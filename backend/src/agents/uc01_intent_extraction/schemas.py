"""Hợp đồng dữ liệu UC-01 theo bảng IntentResult của de_tai_03 §UC-01.

Hai lớp tách bạch:
- `LLMIntentOutput`: phần DUY NHẤT model được phép quyết định (ý định, thực thể, cảm xúc, độ tự tin).
- `IntentResult`: phiếu cuối cùng. `missing_fields` và `route` do code tính (router.py), không lấy
  từ model, nên tin nhắn chứa injection không thể ép route hay bỏ qua bước hỏi lại.
"""

from __future__ import annotations

from enum import StrEnum

from pydantic import Field

from schemas.base import BaseSchema


class Intent(StrEnum):
    FAQ = "faq"
    PRICING = "pricing"
    ORDER_STATUS = "order_status"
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
    """Chỉ điền khi có trong tin nhắn; trường vắng để chuỗi rỗng."""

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
    """Output có cấu trúc của model (structured output)."""

    intents: list[Intent] = Field(min_length=1, max_length=3)
    primary_intent: Intent
    entities: Entities = Field(default_factory=Entities)
    sentiment: Sentiment = Sentiment.NEUTRAL
    confidence: float = Field(ge=0.0, le=1.0)
    rationale: str = ""


class IntentResult(BaseSchema):
    """Phiếu ý định cuối cùng (7 trường tối thiểu của de_tai_03 + rationale)."""

    intents: list[Intent] = Field(min_length=1, max_length=3)
    primary_intent: Intent
    entities: Entities = Field(default_factory=Entities)
    sentiment: Sentiment = Sentiment.NEUTRAL
    confidence: float = Field(ge=0.0, le=1.0)
    missing_fields: list[str] = Field(default_factory=list)
    route: Route
    rationale: str = ""


def validate_llm_output(data) -> LLMIntentOutput:
    """Kiểm tra cấu trúc + nhất quán của output model; lỗi thì để vòng tự sửa xử lý."""
    out = (
        data
        if isinstance(data, LLMIntentOutput)
        else LLMIntentOutput.model_validate(data)
    )
    if out.primary_intent not in out.intents:
        raise ValueError("primary_intent must appear in intents")
    if len(set(out.intents)) != len(out.intents):
        raise ValueError("intents must not contain duplicates")
    return out


def validate_result(data) -> IntentResult:
    """Kiểm tra phiếu cuối: schema + nhất quán chéo giữa các trường."""
    result = (
        data if isinstance(data, IntentResult) else IntentResult.model_validate(data)
    )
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
