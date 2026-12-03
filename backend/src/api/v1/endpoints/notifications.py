"""Ticket updates for the customer's chat (de_tai_03 UC-04, BizCare §4.1 node 6).

    GET /chat/notifications   the widget asks for ticket updates of its own session; each update is
                              handed out once (TicketNotifier.fetch_pending).

Updates are queued when staff change a ticket's status in the staff inbox (staff_tickets.py ->
TicketService.staff_update -> TicketNotifier), only within channel limits (Messenger: 24 hours).
"""

from __future__ import annotations

from fastapi import APIRouter, Query

from api.deps import _validate_workspace_id, validate_widget_session_id
from core.base_schema import BaseSchema
from tools.ticket_service import default_ticket_service

router = APIRouter()


class NotificationOut(BaseSchema):
    notification_id: str
    ticket_id: str
    text: str
    created_at: str


@router.get("/chat/notifications", response_model=list[NotificationOut])
def fetch_notifications(
    workspace_id: str = Query(...),
    session_id: str = Query(..., min_length=1),
) -> list[NotificationOut]:
    workspace_id = _validate_workspace_id(workspace_id)
    validate_widget_session_id(session_id)
    notes = default_ticket_service().notifier.fetch_pending(workspace_id, session_id)
    return [
        NotificationOut(
            notification_id=n.notification_id,
            ticket_id=n.ticket_id,
            text=n.text,
            created_at=n.created_at.isoformat(),
        )
        for n in notes
    ]
