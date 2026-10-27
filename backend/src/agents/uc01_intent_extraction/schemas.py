"""Typed contract for UC-01 intent classification."""

from enum import Enum
from typing import Any

from pydantic import Field, field_validator

from schemas.base import BaseSchema


class Intent(str, Enum):
    FAQ = "faq"
    PRICING = "pricing"
    ORDER_STATUS = "order_status"  # gym registration or florist order lookup
    MEMBERSHIP = "membership"
    BOOKING = "booking"  # gym session / PT or florist consultation booking
    CANCEL = "cancel"
    REFUND_RETURN = "refund_return"
    COMPLAINT = "complaint"
    HUMAN_SUPPORT = "human_support"
    OTHER = "other"


class Route(str, Enum):
    CLARIFY = "clarify"
    LOOKUP = "lookup"
    FAQ = "faq"
    HANDOFF = "handoff"


class Sentiment(str, Enum):
    POSITIVE = "positive"
    NEUTRAL = "neutral"
    NEGATIVE = "negative"


class Entities(BaseSchema):
    member_id: str = ""
    phone: str = ""
    order_code: str = ""  # e.g. MS... (gym registration) or MM... (florist order)
    booking_code: str = (
        ""  # e.g. BKS.../BK... (gym booking) or TV... (florist consultation)
    )
    plan_id: str = ""
    branch: str = ""
    date_time: str = ""
    activity_type: str = ""


class IntentItem(BaseSchema):
    intent: Intent
    entities: Entities = Field(default_factory=Entities)
    missing_fields: list[str] = Field(default_factory=list)


class IntentResult(BaseSchema):
    """Stable output contract; no additional properties are accepted."""

    primary_intent: Intent
    intents: list[IntentItem] = Field(min_length=1, max_length=3)
    entities: Entities = Field(default_factory=Entities)
    sentiment: Sentiment = Sentiment.NEUTRAL
    confidence: float = Field(ge=0.0, le=1.0)
    missing_fields: list[str] = Field(default_factory=list)
    route: Route
    rationale: str = ""

    @field_validator("intents")
    @classmethod
    def primary_must_be_present(cls, value, info):
        # Cross-field consistency is checked by validate_result() below.
        return value


def validate_result(data: Any) -> IntentResult:
    result = (
        data if isinstance(data, IntentResult) else IntentResult.model_validate(data)
    )
    if result.primary_intent not in [item.intent for item in result.intents]:
        raise ValueError("primary_intent must appear in intents")
    if result.missing_fields and result.route != Route.CLARIFY:
        raise ValueError("route must be clarify when missing_fields is non-empty")
    for item in result.intents:
        if item.missing_fields and result.route != Route.CLARIFY:
            raise ValueError(
                "route must be clarify when any intent is missing required fields"
            )
    return result
