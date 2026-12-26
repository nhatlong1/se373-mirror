"""Security & Privacy module for BizCare Helpdesk Agent.

Provides:
- Centralized PII and secret masking hook for all persistence layers (memory, log, trace, checkpoint, profile).
- Health data detection, customer policy disclosure, and consent lifecycle management.
- Audit logging for privacy-sensitive actions and consent records.
"""

from __future__ import annotations

from security.constants import SensitiveDataType
from security.hook import (
    PiiSecurityHook,
    get_security_hook,
    mask_for_audit,
    mask_for_checkpoint,
    mask_for_dlq,
    mask_for_log,
    mask_for_memory,
    mask_for_profile,
    mask_for_trace,
    pseudonymize_audit_customer_id,
)
from security.pii_mask import (
    mask_sensitive_payload,
    mask_text_comprehensive,
    scan_for_unmasked_sensitive_data,
)

__all__ = [
    "PiiSecurityHook",
    "SensitiveDataType",
    "get_security_hook",
    "mask_for_audit",
    "mask_for_checkpoint",
    "mask_for_dlq",
    "mask_for_log",
    "mask_for_memory",
    "mask_for_profile",
    "mask_for_trace",
    "mask_sensitive_payload",
    "mask_text_comprehensive",
    "pseudonymize_audit_customer_id",
    "scan_for_unmasked_sensitive_data",
]
