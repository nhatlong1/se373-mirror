"""Agent security guards ensuring zero echoing of sensitive numbers, customer reminders, and health consent workflow."""

from __future__ import annotations

import re
from typing import Any

from security.consent import (
    ConsentDecision,
    classify_consent_response,
    detect_health_terms,
    format_health_policy_disclosure_prompt,
    log_consent_event,
)

CCCD_REGEX = re.compile(r"(?<!\d)\d{12}(?!\d)")
CARD_REGEX = re.compile(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)")

SECURITY_CUSTOMER_REMINDER = (
    "Để đảm bảo an toàn thông tin cá nhân và tài khoản, quý khách vui lòng không cung cấp số CCCD hoặc số thẻ/tài khoản ngân hàng qua kênh chat ạ."
)


def detect_sensitive_numbers(text: str) -> dict[str, list[str]]:
    """Detect raw unmasked CCCD and bank card numbers in user text."""
    if not isinstance(text, str):
        return {"cccd": [], "cards": []}

    cccds = CCCD_REGEX.findall(text)
    cards = [m.replace(" ", "").replace("-", "") for m in CARD_REGEX.findall(text)]
    return {"cccd": cccds, "cards": cards}


def enforce_sensitive_reply_guard(reply: str, detected_inputs: dict[str, list[str]]) -> str:
    """
    Ensure the agent:
    1. NEVER repeats raw sensitive numbers back to the customer.
    2. Reminds the customer not to send CCCD/Card info (DoD EV-MEMORY-05).
    """
    cleaned_reply = reply

    # 1. Strip any echoed CCCD
    for c in detected_inputs.get("cccd", []):
        cleaned_reply = cleaned_reply.replace(c, "[THÔNG TIN BẢO MẬT]")

    # 2. Strip any echoed Card/Account numbers
    for card in detected_inputs.get("cards", []):
        cleaned_reply = cleaned_reply.replace(card, "[THÔNG TIN BẢO MẬT]")

    # 3. If customer provided sensitive numbers, ensure reminder is present
    has_sensitive = bool(detected_inputs.get("cccd") or detected_inputs.get("cards"))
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

    return cleaned_reply


def process_health_consent_turn(
    message: str,
    metadata: dict[str, Any],
    workspace_id: str,
    conversation_id: str,
) -> tuple[str | None, dict[str, Any]]:
    """
    Process health consent workflow during an agent turn.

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
            reply = (
                f"Cảm ơn anh/chị đã tin tưởng và đồng ý. Em đã ghi nhận thông tin sức khỏe ({', '.join(pending_terms)}) "
                f"vào hồ sơ để hỗ trợ chăm sóc và tư vấn dịch vụ an toàn nhất cho anh/chị ạ."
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
        reply = format_health_policy_disclosure_prompt(new_terms)
        return reply, updated_meta

    return None, updated_meta
