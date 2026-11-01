"""Comprehensive PII & Secret Masking Engine for BizCare Helpdesk Agent.

Fulfills requirements:
- Merged PII list: CCCD, Card/Bank Account, OTP, Password, Unnecessary detailed address, Secret tokens, Phone, Email.
- Handles text, nested dictionaries, lists, and LangChain message objects.
- High performance, deterministic, and safe against regex injection.
"""

from __future__ import annotations

import json
from typing import Any

from langchain_core.messages import (
    AIMessage,
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)

from security.constants import (
    COMPILED_PATTERNS,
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


def mask_text_comprehensive(text: str) -> str:
    """Mask all sensitive PII patterns in string, with JSON-aware recursive handling if valid JSON."""
    if not isinstance(text, str) or not text.strip():
        return text if isinstance(text, str) else ""

    stripped = text.strip()
    if (stripped.startswith("{") and stripped.endswith("}")) or (
        stripped.startswith("[") and stripped.endswith("]")
    ):
        try:
            parsed = json.loads(stripped)
            masked_obj = mask_sensitive_payload(parsed)
            res = json.dumps(masked_obj, ensure_ascii=False)
            for pattern, replacement in COMPILED_PATTERNS:
                res = pattern.sub(replacement, res)
            return res
        except Exception:
            pass

    sanitized = text
    for pattern, replacement in COMPILED_PATTERNS:
        sanitized = pattern.sub(replacement, sanitized)
    return sanitized


def mask_sensitive_payload(data: Any) -> Any:
    """Recursively mask sensitive PII in dicts, lists, primitives, and LangChain messages."""
    if isinstance(data, str):
        return mask_text_comprehensive(data)

    if isinstance(data, BaseMessage):
        masked_content = mask_text_comprehensive(str(data.content)) if data.content else ""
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
        if isinstance(data, SystemMessage):
            return SystemMessage(
                content=masked_content,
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
            if key_lower in ("cccd", "so_cccd", "citizen_id"):
                cleaned[k] = REDACTED_CCCD
            elif key_lower in ("card", "card_number", "so_the", "bank_account", "so_tai_khoan"):
                cleaned[k] = REDACTED_CARD
            elif "otp" in key_lower or key_lower in ("ma_otp", "verification_code"):
                cleaned[k] = REDACTED_OTP
            elif "password" in key_lower or key_lower in ("pass", "mat_khau"):
                cleaned[k] = REDACTED_PASSWORD
            elif key_lower in SENSITIVE_DICT_KEYS or any(
                s in key_lower
                for s in ("access_token", "api_key", "client_secret", "app_secret", "private_key")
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


def scan_for_unmasked_sensitive_data(data: Any) -> list[str]:
    """Audit scanner: returns a list of violation descriptions if unmasked sensitive data is detected."""
    violations: list[str] = []

    def _check_text(text: str) -> None:
        for name, pattern in STRICT_AUDIT_PATTERNS:
            for match in pattern.finditer(text):
                val = match.group(1) if (match.groups() and match.group(1)) else match.group(0)
                if not val.startswith("[REDACTED_") and val not in (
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
            if any(s in key_lower for s in ("access_token", "api_key", "secret", "private_key")):
                if isinstance(v, str) and not v.startswith("[REDACTED_"):
                    violations.append(f"Unmasked SECRET in key '{k}': '{v[:10]}...'")
            if isinstance(v, str):
                _check_text(v)
            else:
                violations.extend(scan_for_unmasked_sensitive_data(v))
    elif isinstance(data, (list, tuple, set)):
        for item in data:
            violations.extend(scan_for_unmasked_sensitive_data(item))

    return violations
