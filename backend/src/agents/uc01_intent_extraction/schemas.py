"""
UC-01 Data Contract based on the `IntentResult` table in de_tai_03 §UC-01.

Two clearly separated classes:

- `LLMIntentOutput`: The ONLY fields the model is allowed to determine (intent, entities, sentiment, and confidence).
- `IntentResult`: The final result. `missing_fields` and `route` are computed by the code (`router.py`), not provided
  by the model. This ensures that messages containing prompt injections cannot force a route or bypass the
  clarification step.
"""

from __future__ import annotations

from enum import StrEnum

from pydantic import Field

from core.base_schema import BaseSchema


class Intent(StrEnum):
    FAQ = "faq"
    PRICING = "pricing"
    PRODUCT_CATALOG = "product_catalog"
    ORDER_STATUS = "order_status"
    ORDER_CREATE = "order_create"
    BOOKING = "booking"
    RESCHEDULE_CANCEL = "reschedule_cancel"
    COMPLAINT = "complaint"
    REFUND_RETURN = "refund_return"
    DISCOUNT_REQUEST = "discount_request"
    HUMAN_REQUEST = "human_request"
    CHITCHAT = "chitchat"
    OUT_OF_SCOPE = "out_of_scope"


class Route(StrEnum):
    ANSWER = "answer"
    LOOKUP = "lookup"
    TICKET = "ticket"
    ACTION = "action"
    HANDOFF = "handoff"
    CLARIFY = "clarify"


class Sentiment(StrEnum):
    POSITIVE = "positive"
    NEUTRAL = "neutral"
    NEGATIVE = "negative"
    ANGRY = "angry"


ENTITY_FIELDS = (
    "order_id",
    "booking_id",
    "phone",
    "email",
    "product",
    "size",
    "date_time",
    "branch",
)


class Entities(BaseSchema):
    """Fill only when present in the message; absent fields are empty strings."""

    order_id: str = ""
    booking_id: str = ""
    phone: str = ""
    email: str = ""
    product: str = ""
    size: str = ""
    date_time: str = ""  # ISO 8601 (YYYY-MM-DD hoặc YYYY-MM-DDTHH:MM)
    branch: str = ""

    def filled(self) -> dict[str, str]:
        return {k: v for k, v in self.model_dump().items() if v}


class LLMIntentOutput(BaseSchema):
    """Structured output of the model."""

    # `rationale` comes FIRST: structured output is generated in field order, so the model states what the
    # customer wants before it picks labels (a one-sentence chain of thought).
    rationale: str = ""
    intents: list[Intent] = Field(min_length=1, max_length=3)
    primary_intent: Intent
    entities: Entities = Field(default_factory=Entities)
    sentiment: Sentiment = Sentiment.NEUTRAL
    confidence: float = Field(ge=0.0, le=1.0)


class IntentResult(BaseSchema):
    """Final intent ticket (the 7 minimum fields of de_tai_03 + rationale)."""

    intents: list[Intent] = Field(min_length=1, max_length=3)
    primary_intent: Intent
    entities: Entities = Field(default_factory=Entities)
    sentiment: Sentiment = Sentiment.NEUTRAL
    confidence: float = Field(ge=0.0, le=1.0)
    missing_fields: list[str] = Field(default_factory=list)
    route: Route
    rationale: str = ""


def validate_llm_output(data) -> LLMIntentOutput:
    """Check the structure + consistency of the model output; errors are handled by the self-repair loop."""
    out = data if isinstance(data, LLMIntentOutput) else LLMIntentOutput.model_validate(data)
    if out.primary_intent not in out.intents:
        raise ValueError("primary_intent must appear in intents")
    if len(set(out.intents)) != len(out.intents):
        raise ValueError("intents must not contain duplicates")
    return out


def validate_result(data) -> IntentResult:
    """Check the final ticket: schema + cross-field consistency."""
    result = data if isinstance(data, IntentResult) else IntentResult.model_validate(data)
    if result.primary_intent not in result.intents:
        raise ValueError("primary_intent must appear in intents")
    if len(set(result.intents)) != len(result.intents):
        raise ValueError("intents must not contain duplicates")
    if result.missing_fields and result.route != Route.CLARIFY:
        raise ValueError("route must be clarify when missing_fields is non-empty")
    if result.route == Route.CLARIFY and not result.missing_fields:
        raise ValueError("route clarify requires at least one missing field")
    unknown = [f for f in result.missing_fields if f not in ENTITY_FIELDS]
    if unknown:
        raise ValueError(f"unknown missing_fields: {unknown}")
    return result
