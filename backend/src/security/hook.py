"""Unified Central Security Hook for BizCare Persistence Layers.

Enforces BizCare §4.2:
- Single centralized interceptor hook for EVERY write into memory, log, trace, and checkpoint.
- Zero bypass: all persistence functions must route through this hook.
- Deterministic auditing and PII masking via PII-Tracer model.
"""

from __future__ import annotations

import hashlib
import logging
from typing import Any, Literal

from security.constants import (
    REDACTED_CARD,
    REDACTED_CCCD,
    REDACTED_SECRET,
)
from security.pii_mask import (
    _apply_special_patterns,
    mask_payload_local,
    mask_sensitive_payload,
    mask_text_comprehensive,
    mask_text_local,
)
from utils.pii_mask import _mask_cccd_and_card

PersistenceTarget = Literal["memory", "checkpoint", "trace", "log", "profile", "audit", "dlq"]

# Structured trace identifiers that must never be corrupted into [TÀI KHOẢN]/[CCCD]
# when sanitizing trace payloads for persistence.
TRACE_STRUCTURED_ALLOWLIST_KEYS: frozenset[str] = frozenset(
    {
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

_logger = logging.getLogger(__name__)


def mask_profile_value(value: Any) -> Any:
    """Mask sensitive credentials (CCCD, card, password, OTP, secrets) while keeping profile names/services intact."""
    if isinstance(value, dict):
        return {k: mask_profile_value(v) for k, v in value.items()}
    if isinstance(value, list):
        return [mask_profile_value(item) for item in value]
    if isinstance(value, tuple):
        return tuple(mask_profile_value(item) for item in value)
    if isinstance(value, set):
        return {mask_profile_value(item) for item in value}
    if not isinstance(value, str):
        return value

    # 1. Detect sensitive credential spans using PII-Tracer model
    from utils.pii_mask import detect_pii

    spans = detect_pii(value)
    credential_spans = [
        s for s in spans if s.get("label") in {"cccd", "account_number", "secret", "private_phone", "private_email"}
    ]

    masked = value
    if credential_spans:
        for s in sorted(credential_spans, key=lambda x: -x["start"]):
            lbl = s.get("label", "")
            rep = REDACTED_CCCD if lbl == "cccd" else (REDACTED_CARD if lbl == "account_number" else REDACTED_SECRET)
            masked = masked[: s["start"]] + rep + masked[s["end"] :]
    else:
        # Check raw CCCD / card token using postprocess from pii_tracer_client
        try:
            from pii_tracer_client.postprocess import is_vietnamese_cccd

            stripped = value.strip()
            if is_vietnamese_cccd(stripped):
                return REDACTED_CCCD
            compact = stripped.replace(" ", "").replace("-", "")
            if compact.isdigit() and len(compact) in range(13, 20) and not compact.startswith("0"):
                return REDACTED_CARD
        except Exception:
            _logger.warning("Fallback CCCD/card check failed in mask_profile_value", exc_info=True)

    # Fallback deterministic masking for embedded CCCDs, payment cards, and secrets
    masked = _mask_cccd_and_card(
        masked,
        skip_business_codes=False,
        cccd_placeholder=REDACTED_CCCD,
        card_placeholder=REDACTED_CARD,
    )
    masked = _apply_special_patterns(masked)

    return masked


def pseudonymize_audit_customer_id(customer_id: str, *, workspace_id: str | None = None) -> str:
    """Deterministically pseudonymize a customer identifier per workspace for audit log correlation.

    Produces underscore-delimited 4-hex-char groups (`cust_xxxx_xxxx_xxxx_xxxx`) so the token
    never exposes the raw phone number and never collides with numeric CCCD/card audit patterns.
    """
    clean_ws = (workspace_id or "default").strip()
    clean_cid = (customer_id or "").strip()
    if not clean_cid:
        return ""
    if clean_cid.startswith("cust_") and len(clean_cid) == 24:
        return clean_cid
    digest = hashlib.sha256(f"{clean_ws}:{clean_cid}".encode()).hexdigest()[:16]
    return f"cust_{digest[0:4]}_{digest[4:8]}_{digest[8:12]}_{digest[12:16]}"


class PiiSecurityHook:
    """Central interceptor ensuring zero unmasked PII reaches disk or storage."""

    _instance: PiiSecurityHook | None = None

    def __init__(self) -> None:
        self._intercept_count = 0

    @classmethod
    def get_instance(cls) -> PiiSecurityHook:
        if cls._instance is None:
            cls._instance = PiiSecurityHook()
        return cls._instance

    def sanitize(
        self,
        payload: Any,
        target: PersistenceTarget,
        *,
        workspace_id: str | None = None,
    ) -> Any:
        """Single centralized entrypoint for all writes into persistent media."""
        if payload is None:
            return None

        self._intercept_count += 1

        if target == "log":
            if isinstance(payload, str):
                return mask_text_local(payload, workspace_id=workspace_id)
            return mask_payload_local(payload, workspace_id=workspace_id)

        if target == "dlq":
            if isinstance(payload, str):
                return mask_text_local(payload, workspace_id=workspace_id)
            return mask_payload_local(payload, workspace_id=workspace_id)

        if target == "audit":
            if isinstance(payload, str):
                return mask_text_local(payload, workspace_id=workspace_id)
            if isinstance(payload, dict):
                effective_ws = workspace_id
                if not effective_ws and isinstance(payload.get("workspace_id"), str):
                    effective_ws = payload["workspace_id"].strip() or None
                raw_customer_id = payload.get("customer_id")
                cleaned = mask_payload_local(payload, workspace_id=effective_ws)
                if isinstance(raw_customer_id, str) and raw_customer_id.strip():
                    cleaned["customer_id"] = pseudonymize_audit_customer_id(
                        raw_customer_id,
                        workspace_id=effective_ws,
                    )
                return cleaned
            return mask_payload_local(payload, workspace_id=workspace_id)

        _logger.debug(
            "PII security hook sanitizing payload (target=%s, workspace_id=%s, total_intercepts=%d)",
            target,
            workspace_id,
            self._intercept_count,
        )

        if target == "profile":
            if isinstance(payload, (str, list, tuple, set)):
                return mask_profile_value(payload)
            if isinstance(payload, dict):
                cleaned = dict(payload)
                if "full_name" in cleaned and isinstance(cleaned["full_name"], str):
                    cleaned["full_name"] = mask_profile_value(cleaned["full_name"])
                if "salutation" in cleaned and isinstance(cleaned["salutation"], str):
                    cleaned["salutation"] = mask_profile_value(cleaned["salutation"])
                if "preferred_services" in cleaned and isinstance(cleaned["preferred_services"], list):
                    cleaned["preferred_services"] = [
                        mask_profile_value(s) for s in cleaned["preferred_services"] if isinstance(s, str)
                    ]
                if "ticket_history" in cleaned and isinstance(cleaned["ticket_history"], list):
                    cleaned["ticket_history"] = [
                        mask_profile_value(t) for t in cleaned["ticket_history"] if isinstance(t, str)
                    ]
                if "attributes" in cleaned and isinstance(cleaned["attributes"], dict):
                    cleaned["attributes"] = mask_profile_value(cleaned["attributes"])
                return cleaned

        normalize_placeholders = target == "trace"
        preserve_structured_keys = TRACE_STRUCTURED_ALLOWLIST_KEYS if target == "trace" else None
        preserve_verified_phone = target == "checkpoint"
        if isinstance(payload, str):
            return mask_text_comprehensive(
                payload,
                workspace_id=workspace_id,
                normalize_placeholders=normalize_placeholders,
                preserve_structured_keys=preserve_structured_keys,
                preserve_verified_phone=preserve_verified_phone,
            )

        return mask_sensitive_payload(
            payload,
            workspace_id=workspace_id,
            normalize_placeholders=normalize_placeholders,
            preserve_structured_keys=preserve_structured_keys,
            preserve_verified_phone=preserve_verified_phone,
        )

    @property
    def total_intercepts(self) -> int:
        return self._intercept_count

    def reset_stats(self) -> None:
        self._intercept_count = 0


def get_security_hook() -> PiiSecurityHook:
    """Access the global security hook singleton."""
    return PiiSecurityHook.get_instance()


def mask_for_checkpoint(payload: Any, *, workspace_id: str | None = None) -> Any:
    """Centralized sanitization for writing to SQLite checkpointer."""
    return get_security_hook().sanitize(payload, "checkpoint", workspace_id=workspace_id)


def mask_for_trace(payload: Any, *, workspace_id: str | None = None) -> Any:
    """Centralized sanitization for writing to run traces."""
    return get_security_hook().sanitize(payload, "trace", workspace_id=workspace_id)


def mask_for_log(payload: Any) -> Any:
    """Centralized sanitization for writing to application logs."""
    return get_security_hook().sanitize(payload, "log")


def mask_for_profile(payload: Any) -> Any:
    """Centralized sanitization for writing to customer profile store (UC-06)."""
    return get_security_hook().sanitize(payload, "profile")


def mask_for_audit(payload: Any, *, workspace_id: str | None = None) -> Any:
    """Centralized fast local sanitization and customer_id pseudonymization for audit logs."""
    return get_security_hook().sanitize(payload, "audit", workspace_id=workspace_id)


def mask_for_dlq(payload: Any, *, workspace_id: str | None = None) -> Any:
    """Centralized fast local sanitization for dead-letter queue payloads."""
    return get_security_hook().sanitize(payload, "dlq", workspace_id=workspace_id)
