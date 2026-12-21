"""Simulated API (mock_apis/): SQLite data, scenario loading, fault injection, rules from policy.json."""

import pytest
from fastapi.testclient import TestClient
from mock_apis.app import create_app
from mock_apis.store import Store

from business_api.contract import BookingStatus, OrderStatus

MM, GYM = "moc-mien-florist", "iron-viet-fitness"
CREATE = {
    "slot_id": "studio@2026-10-21T09:00",
    "customer": {"phone": "0909888777", "full_name": "Đỗ Thị Kiều Oanh"},
    "extra": {"event_type": "wedding", "event_date": "2026-12-20"},
}


def client(workspace, db=":memory:"):
    store = Store(workspace, db)
    return TestClient(create_app(workspace, store)), store


# ---------------------------------------------------------------- dữ liệu


@pytest.mark.parametrize("workspace", [MM, GYM])
def test_seed_data_meets_the_brief(workspace):
    """Brief 2.1: >= 50 customers, >= 100 orders or bookings, across many statuses."""
    _, store = client(workspace)
    assert len(store.all("customers")) >= 50
    records = store.all("orders") + store.all("bookings")
    assert len(records) >= 100
    assert len({r.status for r in records}) >= 3


def test_writes_survive_restart_and_reset_restores_seed(tmp_path):
    db = tmp_path / "mm.db"
    api, _ = client(MM, db)
    code = api.post("/create_booking", json=CREATE).json()["booking"]["code"]

    restarted, store = client(MM, db)  # tắt server, mở lại với cùng file SQLite
    assert store.booking(code) is not None
    restarted.post("/_admin/reset")
    assert store.booking(code) is None


def test_load_scenario_overrides_records_and_clock():
    api, store = client(MM)
    order = store.order("MM10001", "0912345678").model_dump(mode="json")
    order["status"], order["status_label"] = "delivering", "Đang giao"
    api.post(
        "/_admin/load", json={"now": "2026-10-20T09:00:00+07:00", "orders": [order]}
    )
    got = api.post(
        "/get_order", json={"order_code": "MM10001", "phone": "0912345678"}
    ).json()
    assert got["order"]["status"] == OrderStatus.DELIVERING
    assert store.now.day == 20


def test_simulated_fault_then_back_to_normal():
    api, _ = client(MM)
    api.post(
        "/_admin/faults", json={"endpoint": "get_order", "status": 503, "times": 1}
    )
    body = {"order_code": "MM10131", "phone": "0393826437"}
    assert api.post("/get_order", json=body).status_code == 503
    assert api.post("/get_order", json=body).status_code == 200


# ---------------------------------------------------------------- luật nghiệp vụ


def test_dry_run_true_writes_nothing_but_real_write_defaults_to_done():
    """dry_run=true only previews (nothing written); omitting dry_run writes for real."""
    api, store = client(MM)
    before = len(store.all("bookings"))
    preview = api.post("/create_booking", json={**CREATE, "dry_run": True}).json()
    assert preview["outcome"] == "preview" and len(store.all("bookings")) == before
    done = api.post("/create_booking", json=CREATE).json()
    assert done["outcome"] == "done" and len(store.all("bookings")) == before + 1


def test_consultants_are_shared_across_services():
    """Studio and online share 2 consultants (capacity_group): online at 09:00 leaves studio with 1."""
    api, _ = client(MM)
    slots = api.post("/list_available_slots", json={"date": "2026-10-22"}).json()[
        "slots"
    ]
    by_id = {s["slot_id"]: s for s in slots}
    assert (
        by_id["studio@2026-10-22T09:00"]["remaining"] == 1
    )  # TV2024 đặt online lúc 09:00
    assert by_id["studio@2026-10-22T14:00"]["available"] is False


@pytest.mark.parametrize(
    ("code", "phone", "refund"),
    [
        ("TV2001", "0987654321", 4770000),  # còn > 30 ngày: hoàn 100%
        ("TV2005", "0901234567", 1125000),  # còn 20 ngày: hoàn 50%
        ("TV2002", "0905678123", 0),  # còn 12 ngày: không hoàn
    ],
)
def test_deposit_refund_tiers_always_need_approval(code, phone, refund):
    api, _ = client(MM)
    preview = api.post(
        "/cancel_booking", json={"booking_code": code, "phone": phone}
    ).json()
    assert (preview["refund_vnd"], preview["requires_approval"]) == (refund, True)


def test_late_reschedule_needs_approval_then_staff_moves_it():
    api, store = client(MM)  # TV2004: tư vấn online 14:00 hôm nay, còn 6 giờ (< 12 giờ)
    body = {
        "booking_code": "TV2004",
        "phone": "0918222333",
        "new_slot_id": "online@2026-10-20T14:00",
    }
    sent = api.post("/reschedule_booking", json=body)
    assert sent.status_code == 202
    assert store.booking("TV2004").start_at.day == 16  # chưa đổi khi chưa duyệt
    code = sent.json()["request"]["code"]
    api.post(f"/_admin/requests/{code}/decision", json={"decision": "approved"})
    assert store.booking("TV2004").start_at.day == 20


def test_gym_rules_from_policy():
    api, store = client(GYM)
    late = {"booking_code": "BKS002", "phone": "0900000002"}  # PT tối nay, còn 10 giờ
    assert (
        api.post("/cancel_booking", json=late).json()["fee_vnd"] == 200000
    )  # 50% buổi PT
    moved = api.post(
        "/reschedule_booking", json={**late, "new_slot_id": "PT002@2026-10-22T09:00"}
    )
    assert moved.status_code == 409  # PT phải đổi trước 12 giờ
    free = {"booking_code": "BKS003", "phone": "0900000003"}
    assert api.post("/cancel_booking", json=free).json()["outcome"] == "done"
    assert store.booking("BKS003").status == BookingStatus.CANCELLED


def test_gym_booking_needs_matching_member_code():
    api, _ = client(GYM)
    slot = "ZUMBA01@2026-10-26T19:30"
    wrong = {
        "slot_id": slot,
        "customer": {"phone": "0900000005", "member_code": "MB0006"},
    }
    assert api.post("/create_booking", json=wrong).status_code == 422
    right = {
        "slot_id": slot,
        "customer": {"phone": "0900000005", "member_code": "MB0005"},
    }
    assert api.post("/create_booking", json=right).json()["outcome"] == "done"


def test_gym_has_stock_endpoint_with_three_statuses():
    api, _ = client(GYM)
    resp = api.post("/check_stock", json={"query": "foam roller"})
    assert resp.status_code == 200
    items = resp.json()["items"]
    statuses = {s["status"] for i in items for s in i["stock"]}
    assert statuses == {"low_stock"}  # FOAM01: 2 và 1, đều dưới ngưỡng 3
    assert (
        api.post("/check_stock", json={"query": "đai lưng"}).json()["items"][0][
            "stock"
        ][1]["status"]
        == "out_of_stock"
    )
