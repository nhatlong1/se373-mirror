"""Shared text helpers: strip diacritics, tokenise, normalise phone numbers/codes, mask phone numbers in a sentence."""

from __future__ import annotations

import re
import unicodedata
from typing import Any

# Regex duy nhất của file: tìm SĐT nằm lẫn trong một câu bất kỳ để che trước khi lưu log / trace.
_PHONE_IN_TEXT = re.compile(r"(?<!\d)0\d{3} ?\d{3} ?\d{3}(?!\d)")


def fold(text: str) -> str:
    """Lowercase and strip Vietnamese diacritics: 'Hồng Đỏ' -> 'hong do'."""
    text = unicodedata.normalize("NFC", text).lower().replace("đ", "d")
    return "".join(
        c for c in unicodedata.normalize("NFD", text) if unicodedata.category(c) != "Mn"
    )


def words(text: str) -> list[str]:
    """Tokenise, drop punctuation, KEEP Vietnamese diacritics: 'Ok, huỷ đi!' -> ['ok', 'huỷ', 'đi']."""
    text = unicodedata.normalize("NFC", text or "").lower()
    return "".join(c if c.isalnum() else " " for c in text).split()


def contains_phrase(tokens: list[str], phrase: str) -> bool:
    """Whether `phrase` appears as a whole phrase, in order, in the token list `tokens`."""
    target = words(phrase)
    n = len(target)
    return any(tokens[i : i + n] == target for i in range(len(tokens) - n + 1))


def normalize_phone(raw: str) -> str:
    """'0912 345 678', '+84912345678' -> '0912345678'; malformed input raises an error for the LLM."""
    digits = "".join(c for c in raw if c.isdigit())
    if digits.startswith("84") and len(digits) == 11:
        digits = "0" + digits[2:]
    if len(digits) != 10 or not digits.startswith("0"):
        raise ValueError("Số điện thoại phải gồm 10 số và bắt đầu bằng 0.")
    return digits


def normalize_code(raw: str) -> str:
    """Order / booking codes are case-insensitive: ' tv 2003 ' -> 'TV2003' (rule of the API standard)."""
    return "".join(raw.split()).upper()


def mask_phone(phone: str) -> str:
    """0905678123 -> '0905 xxx 123' (same convention as phone_masked in the API standard)."""
    return f"{phone[:4]} xxx {phone[-3:]}"


def mask_phones(text: str) -> str:
    """Mask every phone number in a sentence."""
    return _PHONE_IN_TEXT.sub(
        lambda m: mask_phone(m.group().replace(" ", "")), text or ""
    )


def mask_args(value: Any) -> Any:
    """Mask phone numbers in tool parameters (including nested ones such as customer.phone) before displaying / storing."""
    if isinstance(value, dict):
        return {k: mask_args(v) for k, v in value.items()}
    return mask_phones(value) if isinstance(value, str) else value
