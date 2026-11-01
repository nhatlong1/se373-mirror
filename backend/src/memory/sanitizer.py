"""Pre-checkpoint PII & Secret Sanitizer ensuring 0 unmasked PII reaches SQLite."""

from __future__ import annotations

import re
from typing import Any

from langchain_core.messages import (
    AIMessage,
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)

from memory.state import ConversationState
from observability.pii_masker import mask_sensitive_data, mask_string

# Unmasked pattern checkers used for regex audit scans
UNMASKED_AUDIT_PATTERNS = [
    ("CCCD", re.compile(r"(?<!\d)\d{12}(?!\d)")),
    ("CARD", re.compile(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)")),
    (
        "OTP",
        re.compile(
            r"(?i)\b(?:otp|mã xác thực|ma xac thuc|verification code|mã otp)[:\s=]+([0-9]{4,6})\b"
        ),
    ),
    (
        "PASSWORD",
        re.compile(r"(?i)\b(?:password|mật khẩu|mat khau|pass)[:\s=]+([^\s,;]+)"),
    ),
    ("SECRET_KEY", re.compile(r"\b(?:sk-[a-zA-Z0-9_\-]{15,}|EAAG[a-zA-Z0-9]{10,})\b")),
    ("BEARER", re.compile(r"Bearer\s+(?!\[REDACTED)[a-zA-Z0-9_\-\.]{10,}", re.IGNORECASE)),
]


def sanitize_message(msg: Any) -> Any:
    """Sanitize a LangChain message or message dict before saving to checkpointer."""
    if isinstance(msg, BaseMessage):
        # Create a clean copy with sanitized content
        masked_content = mask_string(str(msg.content)) if msg.content else ""
        masked_additional_kwargs = mask_sensitive_data(msg.additional_kwargs or {})

        if isinstance(msg, HumanMessage):
            return HumanMessage(
                content=masked_content,
                additional_kwargs=masked_additional_kwargs,
                id=msg.id,
            )
        if isinstance(msg, AIMessage):
            # Sanitize tool calls if any
            clean_tool_calls = []
            for tc in getattr(msg, "tool_calls", []) or []:
                clean_tc = dict(tc)
                clean_tc["args"] = mask_sensitive_data(clean_tc.get("args", {}))
                clean_tool_calls.append(clean_tc)
            return AIMessage(
                content=masked_content,
                additional_kwargs=masked_additional_kwargs,
                tool_calls=clean_tool_calls,
                id=msg.id,
            )
        if isinstance(msg, ToolMessage):
            return ToolMessage(
                content=masked_content,
                tool_call_id=msg.tool_call_id,
                additional_kwargs=masked_additional_kwargs,
                id=msg.id,
            )
        if isinstance(msg, SystemMessage):
            return SystemMessage(
                content=masked_content,
                additional_kwargs=masked_additional_kwargs,
                id=msg.id,
            )
        # Fallback for generic BaseMessage
        return type(msg)(
            content=masked_content,
            additional_kwargs=masked_additional_kwargs,
            id=msg.id,
        )

    if isinstance(msg, dict):
        return mask_sensitive_data(msg)

    if isinstance(msg, str):
        return mask_string(msg)

    return msg


def sanitize_conversation_state(state: ConversationState) -> ConversationState:
    """Sanitize all fields in a ConversationState object before checkpoint persistence."""
    cleaned_verified: dict[str, Any] = {}
    for k, v in state.verified_info.items():
        key_lower = str(k).lower()
        if "phone" in key_lower and key_lower != "phone_masked":
            # Keep as phone_masked if phone was stored
            masked_phone = mask_string(str(v))
            cleaned_verified[k] = masked_phone
        else:
            cleaned_verified[k] = mask_sensitive_data(v)

    cleaned_metadata = mask_sensitive_data(state.metadata)
    cleaned_summary = mask_string(state.summary) if state.summary else None
    cleaned_next_step = mask_string(state.next_step) if state.next_step else None

    return ConversationState(
        workspace_id=state.workspace_id,
        conversation_id=state.conversation_id,
        primary_intent=state.primary_intent,
        verified_info=cleaned_verified,
        next_step=cleaned_next_step,
        turn_count=state.turn_count,
        summary=cleaned_summary,
        metadata=cleaned_metadata,
    )


def sanitize_state_dict(state_dict: dict[str, Any]) -> dict[str, Any]:
    """Sanitize state channels dictionary (e.g. for LangGraph checkpointer.put)."""
    cleaned: dict[str, Any] = {}
    for k, v in state_dict.items():
        if k == "messages" and isinstance(v, list):
            cleaned[k] = [sanitize_message(m) for m in v]
        elif k == "verified_info" and isinstance(v, dict):
            cleaned[k] = mask_sensitive_data(v)
        elif k in ("summary", "next_step") and isinstance(v, str):
            cleaned[k] = mask_string(v)
        else:
            cleaned[k] = mask_sensitive_data(v)
    return cleaned


def scan_for_unmasked_pii(data: Any) -> list[str]:
    """Audit helper: recursively scans strings, dicts, or lists and returns violations found."""
    violations: list[str] = []

    def _check_text(text: str) -> None:
        for name, pattern in UNMASKED_AUDIT_PATTERNS:
            match = pattern.search(text)
            if match:
                # Confirm it is not already an explicit [REDACTED_...] tag
                matched_val = match.group(0)
                if not matched_val.startswith("[REDACTED_"):
                    violations.append(f"Unmasked {name} found: '{matched_val[:10]}...'")

    if isinstance(data, str):
        _check_text(data)
    elif isinstance(data, dict):
        for k, v in data.items():
            if isinstance(v, str):
                _check_text(v)
            else:
                violations.extend(scan_for_unmasked_pii(v))
    elif isinstance(data, (list, tuple, set)):
        for item in data:
            violations.extend(scan_for_unmasked_pii(item))

    return violations
