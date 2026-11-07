"""Unified Central Security Hook for BizCare Persistence Layers.

Enforces BizCare §4.2:
- Single centralized interceptor hook for EVERY write into memory, log, trace, and checkpoint.
- Zero bypass: all persistence functions must route through this hook.
- Deterministic auditing and PII masking.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Literal

from security.constants import (
    REDACTED_CARD,
    REDACTED_CCCD,
    REDACTED_OTP,
    REDACTED_PASSWORD,
    REDACTED_SECRET,
)
from security.pii_mask import (
    _SPECIAL_PATTERNS,
    mask_sensitive_payload,
    mask_text_comprehensive,
)

PersistenceTarget = Literal["memory", "checkpoint", "trace", "log", "profile"]

_logger = logging.getLogger("bizcare.security.hook")

_CCCD_RE = re.compile(r"(?<!\d)(?:0\d{2}[ . \-]?\d{3}[ . \-]?\d{3}[ . \-]?\d{3}|\d{12})(?!\d)")
_CARD_RE = re.compile(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)")


def mask_profile_value(value: Any) -> Any:
    """Mask sensitive credentials (CCCD, card, password, OTP, secrets) while keeping profile names/services intact."""
    if not isinstance(value, str):
        return value
    sanitized = value
    for pattern, rep in _SPECIAL_PATTERNS:
        sanitized = pattern.sub(rep, sanitized)
    sanitized = _CCCD_RE.sub(REDACTED_CCCD, sanitized)
    sanitized = _CARD_RE.sub(REDACTED_CARD, sanitized)
    return sanitized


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

    def sanitize(self, payload: Any, target: PersistenceTarget) -> Any:
        """Single centralized entrypoint for all writes into persistent media."""
        if payload is None:
            return None

        self._intercept_count += 1

        if target == "profile":
            if isinstance(payload, str):
                return mask_profile_value(payload)
            if isinstance(payload, dict):
                cleaned = dict(payload)
                if "full_name" in cleaned and isinstance(cleaned["full_name"], str):
                    cleaned["full_name"] = mask_profile_value(cleaned["full_name"])
                if "preferred_services" in cleaned and isinstance(cleaned["preferred_services"], list):
                    cleaned["preferred_services"] = [
                        mask_profile_value(s) for s in cleaned["preferred_services"] if isinstance(s, str)
                    ]
                if "attributes" in cleaned and isinstance(cleaned["attributes"], dict):
                    cleaned["attributes"] = {
                        k: mask_profile_value(v) for k, v in cleaned["attributes"].items()
                    }
                return cleaned

        if isinstance(payload, str):
            return mask_text_comprehensive(payload)

        return mask_sensitive_payload(payload)

    @property
    def total_intercepts(self) -> int:
        return self._intercept_count

    def reset_stats(self) -> None:
        self._intercept_count = 0


def get_security_hook() -> PiiSecurityHook:
    """Access the global security hook singleton."""
    return PiiSecurityHook.get_instance()


def mask_for_memory(payload: Any) -> Any:
    """Centralized sanitization for writing to conversation memory."""
    return get_security_hook().sanitize(payload, "memory")


def mask_for_checkpoint(payload: Any) -> Any:
    """Centralized sanitization for writing to SQLite checkpointer."""
    return get_security_hook().sanitize(payload, "checkpoint")


def mask_for_trace(payload: Any) -> Any:
    """Centralized sanitization for writing to run traces."""
    return get_security_hook().sanitize(payload, "trace")


def mask_for_log(payload: Any) -> Any:
    """Centralized sanitization for writing to application logs."""
    return get_security_hook().sanitize(payload, "log")


def mask_for_profile(payload: Any) -> Any:
    """Centralized sanitization for writing to customer profile store (UC-06)."""
    return get_security_hook().sanitize(payload, "profile")
