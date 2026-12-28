import re
from typing import Any

from security.constants import STRUCTURED_ID_ALLOWLIST_KEYS

# Sensitive dictionary keys to redact directly
SENSITIVE_KEYS = {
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
}

# Explicit secret patterns (still applied to allowlisted structured ID strings)
_SECRET_PATTERNS = [
    # 1. API Keys & Secret Tokens
    (
        re.compile(r"Bearer\s+[a-zA-Z0-9_\-\.]{10,}", re.IGNORECASE),
        "Bearer [REDACTED_SECRET]",
    ),
    (
        re.compile(
            r"(?i)([?&](?:token|access_token|refresh_token|id_token|api_key|apikey|key|secret|client_secret|password|passwd|auth|signature|sig)=)(?!\[)([^&\s#\"'<>]+)"
        ),
        r"\1[REDACTED_SECRET]",
    ),
    (re.compile(r"\b(sk-lf-[a-zA-Z0-9_\-]{8,})\b"), "[REDACTED_SECRET]"),
    (re.compile(r"\b(pk-lf-[a-zA-Z0-9_\-]{8,})\b"), "[REDACTED_SECRET]"),
    (re.compile(r"\b(sk-[a-zA-Z0-9_\-]{15,})\b"), "[REDACTED_SECRET]"),
    (re.compile(r"\b(ghp_[a-zA-Z0-9]{15,})\b"), "[REDACTED_SECRET]"),
    (re.compile(r"\b(EAAG[a-zA-Z0-9]{10,})\b"), "[REDACTED_SECRET]"),
    (re.compile(r"\b(lsv2_pt_[a-zA-Z0-9_\-]{15,})\b"), "[REDACTED_SECRET]"),
    (re.compile(r"(?<![A-Za-z0-9_-])AIza[0-9A-Za-z_\-]{20,}(?![A-Za-z0-9_-])"), "[REDACTED_SECRET]"),
    (
        re.compile(r"(?<![A-Za-z0-9_-])eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}(?![A-Za-z0-9_-])"),
        "[REDACTED_SECRET]",
    ),
    # 2. OTP Codes (4 to 6 digits accompanied by OTP keywords)
    (
        re.compile(r"(?i)\b(otp|mã xác thực|ma xac thuc|verification code|mã otp)[:\s=]+([0-9]{4,6})\b"),
        r"\1: [REDACTED_OTP]",
    ),
    # 3. Passwords (with password keywords)
    (
        re.compile(r"(?i)\b(password|mật khẩu|mat khau|pass)[:\s=]+([^\s,;]+)"),
        r"\1: [REDACTED_PASSWORD]",
    ),
]

# PII patterns skipped for scalar values of keys in STRUCTURED_ID_ALLOWLIST_KEYS
_PII_PATTERNS = [
    # 4. Vietnamese Citizen ID (CCCD - exactly 12 digits)
    (re.compile(r"(?<!\d)\d{12}(?!\d)"), "[REDACTED_CCCD]"),
    # 5. Bank Account / Credit Cards (13 to 19 digits or formatted with spaces/dashes)
    (
        re.compile(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)"),
        "[REDACTED_CARD]",
    ),
    # 6. Phone Numbers (Vietnamese 10 digits starting with 0 or +84)
    (
        re.compile(r"(?<!\d)(?:(?:\+84|0)(?:[ -]?\d){9})(?!\d)"),
        "[REDACTED_PHONE]",
    ),
    # 7. Emails
    (
        re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,}\b"),
        "[REDACTED_EMAIL]",
    ),
]

# Regex patterns for string sanitization
PATTERNS = [*_SECRET_PATTERNS, *_PII_PATTERNS]


def _mask_secret_patterns(text: str) -> str:
    """Mask only explicit secret/credential patterns (skipping phone/card/CCCD regexes)."""
    sanitized = text
    for pattern, replacement in _SECRET_PATTERNS:
        sanitized = pattern.sub(replacement, sanitized)
    return sanitized


def mask_string(text: str) -> str:
    """Mask sensitive patterns in a text string."""
    if not isinstance(text, str):
        return text

    sanitized = text
    for pattern, replacement in PATTERNS:
        sanitized = pattern.sub(replacement, sanitized)
    return sanitized


def mask_sensitive_data(data: Any, **_: Any) -> Any:
    """
    Recursively sanitize dict, list, tuple, or string data.
    Designed for use standalone, as Langfuse SDK v3 ``mask`` callback, or as hide_inputs/hide_outputs.
    """
    if isinstance(data, str):
        return mask_string(data)

    if isinstance(data, dict):
        cleaned: dict[str, Any] = {}
        for k, v in data.items():
            key_lower = str(k).lower().strip()
            # If the key itself is in SENSITIVE_KEYS or contains sensitive keywords
            if key_lower in SENSITIVE_KEYS or any(
                s in key_lower for s in ("access_token", "api_key", "client_secret", "app_secret")
            ):
                cleaned[k] = "[REDACTED_SECRET]"
            elif "password" in key_lower or key_lower in ("pass", "mat_khau"):
                cleaned[k] = "[REDACTED_PASSWORD]"
            elif (
                key_lower in ("phone", "phone_number", "sdt", "so_dien_thoai") or key_lower.endswith("_phone")
            ) and key_lower != "phone_masked":
                cleaned[k] = "[REDACTED_PHONE]"
            elif key_lower in STRUCTURED_ID_ALLOWLIST_KEYS and isinstance(v, str):
                cleaned[k] = _mask_secret_patterns(v)
            else:
                cleaned[k] = mask_sensitive_data(v)
        return cleaned

    if isinstance(data, list):
        return [mask_sensitive_data(item) for item in data]

    if isinstance(data, tuple):
        return tuple(mask_sensitive_data(item) for item in data)

    if isinstance(data, set):
        return {mask_sensitive_data(item) for item in data}

    return data
