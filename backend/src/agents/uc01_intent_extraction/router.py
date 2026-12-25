"""
A deterministic decision: which fields are missing and which route to take.
These decisions do not depend on the model's output.

Each intent (up to 3) becomes a separate step (`PlanStep`), with its own route. The first step is the `primary_intent`.

This ensures that multi-intent messages are processed sequentially without missing any requests:
- Steps with sufficient information are executed.
- Steps with missing information are paused until clarification is received.
- Only one step is addressed with a clarification question per turn.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from .schemas import Entities, Intent, Route
from .tenant import TenantProfile

logger = logging.getLogger(__name__)

# Trường BẮT BUỘC để xử lý từng ý định. Là cấu hình dùng chung cho mọi doanh nghiệp; tiệm không
# có nghiệp vụ tương ứng (theo /meta) thì ý định đó không đi nhánh này (xem TenantProfile.supports).
REQUIRED_FIELDS: dict[Intent, tuple[str, ...]] = {
    Intent.ORDER_STATUS: ("order_id", "phone"),
    Intent.BOOKING: ("date_time",),
    Intent.RESCHEDULE_CANCEL: ("booking_id", "phone"),
    # Nhánh ticket: chỉ cần SĐT để nhân viên liên hệ lại; mã đơn / lịch nếu có thì đi theo entities.
    Intent.COMPLAINT: ("phone",),
    Intent.OUT_OF_SCOPE: ("phone",),  # BizCare §3.3.a
    Intent.REFUND_RETURN: ("phone",),  # BizCare §1.4.3: tiền / đổi trả -> ticket
    Intent.DISCOUNT_REQUEST: ("phone",),
    Intent.HUMAN_REQUEST: ("phone",),
}

INTENT_ROUTE: dict[Intent, Route] = {
    Intent.FAQ: Route.ANSWER,
    Intent.PRICING: Route.ANSWER,
    Intent.PRODUCT_CATALOG: Route.LOOKUP,
    Intent.CHITCHAT: Route.ANSWER,
    Intent.OUT_OF_SCOPE: Route.TICKET,  # BizCare §3.3.a: yêu cầu ngoài phạm vi xử lý bằng ticket
    Intent.ORDER_STATUS: Route.LOOKUP,
    Intent.ORDER_CREATE: Route.ACTION,
    Intent.COMPLAINT: Route.TICKET,
    # BizCare §1.4.2/§1.4.3: hoàn tiền, đổi trả, giảm giá, gặp nhân viên là ngoài phạm vi của trợ lý:
    # không cam kết gì, tạo ticket kèm thông tin đã trích xuất cho nhân viên.
    Intent.REFUND_RETURN: Route.TICKET,
    Intent.DISCOUNT_REQUEST: Route.TICKET,
    Intent.HUMAN_REQUEST: Route.TICKET,
    Intent.BOOKING: Route.ACTION,
    Intent.RESCHEDULE_CANCEL: Route.ACTION,
}
# Ý định liên quan tiền / ưu đãi: câu trả lời phải nói rõ là chưa cam kết gì (BizCare §6).
MONEY_INTENTS = frozenset({Intent.REFUND_RETURN, Intent.DISCOUNT_REQUEST})


@dataclass
class PlanStep:
    intent: Intent
    route: Route  # route khi đủ thông tin
    missing_fields: list[str] = field(default_factory=list)
    reason: str = ""

    @property
    def blocked(self) -> bool:
        return bool(self.missing_fields)


def build_plan(
    intents: list[Intent],
    primary: Intent,
    entities: Entities,
    profile: TenantProfile,
) -> list[PlanStep]:
    ordered = [primary] + [i for i in intents if i != primary]
    have = entities.filled()
    steps: list[PlanStep] = []
    for intent in ordered:
        if not profile.supports(intent):
            # The business does not offer it (absent from /meta) vs. /meta is unreadable right now: the
            # orchestrator answers the first with a ticket offer, the second with "system under maintenance".
            reason = "workspace_unavailable" if profile.meta_unavailable else "unsupported_by_tenant"
            steps.append(PlanStep(intent, Route.ANSWER, reason=reason))
            continue
        missing = [f for f in REQUIRED_FIELDS.get(intent, ()) if f not in have]
        steps.append(PlanStep(intent, INTENT_ROUTE[intent], missing))
    logger.debug(
        "Built intent routing plan workspace_id=%s primary=%s steps=%d",
        profile.workspace_id,
        primary.value,
        len(steps),
    )
    return steps


def decide(plan: list[PlanStep]) -> tuple[Route, list[str]]:
    """(route, missing_fields) for the whole ticket, based on the primary (first) step."""
    primary = plan[0]
    if primary.blocked:
        return Route.CLARIFY, list(primary.missing_fields)
    return primary.route, []


def question_target(plan: list[PlanStep]) -> PlanStep | None:
    """First step that is missing information: each turn asks only for this step (one question)."""
    return next((s for s in plan if s.blocked), None)
