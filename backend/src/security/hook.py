"""Unified Central Security Hook for BizCare Persistence Layers.

Enforces BizCare §4.2:
- Single centralized interceptor hook for EVERY write into memory, log, trace, and checkpoint.
- Zero bypass: all persistence functions must route through this hook.
- Deterministic auditing and PII masking.
"""

from __future__ import annotations

import logging
from typing import Any, Literal

from security.pii_mask import mask_sensitive_payload, mask_text_comprehensive

PersistenceTarget = Literal["memory", "checkpoint", "trace", "log"]

_logger = logging.getLogger("bizcare.security.hook")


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
