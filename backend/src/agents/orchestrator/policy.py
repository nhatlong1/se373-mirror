"""Rules deciding which turns need staff review before being sent to the customer (human review step).

The rules are fixed in code, not decided by the LLM, so they are testable and a customer cannot "talk their
way" around the review.
"""

from __future__ import annotations

import os
from typing import Any

from agents.uc01_intent_extraction.schemas import Intent, Route, Sentiment

# Ý định nhạy cảm: khiếu nại, hoàn tiền/đổi trả, đòi gặp người thật.
REVIEW_INTENTS: dict[str, str] = {
    Intent.COMPLAINT.value: "Khách khiếu nại",
    Intent.REFUND_RETURN.value: "Khách yêu cầu hoàn tiền / đổi trả",
    Intent.HUMAN_REQUEST.value: "Khách muốn gặp nhân viên",
}


def review_enabled() -> bool:
    """Disable with HUMAN_REVIEW_ENABLED=false (e.g. when running automated evals)."""
    return os.getenv("HUMAN_REVIEW_ENABLED", "true").strip().lower() not in (
        "0",
        "false",
        "no",
        "off",
    )


def review_reason(
    intent: dict[str, Any] | None,
    *,
    ungrounded_facts: list[str] | None = None,
    awaiting_confirmation: bool = False,
) -> str | None:
    """Reason the turn needs staff review, or None if it goes straight to the customer.

    - The answer has figures that do not match the tool results (UC-03 grounding check) -> always review.
    - The agent is asking the customer to confirm a write, or asking for missing details -> no review
      (that is a question, not an answer yet; forcing review would only make the customer wait).
    - The customer is very upset, or the intent is in REVIEW_INTENTS -> review.
    """
    if not review_enabled():
        return None
    if ungrounded_facts:
        return "Câu trả lời có thông tin chưa khớp dữ liệu hệ thống: " + ", ".join(
            ungrounded_facts[:3]
        )
    if awaiting_confirmation or not intent:
        return None
    if intent.get("route") == Route.CLARIFY.value:
        return None
    if intent.get("sentiment") == Sentiment.ANGRY.value:
        return "Khách đang rất bức xúc"
    return REVIEW_INTENTS.get(str(intent.get("primary_intent")))
