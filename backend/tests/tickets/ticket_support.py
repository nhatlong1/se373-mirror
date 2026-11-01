"""Fixture chung cho test ticket: DB trong bộ nhớ, đồng hồ giả (tua được 2 giờ / 25 giờ)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from tickets import TicketService, TicketStore, build_ticket_tools
from tools.confirmation import TurnContext
from utils.text import mask_phones

WS = "moc-mien-florist"
OTHER_WS = "iron-viet-fitness"
PHONE = "0912345678"
OTHER_PHONE = "0987654321"


class FakeClock:
    def __init__(self) -> None:
        self.now = datetime(2026, 10, 16, 1, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **delta: float) -> None:
        self.now += timedelta(**delta)


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def service(clock: FakeClock) -> TicketService:
    # mask_phones (regex) thay cho mask_text để test không gọi server PII-Tracer.
    return TicketService(TicketStore(":memory:"), clock=clock, mask=mask_phones)


def make_ctx(workspace_id: str = WS, run_id: str = "run-test") -> TurnContext:
    return TurnContext(workspace_id, "conv-1", 1, "", run_id)


@pytest.fixture
def tools(service: TicketService) -> dict:
    """Bốn tool đúng như LLM thấy, của workspace WS."""
    return {tool.name: tool for tool in build_ticket_tools(make_ctx(), service)}


def wrong_color(**override) -> dict:
    """Tham số create_ticket hợp lệ cho khiếu nại giao sai màu (EV-TICKET-01)."""
    args = {
        "phone": "0912 345 678",
        "category": "order_problem",
        "priority": "normal",
        "priority_reason": "Giao sai màu hoa, khách không nêu hạn gấp",
        "summary": "Đơn MM10001 giao hoa hồng trắng thay vì hồng đỏ như đã đặt; khách muốn được đổi đúng màu.",
        "details": "Khách nhận hoa lúc 9h sáng nay, đã chụp ảnh bó hoa.",
        "related_order_or_booking": "MM10001",
    }
    args.update(override)
    return args
