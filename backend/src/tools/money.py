"""Currency normalizer and header-hint helper for grounding checks."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping
from decimal import Decimal

MULT = {
    "k": 10**3,
    "nghìn": 10**3,
    "ngàn": 10**3,
    "tr": 10**6,
    "triệu": 10**6,
    "m": 10**6,
    "mil": 10**6,
    "tỷ": 10**9,
    "tỉ": 10**9,
    "b": 10**9,
    "bn": 10**9,
}
CUR = {
    "đ": "VND",
    "₫": "VND",
    "đồng": "VND",
    "vnd": "VND",
    "vnđ": "VND",
    "usd": "USD",
    "$": "USD",
}


def alt(d: Mapping[str, object]) -> str:
    return "|".join(sorted(map(re.escape, d), key=len, reverse=True))


END = r"(?![^\W\d_])"  # no letter may follow: rejects "km", "trang"
TOKEN = re.compile(
    rf"(?<![\w.,])(?:(?P<pre>\$|usd|vnd|vnđ)\s*)?(?P<num>\d+(?:[.,]\d+)*)"
    rf"(?:\s*(?P<mult>{alt(MULT)}){END}(?P<tail>\d{{1,3}})?)?"
    rf"(?:\s*(?P<cur>{alt(CUR)}){END})?(?!\w)",
    re.I,
)

GROUPED = r"[1-9]\d{0,2}(?:([.,])\d{3})(?:\1\d{3})*"


def number(s: str, unit: str | None = None) -> Decimal | None:
    """Decimal value of s, or None if malformed or ambiguous."""
    seps = re.findall(r"[.,]", s)
    if not seps:
        return Decimal(s)
    if len(set(seps)) == 2:  # both used: the last is the decimal mark
        whole, frac = s.rsplit(seps[-1], 1)
        if seps.count(seps[-1]) != 1 or not re.fullmatch(GROUPED, whole):
            return None
        return Decimal(re.sub(r"[.,]", "", whole) + "." + frac)
    if len(seps) > 1:  # repeated: grouping only
        return Decimal(re.sub(r"[.,]", "", s)) if re.fullmatch(GROUPED, s) else None
    head, tail = re.split(r"[.,]", s)
    if len(tail) != 3 or not re.fullmatch(r"[1-9]\d{0,2}", head):
        return Decimal(head + "." + tail)  # 1,5  0,500  1500.000
    if unit and MULT[unit.lower()] >= 10**6:  # "1,500 triệu": 1.5 or 1500?
        return None
    return Decimal(head + tail)  # 150.000  1.500k


BEFORE = re.compile(r"\d\s*[-–~]\s*$|\d +$")  # range, or space-grouped digits
# spoken remainders, checked only after a multiplier. "một" is left out: "800k một tháng"
AFTER = re.compile(
    r"\s*(?:rưỡi|rưởi|mốt|hai|ba|bốn|tư|năm|lăm|sáu|bảy|bẩy|tám|chín)(?!\w)"
    r"|\s+\d{1,3}(?=\s*(?:$|[.,;!?)]|ạ(?!\w)))",
    re.I,
)


def money(text: str, assume: tuple[int, str] | None = None) -> list[tuple[int | Decimal | None, str]]:
    """assume=(multiplier, currency): the caller knows bare numbers in text are money."""
    text = unicodedata.normalize("NFKC", text)
    out: list[tuple[int | Decimal | None, str]] = []
    prev: tuple[int, int] | None = None
    for t in TOKEN.finditer(text):
        unit, code = t["mult"], t["cur"] or t["pre"]
        n = number(t["num"], unit)
        cur = CUR[code.lower()] if code else None
        if unit in ("m", "b") and not cur:
            continue  # metres, minutes, bytes
        if not (unit or cur):
            if not assume:
                continue  # not money
            cur = assume[1]
            n = number(t["num"], "triệu" if assume[0] >= 10**6 else None)
        if n is None or BEFORE.search(text[: t.start()]) or (unit and AFTER.match(text, t.end())):
            out.append((None, cur or "VND"))
            prev = None  # unverifiable: flag it
            continue
        if not (unit or t["cur"] or t["pre"]):
            assert assume is not None
            value = n * assume[0]
        else:
            value = n * (MULT[unit.lower()] if unit else 1)
            if t["tail"]:
                value += Decimal(t["tail"]) * MULT[unit.lower()] / 10 ** len(t["tail"])
        amount_val: int | Decimal = int(value) if value == int(value) else value
        currency = cur or "VND"
        # "1 triệu 200 nghìn": add a smaller unit that directly follows a larger one
        mult = MULT[unit.lower()] if unit else 1
        if prev and unit and mult < prev[1] and not text[prev[0] : t.start()].strip():
            prev_val, prev_cur = out[-1]
            if prev_val is not None:
                out[-1] = (prev_val + amount_val, prev_cur)
        else:
            out.append((amount_val, currency))
        prev = (t.end(), mult)
    return out


def unit_from_header(header: str) -> tuple[int, str] | None:
    """(multiplier, currency) if a table header names money, else None."""
    h = unicodedata.normalize("NFKC", header).casefold()
    w = set(re.findall(r"[^\W\d_]+|\$|₫|%", h))
    if w & {"%", "pct", "percent", "phần", "phan"}:
        return None
    cur = next((CUR[x] for x in w if x in CUR), None)
    if not (cur or w & {"gia", "giá", "price", "phi", "phí", "fee", "cost"}):
        return None
    mult = next((MULT[x] for x in w if x in ("k", "nghìn", "ngàn", "tr", "triệu")), 1)
    return mult, cur or "VND"


def unsupported(reply: str, evidence: str, question: str = "") -> list[tuple[int | Decimal | None, str]]:
    """Regex-fallback check: amounts in the reply that nothing backs. Empty list = pass."""
    asked = set(money(question))
    limit = rf"(?:dưới|trên|hơn|quá)\s+({TOKEN.pattern})"  # "dưới 70.000đ" restates the question
    reply = re.sub(
        limit,
        lambda m: "" if set(money(m[1])) <= asked else m[0],
        unicodedata.normalize("NFKC", reply),
        flags=re.I,
    )
    runs = re.findall(r"\d+", evidence) + [
        re.sub(r"[.,]", "", x) for x in re.findall(r"(?<!\d)\d{1,3}(?:[.,]\d{3})+(?!\d)", evidence)
    ]
    known, bare = set(money(evidence)), set(map(int, runs))
    # a bare number counts only from 1000 up: smaller ones collide with days and quantities
    return [(n, c) for n, c in money(reply) if n is None or not ((n, c) in known or (n >= 1000 and n in bare))]
