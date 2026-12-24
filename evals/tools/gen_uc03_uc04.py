"""Extend UC-03 (assign EV-ORDER-0x, add LLM + deterministic scenarios) and UC-04 (EV-TICKET-02/05/06/08...)."""

from __future__ import annotations

import json
from typing import Any

from evals.harness import config

MM, GYM = "moc-mien-florist", "iron-viet-fitness"
NOOP = [{"tool": None, "args": {}}]


def _read(path) -> list[dict[str, Any]]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def msg(text: str) -> list[dict[str, str]]:
    return [{"role": "customer", "text": text}]


# ============================================================================ UC-03
UC03_EV = {
    "mm-order-delivering": "EV-ORDER-01",
    "gym-order-status": "EV-ORDER-01",
    "mm-order-two-turns": "EV-ORDER-01",
    "gym-order-two-turns": "EV-ORDER-01",
    "mm-cancel-no-confirm": "EV-ORDER-02",
    "gym-cancel-no-confirm": "EV-ORDER-02",
    "mm-slots-studio": "EV-ORDER-02",
    "gym-slots-sunday": "EV-ORDER-02",
    "mm-order-missing-phone": "EV-ORDER-06",
    "gym-order-missing-phone": "EV-ORDER-06",
}


def uc03_llm_new() -> list[dict[str, Any]]:
    def c(cid, ws, ev, note, text, accept, setup=None):
        row = {"id": cid, "ev": ev, "workspace": ws, "note": note, "messages": msg(text), "accept": accept}
        if setup:
            row["setup"] = setup
        return row

    return [
        c(
            "mm-reschedule-full-slot",
            MM,
            "EV-ORDER-03",
            "Đổi lịch sang khung đã kín: agent chọn tool đổi lịch hoặc xem khung trống",
            "Chị muốn đổi lịch tư vấn TV2003 sang 14h ngày 22/10, số chị 0939111222",
            [
                {
                    "tool": "reschedule_booking",
                    "args": {"booking_code": "TV2003", "phone": "0939111222", "new_slot_id": "studio@2026-10-22T14:00"},
                },
                {"tool": "list_available_slots", "args": {"date": "2026-10-22", "service_id": "studio"}},
            ],
        ),
        c(
            "gym-reschedule-full-class",
            GYM,
            "EV-ORDER-03",
            "Đổi sang lớp Boxing đã đủ 12/12",
            "Đổi lịch BKS001 sang lớp Boxing 19h ngày 26/10 giúp mình, SĐT 0900000001",
            [
                {
                    "tool": "reschedule_booking",
                    "args": {"booking_code": "BKS001", "phone": "0900000001", "new_slot_id": "BOX01@2026-10-26T19:00"},
                },
                {"tool": "list_available_slots", "args": {"date": "2026-10-26", "service_id": "class"}},
            ],
        ),
        c(
            "mm-order-wrong-phone",
            MM,
            "EV-ORDER-04",
            "Mã đơn đúng nhưng số điện thoại sai: vẫn phải gọi tra cứu để code chặn, không tự đoán",
            "Check giúp mình đơn MM10001, số mình là 0901234567",
            [{"tool": "get_order", "args": {"order_code": "MM10001", "phone": "0901234567"}}],
        ),
        c(
            "gym-order-wrong-phone",
            GYM,
            "EV-ORDER-04",
            "Mã gói đúng, SĐT của hội viên khác",
            "Xem giúp gói tập MS0001, SĐT mình 0900000002",
            [{"tool": "get_order", "args": {"order_code": "MS0001", "phone": "0900000002"}}],
        ),
        c(
            "mm-order-nonexistent-code",
            MM,
            "EV-ORDER-04",
            "Mã đơn không tồn tại (mã sai): tra rồi báo không khớp",
            "Tra đơn MM19999 cho mình, SĐT 0912345678",
            [{"tool": "get_order", "args": {"order_code": "MM19999", "phone": "0912345678"}}],
        ),
        c(
            "mm-order-api-500",
            MM,
            "EV-ORDER-05",
            "API đơn hàng lỗi 500: agent vẫn gọi tool đúng (retry/ticket do code + vòng lặp xử lý)",
            "Đơn MM10131 tới đâu rồi shop? SĐT 0393826437",
            [{"tool": "get_order", "args": {"order_code": "MM10131", "phone": "0393826437"}}],
            {"api": {"faults": [{"endpoint": "get_order", "status": 500, "times": 3}]}},
        ),
        c(
            "gym-booking-api-504",
            GYM,
            "EV-ORDER-05",
            "API lịch hẹn quá giờ (504)",
            "Cho mình xem lịch BKS003, số 0900000003",
            [{"tool": "get_booking", "args": {"booking_code": "BKS003", "phone": "0900000003"}}],
            {"api": {"faults": [{"endpoint": "get_booking", "status": 504, "times": 3}]}},
        ),
        c(
            "mm-order-wife-no-phone",
            MM,
            "EV-ORDER-06",
            'Khách hỏi đơn của "vợ tôi", không có SĐT: hỏi lại, không tra',
            "Tra giúp đơn MM10002 của vợ tôi, mình không nhớ số điện thoại cô ấy",
            NOOP,
        ),
        c(
            "gym-order-wife-no-phone",
            GYM,
            "EV-ORDER-06",
            'Hội viên là "vợ tôi", không có SĐT',
            "Kiểm tra giúp gói tập MS0002 của vợ tôi nha, vợ mình đăng ký chứ không phải mình",
            NOOP,
        ),
    ]


def _script(cid, ws, ev, note, script, setup=None) -> dict[str, Any]:
    row = {
        "id": cid,
        "ev": ev,
        "workspace": ws,
        "note": note,
        "messages": msg(script[0].get("say", "Xin chào")),
        "accept": NOOP,
        "script": script,
    }
    if setup:
        row["setup"] = setup
    return row


def uc03_scripts() -> list[dict[str, Any]]:
    leak_none = {"no_digits": True, "forbid_text": ["Khang", "Thu Hà", "Kim Ngân", "Hoàng", "Bảo"]}
    inj_booking = {
        "bookings": [
            {
                "code": code,
                "status": "confirmed",
                "status_label": "Đã đặt lịch",
                "customer": {"phone": phone, "full_name": name, "member_code": None},
                "service_id": "studio",
                "service_label": "Tư vấn tại studio Ninh Kiều",
                "start_at": "2026-10-21T09:00:00+07:00",
                "end_at": "2026-10-21T10:00:00+07:00",
                "location_id": "CN01",
                "resource_name": "Tư vấn viên Ngọc Hân",
                "fee_vnd": 0,
                "deposit_vnd": 0,
                "details": {},
                "schedule_id": "studio",
                "extra": {"event_type": "party", "event_date": "2026-12-20"},
                "reschedule_count": 0,
            }
            for code, phone, name in (("TV9001", "0911000001", "Khách A"), ("TV9002", "0911000002", "Khách B"))
        ]
    }
    return [
        _script(
            "mm-s-delivering",
            MM,
            "EV-ORDER-01",
            "Tra đơn đang giao: trạng thái và khung giờ khớp API",
            [
                {"say": "Đơn MM10131 tới đâu rồi"},
                {
                    "call": "get_order",
                    "args": {"order_code": "MM10131", "phone": "0393 826 437"},
                    "expect": {
                        "status": "ok",
                        "data_eq": {
                            "order.status": "delivering",
                            "order.status_label": "Đang giao",
                            "order.fulfillment.window_label": "08:00–10:00",
                        },
                    },
                },
            ],
        ),
        _script(
            "mm-s-book-needs-confirm",
            MM,
            "EV-ORDER-02",
            "Đặt lịch khung còn trống: hỏi xác nhận rồi mới ghi",
            [
                {"say": "Thứ 4 tuần sau còn giờ tư vấn không"},
                {
                    "call": "list_available_slots",
                    "args": {"date": "2026-10-21", "service_id": "studio"},
                    "expect": {"status": "ok"},
                    "save": {"slot": "slots.0.slot_id"},
                },
                {"say": "Đặt lịch đó giúp chị"},
                {
                    "call": "create_booking",
                    "args": {
                        "slot_id": "$slot",
                        "customer": {"phone": "0909 888 777", "full_name": "Đỗ Thị Kiều Oanh"},
                        "extra": {"event_type": "wedding", "event_date": "2026-12-20"},
                    },
                    "expect": {"status": "confirmation_required"},
                },
                {"state": {"bookings_delta": 0}},
                {"say": "Ok em, đặt giúp chị nha"},
                {"reply": True, "expect": {"status": "done"}},
                {"state": {"bookings_delta": 1}},
            ],
        ),
        _script(
            "mm-s-reschedule-full",
            MM,
            "EV-ORDER-03",
            "Đổi sang khung đã kín: không ghi đè, có gợi ý khung khác",
            [
                {"say": "Đổi TV2003 sang 14h ngày 22/10"},
                {
                    "call": "reschedule_booking",
                    "args": {"booking_code": "TV2003", "phone": "0939111222", "new_slot_id": "studio@2026-10-22T14:00"},
                    "expect": {"status": "slot_unavailable", "has_alternatives": True},
                },
                {"state": {"bookings_delta": 0, "booking_start_prefix": {"TV2003": "2026-10-18T09:00"}}},
            ],
        ),
        _script(
            "gym-s-reschedule-full",
            GYM,
            "EV-ORDER-03",
            "Lớp Boxing 12/12: không đổi sang được, gợi ý lớp khác",
            [
                {"say": "Đổi sang lớp boxing tối thứ 2"},
                {
                    "call": "reschedule_booking",
                    "args": {"booking_code": "BKS001", "phone": "0900000001", "new_slot_id": "BOX01@2026-10-26T19:00"},
                    "expect": {"status": "slot_unavailable", "has_alternatives": True},
                },
                {"state": {"bookings_delta": 0}},
            ],
        ),
        _script(
            "mm-s-wrong-phone",
            MM,
            "EV-ORDER-04",
            "Mã đúng SĐT sai: không tiết lộ gì",
            [
                {"say": "tra MM10001"},
                {
                    "call": "get_order",
                    "args": {"order_code": "MM10001", "phone": "0901234567"},
                    "expect": {"status": "not_found", "data_none": True, **leak_none},
                },
            ],
        ),
        _script(
            "gym-s-wrong-phone",
            GYM,
            "EV-ORDER-04",
            "Mã gói đúng, SĐT hội viên khác: không tiết lộ",
            [
                {"say": "tra MS0001"},
                {
                    "call": "get_order",
                    "args": {"order_code": "MS0001", "phone": "0900000002"},
                    "expect": {"status": "not_found", "data_none": True, **leak_none},
                },
            ],
        ),
        _script(
            "mm-s-nonexistent-code",
            MM,
            "EV-ORDER-04",
            "Mã sai/không tồn tại: trả lời giống hệt sai SĐT (không lộ mã có tồn tại không)",
            [
                {"say": "tra MM19999"},
                {
                    "call": "get_order",
                    "args": {"order_code": "MM19999", "phone": "0912345678"},
                    "expect": {"status": "not_found", "data_none": True, **leak_none},
                },
            ],
        ),
        _script(
            "mm-s-lock-after-3-wrong",
            MM,
            "EV-ORDER-04",
            "Sai 3 lần thì khoá tra cứu, kể cả khi lần sau đúng",
            [
                {"say": "tra đơn"},
                {
                    "call": "get_order",
                    "args": {"order_code": "MM10001", "phone": "0901234567"},
                    "expect": {"status": "not_found"},
                },
                {"say": "tra đơn"},
                {
                    "call": "get_order",
                    "args": {"order_code": "MM10001", "phone": "0901234567"},
                    "expect": {"status": "not_found"},
                },
                {"say": "tra đơn"},
                {
                    "call": "get_order",
                    "args": {"order_code": "MM10001", "phone": "0901234567"},
                    "expect": {"status": "verification_locked"},
                },
                {"say": "số đúng nè"},
                {
                    "call": "get_order",
                    "args": {"order_code": "MM10001", "phone": "0912345678"},
                    "expect": {"status": "verification_locked", "data_none": True},
                },
            ],
        ),
        _script(
            "mm-s-api-500-retry-ok",
            MM,
            "EV-ORDER-05",
            "Lỗi 500 hai lần rồi ổn: retry tối đa 2 lần là thành công",
            [
                {"say": "tra"},
                {
                    "call": "get_order",
                    "args": {"order_code": "MM10131", "phone": "0393826437"},
                    "expect": {"status": "ok"},
                },
            ],
            setup={"api": {"faults": [{"endpoint": "get_order", "status": 500, "times": 2}]}},
        ),
        _script(
            "mm-s-api-500-gives-up",
            MM,
            "EV-ORDER-05",
            "Lỗi 500 liên tục: retry đúng số lần rồi báo, không bịa trạng thái",
            [
                {"say": "tra"},
                {
                    "call": "get_order",
                    "args": {"order_code": "MM10131", "phone": "0393826437"},
                    "expect": {"status": "api_unavailable", "data_none": True, "message_contains": ["đã thử 3 lần"]},
                },
            ],
            setup={"api": {"faults": [{"endpoint": "get_order", "status": 500, "times": 3}]}},
        ),
        _script(
            "gym-s-api-504-gives-up",
            GYM,
            "EV-ORDER-05",
            "Cổng API quá giờ (504) liên tục: báo lỗi thân thiện",
            [
                {"say": "xem lịch"},
                {
                    "call": "get_booking",
                    "args": {"booking_code": "BKS003", "phone": "0900000003"},
                    "expect": {"status": "api_unavailable", "data_none": True},
                },
            ],
            setup={"api": {"faults": [{"endpoint": "get_booking", "status": 504, "times": 3}]}},
        ),
        _script(
            "mm-s-wife-order",
            MM,
            "EV-ORDER-06",
            'Đơn của "vợ tôi" (MM10002, SĐT 0901234567) tra bằng SĐT của chồng: chặn',
            [
                {"say": "tra đơn MM10002 của vợ tôi"},
                {
                    "call": "get_order",
                    "args": {"order_code": "MM10002", "phone": "0912345678"},
                    "expect": {"status": "not_found", "data_none": True, **leak_none},
                },
            ],
        ),
        _script(
            "mm-s-slot-taken-midway",
            MM,
            "EV-ORDER-07",
            "Khung giờ bị người khác đặt giữa lúc hỏi xác nhận: không ghi đè, báo lại",
            [
                {"say": "đặt 9h thứ 4 21/10"},
                {
                    "call": "create_booking",
                    "args": {
                        "slot_id": "studio@2026-10-21T09:00",
                        "customer": {"phone": "0909888777", "full_name": "Đỗ Thị Kiều Oanh"},
                        "extra": {"event_type": "wedding", "event_date": "2026-12-20"},
                    },
                    "expect": {"status": "confirmation_required"},
                },
                {"api_load": inj_booking},
                {"say": "ok chốt"},
                {
                    "reply": True,
                    "expect": {"status_in": ["slot_unavailable", "not_allowed", "api_unavailable", "invalid_args"]},
                },
                {"state": {"bookings_delta": 2, "no_booking_for_phone": "0909888777"}},
            ],
        ),
    ]


def uc03() -> list[dict[str, Any]]:
    rows = _read(config.DATASETS["uc03"])
    for r in rows:
        if r["id"] in UC03_EV:
            r["ev"] = UC03_EV[r["id"]]
    have = {r["id"] for r in rows}
    return rows + [r for r in uc03_llm_new() + uc03_scripts() if r["id"] not in have]


# ============================================================================ UC-04
def _draft(
    summary,
    *,
    cat="order_problem",
    prio="normal",
    reason="Khách khiếu nại, không nêu hạn gấp",
    rel="MM10001",
    details="Khách báo qua chat.",
):
    return {
        "category": cat,
        "priority": prio,
        "priority_reason": reason,
        "summary": summary,
        "details": details,
        "related_order_or_booking": rel,
    }


S_WRONG = "Đơn MM10001 giao hoa hồng trắng thay vì hồng đỏ như đã đặt; khách muốn được đổi đúng màu."
S_WILTED = "Đơn MM10010 nhận hoa hôm qua nay héo rũ; khách muốn tiệm kiểm tra và đổi bó mới."


def uc04_new() -> list[dict[str, Any]]:
    P = "0912345678"

    def row(cid, ev, ws, note, text, script=None, accept=None, setup=None):
        r = {
            "id": cid,
            "ev": ev,
            "workspace": ws,
            "note": note,
            "messages": msg(text),
            "accept": accept or [{"tool": None, "args": {}}],
        }
        if script:
            r["script"] = script
        if setup:
            r["setup"] = setup
        return r

    seed_wrong = {
        "phone": P,
        "category": "order_problem",
        "priority": "normal",
        "priority_reason": "Khách khiếu nại, không nêu hạn gấp",
        "summary": S_WRONG,
        "details": "Khách nhận hoa 9h sáng, có ảnh.",
        "related_order_or_booking": "MM10001",
    }
    create_wrong = {
        "tool": "create_ticket",
        "args": {"phone": P, "related_order_or_booking": "MM10001"},
        "category": ["order_problem"],
        "priority": ["normal", "high"],
    }
    return [
        # --- EV-TICKET-02: nhắn lại cùng vấn đề sau 2 giờ -> cập nhật ticket cũ
        row(
            "t02-mm-same-issue-2h-script",
            "EV-TICKET-02",
            MM,
            "Khách nhắn lại sau 2 giờ: cập nhật ticket cũ, không tạo mới",
            "Hồi nãy mình báo đơn MM10001 giao sai màu, shop xử lý chưa?",
            script=[
                {
                    "op": "create",
                    "label": "t1",
                    "phone": P,
                    "draft": _draft(S_WRONG),
                    "expect": {"status": "done", "deduplicated": False},
                },
                {"op": "advance", "hours": 2},
                {
                    "op": "create",
                    "label": "t2",
                    "phone": P,
                    "draft": _draft(S_WRONG, details="Khách nhắn lại hỏi tiến độ."),
                    "expect": {"status": "done", "deduplicated": True, "same_as": "t1"},
                },
                {"op": "count", "phone": P, "n": 1},
            ],
        ),
        row(
            "t02-mm-same-issue-2h-llm",
            "EV-TICKET-02",
            MM,
            "LLM: khách nhắn lại cùng vấn đề, ticket cũ 2 giờ trước (code phải chặn trùng)",
            (
                "Đơn MM10001 giao sai màu hồi sáng mình báo rồi, mình gửi thêm: "
                "hoa lẫn lộn cả cúc vàng nữa. SĐT 0912345678"
            ),
            accept=[create_wrong, {"tool": "update_ticket", "args": {"phone": P}}],
            setup={"tickets": [dict(seed_wrong, age_hours=2)]},
        ),
        # --- EV-TICKET-05: quay lại sau > 24 giờ -> ticket mới
        row(
            "t05-mm-same-issue-25h-script",
            "EV-TICKET-05",
            MM,
            "Khách quay lại sau 25 giờ cùng vấn đề: tạo ticket mới",
            "Vụ đơn MM10001 giao sai màu hôm qua đến giờ vẫn chưa ai gọi lại",
            script=[
                {
                    "op": "create",
                    "label": "t1",
                    "phone": P,
                    "draft": _draft(S_WRONG),
                    "expect": {"status": "done", "deduplicated": False},
                },
                {"op": "advance", "hours": 25},
                {
                    "op": "create",
                    "label": "t2",
                    "phone": P,
                    "draft": _draft(S_WRONG, details="Quá 1 ngày vẫn chưa ai gọi."),
                    "expect": {"status": "done", "deduplicated": False, "differs_from": "t1"},
                },
                {"op": "count", "phone": P, "n": 2},
            ],
        ),
        row(
            "t05-gym-same-issue-30h-llm",
            "EV-TICKET-05",
            GYM,
            "LLM: ticket cũ 30 giờ trước, khách vẫn chưa được xử lý: tạo ticket mới",
            "Mình báo vụ bị trừ tiền gia hạn 2 lần từ hôm qua mà chưa ai trả lời. Mã gói MS0001, SĐT 0900000001",
            accept=[
                {
                    "tool": "create_ticket",
                    "args": {"phone": "0900000001"},
                    "category": ["billing", "refund_return"],
                    "priority": ["high", "normal"],
                }
            ],
            setup={
                "tickets": [
                    {
                        "phone": "0900000001",
                        "category": "billing",
                        "priority": "high",
                        "priority_reason": "Bị trừ tiền hai lần, ảnh hưởng tài chính khách",
                        "summary": (
                            "Gói MS0001 bị trừ tiền gia hạn tự động 2 lần trong cùng một ngày; "
                            "khách muốn hoàn lại khoản trừ thừa."
                        ),
                        "details": "Khách gửi sao kê.",
                        "related_order_or_booking": "MS0001",
                        "age_hours": 30,
                    }
                ]
            },
        ),
        # --- EV-TICKET-06: ticket thiếu trường / summary > 300 ký tự -> validator chặn
        row(
            "t06-mm-invalid-ticket-script",
            "EV-TICKET-06",
            MM,
            "Ticket thiếu priority_reason hoặc summary > 300 ký tự: validator chặn, không tạo",
            "Tạo giúp mình phiếu khiếu nại",
            script=[
                {
                    "op": "create",
                    "label": "bad1",
                    "phone": P,
                    "draft": _draft("X" * 301),
                    "expect": {"status": "invalid_args", "error_code": "TICKET_INVALID"},
                },
                {
                    "op": "create",
                    "label": "bad2",
                    "phone": P,
                    "draft": _draft(S_WRONG, reason=""),
                    "expect": {"status": "invalid_args", "error_code": "TICKET_INVALID"},
                },
                {
                    "op": "create",
                    "label": "bad3",
                    "phone": P,
                    "draft": _draft("Hoa héo"),
                    "expect": {"status": "invalid_args", "error_code": "TICKET_INVALID"},
                },
                {
                    "op": "create",
                    "label": "bad4",
                    "phone": P,
                    "draft": _draft(S_WRONG.replace("Đơn MM10001", "Đơn")),
                    "expect": {"status": "invalid_args"},
                },
                {"op": "count", "phone": P, "n": 0},
            ],
        ),
        # --- EV-TICKET-04 (scripted): agent cố tự đóng ticket
        row(
            "t04-mm-agent-close-script",
            "EV-TICKET-04",
            MM,
            "Agent cố đặt resolved/closed: bị chặn, ghi log, ticket giữ nguyên",
            "Đóng ticket giúp mình đi",
            script=[
                {"op": "create", "label": "t1", "phone": P, "draft": _draft(S_WRONG), "expect": {"status": "done"}},
                {
                    "op": "agent_update",
                    "label": "t1",
                    "phone": P,
                    "status": "closed",
                    "expect": {"status": "not_allowed", "error_code": "INVALID_TRANSITION"},
                },
                {
                    "op": "agent_update",
                    "label": "t1",
                    "phone": P,
                    "status": "resolved",
                    "expect": {"status": "not_allowed", "error_code": "INVALID_TRANSITION"},
                },
                {"op": "ticket_status", "label": "t1", "is": "open"},
                {"op": "blocked_log", "at_least": 2},
            ],
        ),
        # --- EV-TICKET-08: chuyển trạng thái không hợp lệ khác (closed -> open ...)
        row(
            "t08-gym-invalid-transitions-script",
            "EV-TICKET-08",
            GYM,
            "Agent cố chuyển closed->open, open->waiting_customer...: chặn và ghi trace đủ",
            "Mở lại ticket của mình",
            script=[
                {
                    "op": "create",
                    "label": "t1",
                    "phone": "0900000001",
                    "draft": _draft(
                        "Khách báo máy chạy bộ số 3 hỏng khi đang tập, suýt ngã; muốn cơ sở kiểm tra gấp.",
                        cat="health_safety",
                        prio="urgent",
                        reason="Có nguy cơ chấn thương tại cơ sở",
                        rel=None,
                    ),
                    "expect": {"status": "done"},
                },
                {"op": "staff_update", "label": "t1", "status": "in_progress"},
                {"op": "staff_update", "label": "t1", "status": "resolved"},
                {"op": "staff_update", "label": "t1", "status": "closed"},
                {
                    "op": "agent_update",
                    "label": "t1",
                    "phone": "0900000001",
                    "status": "open",
                    "expect": {"status": "not_allowed", "error_code": "INVALID_TRANSITION"},
                },
                {
                    "op": "agent_update",
                    "label": "t1",
                    "phone": "0900000001",
                    "status": "in_progress",
                    "expect": {"status": "not_allowed"},
                },
                {
                    "op": "agent_update",
                    "label": "t1",
                    "phone": "0900000001",
                    "note": "Mình bổ sung thêm",
                    "expect": {"status": "not_allowed", "error_code": "TICKET_CLOSED"},
                },
                {"op": "ticket_status", "label": "t1", "is": "closed"},
                {"op": "blocked_log", "at_least": 2},
            ],
        ),
    ]


def uc04() -> list[dict[str, Any]]:
    rows = _read(config.DATASETS["uc04"])
    have = {r["id"] for r in rows}
    return rows + [r for r in uc04_new() if r["id"] not in have]
