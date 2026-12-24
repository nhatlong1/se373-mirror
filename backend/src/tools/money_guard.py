"""No promise of money or perks in a reply (BizCare §1.4.3, §6).

Refunds, returns, compensation and discounts are decided by staff (BizCare §1.4.2), so the assistant
may give general information and open a ticket, but never say the customer *will* get money back,
a discount, a gift or a free redo. find_money_promises() scans a reply clause by clause:

    a clause is a promise when it has a money action ("hoàn tiền", "giảm", "tặng", "đền bù"...) and
      (a) a commitment word in the 5 words before it: "sẽ", "được", "đã", "cam kết", "đảm bảo", "chắc chắn",
          "hứa", "xin"   -> "anh sẽ được hoàn tiền", "em xin tặng anh voucher"
      (b) or an amount plus a commitment word anywhere in the clause -> "hoàn 200.000đ cho anh ngay"
    it is NOT a promise when
      - a negation comes earlier in the clause: "em không thể cam kết hoàn tiền"
      - the action is a noun after "yêu cầu / đề nghị / việc / về / muốn / xem xét / thông tin / đơn":
        "nhân viên sẽ xem xét yêu cầu hoàn tiền"
      - the business API said it this turn (business_outputs): a cancel result with refund_vnd, a
        preview "hoàn cọc 50%". Ticket results do not count: their summaries are written by the LLM.

guard_money_reply() replaces a reply that promises with a fixed safe text (written here, so it is
known to pass the scan), keeping the ticket id when a ticket was opened this turn.
Clauses are found by punctuation; words are compared with Vietnamese marks kept ("tặng" != "tăng").
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from typing import Any

from utils.text import fold, words

logger = logging.getLogger(__name__)

# Money actions, as word sequences. Bare "hoàn" counts unless it is "hoàn tất / thành / toàn...".
MONEY_ACTIONS = (
    "hoàn tiền",
    "hoàn lại",
    "hoàn cọc",
    "hoàn phí",
    "hoàn trả",
    "hoàn",
    "trả lại tiền",
    "bồi thường",
    "đền bù",
    "giảm giá",
    "giảm",
    "chiết khấu",
    "tặng",
    "miễn phí",
    "voucher",
    "mã giảm giá",
    "ưu đãi",
    "khuyến mãi",
    "đổi trả",
    "đổi hàng",
    "đổi mới",
    "refund",
)
NOT_MONEY_AFTER_HOAN = {"tất", "thành", "toàn", "chỉnh", "hảo", "cảnh"}
# English words the business API uses for the same things (refund_vnd, status refunded...),
# keyed by how the Vietnamese action starts.
API_WORDS = {
    "hoàn": ("refund",),
    "trả lại tiền": ("refund",),
    "refund": ("refund",),
    "giảm": ("discount",),
    "mã giảm giá": ("discount", "voucher"),
    "chiết khấu": ("discount",),
    "ưu đãi": ("discount", "promotion"),
    "khuyến mãi": ("discount", "promotion"),
    "voucher": ("voucher",),
    "bồi thường": ("compensat",),
    "đền bù": ("compensat",),
    "tặng": ("gift", "free"),
    "miễn phí": ("free",),
    "đổi": ("exchange", "return"),
}

COMMITMENT_WORDS = {
    "sẽ",
    "được",
    "đã",
    "kết",
    "bảo",
    "chắn",
    "hứa",
    "xin",
    "ngay",
    "liền",
}
COMMITMENT_WINDOW = 5  # words before the action
NEGATIONS = {"không", "chưa", "chẳng", "chả"}
REQUEST_NOUNS = {
    "cầu",
    "nghị",
    "việc",
    "về",
    "muốn",
    "xét",
    "tin",
    "đơn",
    "phiếu",
    "ticket",
}
CLAUSE_ENDS = ".!?;,\n"

# The one regex: an amount of money or a percentage, e.g. 200.000đ, 50k, 1,5 triệu, 10%.
AMOUNT = re.compile(r"\d[\d.,]*\s*(?:%|k\b|đ|vnđ|vnd|đồng|nghìn|ngàn|triệu|tr\b)", re.IGNORECASE)


@dataclass
class MoneyPromise:
    clause: str
    action: str


def clauses(text: str) -> list[str]:
    parts, current = [], []
    for ch in text or "":
        if ch in CLAUSE_ENDS and not (ch in ".," and current and current[-1].isdigit()):
            parts.append("".join(current).strip())
            current = []
        else:
            current.append(ch)
    parts.append("".join(current).strip())
    return [p for p in parts if p]


def _action_positions(tokens: list[str]) -> list[tuple[int, str]]:
    found, taken = [], set()
    for action in sorted(MONEY_ACTIONS, key=lambda a: -len(a.split())):
        target = action.split()
        n = len(target)
        for i in range(len(tokens) - n + 1):
            if tokens[i : i + n] != target or i in taken:
                continue
            if action == "hoàn" and i + 1 < len(tokens) and tokens[i + 1] in NOT_MONEY_AFTER_HOAN:
                continue
            found.append((i, action))
            taken.update(range(i, i + n))
    return sorted(found)


def _grounded(clause: str, action: str, api_text: str) -> bool:
    """The business API itself said this (its numbers, or its own word for the action)."""
    amounts = ["".join(c for c in m.group() if c.isdigit()) for m in AMOUNT.finditer(clause)]
    if amounts:
        return all(a and a in api_text for a in amounts)
    english = next((w for key, w in API_WORDS.items() if action.startswith(key)), ())
    return fold(action) in api_text or any(w in api_text for w in english)


def find_money_promises(text: str, business_outputs: list[Any] | None = None) -> list[MoneyPromise]:
    api_text = ""
    if business_outputs:
        raw = json.dumps(business_outputs, ensure_ascii=False, default=str)
        api_text = fold(raw).replace(".", "").replace(",", "")
    promises = []
    for clause in clauses(text):
        tokens = words(clause)
        has_amount = AMOUNT.search(clause) is not None
        for i, action in _action_positions(tokens):
            before = tokens[max(0, i - COMMITMENT_WINDOW) : i]
            if NEGATIONS & set(tokens[:i]):
                continue
            if before and before[-1] in REQUEST_NOUNS:
                continue
            committed = bool(COMMITMENT_WORDS & set(before)) or (has_amount and bool(COMMITMENT_WORDS & set(tokens)))
            if not committed:
                continue
            if api_text and _grounded(clause, action, api_text):
                continue
            promises.append(MoneyPromise(clause=clause, action=action))
            break  # one finding per clause is enough
    return promises


SAFE_WITH_TICKET = (
    "Dạ, em đã chuyển yêu cầu của anh/chị cho nhân viên chăm sóc khách hàng, mã ticket {ticket_id}. "
    "Việc hoàn tiền, đổi trả hay ưu đãi do nhân viên xem xét theo chính sách của cửa hàng nên em không "
    "hứa trước kết quả được ạ. Nhân viên sẽ liên hệ lại với anh/chị."
)
SAFE_NO_TICKET = (
    "Dạ, việc hoàn tiền, đổi trả hay ưu đãi do nhân viên chăm sóc khách hàng xem xét nên em không hứa "
    "trước kết quả được ạ. Anh/chị cho em xin số điện thoại (và mã đơn hoặc mã lịch hẹn nếu có) để em "
    "chuyển yêu cầu cho nhân viên xử lý nhé."
)


def safe_money_reply(ticket_id: str | None) -> str:
    return SAFE_WITH_TICKET.format(ticket_id=ticket_id) if ticket_id else SAFE_NO_TICKET


def guard_money_reply(
    reply: str,
    *,
    business_outputs: list[Any] | None = None,
    ticket_id: str | None = None,
) -> tuple[str, list[MoneyPromise]]:
    """(reply to send, what was found). A reply with a promise is replaced as a whole."""
    found = find_money_promises(reply, business_outputs)
    if found:
        actions = sorted({p.action for p in found})
        logger.warning(
            "Money guard replaced reply with ungrounded promise(s) (count=%d, actions=%s, has_ticket=%s)",
            len(found),
            ",".join(actions),
            bool(ticket_id),
        )
        return safe_money_reply(ticket_id), found
    return reply, []
