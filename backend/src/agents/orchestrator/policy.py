"""Rules deciding which turns need staff review before being sent to the customer (human review step).

The rules are fixed in code, not decided by the LLM, so they are testable and a customer cannot "talk their
way" around the review. The owner only chooses which of them apply to their workspace (ReviewTrigger, portal).
"""

from __future__ import annotations

import logging
import os
from collections.abc import Collection
from typing import Any

from agents.uc01_intent_extraction.schemas import Intent, Route, Sentiment
from core.config import ReviewTrigger

logger = logging.getLogger(__name__)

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
    triggers: Collection[str] | None = None,
) -> str | None:
    """Reason the turn needs staff review, or None if it goes straight to the customer.

    `triggers`: the workspace's ReviewTrigger values (agent.yaml `review_triggers`, picked on the portal); None =
    all of them. A rule below applies only when its trigger is on.

    - The answer has figures that do not match the tool results (UC-03 grounding check) -> always review.
    - The agent is asking the customer to confirm a write, or asking for missing details -> no review
      (that is a question, not an answer yet; forcing review would only make the customer wait).
    - The customer is very upset, or the intent is in REVIEW_INTENTS -> review.
    """
    if not review_enabled():
        logger.debug("Human review disabled via HUMAN_REVIEW_ENABLED")
        return None
    on = {str(t) for t in (ReviewTrigger if triggers is None else triggers)}
    if ungrounded_facts and ReviewTrigger.UNGROUNDED_FACTS.value in on:
        reason = "Câu trả lời có thông tin chưa khớp dữ liệu hệ thống: " + ", ".join(ungrounded_facts[:3])
        logger.debug("Review triggered by ungrounded_facts count=%d", len(ungrounded_facts))
        return reason
    if awaiting_confirmation or not intent:
        return None
    if intent.get("route") == Route.CLARIFY.value:
        return None
    if intent.get("sentiment") == Sentiment.ANGRY.value and ReviewTrigger.ANGRY.value in on:
        logger.debug("Review triggered by angry sentiment")
        return "Khách đang rất bức xúc"
    primary = str(intent.get("primary_intent"))
    reason = REVIEW_INTENTS.get(primary) if primary in on else None
    if reason:
        logger.debug("Review triggered by primary_intent=%s", primary)
    return reason
