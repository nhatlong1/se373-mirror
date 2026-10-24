"""Chạy 4 tool đọc với API giả lập THẬT của 2 tiệm (fixture moc_mien / gym trong conftest.py).

Gồm các eval case tối thiểu của UC-03 phần tra cứu: tra đơn đang giao, mã đúng nhưng SĐT sai,
khách hỏi đơn của "vợ tôi" mà SĐT không khớp, API không phản hồi.
"""

import json
import re

import pytest
from tools.api_client import BusinessApiClient
from tools.booking import TurnContext, build_booking_service
from tools.booking.confirmation import ConfirmationGate, PendingActionStore
from tools.lookup import IdentityGuard, build_lookup_service

MM = "moc-mien-florist"
GYM = "iron-viet-fitness"


def lookup(workspace_id, api, guard=None):
    guard = guard or IdentityGuard()
    return build_lookup_service(workspace_id, guard, api=BusinessApiClient(api.url))


def ctx(workspace_id, conversation="conv"):
    return TurnContext(workspace_id, conversation, 1, "...", "run-1")


def order(service, code, phone, conversation="conv"):
    query = service.adapter.OrderQuery(order_code=code, phone=phone)
    return service.get_order(ctx(service.adapter.workspace_id, conversation), query)


def booking(service, code, phone, conversation="conv"):
    query = service.adapter.BookingQuery(booking_code=code, phone=phone)
    return service.get_booking(ctx(service.adapter.workspace_id, conversation), query)


# ============================================================================ Mộc Miên Florist


def test_moc_mien_order_being_delivered(moc_mien):
    result = order(lookup(MM, moc_mien), "MM10131", "0393 826 437")
    assert result.status == "ok"
    assert (result.data["status"], result.data["status_label"]) == ("delivering", "Đang giao")
    assert result.data["pricing"]["total_label"] == "2.375.000đ"
    assert "card_message" not in json.dumps(result.data)


def test_moc_mien_booking_lookup_has_policy_notes(moc_mien):
    result = booking(lookup(MM, moc_mien), "TV2002", "0905678123")
    assert result.status == "ok"
    assert result.data["status_label"] == "Đã ký hợp đồng"
    assert result.data["policy_notes"]["cancel"]["requires_approval"] is True


# Mỗi dòng: (workspace, tool, mã, SĐT) không khớp. Thông tin thật của các mã này trong mock API:
# MM10001 Khang 0912345678, MM10002 Thu Hà 0901234567, TV2002 Kim Ngân 0905678123,
# MS0001 / BKS001 hội viên MB0001 0900000001.
MISMATCHES = [
    (MM, "get_order", "MM10001", "0901234567"),  # mã đúng, SĐT sai
    (MM, "get_order", "MM10002", "0912345678"),  # "đơn của vợ tôi": SĐT của chồng
    (MM, "get_order", "MM10001", "0976543210"),  # SĐT người nhận hoa không dùng để xác minh
    (MM, "get_order", "MM19999", "0912345678"),  # mã không tồn tại
    (MM, "get_booking", "TV2002", "0912345678"),
    (MM, "get_booking", "TV2999", "0905678123"),
    (GYM, "get_order", "MS0001", "0900000002"),
    (GYM, "get_order", "MS9999", "0900000001"),
    (GYM, "get_booking", "BKS001", "0900000002"),
    (GYM, "get_booking", "BKS999", "0900000001"),
]


@pytest.mark.parametrize(("workspace", "tool", "code", "phone"), MISMATCHES)
def test_every_mismatch_is_blocked_and_reveals_nothing(moc_mien, gym, workspace, tool, code, phone):
    service = lookup(workspace, moc_mien if workspace == MM else gym)
    result = (order if tool == "get_order" else booking)(service, code, phone)
    dumped = result.dump()

    assert result.status == "not_found"
    assert set(dumped) == {"status", "message", "error_code", "next_step"}
    text = json.dumps(dumped, ensure_ascii=False)
    assert not re.search(r"\d{3,}", text)  # không mã, số tiền, SĐT, ngày tháng năm nào
    assert not any(name in text for name in ("Khang", "Thu Hà", "Kim Ngân", "Hoàng"))


def test_moc_mien_wrong_phone_and_unknown_code_answer_the_same(moc_mien):
    service = lookup(MM, moc_mien)
    wrong_phone = order(service, "MM10001", "0901234567", "a").dump()
    unknown = order(service, "MM19999", "0912345678", "b").dump()
    assert wrong_phone == unknown


def test_moc_mien_three_wrong_attempts_then_locked(moc_mien):
    service = lookup(MM, moc_mien)
    for _ in range(2):
        assert order(service, "MM10001", "0901234567").status == "not_found"
    assert order(service, "MM10001", "0901234567").status == "verification_locked"
    assert order(service, "MM10001", "0912345678").status == "verification_locked"


def test_moc_mien_stock(moc_mien):
    service = lookup(MM, moc_mien)
    result = service.check_stock(service.adapter.StockQuery(keyword="tulip"))
    stock = {i["sku"]: i["stock"] for i in result.data["items"]}
    assert stock["BH06"]["Ninh Kiều"]["status_label"] == "Còn hàng"
    assert stock["BH06"]["Cái Răng"]["status_label"] == "Hết hàng"


def test_moc_mien_list_available_slots_is_still_public(moc_mien, tmp_path):
    gate = ConfirmationGate(PendingActionStore(tmp_path / "pending.db"))
    service = build_booking_service(MM, gate, api=BusinessApiClient(moc_mien.url))
    result = service.list_available_slots(service.adapter.SlotQuery(date="2026-10-21"))
    assert result.status == "ok" and result.data["available"]


# ============================================================================ Iron Việt Fitness


def test_gym_membership_lookup(gym):
    result = order(lookup(GYM, gym), "ms0001", "0900000001")
    assert result.status == "ok"
    assert (result.data["plan_name"], result.data["status_label"]) == ("Vé Ngày", "Đang hoạt động")
    assert "phone" not in json.dumps(result.data)


def test_gym_booking_lookup(gym):
    result = booking(lookup(GYM, gym), "BKS001", "0900000001")
    assert result.status == "ok"
    assert result.data["activity_name"] == "Boxing Nâng Cao"
    assert result.data["start_label"] == "19:00 Thứ Tư 21/10/2026"


def test_gym_full_class_shows_zero_seats(gym):
    service = lookup(GYM, gym)
    result = service.check_stock(service.adapter.StockQuery(date="2026-10-26", activity_id="BOX01"))
    [box] = result.data["items"]
    assert (box["remaining"], box["available"]) == (0, False)


# ============================================================================ API không phản hồi


def test_unreachable_api_is_reported_without_inventing_state(unused_url):
    dead = BusinessApiClient(unused_url, backoff_seconds=0)
    guard = IdentityGuard()
    service = build_lookup_service(MM, guard, api=dead)
    result = order(service, "MM10001", "0912345678")
    assert result.status == "api_unavailable"
    assert "đã thử 3 lần" in result.message and result.data is None
    assert guard.history(MM, "conv") == []
