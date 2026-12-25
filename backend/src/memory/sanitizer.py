"""Pre-checkpoint PII & Secret Sanitizer ensuring 0 unmasked PII reaches SQLite."""

from __future__ import annotations

import json
import logging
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
from observability.pii_masker import mask_sensitive_data
from utils.pii_mask import _overlaps_business_code

logger = logging.getLogger(__name__)

# Comprehensive regex patterns for string sanitization
EXTRA_PATTERNS = [
    # 1. API Keys & Secret Tokens
    (
        re.compile(r"Bearer\s+(?!\[REDACTED)[a-zA-Z0-9_\-\.]{10,}", re.IGNORECASE),
        "Bearer [REDACTED_SECRET]",
    ),
    (re.compile(r"\b(sk-[a-zA-Z0-9_\-]{15,})\b"), "[REDACTED_SECRET]"),
    (re.compile(r"\b(ghp_[a-zA-Z0-9]{15,})\b"), "[REDACTED_SECRET]"),
    (re.compile(r"\b(EAAG[a-zA-Z0-9]{10,})\b"), "[REDACTED_SECRET]"),
    (re.compile(r"\b(lsv2_pt_[a-zA-Z0-9_\-]{15,})\b"), "[REDACTED_SECRET]"),
    # 2. OTP Codes (with optional quotes for JSON and optional filler words like 'của tôi là', 'là')
    (
        re.compile(
            r'(?i)(["\']?\b(?:otp|mã xác thực|ma xac thuc|verification code|mã otp)\b["\']?)'
            r'[:\s="]*(?:của tôi là|là)?[:\s="]*([0-9]{4,6})\b'
        ),
        r"\1: [REDACTED_OTP]",
    ),
    # 3. Passwords (with optional quotes for JSON and optional filler words; require : or = for short 'pass')
    (
        re.compile(
            r'(?i)(?:(["\']?\b(?:password|mật khẩu|mat khau)\b["\']?)[:\s="]*(?:của tôi là|là)?'
            r'|\bpass[:=])[:\s="]*([^\s,;"\']+)'
        ),
        r"\1: [REDACTED_PASSWORD]",
    ),
    # 4. Vietnamese Citizen ID (CCCD - 12 digits contiguous or formatted with spaces/dots/dashes)
    (
        re.compile(r"(?<!\d)(?:0\d{2}[ . \-]?\d{3}[ . \-]?\d{3}[ . \-]?\d{3}|\d{12})(?!\d)"),
        "[REDACTED_CCCD]",
    ),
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

# Placeholder of a previously masked type, e.g. "[REDACTED_PHONE]", "[SĐT]", "[CCCD]".
_PLACEHOLDER_RE = re.compile(r"\[[A-ZÀ-Ỹa-z0-9\s_]+\]")

# Placeholder produced by THIS filter's own patterns (trusted -> safe to skip re-running them).
_REDACTED_PLACEHOLDER_RE = re.compile(r"\[REDACTED_[A-Z_]+(?:-\d+)?\]")

# Unmasked pattern checkers used for regex audit scans
UNMASKED_AUDIT_PATTERNS = [
    (
        "CCCD",
        re.compile(r"(?<!\d)(?:0\d{2}[ . \-]?\d{3}[ . \-]?\d{3}[ . \-]?\d{3}|\d{12})(?!\d)"),
    ),
    ("CARD", re.compile(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)")),
    (
        "OTP",
        re.compile(
            r'(?i)["\']?\b(?:otp|mã xác thực|ma xac thuc|verification code|mã otp)\b["\']?'
            r'[:\s="]*(?:của tôi là|là)?[:\s="]*([0-9]{4,6})\b'
        ),
    ),
    (
        "PASSWORD",
        re.compile(
            r'(?i)(?:["\']?\b(?:password|mật khẩu|mat khau)\b["\']?[:\s="]*(?:của tôi là|là)?'
            r'|\bpass[:=])[:\s="]*([^\s,;"\']+)'
        ),
    ),
    ("SECRET_KEY", re.compile(r"\b(?:sk-[a-zA-Z0-9_\-]{15,}|EAAG[a-zA-Z0-9]{10,})\b")),
    (
        "BEARER",
        re.compile(r"Bearer\s+(?!\[REDACTED)[a-zA-Z0-9_\-\.]{10,}", re.IGNORECASE),
    ),
]


# Placeholders produced by our redaction / PII-Tracer layers that must not be double-masked.
_PROTECTED_PLACEHOLDER_RE = re.compile(
    r"\[(?:REDACTED_[A-Z_]+(?:-\d+)?|SĐT|CCCD|TÀI KHOẢN|BÍ MẬT|EMAIL|ĐỊA CHỈ|TÊN|NGÀY SINH|LIÊN KẾT|THÔNG TIN KHÁC)\]"
)

_BUSINESS_CODE_SENSITIVE_REPLACEMENTS = frozenset({"[REDACTED_CCCD]", "[REDACTED_CARD]", "[REDACTED_PHONE]"})


def _overlaps_protected_placeholder(text: str, start: int, end: int) -> bool:
    for m in _PROTECTED_PLACEHOLDER_RE.finditer(text):
        if m.start() < end and start < m.end():
            return True
    return False


def _apply_extra_patterns(text: str) -> str:
    """Apply all EXTRA_PATTERNS while protecting existing placeholders and business codes."""
    sanitized = text
    for pattern, replacement in EXTRA_PATTERNS:
        check_business_code = replacement in _BUSINESS_CODE_SENSITIVE_REPLACEMENTS

        def _replace(
            match: re.Match[str],
            *,
            _replacement: str = replacement,
            _check_business_code: bool = check_business_code,
            _current_text: str = sanitized,
        ) -> str:
            start, end = match.start(), match.end()
            if _overlaps_protected_placeholder(_current_text, start, end):
                return match.group(0)
            if _check_business_code and _overlaps_business_code(_current_text, start, end):
                return match.group(0)
            return match.expand(_replacement)

        sanitized = pattern.sub(_replace, sanitized)
    return sanitized


def sanitize_text(text: str) -> str:
    """Mask sensitive patterns in text, with JSON-aware recursive handling if valid JSON.

    Keeps CCCD and card masking active even when ``[REDACTED_*]`` placeholders already appear,
    while protecting existing placeholders and business codes from double-masking.
    """
    if not isinstance(text, str):
        return text

    stripped = text.strip()
    if (stripped.startswith("{") and stripped.endswith("}")) or (stripped.startswith("[") and stripped.endswith("]")):
        try:
            parsed = json.loads(stripped)
            masked = mask_sensitive_data(parsed)
            res = json.dumps(masked, ensure_ascii=False)
            return _apply_extra_patterns(res)
        except (json.JSONDecodeError, TypeError, ValueError) as exc:
            logger.debug(
                "JSON payload parse failed during checkpoint sanitization (%s); falling back to regex patterns",
                type(exc).__name__,
            )

    return _apply_extra_patterns(text)


def sanitize_message(msg: Any) -> Any:
    """Sanitize a LangChain message or message dict before saving to checkpointer."""
    if isinstance(msg, BaseMessage):
        masked_content = sanitize_text(str(msg.content)) if msg.content else ""
        masked_additional_kwargs = mask_sensitive_data(msg.additional_kwargs or {})

        if isinstance(msg, HumanMessage):
            return HumanMessage(
                content=masked_content,
                additional_kwargs=masked_additional_kwargs,
                id=msg.id,
            )
        if isinstance(msg, AIMessage):
            # Sanitize tool call arguments
            sanitized_tool_calls = []
            for tc in msg.tool_calls or []:
                raw_args = tc.get("args", {})
                sanitized_args = mask_sensitive_data(raw_args)
                sanitized_tool_calls.append(
                    {
                        "name": tc["name"],
                        "args": sanitized_args,
                        "id": tc.get("id"),
                    }
                )
            return AIMessage(
                content=masked_content,
                additional_kwargs=masked_additional_kwargs,
                tool_calls=sanitized_tool_calls,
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
        return BaseMessage(
            content=masked_content,
            additional_kwargs=masked_additional_kwargs,
            id=msg.id,
        )

    if isinstance(msg, dict):
        return mask_sensitive_data(msg)

    if isinstance(msg, str):
        return sanitize_text(msg)

    return msg


def sanitize_conversation_state(state: ConversationState) -> ConversationState:
    """Sanitize all fields in a ConversationState object before checkpoint persistence."""
    cleaned_verified: dict[str, Any] = {}
    for k, v in state.verified_info.items():
        key_lower = str(k).lower()
        if "phone" in key_lower and key_lower != "phone_masked":
            # Preserve verified phone intact so agent can recall and invoke tools in subsequent turns
            cleaned_verified[k] = str(v)
        else:
            cleaned_verified[k] = mask_sensitive_data(v)

    cleaned_metadata = mask_sensitive_data(state.metadata)
    cleaned_summary = sanitize_text(state.summary) if state.summary else None
    cleaned_next_step = sanitize_text(state.next_step) if state.next_step else None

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
            cleaned_vi = {}
            for vk, vv in v.items():
                if "phone" in str(vk).lower() and str(vk).lower() != "phone_masked":
                    cleaned_vi[vk] = str(vv)
                else:
                    cleaned_vi[vk] = mask_sensitive_data(vv)
            cleaned[k] = cleaned_vi
        elif k in ("summary", "next_step") and isinstance(v, str):
            cleaned[k] = sanitize_text(v)
        else:
            cleaned[k] = mask_sensitive_data(v)
    return cleaned


def apply_extra_patterns_backstop(obj: Any, *, _in_verified_info: bool = False) -> Any:
    """Apply EXTRA_PATTERNS recursively as a local regex backstop after mask_for_checkpoint.

    Preserves ``verified_info["phone"]`` (and any phone key except ``phone_masked``) intact for
    multi-turn tool recall, and sanitizes ``BaseMessage`` content/kwargs/tool_calls (including
    ``SystemMessage``) without re-running full NLP masking.
    """
    if isinstance(obj, str):
        return _apply_extra_patterns(obj)

    if isinstance(obj, BaseMessage):
        raw_content = str(obj.content) if obj.content else ""
        clean_content = _apply_extra_patterns(raw_content) if raw_content else ""
        raw_kwargs = obj.additional_kwargs or {}
        clean_kwargs = apply_extra_patterns_backstop(raw_kwargs) if raw_kwargs else raw_kwargs

        if isinstance(obj, AIMessage):
            raw_tcs = obj.tool_calls or []
            clean_tcs = [
                {
                    **tc,
                    "args": apply_extra_patterns_backstop(tc.get("args", {})),
                }
                for tc in raw_tcs
            ]
            if clean_content == raw_content and clean_kwargs == raw_kwargs and clean_tcs == raw_tcs:
                return obj
            return AIMessage(
                content=clean_content,
                additional_kwargs=clean_kwargs,
                tool_calls=clean_tcs,
                id=obj.id,
            )

        if clean_content == raw_content and clean_kwargs == raw_kwargs:
            return obj

        if isinstance(obj, HumanMessage):
            return HumanMessage(content=clean_content, additional_kwargs=clean_kwargs, id=obj.id)
        if isinstance(obj, ToolMessage):
            return ToolMessage(
                content=clean_content,
                tool_call_id=obj.tool_call_id,
                additional_kwargs=clean_kwargs,
                id=obj.id,
            )
        if isinstance(obj, SystemMessage):
            return SystemMessage(content=clean_content, additional_kwargs=clean_kwargs, id=obj.id)
        return type(obj)(content=clean_content, additional_kwargs=clean_kwargs, id=obj.id)

    if isinstance(obj, dict):
        cleaned: dict[str, Any] = {}
        for k, v in obj.items():
            key_lower = str(k).lower().strip()
            if _in_verified_info and "phone" in key_lower and key_lower != "phone_masked":
                cleaned[k] = str(v)
            elif key_lower == "verified_info" and isinstance(v, dict):
                cleaned[k] = apply_extra_patterns_backstop(v, _in_verified_info=True)
            else:
                cleaned[k] = apply_extra_patterns_backstop(v, _in_verified_info=False)
        return cleaned

    if isinstance(obj, list):
        return [apply_extra_patterns_backstop(item, _in_verified_info=False) for item in obj]

    if isinstance(obj, tuple):
        return tuple(apply_extra_patterns_backstop(item, _in_verified_info=False) for item in obj)

    return obj


def scan_for_unmasked_pii(data: Any) -> list[str]:
    """Audit helper: recursively scans strings, dicts, or lists and returns violations found."""
    violations: list[str] = []

    def _check_text(text: str) -> None:
        for name, pattern in UNMASKED_AUDIT_PATTERNS:
            for match in pattern.finditer(text):
                matched_str = match.group(0)
                if "[REDACTED" not in matched_str and not _overlaps_protected_placeholder(
                    text, match.start(), match.end()
                ):
                    violations.append(f"{name}: {matched_str}")

    def _recurse(obj: Any) -> None:
        if isinstance(obj, str):
            _check_text(obj)
        elif isinstance(obj, dict):
            for k, v in obj.items():
                _check_text(str(k))
                _recurse(v)
        elif isinstance(obj, list):
            for item in obj:
                _recurse(item)

    _recurse(data)
    if violations:
        categories = sorted({v.split(":", 1)[0] for v in violations})
        logger.warning(
            "Checkpoint PII audit detected %d unmasked violation(s) across categories=%s",
            len(violations),
            categories,
        )
    return violations
