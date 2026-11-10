"""Anti-hallucination validator: statuses, dates, times and amounts in replies must appear in the tool results."""

import json

from tools import find_ungrounded_facts

ORDER_RESULT = {  # kết quả get_order theo chuẩn API
    "status": "ok",
    "message": "Đã xác minh: mã MM10001 khớp số điện thoại.",
    "data": {
        "order": {
            "code": "MM10001",
            "status": "confirmed",
            "status_label": "Đã xác nhận",
            "total_vnd": 418000,
            "paid_vnd": 418000,
            "payment_status": "paid",
            "fulfillment": {
                "type": "delivery",
                "scheduled_date": "2026-10-20",
                "window_label": "10:00–12:00",
            },
            "items": [
                {"name": "Bó Thương Thương", "quantity": 1, "amount_vnd": 420000}
            ],
            "timeline": [
                {"at": "2026-10-14T20:18:00+07:00", "note": "Đã nhận thanh toán."}
            ],
        }
    },
    "next_step": "Không nói là đã huỷ/đổi xong.",
}


def test_grounded_reply_passes():
    reply = (
        "Dạ đơn MM10001 của anh đã xác nhận và đã thanh toán 418.000đ ạ. Hoa giao ngày 20/10 "
        "trong khung 10:00–12:00, bó hoa 420k, tiệm nhận thanh toán lúc 20h18 ngày 14/10."
    )
    assert find_ungrounded_facts(reply, [ORDER_RESULT]) == []


def test_invented_facts_are_reported():
    reply = "Đơn của anh đang giao, dự kiến tới lúc 15:00 ngày 21/10, tổng 450.000đ ạ."
    assert find_ungrounded_facts(reply, [ORDER_RESULT]) == [
        "số tiền 450.000đ",
        "ngày 21/10",
        "giờ 15:00",
        "trạng thái 'đang giao'",
    ]


def test_money_formats_are_normalised():
    result = {
        "data": {"refund_vnd": 1495000, "fee_vnd": 418000, "deposit_vnd": 2000000}
    }
    reply = "Hoàn 1.495.000 đồng, phí 418k, cọc 2 triệu; tổng 1,5 triệu."
    assert find_ungrounded_facts(reply, [result]) == ["số tiền 1,5triệu"]


def test_status_is_checked_against_enum_values():
    booking = {"data": {"booking": {"status": "cancelled", "status_label": "Đã huỷ"}}}
    assert find_ungrounded_facts("Lịch của chị đã hủy rồi ạ", [booking]) == []
    assert (
        find_ungrounded_facts("lich da huy roi a", [booking]) == []
    )  # không dấu vẫn nhận ra
    assert find_ungrounded_facts("Lịch vẫn đang chờ duyệt ạ", [booking]) == [
        "trạng thái 'chờ duyệt'"
    ]


def test_guidance_text_does_not_count_as_data():
    # next_step có chữ "đã huỷ" nhưng đó là hướng dẫn cho LLM, không phải trạng thái của đơn.
    assert find_ungrounded_facts("Đơn đã huỷ rồi ạ.", [ORDER_RESULT]) == [
        "trạng thái 'đã huỷ'"
    ]


def test_durations_and_common_phrases_are_not_times_or_dates():
    reply = "Còn 10 giờ nữa mới tới giờ giao, shop hỗ trợ 24/7, đổi trước 2h là được ạ."
    assert find_ungrounded_facts(reply, [ORDER_RESULT]) == []


def test_accepts_json_strings_like_tool_messages():
    slots = {
        "data": {"slots": [{"start_at": "2026-10-26T19:00:00+07:00", "remaining": 0}]}
    }
    reply = "Lớp Boxing lúc 19h00 Thứ Hai 26/10 đã kín chỗ ạ."
    assert find_ungrounded_facts(reply, [json.dumps(slots)]) == []


def test_no_tool_result_means_every_fact_is_ungrounded():
    assert find_ungrounded_facts("Đơn giao lúc 9:30 ngày 17/10 ạ.", []) == [
        "ngày 17/10",
        "giờ 09:30",
    ]
