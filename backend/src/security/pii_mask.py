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

from security.constants import (
    CUSTOMER_CONTEXT_METADATA_KEY,
    REDACTED_ADDRESS,
    REDACTED_CARD,
    REDACTED_CCCD,
    REDACTED_EMAIL,
    REDACTED_OTP,
    REDACTED_PASSWORD,
    REDACTED_PHONE,
    REDACTED_SECRET,
    SENSITIVE_DICT_KEYS,
    STRICT_AUDIT_PATTERNS,
    STRUCTURED_ID_ALLOWLIST_KEYS,
)
from utils.pii_mask import (
    _API_KEY_EXPLICIT_RE,
    _BEARER_EXPLICIT_RE,
    _FALLBACK_EMAIL_RE,
    _FALLBACK_PHONE_RE,
    _OTP_EXPLICIT_RE,
    _URL_SECRET_PARAM_RE,
    _mask_cccd_and_card,
    _mask_explicit_passwords,
    _overlaps_business_code,
    is_internal_workflow_token,
    is_workspace_public_entity,
    register_pii_cache_clearer,
)
from utils.pii_mask import mask_text as pii_tracer_mask_text

logger = logging.getLogger(__name__)

# Legacy placeholders emitted by memory/sanitizer.py and observability/pii_masker.py.
# Normalizing them on trace persistence unifies every trace file onto the canonical Vietnamese tags
# ([SĐT], [CCCD], [TÀI KHOẢN], [BÍ MẬT], [EMAIL], [ĐỊA CHỈ]) with zero [REDACTED_PHONE] drift.
_LEGACY_PLACEHOLDER_MAP: tuple[tuple[str, str], ...] = (
    ("[REDACTED_PHONE]", REDACTED_PHONE),
    ("[REDACTED_CCCD]", REDACTED_CCCD),
    ("[REDACTED_CARD]", REDACTED_CARD),
    ("[REDACTED_OTP]", REDACTED_OTP),
    ("[REDACTED_PASSWORD]", REDACTED_PASSWORD),
    ("[REDACTED_SECRET]", REDACTED_SECRET),
    ("[REDACTED_EMAIL]", REDACTED_EMAIL),
    ("[REDACTED_ADDRESS]", REDACTED_ADDRESS),
)

# Structured business / workflow / observability keys that carry machine metadata, KB identifiers,
# slot timestamps, branch codes, or prices rather than customer PII.
_STRUCTURED_ALLOWLIST_KEYS: frozenset[str] = STRUCTURED_ID_ALLOWLIST_KEYS | frozenset(
    {
        # Verified business entities & identifiers
        "customer_name",
        "customer",
        "id",
        "branch",
        "service_label",
        "code",
        # KB / RAG metadata (doc_id, source_url, section must never be scanned by PII-Tracer)
        "source_url",
        "section",
        "version",
        "title",
        "score",
        "dense_score",
        "show_quote",
        "chunk_index",
        "documents_count",
        "attempts",
        "flagged_injection",
        "no_info",
        # Timestamps, booking dates & slot bounds
        "timestamp",
        "created_at",
        "updated_at",
        "at",
        "start_time",
        "end_time",
        "start_at",
        "end_at",
        "proposed_at",
        "decided_at",
        "date",
        "time",
        "date_time",
        "event_date",
        "event_type",
        "timezone",
        # Pricing & numeric business fields
        "price",
        "unit_price",
        "total",
        "subtotal",
        "discount",
        "fee",
        "deposit",
        # Workflow, routing, review & telemetry metadata
        "status",
        "category",
        "priority",
        "status_label",
        "action",
        "actor",
        "endpoint",
        "type",
        "label",
        "route",
        "node",
        "handler",
        "skill",
        "verdict",
        "final_verdict",
        "primary_intent",
        "intents",
        "sentiment",
        "confidence",
        "missing_fields",
        "channel",
        "phone_masked",
        "tool_name",
        "tool_calls_count",
        "proposed_turn",
        "decided_turn",
        "rounds_count",
        "reviewer_overhead_ms",
        "history_turns",
        "used",
        "tool",
        "intent",
        "rule",
        "severity",
        "event",
        "reviewer_role",
        "send_permitted",
        "reply_replaced",
        "compacted",
        "rejected",
        "model_name",
        "sender",
        "receiver",
        "round",
        "source",
        "total_latency_ms",
        "latency_ms",
        "token_usage",
    }
)

# Public KB excerpts and internal reviewer instructions: NEVER send to the noisy NLP PII-Tracer
# (which corrupts product names, CSV prices, shop addresses, and static "mã OTP trong..." guidance);
# still run strict deterministic credential/secret audit masking so leaked API keys/CCCDs never slip through.
_DETERMINISTIC_SECRET_ONLY_KEYS = frozenset({"quote", "chunk_text", "suggestion"})


def _apply_special_patterns(text: str) -> str:
    sanitized = _BEARER_EXPLICIT_RE.sub(rf"\g<1>{REDACTED_SECRET}", text)
    sanitized = _URL_SECRET_PARAM_RE.sub(rf"\g<1>{REDACTED_SECRET}", sanitized)
    sanitized = _API_KEY_EXPLICIT_RE.sub(REDACTED_SECRET, sanitized)
    sanitized = _OTP_EXPLICIT_RE.sub(rf"\g<1>{REDACTED_OTP}", sanitized)
    sanitized = _FALLBACK_EMAIL_RE.sub(REDACTED_EMAIL, sanitized)
    return _mask_explicit_passwords(sanitized, placeholder=REDACTED_PASSWORD)


def normalize_legacy_placeholders(text: str) -> str:
    """Replace legacy [REDACTED_*] placeholders with canonical Vietnamese placeholders ([SĐT], [CCCD], ...)."""
    if not isinstance(text, str) or "[REDACTED_" not in text:
        return text
    out = text
    for old, new in _LEGACY_PLACEHOLDER_MAP:
        if old in out:
            out = out.replace(old, new)
    return out


def _mask_secrets_only(text: str, *, workspace_id: str | None = None, normalize_placeholders: bool = False) -> str:
    """Deterministic credential-only sanitizer for KB quotes & internal reviewer suggestions."""
    sanitized = _apply_special_patterns(text)
    sanitized = _mask_cccd_and_card(
        sanitized,
        workspace_id=workspace_id,
        skip_business_codes=False,
        cccd_placeholder=REDACTED_CCCD,
        card_placeholder=REDACTED_CARD,
    )
    if normalize_placeholders:
        sanitized = normalize_legacy_placeholders(sanitized)
    return sanitized


def mask_text_local(text: str, *, workspace_id: str | None = None) -> str:
    """Fast, local, deterministic PII redaction for logging (never calls remote PII-Tracer).

    Masks Bearer tokens, API keys, OTPs, explicit passwords, emails, CCCD (12 digits),
    bank cards/accounts (13-19 digits), and Vietnamese phone numbers (10 digits / +84).
    """
    if not isinstance(text, str) or not text:
        return text if isinstance(text, str) else ""

    sanitized = _apply_special_patterns(text)
    sanitized = _mask_cccd_and_card(
        sanitized,
        workspace_id=workspace_id,
        skip_business_codes=True,
        cccd_placeholder=REDACTED_CCCD,
        card_placeholder=REDACTED_CARD,
    )

    def _replace_phone(match: re.Match[str]) -> str:
        raw = match.group(0)
        if _overlaps_business_code(sanitized, match.start(), match.end()):
            return raw
        if workspace_id and is_workspace_public_entity(workspace_id, raw, label="private_phone"):
            return raw
        return REDACTED_PHONE

    return _FALLBACK_PHONE_RE.sub(_replace_phone, sanitized)


def _mask_dict_value_by_key(key_lower: str, value: Any) -> str | None:
    """Return the canonical redaction placeholder when a dictionary key (or key/value pair) is sensitive."""
    if key_lower in ("cccd", "so_cccd", "citizen_id"):
        return REDACTED_CCCD
    if key_lower in (
        "card",
        "card_number",
        "so_the",
        "bank_account",
        "so_tai_khoan",
    ):
        return REDACTED_CARD
    if "otp" in key_lower or key_lower in ("ma_otp", "verification_code"):
        return REDACTED_OTP
    if "password" in key_lower or key_lower in ("pass", "mat_khau"):
        return REDACTED_PASSWORD
    if (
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
            and isinstance(value, str)
            and (value.startswith(("sk-", "pk-lf-")) or "secret" in value.lower())
        )
    ):
        return REDACTED_SECRET
    if (
        key_lower in ("phone", "phone_number", "sdt", "so_dien_thoai") or key_lower.endswith("_phone")
    ) and key_lower != "phone_masked":
        return REDACTED_PHONE
    if key_lower in ("email", "mail"):
        return REDACTED_EMAIL
    return None


def mask_payload_local(
    data: Any,
    *,
    workspace_id: str | None = None,
    preserve_verified_phone: bool = False,
) -> Any:
    """Recursively mask sensitive keys, text values, and LangChain messages locally without remote network calls."""
    if isinstance(data, str):
        return mask_text_local(data, workspace_id=workspace_id)

    if isinstance(data, BaseMessage):
        if isinstance(data, SystemMessage) and not _should_mask_system_message(data):
            return data

        content_str = str(data.content) if data.content else ""
        masked_content = mask_text_local(content_str, workspace_id=workspace_id) if content_str else ""
        masked_additional_kwargs = mask_payload_local(
            data.additional_kwargs or {},
            workspace_id=workspace_id,
            preserve_verified_phone=preserve_verified_phone,
        )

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
                clean_tc["args"] = mask_payload_local(
                    clean_tc.get("args", {}),
                    workspace_id=workspace_id,
                    preserve_verified_phone=preserve_verified_phone,
                )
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
        effective_ws = workspace_id
        if not effective_ws:
            raw_ws = data.get("workspace_id")
            if isinstance(raw_ws, str) and raw_ws.strip():
                effective_ws = raw_ws.strip()

        cleaned: dict[str, Any] = {}
        for k, v in data.items():
            key_lower = str(k).lower().strip()
            if preserve_verified_phone and key_lower == "verified_info" and isinstance(v, dict):
                cleaned_vi: dict[str, Any] = {}
                for vi_k, vi_v in v.items():
                    vi_k_lower = str(vi_k).lower().strip()
                    if "phone" in vi_k_lower and vi_k_lower != "phone_masked":
                        cleaned_vi[vi_k] = str(vi_v)
                    else:
                        redacted_vi = _mask_dict_value_by_key(vi_k_lower, vi_v)
                        if redacted_vi is not None:
                            cleaned_vi[vi_k] = redacted_vi
                        elif vi_k_lower in STRUCTURED_ID_ALLOWLIST_KEYS and not isinstance(
                            vi_v, dict | list | tuple | set | BaseMessage
                        ):
                            cleaned_vi[vi_k] = _apply_special_patterns(vi_v) if isinstance(vi_v, str) else vi_v
                        else:
                            cleaned_vi[vi_k] = mask_payload_local(
                                vi_v,
                                workspace_id=effective_ws,
                                preserve_verified_phone=False,
                            )
                cleaned[k] = cleaned_vi
                continue
            redacted = _mask_dict_value_by_key(key_lower, v)
            if redacted is not None:
                cleaned[k] = redacted
            elif key_lower in STRUCTURED_ID_ALLOWLIST_KEYS and not isinstance(
                v, dict | list | tuple | set | BaseMessage
            ):
                cleaned[k] = _apply_special_patterns(v) if isinstance(v, str) else v
            else:
                cleaned[k] = mask_payload_local(
                    v,
                    workspace_id=effective_ws,
                    preserve_verified_phone=preserve_verified_phone,
                )
        return cleaned

    if isinstance(data, list):
        return [
            mask_payload_local(
                item,
                workspace_id=workspace_id,
                preserve_verified_phone=preserve_verified_phone,
            )
            for item in data
        ]

    if isinstance(data, tuple):
        return tuple(
            mask_payload_local(
                item,
                workspace_id=workspace_id,
                preserve_verified_phone=preserve_verified_phone,
            )
            for item in data
        )

    if isinstance(data, set):
        return {
            mask_payload_local(
                item,
                workspace_id=workspace_id,
                preserve_verified_phone=preserve_verified_phone,
            )
            for item in data
        }

    return data


@functools.lru_cache(maxsize=2048)
def mask_text_comprehensive(
    text: str,
    *,
    workspace_id: str | None = None,
    normalize_placeholders: bool = False,
    preserve_structured_keys: frozenset[str] | None = None,
    preserve_verified_phone: bool = False,
) -> str:
    """Mask sensitive PII using the PII-Tracer model, with recursive JSON-aware payload handling.

    Cached per exact (text, workspace_id, normalize_placeholders, preserve_structured_keys, preserve_verified_phone):
    the UC-08 reviewer and the trace writer mask the same draft/message strings more than once per turn.
    """
    if not isinstance(text, str) or not text.strip():
        return text if isinstance(text, str) else ""

    # Định danh nội bộ (uc01, uc08_review, fast_reply, intent-extraction...) không phải PII:
    # bỏ qua từng bước (không gọi remote PII-Tracer) thay vì để model gán nhầm ["TÊN"].
    # Chuỗi trộn lẫn placeholder + PII thô không khớp cổng này nên vẫn được che đầy đủ.
    if is_internal_workflow_token(text):
        return text

    stripped = text.strip()
    if (stripped.startswith("{") and stripped.endswith("}")) or (stripped.startswith("[") and stripped.endswith("]")):
        try:
            parsed = json.loads(stripped)
            masked_obj = mask_sensitive_payload(
                parsed,
                workspace_id=workspace_id,
                normalize_placeholders=normalize_placeholders,
                preserve_structured_keys=preserve_structured_keys,
                preserve_verified_phone=preserve_verified_phone,
            )
            res = json.dumps(masked_obj, ensure_ascii=False)
            res = _apply_special_patterns(res)
            if normalize_placeholders:
                res = normalize_legacy_placeholders(res)
            return res
        except (ValueError, TypeError):
            logger.debug("JSON payload parse failed during comprehensive PII masking; falling back to text masking")

    sanitized = _apply_special_patterns(text)
    sanitized = pii_tracer_mask_text(
        sanitized,
        workspace_id=workspace_id,
        phone_placeholder=REDACTED_PHONE,
    )
    if normalize_placeholders:
        sanitized = normalize_legacy_placeholders(sanitized)
    return sanitized


register_pii_cache_clearer(mask_text_comprehensive.cache_clear)


def _is_allowlisted_structured_key(key_lower: str) -> bool:
    return key_lower in _STRUCTURED_ALLOWLIST_KEYS or key_lower.endswith("_vnd")


def _is_compacted_summary_message(msg: SystemMessage) -> bool:
    """Return True when a SystemMessage represents a compacted conversation summary."""
    kwargs = msg.additional_kwargs or {}
    if kwargs.get("is_compacted_summary") or kwargs.get("compacted_summary"):
        return True
    response_meta = getattr(msg, "response_metadata", None) or {}
    return bool(response_meta.get("is_compacted_summary") or response_meta.get("compacted_summary"))


def _has_customer_context_metadata(msg: SystemMessage) -> bool:
    """Return True when a SystemMessage carries dynamic per-turn customer context."""
    kwargs = msg.additional_kwargs or {}
    if kwargs.get(CUSTOMER_CONTEXT_METADATA_KEY):
        return True
    response_meta = getattr(msg, "response_metadata", None) or {}
    return bool(response_meta.get(CUSTOMER_CONTEXT_METADATA_KEY))


def _should_mask_system_message(msg: SystemMessage) -> bool:
    """Return True when a SystemMessage contains dynamic customer data rather than static developer prompts."""
    return _is_compacted_summary_message(msg) or _has_customer_context_metadata(msg)


def mask_sensitive_payload(
    data: Any,
    *,
    workspace_id: str | None = None,
    normalize_placeholders: bool = False,
    preserve_structured_keys: frozenset[str] | None = None,
    preserve_verified_phone: bool = False,
) -> Any:
    """Recursively mask sensitive PII in dicts, lists, primitives, and LangChain messages using pii_mask."""
    if isinstance(data, str):
        return mask_text_comprehensive(
            data,
            workspace_id=workspace_id,
            normalize_placeholders=normalize_placeholders,
            preserve_structured_keys=preserve_structured_keys,
            preserve_verified_phone=preserve_verified_phone,
        )

    if isinstance(data, BaseMessage):
        if isinstance(data, SystemMessage) and not _should_mask_system_message(data):
            # System prompt contains developer instructions, zero customer PII
            return data

        content_str = str(data.content) if data.content else ""
        if _is_already_masked(content_str):
            # Toàn bộ nội dung chỉ là placeholder + dấu câu: không còn gì để che, không gọi remote.
            # Có bất kỳ chữ / chữ số thô nào thì vẫn rơi xuống nhánh che đầy đủ bên dưới.
            masked_content = normalize_legacy_placeholders(content_str) if normalize_placeholders else content_str
        else:
            masked_content = (
                mask_text_comprehensive(
                    content_str,
                    workspace_id=workspace_id,
                    normalize_placeholders=normalize_placeholders,
                    preserve_structured_keys=preserve_structured_keys,
                    preserve_verified_phone=preserve_verified_phone,
                )
                if content_str
                else ""
            )

        masked_additional_kwargs = mask_sensitive_payload(
            data.additional_kwargs or {},
            workspace_id=workspace_id,
            normalize_placeholders=normalize_placeholders,
            preserve_structured_keys=preserve_structured_keys,
            preserve_verified_phone=preserve_verified_phone,
        )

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
                clean_tc["args"] = mask_sensitive_payload(
                    clean_tc.get("args", {}),
                    workspace_id=workspace_id,
                    normalize_placeholders=normalize_placeholders,
                    preserve_structured_keys=preserve_structured_keys,
                    preserve_verified_phone=preserve_verified_phone,
                )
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
        effective_ws = workspace_id
        if not effective_ws:
            raw_ws = data.get("workspace_id")
            if isinstance(raw_ws, str) and raw_ws.strip():
                effective_ws = raw_ws.strip()

        cleaned: dict[str, Any] = {}
        for k, v in data.items():
            key_lower = str(k).lower().strip()
            # Secret keys always take precedence over any structured allowlist.
            if key_lower in SENSITIVE_DICT_KEYS:
                redacted = _mask_dict_value_by_key(key_lower, v)
                if redacted is not None:
                    cleaned[k] = redacted
                    continue
            # Structured trace identifiers (langfuse_trace_id, review_id, run_id, workspace_id, order codes, etc.)
            # must stay intact without CCCD/card digit heuristics corrupting them into [TÀI KHOẢN].
            if (
                key_lower in STRUCTURED_ID_ALLOWLIST_KEYS
                or (preserve_structured_keys and key_lower in preserve_structured_keys)
            ) and not isinstance(v, dict | list | tuple | set | BaseMessage):
                if isinstance(v, str):
                    sanitized_id = _apply_special_patterns(v)
                    cleaned[k] = normalize_legacy_placeholders(sanitized_id) if normalize_placeholders else sanitized_id
                else:
                    cleaned[k] = v
                continue
            # Verified business entity fields and machine metadata must NOT be scanned with remote PII model.
            # Container/message values must always recurse so nested PII/secrets are redacted.
            if _is_allowlisted_structured_key(key_lower) and not isinstance(v, dict | list | tuple | set | BaseMessage):
                cleaned[k] = (
                    _mask_secrets_only(
                        v,
                        workspace_id=effective_ws,
                        normalize_placeholders=normalize_placeholders,
                    )
                    if isinstance(v, str)
                    else v
                )
                continue
            if key_lower in _DETERMINISTIC_SECRET_ONLY_KEYS and isinstance(v, str):
                cleaned[k] = _mask_secrets_only(
                    v,
                    workspace_id=effective_ws,
                    normalize_placeholders=normalize_placeholders,
                )
                continue
            if key_lower == "verified_info" and isinstance(v, dict):
                cleaned_vi = {}
                for vi_k, vi_v in v.items():
                    vi_k_lower = str(vi_k).lower().strip()
                    if vi_k_lower in SENSITIVE_DICT_KEYS:
                        redacted_vi = _mask_dict_value_by_key(vi_k_lower, vi_v)
                        if redacted_vi is not None:
                            cleaned_vi[vi_k] = redacted_vi
                            continue
                    if "phone" in vi_k_lower and vi_k_lower != "phone_masked":
                        cleaned_vi[vi_k] = str(vi_v) if preserve_verified_phone else REDACTED_PHONE
                    elif (
                        vi_k_lower in STRUCTURED_ID_ALLOWLIST_KEYS
                        or (preserve_structured_keys and vi_k_lower in preserve_structured_keys)
                    ) and not isinstance(vi_v, dict | list | tuple | set | BaseMessage):
                        if isinstance(vi_v, str):
                            sanitized_id = _apply_special_patterns(vi_v)
                            cleaned_vi[vi_k] = (
                                normalize_legacy_placeholders(sanitized_id) if normalize_placeholders else sanitized_id
                            )
                        else:
                            cleaned_vi[vi_k] = vi_v
                    elif vi_k_lower in (
                        "customer_name",
                        "customer",
                        "order_id",
                        "order_code",
                        "booking_id",
                        "booking_code",
                    ) and not isinstance(vi_v, dict | list | tuple | set | BaseMessage):
                        cleaned_vi[vi_k] = (
                            _mask_secrets_only(
                                vi_v,
                                workspace_id=effective_ws,
                                normalize_placeholders=normalize_placeholders,
                            )
                            if isinstance(vi_v, str)
                            else vi_v
                        )
                    else:
                        cleaned_vi[vi_k] = mask_sensitive_payload(
                            vi_v,
                            workspace_id=effective_ws,
                            normalize_placeholders=normalize_placeholders,
                            preserve_structured_keys=preserve_structured_keys,
                            preserve_verified_phone=preserve_verified_phone,
                        )
                cleaned[k] = cleaned_vi
                continue
            redacted = _mask_dict_value_by_key(key_lower, v)
            if redacted is not None:
                cleaned[k] = redacted
            else:
                cleaned[k] = mask_sensitive_payload(
                    v,
                    workspace_id=effective_ws,
                    normalize_placeholders=normalize_placeholders,
                    preserve_structured_keys=preserve_structured_keys,
                    preserve_verified_phone=preserve_verified_phone,
                )
        return cleaned

    if isinstance(data, list):
        return [
            mask_sensitive_payload(
                item,
                workspace_id=workspace_id,
                normalize_placeholders=normalize_placeholders,
                preserve_structured_keys=preserve_structured_keys,
                preserve_verified_phone=preserve_verified_phone,
            )
            for item in data
        ]

    if isinstance(data, tuple):
        return tuple(
            mask_sensitive_payload(
                item,
                workspace_id=workspace_id,
                normalize_placeholders=normalize_placeholders,
                preserve_structured_keys=preserve_structured_keys,
                preserve_verified_phone=preserve_verified_phone,
            )
            for item in data
        )

    if isinstance(data, set):
        return {
            mask_sensitive_payload(
                item,
                workspace_id=workspace_id,
                normalize_placeholders=normalize_placeholders,
                preserve_structured_keys=preserve_structured_keys,
                preserve_verified_phone=preserve_verified_phone,
            )
            for item in data
        }

    return data


# Placeholders written by this module (e.g. "[SĐT]", "[REDACTED_PHONE]", "[TÀI KHOẢN]").
# A whole string that is nothing but placeholders + separators/punctuation: already fully masked.
_MASKED_ONLY_RE = re.compile(r"(?:\[[A-ZÀ-Ỹa-z0-9\s_]+\]|[\s,.;:!?/|()\-–—…'\"”’])+")


def _is_already_masked(text: str) -> bool:
    """True only when ``text`` consists solely of [TYPE] placeholders and punctuation/whitespace."""
    return bool(text.strip()) and _MASKED_ONLY_RE.fullmatch(text) is not None


# Standard non-PII technical identifiers whose random hex/digit runs can accidentally
# match 12-digit CCCD or 13-19-digit CARD regexes (e.g. LangGraph UUID4 task_ids, SHA-256 digests).
_UUID_RE = re.compile(
    r"(?<![0-9a-fA-F])[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}(?![0-9a-fA-F])"
)
_SHA256_HEX_RE = re.compile(r"(?<![0-9a-fA-F])[0-9a-fA-F]{64}(?![0-9a-fA-F])")


def _within_non_pii_identifier(text: str, start: int, end: int) -> bool:
    """True when [start, end) lies entirely inside a standard UUID or 64-char hex digest."""
    for id_pattern in (_UUID_RE, _SHA256_HEX_RE):
        for id_match in id_pattern.finditer(text):
            if id_match.start() <= start and end <= id_match.end():
                return True
    return False


def scan_for_unmasked_sensitive_data(data: Any) -> list[str]:
    """Audit scanner: returns a list of violation descriptions if unmasked sensitive data is detected."""
    violations: list[str] = []

    def _check_text(text: str) -> None:
        for name, pattern in STRICT_AUDIT_PATTERNS:
            for match in pattern.finditer(text):
                if name in ("CCCD", "CARD") and _within_non_pii_identifier(text, match.start(), match.end()):
                    continue
                val = match.group(1) if (match.groups() and match.group(1)) else match.group(0)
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
            # Flag any unmasked string stored under a secret-like key name regardless of value length
            if (
                any(s in key_lower for s in ("access_token", "api_key", "secret", "private_key"))
                and isinstance(v, str)
                and not v.startswith("[")
            ):
                violations.append(f"Unmasked SECRET in key '{k}': '{v[:10]}...'")
            if isinstance(v, str):
                _check_text(v)
            else:
                violations.extend(scan_for_unmasked_sensitive_data(v))
    elif isinstance(data, list | tuple | set):
        for item in data:
            violations.extend(scan_for_unmasked_sensitive_data(item))

    if violations:
        logger.warning("Audit scan detected %d unmasked sensitive data violation(s)", len(violations))

    return violations
