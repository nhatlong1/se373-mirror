"""Anti-hallucination validator (UC-03 criterion 3): amounts, dates, times and statuses in the agent's reply
must appear in that turn's tool results. Fixed rules, no LLM, so it is testable.

    problems = find_ungrounded_facts(reply, [tool_output_1, tool_output_2])
    if problems: ...  # e.g. ["số tiền 450.000đ", "trạng thái 'đang giao'"] -> let the LLM redraft

How: collect the "facts" from the tool results (numbers, ISO dates/times, status enum values, words in labels),
then check every piece of information in the reply. Statuses are compared using the API standard's enum.
"""

from __future__ import annotations

import json
import logging
import os
import re
from collections.abc import Iterable
from datetime import datetime
from decimal import Decimal
from typing import Any

from business_api.contract import OrderStatus, PaymentStatus, RequestStatus
from tools.money import money, unit_from_header
from utils.text import contains_phrase, fold, words

logger = logging.getLogger(__name__)

# Ba mẫu duy nhất: số tiền có đơn vị, ngày dd/mm(/yyyy), giờ hh:mm / hhhmm / "lúc 9h".
MONEY = re.compile(r"(\d[\d.,]*)\s*(triệu|tr|nghìn|ngàn|k|đồng|đ|vnd)(?!\w)", re.IGNORECASE)
DATE = re.compile(r"(?<![\d/])(\d{1,2})/(\d{1,2})(?:/(\d{4}))?(?![\d/])")
TIME = re.compile(r"(?<![\d:])(\d{1,2})[:h](\d{2})(?!\d)|lúc (\d{1,2}) ?(?:h|giờ)(?!\w)")
SCALE = {"triệu": 1_000_000, "tr": 1_000_000, "nghìn": 1000, "ngàn": 1000, "k": 1000}
STATUS_KEYS = {"status", "payment_status"}
IGNORED_KEYS = {"next_step"}  # hướng dẫn cho LLM (vd "không nói là đã huỷ"), không phải dữ liệu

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


def _money_normalizer_enabled() -> bool:
    """Kill switch for tools.money table/header normalization.

    Enabled by default; set GROUNDING_MONEY_NORMALIZER_ENABLED=false to disable.
    """
    raw = (os.getenv("GROUNDING_MONEY_NORMALIZER_ENABLED") or "").strip().lower()
    return raw not in {"0", "false", "no", "off"}


def _table_money(text: str) -> list[tuple[int | Decimal | None, str]]:
    """Extract money from pipe/CSV tables using unit_from_header as the `assume` hint."""
    out: list[tuple[int | Decimal | None, str]] = []
    for sep in ("|", ","):
        if sep not in text:
            continue
        cols: dict[int, tuple[int, str]] = {}
        width = 0
        for raw in text.splitlines():
            cells = [c.strip() for c in raw.strip().strip("|").split(sep)] if sep in raw else []
            if len(cells) < 2:
                cols = {}
            elif not cols or len(cells) != width:
                cols = {
                    i: hint for i, c in enumerate(cells) if len(c) <= 40 and (hint := unit_from_header(c)) is not None
                }
                width = len(cells) if cols else 0
            else:
                for i, hint in cols.items():
                    out.extend(money(cells[i], assume=hint))
    return out


def _dates(text: str) -> set[tuple[int, int, int | None]]:
    found = set()
    for day, month, year in DATE.findall(text):
        if (day, month) != ("24", "7") or year:  # "hỗ trợ 24/7" không phải ngày
            found.add((int(day), int(month), int(year) if year else None))
    return found


def _times(text: str) -> set[tuple[int, int]]:
    return {(int(h or h2), int(m or 0)) for h, m, h2 in TIME.findall(text)}


class _Facts:
    """What the tool results actually say."""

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
                    # logging-guardrail: ignore[silent-except]: plain-text tool output is collected as raw string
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
            # Negative amounts are discounts/refunds; customers see their magnitude (e.g. -125000 -> "125.000đ").
            self.amounts.add(abs(round(value)))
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
            # logging-guardrail: ignore[silent-except]: non-ISO text continues to money/number extraction
            pass
        if _money_normalizer_enabled():
            extracted = money(text, assume=unit_from_header(key) if key else None) + _table_money(text)
            self.amounts |= {round(v) for v, _ in extracted if v is not None}
        else:
            self.amounts |= {_amount(n, u) for n, u in MONEY.findall(text)}
        self.dates |= _dates(text)
        self.times |= _times(text)
        self.tokens += words(fold(text)) + ["|"]  # "|" ngăn hai chuỗi liền nhau ghép thành cụm


BUDGET_MONEY = re.compile(
    r"(?:dưới|trên|khoảng|tầm|tối\s*đa|tối\s*thiểu|ngân\s*sách|từ|đến|<=|>=|<|>)\s*" + MONEY.pattern,
    re.IGNORECASE,
)
_QUANTITY_RE = re.compile(r"\b(\d{1,4})\b")


def is_computed_subtotal(amount: int, grounded_amounts: set[int], text: str) -> bool:
    """True when `amount` is an exact arithmetic subtotal derived from grounded unit prices.

    Accepts:
    - Single-item multiplication: `qty * unit_price` where `unit_price >= 1000` is in
      `grounded_amounts` and integer `qty` (2..1000) appears in `text` (e.g. 30 × 18.000đ = 540.000đ).
    - Sum of two grounded items/subtotals (e.g. 350.000đ + 420.000đ = 770.000đ).
    Hallucinated or miscalculated amounts still return False.
    """
    if amount <= 0 or not grounded_amounts:
        return False
    unit_prices = {p for p in grounded_amounts if p >= 1000}
    if not unit_prices:
        return False
    quantities = {int(m.group(1)) for m in _QUANTITY_RE.finditer(text or "") if 2 <= int(m.group(1)) <= 1000}
    for unit_price in unit_prices:
        if amount % unit_price == 0 and (amount // unit_price) in quantities:
            return True
    single_terms = set(unit_prices) | {p * q for p in unit_prices for q in quantities if p * q < amount}
    return any((amount - term) in single_terms for term in single_terms)


def extract_budget_amounts(text: str | None) -> set[int]:
    """Return VND amounts stated as a budget/filter range (e.g. 'dưới 500k', 'khoảng 500.000đ').

    Does NOT include claimed order/product prices like 'giá 150.000đ phải không?'.
    """
    if not text:
        return set()
    return {_amount(m.group(1), m.group(2)) for m in BUDGET_MONEY.finditer(text)}


def find_ungrounded_facts(
    reply: str,
    tool_outputs: Iterable[Any],
    *,
    customer_text: str | None = None,
) -> list[str]:
    """Information in `reply` that is not in `tool_outputs` (dicts / JSON strings). Empty = fine.

    Budget/filter amounts explicitly stated by the customer (e.g. `"dưới 500k"`) are allowed
    when `customer_text` is passed.
    """
    facts = _Facts(tool_outputs)
    allowed_amounts = facts.amounts | extract_budget_amounts(customer_text)
    subtotal_context = f"{reply}\n{customer_text or ''}"
    day_months = {(d, m) for d, m, _ in facts.dates}
    problems = [
        f"số tiền {number}{unit}"
        for number, unit in MONEY.findall(reply)
        if _amount(number, unit) not in allowed_amounts
        and not is_computed_subtotal(_amount(number, unit), facts.amounts, subtotal_context)
    ]
    for day, month, year in sorted(_dates(reply), key=str):
        known = (day, month, year) in facts.dates if year else (day, month) in day_months
        if not known:
            problems.append(f"ngày {day:02d}/{month:02d}" + (f"/{year}" if year else ""))
    problems += [f"giờ {h:02d}:{m:02d}" for h, m in sorted(_times(reply)) if (h, m) not in facts.times]
    reply_tokens = words(fold(reply))  # so không dấu: 'đã hủy' = 'đã huỷ' = 'da huy'
    for status, phrases in STATUS_PHRASES.items():
        for phrase in phrases:
            said = contains_phrase(reply_tokens, fold(phrase))
            known = status in facts.statuses or contains_phrase(facts.tokens, fold(phrase))
            if said and not known:
                problems.append(f"trạng thái '{phrase}'")
    return problems


def _configured_staff_hours(workspace_id: str | None) -> str | None:
    """The workspace's configured staff hours (agent.yaml / STAFF_HOURS), or None when unavailable."""
    try:
        from core.config import load_agent_config

        hours = load_agent_config(workspace_id).staff_hours
        return str(hours) if hours else None
    except Exception:  # grounding must still work offline / in tests
        logger.debug(
            "Failed to load configured staff hours for workspace_id=%s",
            workspace_id,
            exc_info=True,
        )
        return None


def grounding_evidence(
    workspace_id: str | None,
    tool_outputs: Iterable[Any],
    *,
    rag_chunks: Iterable[Any] = (),
    verified_info: Any = None,
) -> list[Any]:
    """Every legitimate source of truth for grounding a reply's figures in this workspace.

    A figure is grounded when it appears in the turn's tool results, the retrieved knowledge,
    verified info, or the workspace's configured staff hours. The customer's message is
    deliberately not evidence: a customer can state any price/date/status, so the agent must not
    repeat it as a fact unless a tool or the knowledge base confirms it. This is
    the single seam both UC-03's grounding check and the UC-08 reviewer consult, so they agree on
    what counts as evidence (BizCare §3.5.a, §3.8.a). Staff hours come from configuration, not from
    a tool call, yet are a legitimate fact to state. Policy compliance is checked separately, so the
    policy blob is deliberately not a blanket source of figures here.
    """
    sources: list[Any] = [*tool_outputs, *rag_chunks]
    if verified_info:
        sources.append(verified_info)
    hours = _configured_staff_hours(workspace_id)
    if hours:
        sources.append({"staff_hours": hours})
    return sources
