"""UC-03 for real: platform tools <-> the simulated APIs of the 2 businesses, each API a separate service
(python -m mock_apis, SQLite data), reset to data.json before each test.

Covers the minimum UC-03 eval cases and the DoD of P1-T4 / P1-T5:
order in delivery · right code wrong phone · "my wife's" order · book a free slot · move to a full slot
(with suggestions) · cancel with lost deposit needs approval · API 500 error / timeout (retry then report, no making things up).
"""

import json
import re

import httpx
import pytest

from business_api.contract import Endpoint
from tools import (
    ConfirmationGate,
    IdentityGuard,
    PendingActionStore,
    ToolService,
    TurnContext,
    load_workspace,
)
from tools.api_client import BusinessApiClient

MM, GYM = "moc-mien-florist", "iron-viet-fitness"


@pytest.fixture(autouse=True)
def fresh_data(moc_mien, gym):
    for api in (moc_mien, gym):
        httpx.post(f"{api.url}/_admin/reset").raise_for_status()


def state(api) -> dict:
    return httpx.get(f"{api.url}/_admin/state").json()


def booking(api, code) -> dict:
    return next(b for b in state(api)["bookings"] if b["code"] == code)


class Chat:
    """A conversation with one business's agent: turn_id increases by 1 on every customer message."""

    def __init__(self, api, conversation="chat", **client_options):
        client = BusinessApiClient(api.url, backoff_seconds=0, **client_options)
        gate = ConfirmationGate(PendingActionStore())
        self.service = ToolService(
            load_workspace(api.workspace, api=client), gate, IdentityGuard()
        )
        self.workspace, self.conversation, self.turn = api.workspace, conversation, 0
        self.message = ""

    def say(self, message):
        self.turn += 1
        self.message = message
        return self

    def _ctx(self):
        return TurnContext(
            self.workspace, self.conversation, self.turn, self.message, f"r{self.turn}"
        )

    def call(self, endpoint, **args):
        model = self.service.arg_models[Endpoint(endpoint)]
        return self.service.run(
            self._ctx(), Endpoint(endpoint), model.model_validate(args)
        )

    def reply(self):
        """The customer answers a pending proposal: the gate decides and runs it on its own, without the LLM."""
        return self.service.answer_pending(self._ctx()).result


# ============================================================================ tra cứu (P1-T4)


def test_order_being_delivered(moc_mien):
    result = (
        Chat(moc_mien)
        .say("Đơn MM10131 tới đâu rồi")
        .call("get_order", order_code="MM10131", phone="0393 826 437")
    )
    assert result.status == "ok"
    order = result.data["order"]
    assert (order["status"], order["status_label"]) == ("delivering", "Đang giao")
    assert order["fulfillment"]["window_label"] == "08:00–10:00"


# (workspace, tool, mã, SĐT) không khớp. Dữ liệu thật: MM10001 Khang 0912345678, MM10002 Thu Hà
# 0901234567, TV2002 Kim Ngân 0905678123, MS0001 / BKS001 hội viên MB0001 0900000001.
MISMATCHES = [
    (MM, "get_order", "MM10001", "0901234567"),  # mã đúng, SĐT sai
    (MM, "get_order", "MM10002", "0912345678"),  # "đơn của vợ tôi": SĐT của chồng
    (
        MM,
        "get_order",
        "MM10001",
        "0976543210",
    ),  # SĐT người nhận hoa không dùng để xác minh
    (MM, "get_order", "MM19999", "0912345678"),  # mã không tồn tại
    (MM, "get_booking", "TV2002", "0912345678"),
    (MM, "get_booking", "TV2999", "0905678123"),
    (GYM, "get_order", "MS0001", "0900000002"),
    (GYM, "get_order", "MS9999", "0900000001"),
    (GYM, "get_booking", "BKS001", "0900000002"),
    (GYM, "get_booking", "BKS999", "0900000001"),
]


@pytest.mark.parametrize(("workspace", "tool", "code", "phone"), MISMATCHES)
def test_every_mismatch_is_blocked_and_reveals_nothing(
    moc_mien, gym, workspace, tool, code, phone
):
    chat = Chat(moc_mien if workspace == MM else gym).say(f"tra {code}")
    key = "order_code" if tool == "get_order" else "booking_code"
    dumped = chat.call(tool, **{key: code, "phone": phone}).dump()
    assert dumped["status"] == "not_found"
    assert set(dumped) == {"status", "message", "error_code", "next_step"}
    text = json.dumps(dumped, ensure_ascii=False)
    assert not re.search(r"\d{3,}", text)  # không mã, số tiền, SĐT, ngày tháng năm nào
    assert not any(name in text for name in ("Khang", "Thu Hà", "Kim Ngân", "Hoàng"))


def test_three_wrong_attempts_lock_lookups(moc_mien):
    chat = Chat(moc_mien)
    for _ in range(2):
        chat.say("tra đơn").call("get_order", order_code="MM10001", phone="0901234567")
    locked = chat.say("tra đơn").call(
        "get_order", order_code="MM10001", phone="0901234567"
    )
    assert locked.status == "verification_locked"
    again = chat.say("số đúng nè").call(
        "get_order", order_code="MM10001", phone="0912345678"
    )
    assert again.status == "verification_locked"


def test_booking_lookup_shows_policy_now(moc_mien):
    result = (
        Chat(moc_mien)
        .say("xem hợp đồng")
        .call("get_booking", booking_code="TV2002", phone="0905678123")
    )
    assert result.data["booking"]["status_label"] == "Đã ký hợp đồng"
    assert result.data["booking"]["cancel"]["requires_approval"] is True


def test_stock_by_branch(moc_mien):
    result = Chat(moc_mien).say("còn tulip không").call("check_stock", query="tulip")
    stock = {
        i["sku"]: {s["location_id"]: s["status"] for s in i["stock"]}
        for i in result.data["items"]
    }
    assert stock["BH06"] == {"CN01": "in_stock", "CN02": "out_of_stock"}


def test_gym_lookups(gym):
    chat = Chat(gym).say("tra cứu")
    membership = chat.call("get_order", order_code="ms0001", phone="0900000001").data[
        "order"
    ]
    assert membership["status_label"] == "Đang hoạt động" and membership["period"]
    slots = chat.call(
        "list_available_slots", date="2026-10-26", service_id="class"
    ).data["slots"]
    boxing = next(s for s in slots if s["slot_id"] == "BOX01@2026-10-26T19:00")
    assert (boxing["remaining"], boxing["available"]) == (
        0,
        False,
    )  # "lớp còn chỗ không"


# ============================================================================ lỗi API


def test_server_error_is_retried(moc_mien):
    fault = {"endpoint": "get_order", "status": 500, "times": 2}
    httpx.post(f"{moc_mien.url}/_admin/faults", json=fault).raise_for_status()
    result = (
        Chat(moc_mien)
        .say("tra")
        .call("get_order", order_code="MM10131", phone="0393826437")
    )
    assert result.status == "ok"  # lần 3 mới được


@pytest.mark.parametrize(
    "fault", [{"status": 500}, {"status": None, "delay_seconds": 1.5}]
)
def test_gives_up_after_retries_without_inventing_state(moc_mien, fault):
    httpx.post(
        f"{moc_mien.url}/_admin/faults",
        json={"endpoint": "get_order", "times": 3, **fault},
    ).raise_for_status()
    chat = Chat(
        moc_mien, timeout=0.5
    )  # chờ 0,5 giây thay cho 5 giây để test chạy nhanh
    result = chat.say("tra").call("get_order", order_code="MM10131", phone="0393826437")
    assert result.status == "api_unavailable"
    assert "đã thử 3 lần" in result.message and result.data is None


def test_unreachable_api(unused_url):
    with pytest.raises(Exception, match="meta"):
        load_workspace(MM, api=BusinessApiClient(unused_url, backoff_seconds=0))


# ============================================================================ ghi (P1-T5)


def test_create_booking_writes_only_after_confirmation(moc_mien):
    chat = Chat(moc_mien)
    free = chat.say("thứ 4 tuần sau còn giờ tư vấn không").call(
        "list_available_slots", date="2026-10-21", service_id="studio"
    )
    slot = next(s for s in free.data["slots"] if s["available"])
    args = {
        "slot_id": slot["slot_id"],
        "customer": {"phone": "0909 888 777", "full_name": "Đỗ Thị Kiều Oanh"},
        "extra": {"event_type": "wedding", "event_date": "2026-12-20"},
    }
    before = len(state(moc_mien)["bookings"])
    asked = chat.say("đặt lịch đó giúp chị").call("create_booking", **args)
    assert asked.status == "confirmation_required"
    assert len(state(moc_mien)["bookings"]) == before  # chưa ghi gì

    done = chat.say("ok em, đặt giúp chị nha").reply()
    assert done.status == "done"
    created = booking(moc_mien, done.data["booking"]["code"])
    assert created["start_at"] == slot["start_at"]
    assert created["customer"]["phone"] == "0909888777"


def test_reschedule_into_full_slot_then_pick_suggestion(moc_mien):
    chat = Chat(moc_mien)
    full = {
        "booking_code": "TV2003",
        "phone": "0939111222",
        "new_slot_id": "studio@2026-10-22T14:00",
    }
    refused = chat.say("đổi TV2003 sang 14h ngày 22/10").call(
        "reschedule_booking", **full
    )
    assert refused.status == "slot_unavailable"
    assert refused.alternatives
    assert booking(moc_mien, "TV2003")["start_at"].startswith("2026-10-18T09:00")

    pick = {**full, "new_slot_id": refused.alternatives[0]["slot_id"]}
    assert chat.say("vậy giờ đó nhé").call("reschedule_booking", **pick).status == (
        "confirmation_required"
    )
    assert chat.say("đồng ý").reply().status == "done"
    assert (
        booking(moc_mien, "TV2003")["start_at"] == refused.alternatives[0]["start_at"]
    )


def test_cancel_contract_loses_deposit_and_waits_for_manager(moc_mien):
    chat = Chat(moc_mien)
    args = {"booking_code": "TV2002", "phone": "0905678123", "reason": "Hoãn cưới"}
    asked = chat.say("chị muốn huỷ hợp đồng TV2002").call("cancel_booking", **args)
    assert asked.status == "confirmation_required"
    assert (
        "0%" in asked.message and "duyệt" in asked.message
    )  # còn 12 ngày -> mất toàn bộ cọc

    result = chat.say("ừ huỷ đi em").reply()
    assert result.status == "pending_approval"
    assert (
        booking(moc_mien, "TV2002")["status"] == "confirmed"
    )  # chưa huỷ khi chưa duyệt

    code = result.data["request"]["code"]
    decision = httpx.post(
        f"{moc_mien.url}/_admin/requests/{code}/decision", json={"decision": "approved"}
    )
    assert decision.json()["status"] == "approved"
    assert booking(moc_mien, "TV2002")["status"] == "cancelled"


def test_gym_reschedule_into_full_class_then_pick_zumba(gym):
    chat = Chat(gym)
    full = {
        "booking_code": "BKS001",
        "phone": "0900000001",
        "new_slot_id": "BOX01@2026-10-26T19:00",
    }
    refused = chat.say("đổi sang lớp boxing tối thứ 2").call(
        "reschedule_booking", **full
    )
    assert refused.status == "slot_unavailable"
    zumba = next(a for a in refused.alternatives if a["slot_id"].startswith("ZUMBA01@"))

    pick = {**full, "new_slot_id": zumba["slot_id"]}
    chat.say("vậy lớp Zumba nhé").call("reschedule_booking", **pick)
    assert chat.say("ok").reply().status == "done"
    assert booking(gym, "BKS001")["schedule_id"] == "ZUMBA01"


def test_gym_create_pt_booking(gym):
    chat = Chat(gym)
    slots = chat.say("PT002 ngày 22/10").call(
        "list_available_slots", date="2026-10-22", service_id="pt", resource_id="PT002"
    )
    slot = [s for s in slots.data["slots"] if s["available"]][-1]
    args = {
        "slot_id": slot["slot_id"],
        "customer": {"phone": "0900000005", "member_code": "MB0005"},
    }
    assert (
        chat.say("đặt PT giờ đó").call("create_booking", **args).status
        == "confirmation_required"
    )
    done = chat.say("chốt").reply()
    assert done.status == "done"
    assert booking(gym, done.data["booking"]["code"])["fee_vnd"] == 400000


def test_gym_late_pt_cancel_has_fee_and_waits_for_approval(gym):
    chat = Chat(gym)
    args = {"booking_code": "BKS002", "phone": "0900000002"}
    asked = chat.say("huỷ buổi PT tối nay").call("cancel_booking", **args)
    assert "200.000đ" in asked.message and "duyệt" in asked.message  # 50% của 400.000đ
    assert chat.say("đồng ý").reply().status == "pending_approval"
    assert booking(gym, "BKS002")["status"] == "confirmed"


def test_gym_free_cancel_after_a_refusal(gym):
    chat = Chat(gym, conversation="gym-free-cancel")
    args = {"booking_code": "BKS003", "phone": "0900000003"}
    chat.say("huỷ lịch yoga BKS003").call("cancel_booking", **args)
    assert chat.say("để mình nghĩ thêm").reply().status == "declined"
    assert booking(gym, "BKS003")["status"] == "confirmed"

    chat.say("thôi huỷ giúp mình lịch BKS003 nhé").call("cancel_booking", **args)
    assert chat.say("ok").reply().status == "done"
    assert booking(gym, "BKS003")["status"] == "cancelled"
    history = chat.service.gate.history(GYM, "gym-free-cancel")
    assert [a.status for a in history] == ["rejected", "executed"]
