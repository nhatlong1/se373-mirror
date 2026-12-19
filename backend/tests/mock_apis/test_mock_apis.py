"""Simulated API (mock_apis/): SQLite data, scenario loading, fault injection, rules from policy.json."""

import pytest
from fastapi.testclient import TestClient
from mock_apis.app import create_app, drop_capabilities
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


# ---------------------------------------------------------------- danh mục sản phẩm (list_products)


@pytest.mark.parametrize("workspace", [MM, GYM])
def test_every_product_belongs_to_a_declared_group(workspace):
    _, store = client(workspace)
    groups = {c.id for c in store.meta.product.categories}
    assert {p.category for p in store.all("products")} == groups


def test_catalog_search_filters_by_words_group_and_price():
    api, _ = client(MM)
    roses = api.post("/list_products", json={"query": "hoa hồng", "max_price_vnd": 500000}).json()
    assert roses["items"] and all(i["price_vnd"] <= 500000 for i in roses["items"])
    assert roses["total"] == len(roses["items"])
    assert {i["category"] for i in api.post("/list_products", json={"category": "chia-buon"}).json()["items"]} == {
        "chia-buon"
    }
    everything = api.post("/list_products", json={}).json()
    assert everything["total"] == 50 and len(everything["items"]) == 20  # tối đa 20, total cho biết còn nữa
    assert everything["items"][0]["sku"] == "BH01"  # giữ thứ tự danh mục của tiệm
    tulip = api.post("/list_products", json={"sku": "bh06"}).json()["items"]
    assert [i["sku"] for i in tulip] == ["BH06"] and "tháng 10" in tulip[0]["description"]


def test_catalog_falls_back_to_best_partial_match():
    api, _ = client(GYM)
    # "găng tay đỏ": không sản phẩm nào có đủ 3 từ -> trả các găng tay (khớp nhiều từ nhất) thay vì rỗng.
    items = api.post("/list_products", json={"query": "găng tay đỏ"}).json()["items"]
    assert {i["sku"] for i in items[:2]} == {"GT01", "GT02"}
    nothing = api.post("/list_products", json={"query": "xyz"}).json()
    assert nothing["items"] == [] and nothing["total"] == 0


def test_without_flag_hides_groups_from_meta_and_drops_their_endpoints():
    store = Store(MM, ":memory:")
    store.meta = drop_capabilities(store.meta, ["product", "stock", "request"])
    api = TestClient(create_app(MM, store))
    meta = api.get("/meta").json()
    assert "product" not in meta and "stock" not in meta and not meta.get("request_types")
    assert meta["order"] and meta["booking"]  # nhóm khác giữ nguyên
    assert api.post("/list_products", json={}).status_code == 404
    assert api.post("/check_stock", json={"query": "hồng"}).status_code == 404
