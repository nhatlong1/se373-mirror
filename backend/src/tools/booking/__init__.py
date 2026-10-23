"""Tool lịch hẹn cho UC-03.

Gồm list_available_slots (đọc) và 3 tool ghi create_booking, reschedule_booking, cancel_booking.

Cách dùng trong graph (mỗi lượt khách nhắn):

    gate = ConfirmationGate(PendingActionStore("data/pending_actions.db"))  # tạo 1 lần
    ctx = TurnContext(workspace_id, conversation_id, turn_id, customer_message, run_id)
    tools = build_booking_tools(ctx, build_booking_service(workspace_id, gate))
"""

from tools.booking.confirmation import (
    ConfirmationGate,
    PendingAction,
    PendingActionStore,
    TurnContext,
    classify_confirmation,
)
from tools.booking.langchain_tools import build_booking_tools
from tools.booking.service import BookingService, ToolResult
from tools.booking.workspaces import WORKSPACES, build_booking_service

__all__ = [
    "WORKSPACES",
    "BookingService",
    "ConfirmationGate",
    "PendingAction",
    "PendingActionStore",
    "ToolResult",
    "TurnContext",
    "build_booking_service",
    "build_booking_tools",
    "classify_confirmation",
]
