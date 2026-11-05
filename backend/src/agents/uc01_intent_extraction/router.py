"""Quyết định xác định: thiếu trường nào, route nào. Không phụ thuộc vào lời model.

Mỗi ý định (tối đa 3) thành một bước (PlanStep) có route riêng. Bước đầu là primary_intent. Nhờ
vậy tin nhiều ý được xử lý lần lượt, không bỏ sót ý nào: bước nào đủ thông tin thì chạy, bước
nào thiếu thì chờ hỏi lại (mỗi lượt chỉ hỏi cho một bước).
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .schemas import Entities, Intent, Route
from .tenant import TenantProfile

# Trường BẮT BUỘC để xử lý từng ý định. Là cấu hình dùng chung cho mọi doanh nghiệp; tiệm không
# có nghiệp vụ tương ứng (theo /meta) thì ý định đó không đi nhánh này (xem TenantProfile.supports).
REQUIRED_FIELDS: dict[Intent, tuple[str, ...]] = {
    Intent.ORDER_STATUS: ("order_id", "phone"),
    Intent.REFUND_RETURN: ("order_id",),
    Intent.BOOKING: ("date_time",),
    Intent.RESCHEDULE_CANCEL: ("booking_id", "phone"),
    Intent.COMPLAINT: ("phone",),  # cần SĐT để lập ticket và liên hệ lại
    Intent.OUT_OF_SCOPE: (
        "phone",
    ),  # ngoài phạm vi -> ticket (BizCare §3.3.a), cần SĐT
}

INTENT_ROUTE: dict[Intent, Route] = {
    Intent.FAQ: Route.ANSWER,
    Intent.PRICING: Route.ANSWER,
    Intent.CHITCHAT: Route.ANSWER,
    Intent.OUT_OF_SCOPE: Route.TICKET,  # BizCare §3.3.a: yêu cầu ngoài phạm vi xử lý bằng ticket
    Intent.ORDER_STATUS: Route.LOOKUP,
    Intent.COMPLAINT: Route.TICKET,
    Intent.REFUND_RETURN: Route.ACTION,
    Intent.DISCOUNT_REQUEST: Route.ACTION,
    Intent.BOOKING: Route.ACTION,
    Intent.RESCHEDULE_CANCEL: Route.ACTION,
    Intent.HUMAN_REQUEST: Route.HANDOFF,
}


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
            steps.append(PlanStep(intent, Route.ANSWER, reason="unsupported_by_tenant"))
            continue
        missing = [f for f in REQUIRED_FIELDS.get(intent, ()) if f not in have]
        steps.append(PlanStep(intent, INTENT_ROUTE[intent], missing))
    return steps


def decide(plan: list[PlanStep]) -> tuple[Route, list[str]]:
    """(route, missing_fields) của cả phiếu: dựa trên bước primary (bước đầu)."""
    primary = plan[0]
    if primary.blocked:
        return Route.CLARIFY, list(primary.missing_fields)
    return primary.route, []


def question_target(plan: list[PlanStep]) -> PlanStep | None:
    """Bước đầu tiên đang thiếu thông tin: mỗi lượt chỉ hỏi cho bước này (1 câu hỏi)."""
    return next((s for s in plan if s.blocked), None)
