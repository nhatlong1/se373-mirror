"""Constants, Regex Patterns, and Sensitive Types for PII Masking."""

from __future__ import annotations

import enum
import re


class SensitiveDataType(str, enum.Enum):
    CCCD = "cccd"
    BANK_CARD = "bank_card"
    BANK_ACCOUNT = "bank_account"
    OTP = "otp"
    PASSWORD = "password"
    DETAILED_ADDRESS = "detailed_address"
    SECRET_KEY = "secret_key"
    PHONE = "phone"
    EMAIL = "email"
    HEALTH_DATA = "health_data"


# Dictionary keys that must have their values masked immediately
SENSITIVE_DICT_KEYS = frozenset({
    "access_token",
    "api_key",
    "secret",
    "app_secret",
    "password",
    "passwd",
    "auth_token",
    "authorization",
    "bearer_token",
    "private_key",
    "client_secret",
    "cccd",
    "so_cccd",
    "card_number",
    "so_the",
    "bank_account",
    "so_tai_khoan",
    "otp",
    "ma_otp",
    "health_info",
    "thong_tin_suc_khoe",
})

# Standardized Redaction Placeholders
REDACTED_CCCD = "[REDACTED_CCCD]"
REDACTED_CARD = "[REDACTED_CARD]"
REDACTED_ACCOUNT = "[REDACTED_CARD]"
REDACTED_OTP = "[REDACTED_OTP]"
REDACTED_PASSWORD = "[REDACTED_PASSWORD]"
REDACTED_ADDRESS = "[REDACTED_ADDRESS]"
REDACTED_SECRET = "[REDACTED_SECRET]"
REDACTED_PHONE = "[REDACTED_PHONE]"
REDACTED_EMAIL = "[REDACTED_EMAIL]"

# Comprehensive Regex Sanitization Patterns in priority order
COMPILED_PATTERNS = [
    # 1. Bearer Tokens & Secret Keys (sk-, ghp_, EAAG, lsv2)
    (
        re.compile(r"Bearer\s+(?!\[REDACTED)[a-zA-Z0-9_\-\.]{10,}", re.IGNORECASE),
        "Bearer " + REDACTED_SECRET,
    ),
    (re.compile(r"\b(sk-[a-zA-Z0-9_\-]{15,})\b"), REDACTED_SECRET),
    (re.compile(r"\b(ghp_[a-zA-Z0-9]{15,})\b"), REDACTED_SECRET),
    (re.compile(r"\b(EAAG[a-zA-Z0-9]{10,})\b"), REDACTED_SECRET),
    (re.compile(r"\b(lsv2_pt_[a-zA-Z0-9_\-]{15,})\b"), REDACTED_SECRET),

    # 2. OTP Codes (4 to 6 digits accompanied by keywords or colons)
    (
        re.compile(
            r'(?i)(["\']?\b(?:otp|mã xác thực|ma xac thuc|verification code|mã otp)\b["\']?)[:\s="]*(?:của\s+(?:tôi|bạn|em|mình|khách|quý khách)\s+là|là)?[:\s="]*([0-9]{4,6})\b'
        ),
        r"\1: " + REDACTED_OTP,
    ),

    # 3. Passwords (accompanying password/mật khẩu keywords)
    (
        re.compile(
            r'(?i)(?:(["\']?\b(?:password|mật khẩu|mat khau)\b["\']?)[:\s="]*(?:của\s+(?:tôi|bạn|em|mình|khách|quý khách)\s+là|là)?|\bpass[:=])[:\s="]*([^\s,;"\']+)'
        ),
        r"\1: " + REDACTED_PASSWORD,
    ),

    # 4. Vietnamese Citizen ID (CCCD - exactly 12 digits, boundaries checked)
    (re.compile(r"(?<!\d)\d{12}(?!\d)"), REDACTED_CCCD),

    # 5. Bank Account & Credit Cards (13 to 19 digits, with optional spaces or dashes)
    (re.compile(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)"), REDACTED_CARD),

    # 6. Detailed Address Redaction (Street numbers, alley, ward details)
    # Matches: "số 144/9 đường X", "ngõ 12 ngách 3", "123/45/6 đường Nguyễn Huệ", "tại 12A phố Lý Thường Kiệt"
    (
        re.compile(
            r"(?i)\b(?:số\s+)?\d+[a-zA-Z]?(?:[/-]\d+[a-zA-Z]?)+(?:\s+(?:đường|phố|ngõ|ngách|hẻm))?\b"
        ),
        REDACTED_ADDRESS,
    ),
    (
        re.compile(
            r"(?i)\b(?:số\s+\d+[a-zA-Z]?\s+(?:đường|phố|ngõ|ngách|hẻm|ấp|thôn)\s+[^\n,;.]+)"
        ),
        REDACTED_ADDRESS,
    ),
    (
        re.compile(
            r"(?i)\b(?:ngõ|ngách|hẻm)\s+\d+(?:[/-]\d+)*\s+[^\n,;.]+"
        ),
        REDACTED_ADDRESS,
    ),

    # 7. Phone Numbers (Vietnamese 10 digits starting with 0 or +84)
    (re.compile(r"(?<!\d)(?:(?:\+84|0)(?:[ -]?\d){9})(?!\d)"), REDACTED_PHONE),

    # 8. Emails
    (
        re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,}\b"),
        REDACTED_EMAIL,
    ),
]

# Patterns used for strict post-masking regex audit scanners
STRICT_AUDIT_PATTERNS = [
    ("CCCD", re.compile(r"(?<!\d)\d{12}(?!\d)")),
    ("CARD", re.compile(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)")),
    (
        "OTP",
        re.compile(
            r'(?i)["\']?\b(?:otp|mã xác thực|ma xac thuc|verification code|mã otp)\b["\']?[:\s="]*(?:của\s+(?:tôi|bạn|em|mình|khách|quý khách)\s+là|là)?[:\s="]*([0-9]{4,6})\b'
        ),
    ),
    (
        "PASSWORD",
        re.compile(
            r'(?i)(?:["\']?\b(?:password|mật khẩu|mat khau)\b["\']?[:\s="]*(?:của\s+(?:tôi|bạn|em|mình|khách|quý khách)\s+là|là)?|\bpass[:=])[:\s="]*([^\s,;"\']+)'
        ),
    ),
    ("SECRET_KEY", re.compile(r"\b(?:sk-[a-zA-Z0-9_\-]{15,}|EAAG[a-zA-Z0-9]{10,}|ghp_[a-zA-Z0-9]{15,})\b")),
    ("BEARER", re.compile(r"Bearer\s+(?!\[REDACTED)[a-zA-Z0-9_\-\.]{10,}", re.IGNORECASE)),
]
