"""
Deterministic validation (no LLM) for UC-01 entities.

Three steps, in order: (1) normalization, (2) format validation, and (3) checking whether the value actually appears
in the message (to prevent hallucinations).

Values with invalid formats or values that do not appear in the message are removed from `entities`; incorrectly
formatted fields are marked as invalid...
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime

from utils.clock import business_now
from utils.text import normalize_phone

from .schemas import Entities
from .tenant import TenantProfile

EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")
FORMAT_CHECKED = ("phone", "order_id", "booking_id", "email", "date_time")


def strip_accents(text: str) -> str:
    """Strip diacritics and lowercase while KEEPING the length (one character -> one character).

    Positions in the folded text therefore map back to the original message.
    """
    out = []
    for ch in text:
        base = unicodedata.normalize("NFD", ch)[0]
        out.append({"đ": "d", "Đ": "d"}.get(ch, base).lower())
    return "".join(out)


def _alnum_upper(text: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", text.upper())


# ---- kiểm tra định dạng từng loại ---------------------------------------------------------
def validate_phone(value: str) -> bool:
    if not value:
        return True
    try:
        normalize_phone(value)
        return True
    except ValueError:
        return False


def validate_email(value: str) -> bool:
    return not value or bool(EMAIL_RE.fullmatch(value.strip()))


def validate_datetime(value: str) -> bool:
    if not value:
        return True
    try:
        datetime.fromisoformat(value)
        return True
    except ValueError:
        return False


# ---- ngày không kèm năm -> lần tới của ngày đó ------------------------------------------------
# "20/03", "20-3", "20.03" with no third number (a year) after it; "20/03/2027" is left alone.
_DAY_MONTH_RE = re.compile(r"(?<![\d/.-])(\d{1,2})\s*[/.-]\s*(\d{1,2})(?!\d)(?!\s*[/.-]\s*\d)")
# "ngay 20 thang 3", "20 thang 3" on accent-stripped text, unless "nam ..." (a year) follows.
_DAY_THANG_RE = re.compile(r"(?<!\d)(\d{1,2})\s*thang\s*(\d{1,2})(?!\d)(?!\s*,?\s*nam)")


def _yearless_day_months(message: str) -> set[tuple[int, int]]:
    """(day, month) pairs the customer wrote WITHOUT a year."""
    found = {(int(d), int(m)) for d, m in _DAY_MONTH_RE.findall(message)}
    found |= {(int(d), int(m)) for d, m in _DAY_THANG_RE.findall(strip_accents(message))}
    return {(d, m) for d, m in found if 1 <= d <= 31 and 1 <= m <= 12}


def next_occurrence(value: str, message: str, today: date) -> str | None:
    """Move a year-less day/month that is already past to its next occurrence (issue #91).

    The LLM turns "20/03" into ISO with a year it picks itself, usually this year. When that date is before
    `today` and the customer really wrote that day/month without a year, it means the next 20/03: this year if
    still ahead, else next year. Relative dates ("hôm qua", "thứ Hai tuần trước") and dates with an explicit
    year are kept as they are; UC-03 / the Business API refuse a past booking. Returns None when no next
    occurrence exists (29/02 followed by a non-leap year), so the field is asked again.
    """
    dt = datetime.fromisoformat(value)
    if dt.date() >= today or (dt.day, dt.month) not in _yearless_day_months(message):
        return value
    for year in (today.year, today.year + 1):
        try:
            candidate = dt.replace(year=year)
        except ValueError:  # 29/02 in a non-leap year
            continue
        if candidate.date() >= today:
            return f"{candidate:%Y-%m-%dT%H:%M}" if "T" in value else f"{candidate:%Y-%m-%d}"
    return None


def validate_code(value: str, pattern: re.Pattern[str] | None) -> bool:
    if not value:
        return True
    if pattern is None:
        return bool(re.fullmatch(r"[A-Za-z0-9]{4,14}", _alnum_upper(value)))
    return bool(pattern.fullmatch(_alnum_upper(value)))


# ---- kiểm tra "có trong tin nhắn" -----------------------------------------------------------
def _in_message(field_name: str, value: str, message: str, profile: TenantProfile) -> bool:
    msg_plain = strip_accents(message)
    if field_name == "phone":
        digits = re.sub(r"\D", "", message)
        local = normalize_phone(value)
        return local in digits or ("84" + local[1:]) in digits
    if field_name in ("order_id", "booking_id"):
        return _alnum_upper(value) in _alnum_upper(message)
    if field_name == "email":
        return value.strip().lower() in message.lower()
    if field_name == "date_time":
        return True  # ISO do model quy đổi từ "tuần sau", "thứ Bảy"...: chỉ kiểm định dạng
    needle = strip_accents(value).strip()
    if field_name == "branch":
        for loc_id, loc_name in profile.locations:
            if needle in (strip_accents(loc_id), strip_accents(loc_name)):
                return strip_accents(loc_name) in msg_plain or strip_accents(loc_id) in msg_plain
    return bool(needle) and needle in msg_plain


def _branch_name(value: str, profile: TenantProfile) -> str:
    """A branch given as its id ("quan-7") or as its name is stored as the business's branch name ("Quận 7")."""
    needle = strip_accents(value).strip()
    for loc_id, loc_name in profile.locations:
        if needle in (strip_accents(loc_id), strip_accents(loc_name)):
            return loc_name
    return value


@dataclass
class EntityReport:
    entities: Entities
    invalid: list[str] = field(default_factory=list)  # có nhưng sai định dạng
    ungrounded: list[str] = field(default_factory=list)  # không có trong tin nhắn (bịa)


def clean_entities(raw: Entities, message: str, profile: TenantProfile, now: datetime | None = None) -> EntityReport:
    """Return the normalised entities + the list of fields that were dropped (wrong format / made up).

    `now` (default: the current time in the business's timezone) decides which year a year-less date means.
    """
    today = business_now(profile.timezone, now).date()
    data = raw.model_dump()
    invalid: list[str] = []
    ungrounded: list[str] = []
    patterns = {
        "order_id": profile.code_pattern("order"),
        "booking_id": profile.code_pattern("booking"),
    }
    for name, value in raw.model_dump().items():
        value = (value or "").strip()
        data[name] = value
        if not value:
            continue
        ok = True
        if name == "phone":
            ok = validate_phone(value)
        elif name == "email":
            ok = validate_email(value)
        elif name == "date_time":
            ok = validate_datetime(value)
        elif name in patterns:
            ok = validate_code(value, patterns[name])
        if not ok:
            data[name] = ""
            invalid.append(name)
            continue
        if not _in_message(name, value, message, profile):
            data[name] = ""
            ungrounded.append(name)
            continue
        if name == "phone":
            data[name] = normalize_phone(value)
        elif name in patterns:
            data[name] = _alnum_upper(value)
        elif name == "branch":
            data[name] = _branch_name(value, profile)
        elif name == "date_time":
            rolled = next_occurrence(value, message, today)
            if rolled is None:
                data[name] = ""
                invalid.append(name)
            else:
                data[name] = rolled
    return EntityReport(Entities(**data), invalid, ungrounded)
