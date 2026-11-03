"""Shared helpers for the UC-04 ticket tests: constants, a fake clock (jump 2h / 25h), sample arguments."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from tools import TurnContext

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


def make_ctx(workspace_id: str = WS, run_id: str = "run-test") -> TurnContext:
    return TurnContext(workspace_id, "conv-1", 1, "", run_id)


def wrong_color(**override) -> dict:
    """Valid create_ticket arguments for a wrong-color complaint (EV-TICKET-01)."""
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


def created_id(result: dict) -> str:
    assert result["status"] == "done", result
    return result["data"]["ticket"]["ticket_id"]
