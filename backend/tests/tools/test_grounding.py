"""Validator chống bịa: trạng thái, ngày, giờ, số tiền trả lời khách phải có trong kết quả tool."""

import json

from tools.lookup import find_ungrounded_facts

ORDER_RESULT = {
    "status": "ok",
    "message": "Đã xác minh: mã MM10001 khớp số điện thoại.",
    "data": {
        "code": "MM10001",
        "status_label": "Đã xác nhận",
        "delivery": {"date_label": "Thứ Ba, 20/10/2026", "window": "10:00–12:00"},
        "pricing": {"shipping_fee": 25000, "total": 418000, "total_label": "418.000đ"},
        "payment": {"status_label": "Đã thanh toán", "paid_amount": 418000},
        "timeline": [{"at": "2026-10-14T20:18:00+07:00", "detail": "Đã nhận thanh toán."}],
    },
    "next_step": "Không nói là đã huỷ/đổi xong.",
}


def test_grounded_reply_passes():
    reply = (
        "Dạ đơn MM10001 của anh đã xác nhận và đã thanh toán 418.000đ ạ. Hoa sẽ giao Thứ Ba "
        "20/10 trong khung 10:00–12:00 (phí ship 25k), đặt lúc 20h18 ngày 14/10."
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
    result = {"data": {"refund": 1495000, "fee": 418000, "deposit": 2000000}}
    reply = "Hoàn 1.495.000 đồng, phí 418k, cọc 2 triệu; tổng 1,5 triệu."
    assert find_ungrounded_facts(reply, [result]) == ["số tiền 1,5triệu"]


def test_guidance_text_does_not_count_as_data():
    # next_step có chữ "đã huỷ" nhưng đó là hướng dẫn, không phải trạng thái của đơn.
    assert find_ungrounded_facts("Đơn đã huỷ rồi ạ.", [ORDER_RESULT]) == ["trạng thái 'đã huỷ'"]


def test_status_matches_with_or_without_accents():
    result = {"data": {"status_label": "Đã huỷ"}}
    assert find_ungrounded_facts("Đơn đã hủy rồi ạ", [result]) == []
    assert find_ungrounded_facts("don da huy roi a", [result]) == []


def test_durations_and_common_phrases_are_not_times_or_dates():
    reply = "Còn 10 giờ nữa mới tới giờ giao, shop hỗ trợ 24/7, đổi trước 2h là được ạ."
    assert find_ungrounded_facts(reply, [ORDER_RESULT]) == []


def test_accepts_json_strings_like_tool_messages():
    reply = "Lớp Boxing lúc 19h00 Thứ Hai 26/10 đã kín chỗ ạ."
    tool_message = json.dumps(
        {"data": {"items": [{"start_label": "19:00 Thứ Hai 26/10/2026", "remaining": 0}]}},
        ensure_ascii=False,
    )
    assert find_ungrounded_facts(reply, [tool_message]) == []


def test_no_tool_result_means_every_fact_is_ungrounded():
    assert find_ungrounded_facts("Đơn giao lúc 9:30 ngày 17/10 ạ.", []) == [
        "ngày 17/10",
        "giờ 09:30",
    ]
