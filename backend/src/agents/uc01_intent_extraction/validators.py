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
from datetime import datetime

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


def clean_entities(raw: Entities, message: str, profile: TenantProfile) -> EntityReport:
    """Return the normalised entities + the list of fields that were dropped (wrong format / made up)."""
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
    return EntityReport(Entities(**data), invalid, ungrounded)
