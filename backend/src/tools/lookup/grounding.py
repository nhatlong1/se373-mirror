"""Validator chống bịa thông tin đơn / lịch (UC-03 tiêu chí 3).

Sau khi LLM soạn câu trả lời, đối chiếu mọi SỐ TIỀN, NGÀY, GIỜ và TRẠNG THÁI trong câu trả lời với
kết quả tool của lượt đó. Thông tin nào không có trong kết quả tool thì coi là bịa: graph cho LLM
soạn lại hoặc chuyển reviewer. Dùng luật cố định (regex), không dùng LLM, để kết quả luôn giống
nhau và kiểm thử được. Luật thiên về chặt: thà bắt nhầm một câu (soạn lại) còn hơn lọt tin sai.

    problems = find_ungrounded_facts(reply, [tool_result_1, tool_result_2])
    if problems: ...  # vd ["số tiền 450.000đ", "trạng thái 'đang giao'"]
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from typing import Any

from tools.lookup.adapters import fold

# Hướng dẫn cho LLM (next_step) có chữ như "không nói là đã huỷ" nên không tính là dữ liệu.
IGNORED_KEYS = frozenset({"next_step"})

_MONEY = re.compile(
    r"(?<![\d.,])(\d{1,3}(?:[.,]\d{3})+|\d+(?:[.,]\d+)?)\s*"
    r"(triệu|tr|nghìn|ngàn|k|đồng|vnđ|vnd|đ)(?!\w)"
)
_THOUSANDS = re.compile(r"\d{1,3}(?:[.,]\d{3})+")
_SCALE = {"triệu": 1_000_000, "tr": 1_000_000, "nghìn": 1000, "ngàn": 1000, "k": 1000}

_DATE_DMY = re.compile(r"(?<![\d/])(\d{1,2})/(\d{1,2})(?:/(\d{4}))?(?![\d/])")
_DATE_WORDS = re.compile(r"ngày (\d{1,2}) tháng (\d{1,2})(?: năm (\d{4}))?")
_DATE_ISO = re.compile(r"(?<!\d)(\d{4})-(\d{2})-(\d{2})(?!\d)")

# 14:00, 14h30, 2026-10-14T20:18:00
_TIME_CLOCK = re.compile(r"(?<![\d:])([01]?\d|2[0-3])[:h](\d{2})(?::\d{2})?(?![\d:])")
# "14h", "14 giờ" chỉ tính là giờ hẹn khi đi sau lúc/từ/đến... hoặc đứng đầu một khoảng "10h-12h";
# nếu không sẽ nhầm với thời lượng như "còn 10 giờ", "trong 2h".
_TIME_WORD = re.compile(
    r"(?:(?:lúc|từ|đến|tới|khoảng|vào)\s+|[-–]\s*)([01]?\d|2[0-3])\s*(?:h|giờ)(?!\w)"
    r"|(?<![\d:])([01]?\d|2[0-3])\s*(?:h|giờ)\s*(?=[-–])"
)

# Nhãn trạng thái của đơn / lịch / thanh toán / yêu cầu ở cả hai tiệm.
STATUS_PHRASES = (
    "đang giao", "đã giao", "giao không thành công", "giao thất bại", "đang cắm hoa",
    "đã xác nhận", "chờ xác nhận", "chờ thanh toán", "đã thanh toán", "chưa thanh toán",
    "đã thanh toán một phần", "đã huỷ", "đã hoàn tiền", "đang xử lý hoàn tiền", "đã đặt cọc",
    "đã ký hợp đồng", "đã tư vấn", "đã đặt lịch", "đang hoạt động", "hết hạn", "chờ duyệt",
    "đã duyệt", "bị từ chối", "hoàn tất",
)  # fmt: skip


def _amount(number: str, unit: str) -> int:
    if _THOUSANDS.fullmatch(number):  # 418.000 / 1,495,000: dấu phân cách hàng nghìn
        value = float(re.sub(r"[.,]", "", number))
    else:  # 1,5 triệu / 1.5tr: dấu thập phân
        value = float(number.replace(",", "."))
    return round(value * _SCALE.get(unit, 1))


def _dates(text: str) -> set[tuple[int, ...]]:
    found = set()
    for pattern, order in (
        (_DATE_DMY, (0, 1, 2)),
        (_DATE_WORDS, (0, 1, 2)),
        (_DATE_ISO, (2, 1, 0)),
    ):
        for m in pattern.finditer(text):
            groups = m.groups()
            day, month, year = (groups[i] for i in order)
            if (day, month) == ("24", "7") and not year:  # "hỗ trợ 24/7"
                continue
            if 1 <= int(day) <= 31 and 1 <= int(month) <= 12:
                found.add((int(day), int(month), int(year) if year else None))
    return found


def _times(text: str, *, loose: bool) -> set[tuple[int, int]]:
    found = {(int(h), int(m)) for h, m in _TIME_CLOCK.findall(text)}
    if loose:
        found |= {(int(a or b), 0) for a, b in _TIME_WORD.findall(text)}
    return found


def _strings_and_numbers(value: Any, strings: list[str], numbers: set[int]) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            if key not in IGNORED_KEYS:
                _strings_and_numbers(item, strings, numbers)
    elif isinstance(value, list):
        for item in value:
            _strings_and_numbers(item, strings, numbers)
    elif isinstance(value, bool) or value is None:
        return
    elif isinstance(value, int | float):
        numbers.add(round(value))
    else:
        strings.append(str(value))


def find_ungrounded_facts(reply: str, tool_outputs: Iterable[Any]) -> list[str]:
    """Trả về các thông tin trong `reply` không xuất hiện trong `tool_outputs` (rỗng = an toàn).

    tool_outputs: kết quả tool của lượt này (dict, hoặc chuỗi JSON như nội dung ToolMessage).
    """
    strings: list[str] = []
    numbers: set[int] = set()
    for output in tool_outputs:
        if isinstance(output, str):
            try:
                output = json.loads(output)
            except ValueError:
                pass
        _strings_and_numbers(output, strings, numbers)
    source = "\n".join(strings).lower()
    amounts = numbers | {_amount(n, u) for n, u in _MONEY.findall(source)}
    dates = _dates(source)
    day_months = {(d, m) for d, m, _ in dates}
    times = _times(source, loose=False)
    folded_source = fold(source)

    text = reply.lower()
    problems = []
    for number, unit in _MONEY.findall(text):
        if _amount(number, unit) not in amounts:
            problems.append(f"số tiền {number}{unit}")
    for day, month, year in sorted(_dates(text), key=str):
        grounded = (day, month, year) in dates if year else (day, month) in day_months
        if not grounded:
            problems.append(f"ngày {day:02d}/{month:02d}" + (f"/{year}" if year else ""))
    for hour, minute in sorted(_times(text, loose=True)):
        if (hour, minute) not in times:
            problems.append(f"giờ {hour:02d}:{minute:02d}")
    folded_reply = fold(text)
    for phrase in STATUS_PHRASES:  # so không dấu: "đã hủy" / "đã huỷ" / "da huy" là một
        pattern = rf"\b{fold(phrase)}\b"
        if re.search(pattern, folded_reply) and not re.search(pattern, folded_source):
            problems.append(f"trạng thái '{phrase}'")
    return problems
