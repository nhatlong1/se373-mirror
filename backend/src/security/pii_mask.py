"""Comprehensive PII & Secret Masking Engine for BizCare Helpdesk Agent.

Fulfills requirements:
- Uses vendor/pii_tracer_client via utils.pii_mask (BIOES token classifier + Viterbi)
- Covers: CCCD, Card/Bank Account, OTP, Password, Unnecessary detailed address, Secret tokens, Phone, Email.
- Handles text, nested dictionaries, lists, and LangChain message objects.
- High performance, deterministic, and safe against regex injection.
"""

from __future__ import annotations

import functools
import json
import re
from typing import Any

from langchain_core.messages import (
    AIMessage,
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)

from security.constants import (
    REDACTED_CARD,
    REDACTED_CCCD,
    REDACTED_EMAIL,
    REDACTED_OTP,
    REDACTED_PASSWORD,
    REDACTED_PHONE,
    REDACTED_SECRET,
    SENSITIVE_DICT_KEYS,
    STRICT_AUDIT_PATTERNS,
)
from utils.pii_mask import is_internal_workflow_token
from utils.pii_mask import mask_text as pii_tracer_mask_text

# Additional regexes for developer secrets/tokens, OTPs, and passwords that supplement the NLP entity model
_SPECIAL_PATTERNS = [
    # 1. Bearer Tokens & Secret Keys (sk-, ghp_, EAAG, lsv2)
    (
        re.compile(r"Bearer\s+(?!\[)[a-zA-Z0-9_\-\.]{10,}", re.IGNORECASE),
        "Bearer " + REDACTED_SECRET,
    ),
    (
        re.compile(
            r"\b(?:sk-[a-zA-Z0-9_\-]{10,}|EAAG[a-zA-Z0-9]{10,}|ghp_[a-zA-Z0-9]{10,}|lsv2_pt_[a-zA-Z0-9_\-]{10,})\b"
        ),
        REDACTED_SECRET,
    ),
    # 2. OTP Codes (4 to 6 digits accompanied by keywords)
    (
        re.compile(
            r'(?i)(["\']?\b(?:otp|mã xác thực|ma xac thuc|verification code|mã otp)\b["\']?[:\s="]*(?:của\s+(?:tôi|bạn|em|mình|khách|quý khách)\s+là|là)?[:\s="]*)([0-9]{4,6})\b'
        ),
        r"\g<1>" + REDACTED_OTP,
    ),
    # 3. Passwords (accompanying password/mật khẩu keywords)
    (
        re.compile(
            r'(?i)(["\']?\b(?:password|mật khẩu|mat khau)\b["\']?[:\s="]*(?:của\s+(?:tôi|bạn|em|mình|khách|quý khách)\s+là|là)?[:\s="]*|\bpass[:=]\s*)([^\s,;"\']+)'
        ),
        r"\g<1>" + REDACTED_PASSWORD,
    ),
    # 4. Email addresses
    (
        re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,}\b"),
        REDACTED_EMAIL,
    ),
]


@functools.lru_cache(maxsize=2048)
def mask_text_comprehensive(text: str) -> str:
    """Mask sensitive PII using the PII-Tracer model, with recursive JSON-aware payload handling.

    Cached per exact text: the UC-08 reviewer and the trace writer mask the same draft/message
    strings more than once per turn.
    """
    if not isinstance(text, str) or not text.strip():
        return text if isinstance(text, str) else ""

    # Định danh nội bộ (uc01, uc08_review, fast_reply, intent-extraction...) không phải PII:
    # bỏ qua từng bước (không gọi remote PII-Tracer) thay vì để model gán nhầm ["TÊN"].
    # Chuỗi trộn lẫn placeholder + PII thô không khớp cổng này nên vẫn được che đầy đủ.
    if is_internal_workflow_token(text):
        return text

    stripped = text.strip()
    if (stripped.startswith("{") and stripped.endswith("}")) or (
        stripped.startswith("[") and stripped.endswith("]")
    ):
        try:
            parsed = json.loads(stripped)
            masked_obj = mask_sensitive_payload(parsed)
            res = json.dumps(masked_obj, ensure_ascii=False)
            for pattern, rep in _SPECIAL_PATTERNS:
                res = pattern.sub(rep, res)
            return res
        except Exception:
            pass

    sanitized = text
    for pattern, rep in _SPECIAL_PATTERNS:
        sanitized = pattern.sub(rep, sanitized)

    sanitized = pii_tracer_mask_text(sanitized)
    return sanitized


def mask_sensitive_payload(data: Any) -> Any:
    """Recursively mask sensitive PII in dicts, lists, primitives, and LangChain messages using pii_mask."""
    if isinstance(data, str):
        return mask_text_comprehensive(data)

    if isinstance(data, BaseMessage):
        if isinstance(data, SystemMessage):
            # System prompt contains developer instructions, zero customer PII
            return data

        content_str = str(data.content) if data.content else ""
        if _is_already_masked(content_str):
            # Toàn bộ nội dung chỉ là placeholder + dấu câu: không còn gì để che, không gọi remote.
            # Có bất kỳ chữ / chữ số thô nào thì vẫn rơi xuống nhánh che đầy đủ bên dưới.
            masked_content = content_str
        else:
            masked_content = mask_text_comprehensive(content_str) if content_str else ""

        masked_additional_kwargs = mask_sensitive_payload(data.additional_kwargs or {})

        if isinstance(data, HumanMessage):
            return HumanMessage(
                content=masked_content,
                additional_kwargs=masked_additional_kwargs,
                id=data.id,
            )
        if isinstance(data, AIMessage):
            clean_tool_calls = []
            for tc in getattr(data, "tool_calls", []) or []:
                clean_tc = dict(tc)
                clean_tc["args"] = mask_sensitive_payload(clean_tc.get("args", {}))
                clean_tool_calls.append(clean_tc)
            return AIMessage(
                content=masked_content,
                additional_kwargs=masked_additional_kwargs,
                tool_calls=clean_tool_calls,
                id=data.id,
            )
        if isinstance(data, ToolMessage):
            return ToolMessage(
                content=masked_content,
                tool_call_id=data.tool_call_id,
                additional_kwargs=masked_additional_kwargs,
                id=data.id,
            )
        return type(data)(
            content=masked_content,
            additional_kwargs=masked_additional_kwargs,
            id=data.id,
        )

    if isinstance(data, dict):
        cleaned: dict[str, Any] = {}
        for k, v in data.items():
            key_lower = str(k).lower().strip()
            # Verified business entity fields and machine metadata must NOT be scanned with remote PII model
            if key_lower in (
                "customer_name",
                "customer",
                "order_code",
                "booking_code",
                "ticket_id",
                "id",
                "tool_call_id",
                "run_id",
                "conversation_id",
                "workspace_id",
                "status",
                "category",
                "priority",
                "status_label",
                "action",
                "actor",
                "timestamp",
                "created_at",
                "updated_at",
                "at",
                "endpoint",
                "type",
                "label",
                "route",
                "start_time",
                "end_time",
                "total_latency_ms",
                "latency_ms",
                "token_usage",
            ):
                cleaned[k] = v
                continue
            if key_lower == "verified_info" and isinstance(v, dict):
                cleaned_vi = {}
                for vi_k, vi_v in v.items():
                    vi_k_lower = str(vi_k).lower().strip()
                    if "phone" in vi_k_lower and vi_k_lower != "phone_masked":
                        cleaned_vi[vi_k] = str(vi_v)
                    elif vi_k_lower in (
                        "customer_name",
                        "customer",
                        "order_code",
                        "booking_code",
                    ):
                        cleaned_vi[vi_k] = vi_v
                    else:
                        cleaned_vi[vi_k] = mask_sensitive_payload(vi_v)
                cleaned[k] = cleaned_vi
                continue
            if key_lower in ("cccd", "so_cccd", "citizen_id"):
                cleaned[k] = REDACTED_CCCD
            elif key_lower in (
                "card",
                "card_number",
                "so_the",
                "bank_account",
                "so_tai_khoan",
            ):
                cleaned[k] = REDACTED_CARD
            elif "otp" in key_lower or key_lower in ("ma_otp", "verification_code"):
                cleaned[k] = REDACTED_OTP
            elif "password" in key_lower or key_lower in ("pass", "mat_khau"):
                cleaned[k] = REDACTED_PASSWORD
            elif (
                key_lower in SENSITIVE_DICT_KEYS
                or any(
                    s in key_lower
                    for s in (
                        "access_token",
                        "api_key",
                        "client_secret",
                        "app_secret",
                        "private_key",
                        "secret",
                    )
                )
                or (
                    key_lower == "key"
                    and isinstance(v, str)
                    and (v.startswith("sk-") or "secret" in v.lower())
                )
            ):
                cleaned[k] = REDACTED_SECRET
            elif (
                key_lower in ("phone", "phone_number", "sdt", "so_dien_thoai")
                or key_lower.endswith("_phone")
            ) and key_lower != "phone_masked":
                cleaned[k] = REDACTED_PHONE
            elif key_lower in ("email", "mail"):
                cleaned[k] = REDACTED_EMAIL
            else:
                cleaned[k] = mask_sensitive_payload(v)
        return cleaned

    if isinstance(data, list):
        return [mask_sensitive_payload(item) for item in data]

    if isinstance(data, tuple):
        return tuple(mask_sensitive_payload(item) for item in data)

    if isinstance(data, set):
        return {mask_sensitive_payload(item) for item in data}

    return data


# Placeholders written by this module (e.g. "[SĐT]", "[REDACTED_PHONE]", "[TÀI KHOẢN]").
# A whole string that is nothing but placeholders + separators/punctuation: already fully masked.
_MASKED_ONLY_RE = re.compile(r"(?:\[[A-ZÀ-Ỹa-z0-9\s_]+\]|[\s,.;:!?/|()\-–—…'\"”’])+")


def _is_already_masked(text: str) -> bool:
    """True only when ``text`` consists solely of [TYPE] placeholders and punctuation/whitespace."""
    return bool(text.strip()) and _MASKED_ONLY_RE.fullmatch(text) is not None


def scan_for_unmasked_sensitive_data(data: Any) -> list[str]:
    """Audit scanner: returns a list of violation descriptions if unmasked sensitive data is detected."""
    violations: list[str] = []

    def _check_text(text: str) -> None:
        for name, pattern in STRICT_AUDIT_PATTERNS:
            for match in pattern.finditer(text):
                val = (
                    match.group(1)
                    if (match.groups() and match.group(1))
                    else match.group(0)
                )
                if not val.startswith("[") and val not in (
                    REDACTED_OTP,
                    REDACTED_PASSWORD,
                    REDACTED_CCCD,
                    REDACTED_CARD,
                    REDACTED_SECRET,
                ):
                    violations.append(f"Unmasked {name} found: '{val[:10]}...'")

    if isinstance(data, str):
        _check_text(data)
    elif isinstance(data, dict):
        for k, v in data.items():
            key_lower = str(k).lower()
            if any(
                s in key_lower
                for s in ("access_token", "api_key", "secret", "private_key")
            ):
                if isinstance(v, str) and not v.startswith("["):
                    violations.append(f"Unmasked SECRET in key '{k}': '{v[:10]}...'")
            if isinstance(v, str):
                _check_text(v)
            else:
                violations.extend(scan_for_unmasked_sensitive_data(v))
    elif isinstance(data, (list, tuple, set)):
        for item in data:
            violations.extend(scan_for_unmasked_sensitive_data(item))

    return violations
