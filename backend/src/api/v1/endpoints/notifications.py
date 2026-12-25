"""Ticket updates for the customer's chat (de_tai_03 UC-04, BizCare §4.1 node 6).

    GET /chat/notifications   the widget asks for ticket updates of its own session; each update is
                              handed out once (TicketNotifier.fetch_pending).

Updates are queued when staff change a ticket's status in the staff inbox (staff_tickets.py ->
TicketService.staff_update -> TicketNotifier), only within channel limits (Messenger: 24 hours).
"""

from __future__ import annotations

import logging
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from api.deps import (
    _validate_workspace_id,
    require_widget_session,
    resolve_widget_session_scope,
)
from core.base_schema import BaseSchema
from services.widget_security import WidgetSessionClaims
from tools.ticket_service import default_ticket_service

logger = logging.getLogger(__name__)
router = APIRouter()


class NotificationOut(BaseSchema):
    notification_id: str
    ticket_id: str
    text: str
    created_at: str


@router.get("/chat/notifications", response_model=list[NotificationOut])
def fetch_notifications(
    widget_session: Annotated[WidgetSessionClaims, Depends(require_widget_session)],
    workspace_id: Annotated[str | None, Query()] = None,
    session_id: Annotated[str | None, Query(min_length=1)] = None,
) -> list[NotificationOut]:
    resolved_ws, resolved_sid = resolve_widget_session_scope(
        widget_session,
        workspace_id=workspace_id,
        session_id=session_id,
    )
    resolved_ws = _validate_workspace_id(resolved_ws)
    notes = default_ticket_service().notifier.fetch_pending(resolved_ws, resolved_sid)
    logger.debug(
        "Fetched %d pending notification(s) workspace_id=%s session_id=%s",
        len(notes),
        resolved_ws,
        resolved_sid,
    )
    return [
        NotificationOut(
            notification_id=n.notification_id,
            ticket_id=n.ticket_id,
            text=n.text,
            created_at=n.created_at.isoformat(),
        )
        for n in notes
    ]
