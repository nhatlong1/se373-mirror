"""UC-04 ticket endpoints around the chat (de_tai_03 UC-04, BizCare §5.3, §4.1 node 6).

    POST /tickets/{ticket_id}/status   staff changes a ticket's status (stand-in for the staff inbox);
                                       needs header X-Staff-Token = env STAFF_API_TOKEN, and is
                                       switched off (403) while that variable is unset.
    GET  /chat/notifications           the widget asks for ticket updates of its own session; each
                                       update is handed out once (TicketNotifier.fetch_pending).

Staff updates go through TicketService.staff_update, so the state machine still blocks invalid
changes (EV-TICKET-04/08) and every real change notifies the customer within channel limits.
"""

from __future__ import annotations

import os
import secrets

from fastapi import APIRouter, Header, Query
from pydantic import Field

from api.deps import _validate_workspace_id
from core.exceptions import BadRequestError, ForbiddenError, NotFoundError
from schemas.base import BaseSchema
from schemas.ticket import TicketStatus
from tools.ticket_service import InvalidTransition, default_ticket_service

router = APIRouter()
STAFF_TOKEN_ENV = "STAFF_API_TOKEN"


class StaffStatusRequest(BaseSchema):
    workspace_id: str = Field(..., description="Workspace the ticket belongs to")
    status: TicketStatus = Field(..., description="New status set by staff")
    note: str | None = Field(
        None, description="Internal staff note (not sent to the customer)"
    )


class NotificationOut(BaseSchema):
    notification_id: str
    ticket_id: str
    text: str
    created_at: str


class StaffStatusResponse(BaseSchema):
    ticket_id: str
    status: TicketStatus
    notification_status: str | None = Field(
        None, description="pending / skipped (with reason) / none when nothing changed"
    )
    notification_reason: str | None = None


def _check_staff(token: str | None) -> None:
    expected = os.getenv(STAFF_TOKEN_ENV)
    if not expected:
        raise ForbiddenError(detail=f"Staff API is disabled: set {STAFF_TOKEN_ENV}.")
    if not token or not secrets.compare_digest(token, expected):
        raise ForbiddenError(detail="Invalid staff token.")


@router.post("/tickets/{ticket_id}/status", response_model=StaffStatusResponse)
def staff_set_status(
    ticket_id: str,
    payload: StaffStatusRequest,
    x_staff_token: str | None = Header(None),
) -> StaffStatusResponse:
    _check_staff(x_staff_token)
    workspace_id = _validate_workspace_id(payload.workspace_id)
    service = default_ticket_service()
    before = service.store.get(workspace_id, ticket_id)
    try:
        ticket = service.staff_update(
            workspace_id, ticket_id, status=payload.status, note=payload.note
        )
    except KeyError as err:
        raise NotFoundError(detail=f"Ticket {ticket_id} not found.") from err
    except InvalidTransition as err:
        raise BadRequestError(detail=str(err)) from err
    note = None
    if before is not None and before.status != ticket.status:
        notes = service.store.notifications(workspace_id, ticket_id=ticket_id)
        note = notes[-1] if notes else None
    return StaffStatusResponse(
        ticket_id=ticket.ticket_id,
        status=ticket.status,
        notification_status=note.status if note else None,
        notification_reason=note.reason if note else None,
    )


@router.get("/chat/notifications", response_model=list[NotificationOut])
def fetch_notifications(
    workspace_id: str = Query(...),
    session_id: str = Query(..., min_length=1),
) -> list[NotificationOut]:
    workspace_id = _validate_workspace_id(workspace_id)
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
