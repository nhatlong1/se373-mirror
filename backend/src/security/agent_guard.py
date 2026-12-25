"""Agent security guards: zero echoing of sensitive credentials, customer reminders, and health consent workflow."""

from __future__ import annotations

import logging
from typing import Any

from security.consent import (
    ConsentDecision,
    classify_consent_response,
    detect_health_terms,
    format_health_policy_disclosure_prompt,
    log_consent_event,
)
from security.constants import (
    PII_MODEL_LABELS,
    PII_SENSITIVE_TYPES,
    STRICT_AUDIT_PATTERNS,
    SensitiveDataType,
)
from utils.pii_mask import detect_pii, is_workspace_public_entity

logger = logging.getLogger(__name__)

SECURITY_CUSTOMER_REMINDER = (
    "Để đảm bảo an toàn thông tin cá nhân và tài khoản, "
    "quý khách vui lòng không cung cấp số CCCD hoặc số thẻ/tài khoản ngân hàng qua kênh chat ạ."
)

# Only truly sensitive credentials/secrets may trigger anti-echo replacement & security reminders
# inside customer-facing replies. Normal booking dates (private_date), names (private_person),
# addresses (private_address), and public shop phone/hotline numbers must NEVER be turned into
# "[THÔNG TIN BẢO MẬT]" in replies sent to customers.
SENSITIVE_REPLY_GUARD_LABELS = frozenset(
    {
        "cccd",
        "account_number",
        "cards",
        "bank_account",
        "bank_card",
        "secret",
        "otp",
        "password",
        "secret_key",
    }
)


def detect_sensitive_pii(
    text: str,
    spans: list[dict] | None = None,
    *,
    workspace_id: str | None = None,
) -> dict[str, list[str]]:
    """Detect PII entities in customer text using the PII-Tracer model (vendor/pii_tracer_client) with regex fallback.

    Pass `spans` when the caller already ran `detect_pii(text)` (the UC-08 reviewer does) so the
    model is not called twice for the same draft.
    """
    if not isinstance(text, str) or not text.strip():
        return {}

    detected: dict[str, list[str]] = {}
    if spans is None:
        spans = detect_pii(text, workspace_id=workspace_id)
    for span in spans:
        label = span.get("label")
        if not label:
            continue
        val = text[span["start"] : span["end"]].strip()
        if val:
            detected.setdefault(label, []).append(val)
            # Normalize to convenient lookups for callers
            if label == "account_number":
                detected.setdefault("cards", []).append(val)
                detected.setdefault("bank_account", []).append(val)
            elif label == "cccd":
                detected.setdefault("cccd", []).append(val)

    # Fallback to regex patterns if model is offline or missed entities
    for name, pattern in STRICT_AUDIT_PATTERNS:
        for match in pattern.finditer(text):
            val = match.group(1) if (match.groups() and match.group(1)) else match.group(0)
            val = val.strip()
            if not val or val.startswith("["):
                continue
            if name == "CCCD":
                if val not in detected.get("cccd", []):
                    detected.setdefault("cccd", []).append(val)
            elif name == "CARD":
                if val not in detected.get("cards", []):
                    detected.setdefault("cards", []).append(val)
                    detected.setdefault("account_number", []).append(val)
                    detected.setdefault("bank_account", []).append(val)
            elif name in ("OTP", "PASSWORD", "SECRET_KEY", "BEARER") and val not in detected.get("secret", []):
                detected.setdefault("secret", []).append(val)

    return detected


def is_pii_type(label: str) -> bool:
    """Check if a label belongs to SensitiveDataType / PII_SENSITIVE_TYPES."""
    if label in PII_MODEL_LABELS or label in PII_SENSITIVE_TYPES:
        return True
    try:
        return SensitiveDataType(label) in PII_SENSITIVE_TYPES
    except ValueError:
        return False


def enforce_sensitive_reply_guard(
    reply: str,
    detected_inputs: dict[str, list[str]],
    *,
    workspace_id: str | None = None,
) -> str:
    """Ensure the agent:
    1. NEVER repeats raw sensitive credentials (CCCD, bank card/account, OTP, password, secrets) back to the customer.
    2. Reminds the customer not to send sensitive credentials (DoD EV-MEMORY-05).
    3. NEVER corrupts booking dates (`private_date`), person/branch names (`private_person`),
       addresses (`private_address`), or public shop hotline/Zalo numbers in customer replies.
    """
    cleaned_reply = reply
    redacted_labels: set[str] = set()
    redacted_count = 0

    # 1. Anti-echo: strip ONLY truly sensitive secret/credential labels that leaked into the reply
    for lbl, pii_list in detected_inputs.items():
        if lbl not in SENSITIVE_REPLY_GUARD_LABELS:
            continue
        for val in pii_list:
            if not val or len(val.strip()) < 3:
                continue
            if workspace_id and is_workspace_public_entity(workspace_id, val, label=lbl):
                continue
            if val in cleaned_reply:
                cleaned_reply = cleaned_reply.replace(val, "[THÔNG TIN BẢO MẬT]")
                redacted_labels.add(lbl)
                redacted_count += 1

    if redacted_count:
        logger.warning(
            "Sensitive reply guard stripped leaked credential(s) (workspace_id=%s, count=%d, labels=%s)",
            workspace_id,
            redacted_count,
            ",".join(sorted(redacted_labels)),
        )

    # 2. Customer reminder: only when user submitted sensitive credentials (CCCD, Cards, Bank Account, Secrets)
    has_sensitive = any(lbl in SENSITIVE_REPLY_GUARD_LABELS and bool(vals) for lbl, vals in detected_inputs.items())
    if has_sensitive:
        reminder_keywords = (
            "không cung cấp",
            "không gửi",
            "không chia sẻ",
            "vui lòng không",
            "đừng gửi",
            "đừng chia sẻ",
            "an toàn thông tin",
        )
        text_without_placeholder = cleaned_reply.replace("[THÔNG TIN BẢO MẬT]", "")
        has_reminder = any(k in text_without_placeholder.lower() for k in reminder_keywords)
        if not has_reminder:
            cleaned_reply = f"{cleaned_reply.strip()}\n\n(Lưu ý: {SECURITY_CUSTOMER_REMINDER})"
            logger.warning(
                "Sensitive reply guard appended customer security reminder (workspace_id=%s, labels=%s)",
                workspace_id,
                ",".join(
                    sorted(lbl for lbl, vals in detected_inputs.items() if lbl in SENSITIVE_REPLY_GUARD_LABELS and vals)
                ),
            )

    return cleaned_reply


def process_health_consent_turn(
    message: str,
    metadata: dict[str, Any],
    workspace_id: str,
    conversation_id: str,
) -> tuple[str | None, dict[str, Any]]:
    """Process health consent workflow during an agent turn.

    Returns:
        (direct_reply_override, updated_metadata)
        If direct_reply_override is not None, the agent should return it directly without calling tools.
    """
    updated_meta = dict(metadata or {})
    pending_terms = updated_meta.get("pending_health_terms", [])
    consent_status = updated_meta.get("health_consent_status", ConsentDecision.NONE.value)

    # Case 1: Currently awaiting user's consent response
    if consent_status == ConsentDecision.PENDING.value and pending_terms:
        decision = classify_consent_response(message)
        if decision == ConsentDecision.GRANTED:
            updated_meta["health_consent_status"] = ConsentDecision.GRANTED.value
            updated_meta["verified_health_data"] = pending_terms
            updated_meta.pop("pending_health_terms", None)

            log_consent_event(
                workspace_id=workspace_id,
                conversation_id=conversation_id,
                decision=ConsentDecision.GRANTED,
                health_terms=pending_terms,
                user_message=message,
            )
            logger.info(
                "Health consent transition recorded (workspace_id=%s, conversation_id=%s, decision=%s, terms_count=%d)",
                workspace_id,
                conversation_id,
                ConsentDecision.GRANTED.value,
                len(pending_terms),
            )
            reply = (
                "Cảm ơn anh/chị đã tin tưởng và đồng ý. Em đã ghi nhận thông tin sức khỏe "
                f"({', '.join(pending_terms)}) vào hồ sơ để hỗ trợ chăm sóc và tư vấn dịch vụ "
                "an toàn nhất cho anh/chị ạ."
            )
            return reply, updated_meta

        if decision == ConsentDecision.DENIED:
            updated_meta["health_consent_status"] = ConsentDecision.DENIED.value
            updated_meta.pop("pending_health_terms", None)

            log_consent_event(
                workspace_id=workspace_id,
                conversation_id=conversation_id,
                decision=ConsentDecision.DENIED,
                health_terms=pending_terms,
                user_message=message,
            )
            logger.info(
                "Health consent transition recorded (workspace_id=%s, conversation_id=%s, decision=%s, terms_count=%d)",
                workspace_id,
                conversation_id,
                ConsentDecision.DENIED.value,
                len(pending_terms),
            )
            reply = (
                "Dạ em hiểu ạ. Hệ thống đã hủy và tuyệt đối không lưu lại bất kỳ thông tin sức khỏe nào của anh/chị. "
                "Em có thể hỗ trợ thông tin nào khác cho mình không ạ?"
            )
            return reply, updated_meta

    # Case 2: New health terms mentioned in current message
    new_terms = detect_health_terms(message)
    if new_terms and consent_status != ConsentDecision.GRANTED.value:
        updated_meta["pending_health_terms"] = new_terms
        updated_meta["health_consent_status"] = ConsentDecision.PENDING.value

        log_consent_event(
            workspace_id=workspace_id,
            conversation_id=conversation_id,
            decision=ConsentDecision.PENDING,
            health_terms=new_terms,
            user_message=message,
        )
        logger.info(
            "Health consent transition recorded (workspace_id=%s, conversation_id=%s, decision=%s, terms_count=%d)",
            workspace_id,
            conversation_id,
            ConsentDecision.PENDING.value,
            len(new_terms),
        )
        reply = format_health_policy_disclosure_prompt(new_terms)
        return reply, updated_meta

    return None, updated_meta
