"""Constants, Sensitive Types Enum, and Audit Patterns for PII Masking.

Aligned with:
- vendor/pii_tracer_client and utils/pii_mask (model-based PII classification & placeholders)
- BizCare §3.7.a, §4.2, and UC-06 specifications
"""

from __future__ import annotations

import enum
import re

from utils.pii_mask import LABEL_VI


class SensitiveDataType(enum.StrEnum):
    """Enumeration of all sensitive data types recognized across BizCare and PII-Tracer."""

    CCCD = "cccd"
    ACCOUNT_NUMBER = "account_number"
    BANK_CARD = "bank_card"
    BANK_ACCOUNT = "bank_account"
    SECRET = "secret"
    OTP = "otp"
    PASSWORD = "password"
    SECRET_KEY = "secret_key"
    DETAILED_ADDRESS = "detailed_address"
    PRIVATE_ADDRESS = "private_address"
    PHONE = "phone"
    PRIVATE_PHONE = "private_phone"
    EMAIL = "email"
    PRIVATE_EMAIL = "private_email"
    PERSON = "person"
    PRIVATE_PERSON = "private_person"
    HEALTH_DATA = "health_data"


# Set of sensitive types that trigger customer security reminders & zero-echoing
PII_SENSITIVE_TYPES = frozenset(SensitiveDataType)

# Raw token labels produced by vendor/pii_tracer_client
PII_MODEL_LABELS = frozenset(
    {
        "cccd",
        "account_number",
        "secret",
        "private_address",
        "private_phone",
        "private_email",
        "private_person",
    }
)

# Dictionary keys that must have their values masked immediately
SENSITIVE_DICT_KEYS = frozenset(
    {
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
    }
)

# Shared structured trace/entity identifier keys whose scalar values must not be
# corrupted by phone/CCCD/card heuristics across security and observability maskers.
STRUCTURED_ID_ALLOWLIST_KEYS: frozenset[str] = frozenset(
    {
        "langfuse_trace_id",
        "review_id",
        "run_id",
        "workspace_id",
        "conversation_id",
        "order_id",
        "order_code",
        "booking_id",
        "booking_code",
        "ticket_id",
        "action_id",
        "tool_call_id",
        "proposed_run_id",
        "decided_run_id",
        "doc_id",
        "slot_id",
        "branch_id",
        "location_id",
        "service_id",
        "zone_id",
        "product_code",
        "sku",
    }
)

# Standardized placeholders aligned with utils.pii_mask / pii-tracer
REDACTED_CCCD = f"[{LABEL_VI.get('cccd', 'CCCD')}]"
REDACTED_CARD = f"[{LABEL_VI.get('account_number', 'TÀI KHOẢN')}]"
REDACTED_ACCOUNT = f"[{LABEL_VI.get('account_number', 'TÀI KHOẢN')}]"
REDACTED_OTP = f"[{LABEL_VI.get('secret', 'BÍ MẬT')}]"
REDACTED_PASSWORD = f"[{LABEL_VI.get('secret', 'BÍ MẬT')}]"
REDACTED_ADDRESS = f"[{LABEL_VI.get('private_address', 'ĐỊA CHỈ')}]"
REDACTED_SECRET = f"[{LABEL_VI.get('secret', 'BÍ MẬT')}]"
REDACTED_PHONE = f"[{LABEL_VI.get('private_phone', 'SĐT')}]"
REDACTED_EMAIL = f"[{LABEL_VI.get('private_email', 'EMAIL')}]"
REDACTED_PERSON = f"[{LABEL_VI.get('private_person', 'TÊN')}]"

# Metadata marker on SystemMessage instances that carry per-turn dynamic customer context
CUSTOMER_CONTEXT_METADATA_KEY = "contains_customer_context"

# Patterns used for strict post-masking regex audit scanners (DoD §3.7.b)
STRICT_AUDIT_PATTERNS = [
    ("CCCD", re.compile(r"(?<!\d)\d{12}(?!\d)")),
    ("CARD", re.compile(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)")),
    (
        "OTP",
        re.compile(
            r'(?i)["\']?\b(?:otp|mã xác thực|ma xac thuc|verification code|mã otp)\b["\']?'
            r'[:\s="]*(?:của\s+(?:tôi|bạn|em|mình|khách|quý khách)\s+là|là)?[:\s="]*([0-9]{4,6})\b'
        ),
    ),
    (
        "PASSWORD",
        re.compile(
            r'(?i)(?:["\']?\b(?:password|mật khẩu|mat khau)\b["\']?'
            r'[:\s="]*(?:của\s+(?:tôi|bạn|em|mình|khách|quý khách)\s+là|là)?|\bpass[:=])'
            r'[:\s="]*([^\s,;"\']+)'
        ),
    ),
    (
        "SECRET_KEY",
        re.compile(
            r"(?<![A-Za-z0-9_-])(?:"
            r"sk-lf-[a-zA-Z0-9_\-]{8,}"
            r"|pk-lf-[a-zA-Z0-9_\-]{8,}"
            r"|sk-[a-zA-Z0-9_\-]{15,}"
            r"|EAAG[a-zA-Z0-9]{10,}"
            r"|ghp_[a-zA-Z0-9]{15,}"
            r"|lsv2_pt_[a-zA-Z0-9_\-]{10,}"
            r"|AIza[0-9A-Za-z_\-]{20,}"
            r")(?![A-Za-z0-9_-])"
        ),
    ),
    (
        "JWT",
        re.compile(r"(?<![A-Za-z0-9_-])eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}(?![A-Za-z0-9_-])"),
    ),
    (
        "URL_SECRET",
        re.compile(
            r"(?i)[?&](?:token|access_token|refresh_token|id_token|api_key|apikey|key|secret|client_secret|password|passwd|auth|signature|sig)=(?!\[)([^&\s#\"'<>]+)"
        ),
    ),
    (
        "BEARER",
        re.compile(
            r"Bearer\s+(?!\[(?:REDACTED|BÍ MẬT|TÀI KHOẢN))[a-zA-Z0-9_\-\.]{10,}",
            re.IGNORECASE,
        ),
    ),
]
