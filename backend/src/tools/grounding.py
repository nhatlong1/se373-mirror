"""Validator chống bịa (UC-03 tiêu chí 3): số tiền, ngày, giờ, trạng thái trong câu trả lời của
agent phải có trong kết quả tool của lượt đó. Luật cố định, không dùng LLM, để kiểm thử được.

    problems = find_ungrounded_facts(reply, [tool_output_1, tool_output_2])
    if problems: ...  # vd ["số tiền 450.000đ", "trạng thái 'đang giao'"] -> cho LLM soạn lại

Cách làm: gom "sự thật" từ kết quả tool (số, ngày giờ ISO, giá trị enum trạng thái, chữ trong nhãn),
rồi kiểm từng thông tin trong câu trả lời. Trạng thái so bằng enum của chuẩn API.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from datetime import datetime
from typing import Any

from business_api.contract import OrderStatus, PaymentStatus, RequestStatus
from utils.text import contains_phrase, fold, words

# Ba mẫu duy nhất: số tiền có đơn vị, ngày dd/mm(/yyyy), giờ hh:mm / hhhmm / "lúc 9h".
MONEY = re.compile(
    r"(\d[\d.,]*)\s*(triệu|tr|nghìn|ngàn|k|đồng|đ|vnd)(?!\w)", re.IGNORECASE
)
DATE = re.compile(r"(?<![\d/])(\d{1,2})/(\d{1,2})(?:/(\d{4}))?(?![\d/])")
TIME = re.compile(
    r"(?<![\d:])(\d{1,2})[:h](\d{2})(?!\d)|lúc (\d{1,2}) ?(?:h|giờ)(?!\w)"
)
SCALE = {"triệu": 1_000_000, "tr": 1_000_000, "nghìn": 1000, "ngàn": 1000, "k": 1000}
STATUS_KEYS = {"status", "payment_status"}
IGNORED_KEYS = {
    "next_step"
}  # hướng dẫn cho LLM (vd "không nói là đã huỷ"), không phải dữ liệu

# Cách khách hay nói về từng trạng thái chuẩn.
STATUS_PHRASES: dict[str, tuple[str, ...]] = {
    OrderStatus.PENDING: ("chờ xác nhận", "chờ thanh toán"),
    OrderStatus.CONFIRMED: ("đã xác nhận",),
    OrderStatus.PROCESSING: ("đang chuẩn bị", "đang cắm hoa"),
    OrderStatus.DELIVERING: ("đang giao",),
    OrderStatus.COMPLETED: ("đã giao", "đã hoàn thành"),
    OrderStatus.FAILED: ("giao không thành công", "giao thất bại"),
    OrderStatus.ACTIVE: ("đang hoạt động", "còn hiệu lực"),
    OrderStatus.EXPIRED: ("hết hạn",),
    OrderStatus.CANCELLED: ("đã huỷ",),
    OrderStatus.REFUNDED: ("đã hoàn tiền",),
    PaymentStatus.PAID: ("đã thanh toán",),
    PaymentStatus.UNPAID: ("chưa thanh toán",),
    RequestStatus.PENDING_APPROVAL: ("chờ duyệt",),
    RequestStatus.APPROVED: ("đã duyệt",),
    RequestStatus.REJECTED: ("bị từ chối",),
}


def _amount(number: str, unit: str) -> int:
    parts = number.replace(",", ".").strip(".").split(".")
    if len(parts) > 1 and all(len(p) == 3 for p in parts[1:]):  # 418.000, 1.495.000
        value = float("".join(parts))
    else:  # 1,5 triệu, 2tr
        value = float(".".join(parts[:2]))
    return round(value * SCALE.get(unit.lower(), 1))


def _dates(text: str) -> set[tuple[int, int, int | None]]:
    found = set()
    for day, month, year in DATE.findall(text):
        if (day, month) != ("24", "7") or year:  # "hỗ trợ 24/7" không phải ngày
            found.add((int(day), int(month), int(year) if year else None))
    return found


def _times(text: str) -> set[tuple[int, int]]:
    return {(int(h or h2), int(m or 0)) for h, m, h2 in TIME.findall(text)}


class _Facts:
    """Những gì kết quả tool thật sự nói."""

    def __init__(self, outputs: Iterable[Any]) -> None:
        self.amounts: set[int] = set()
        self.dates: set[tuple[int, int, int | None]] = set()
        self.times: set[tuple[int, int]] = set()
        self.statuses: set[str] = set()
        self.tokens: list[str] = []
        for output in outputs:
            if isinstance(output, str):
                try:
                    output = json.loads(output)
                except ValueError:
                    pass
            self._collect(output)

    def _collect(self, value: Any, key: str = "") -> None:
        if key in IGNORED_KEYS:
            return
        if isinstance(value, dict):
            for k, v in value.items():
                self._collect(v, k)
        elif isinstance(value, list):
            for v in value:
                self._collect(v, key)
        elif isinstance(value, bool) or value is None:
            return
        elif isinstance(value, int | float):
            self.amounts.add(round(value))
        else:
            self._text(str(value), key)

    def _text(self, text: str, key: str) -> None:
        if key in STATUS_KEYS:
            self.statuses.add(text)
        try:  # ngày giờ ISO: 2026-10-21 hoặc 2026-10-21T09:00:00+07:00
            moment = datetime.fromisoformat(text)
            self.dates.add((moment.day, moment.month, moment.year))
            if "T" in text:
                self.times.add((moment.hour, moment.minute))
            return
        except ValueError:
            pass
        self.amounts |= {_amount(n, u) for n, u in MONEY.findall(text)}
        self.dates |= _dates(text)
        self.times |= _times(text)
        self.tokens += words(fold(text)) + [
            "|"
        ]  # "|" ngăn hai chuỗi liền nhau ghép thành cụm


def find_ungrounded_facts(reply: str, tool_outputs: Iterable[Any]) -> list[str]:
    """Thông tin trong `reply` không có trong `tool_outputs` (dict / chuỗi JSON). Rỗng = ổn."""
    facts = _Facts(tool_outputs)
    day_months = {(d, m) for d, m, _ in facts.dates}
    problems = [
        f"số tiền {number}{unit}"
        for number, unit in MONEY.findall(reply)
        if _amount(number, unit) not in facts.amounts
    ]
    for day, month, year in sorted(_dates(reply), key=str):
        known = (
            (day, month, year) in facts.dates if year else (day, month) in day_months
        )
        if not known:
            problems.append(
                f"ngày {day:02d}/{month:02d}" + (f"/{year}" if year else "")
            )
    problems += [
        f"giờ {h:02d}:{m:02d}"
        for h, m in sorted(_times(reply))
        if (h, m) not in facts.times
    ]
    reply_tokens = words(fold(reply))  # so không dấu: 'đã hủy' = 'đã huỷ' = 'da huy'
    for status, phrases in STATUS_PHRASES.items():
        for phrase in phrases:
            said = contains_phrase(reply_tokens, fold(phrase))
            known = status in facts.statuses or contains_phrase(
                facts.tokens, fold(phrase)
            )
            if said and not known:
                problems.append(f"trạng thái '{phrase}'")
    return problems
