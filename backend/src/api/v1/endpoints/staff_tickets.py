"""Staff Inbox API Endpoints (BizCare §5.3, §1.3, §6; de_tai_03 §5.c, UC-04).

Endpoints:
- GET  /api/v1/staff/tickets: Queue filtering by status and priority, text search, pagination.
- GET  /api/v1/staff/tickets/{ticket_id}: Ticket detail with unmasked customer contact info for authenticated staff.
- POST /api/v1/staff/tickets/{ticket_id}/transition: Status transitions strictly enforced by ticket state machine,
  customer notification logging (P2-T9), and staff notes.
"""

from __future__ import annotations

import logging
import re
from collections import Counter
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, Query
from pydantic import Field

from api.deps import require_staff
from core.base_schema import BaseSchema
from core.exceptions import BadRequestError, NotFoundError
from schemas.auth import User
from schemas.ticket import (
    STATUS_LABELS,
    Channel,
    HistoryEntry,
    Priority,
    Ticket,
    TicketStatus,
)
from tools.ticket_service import (
    InvalidTransition,
    TicketService,
    default_ticket_service,
)

logger = logging.getLogger("bizcare.api.staff_tickets")
router = APIRouter()


class StaffTicketSummary(BaseSchema):
    ticket_id: str
    workspace_id: str
    category: str
    priority: Priority
    priority_reason: str
    summary: str
    status: TicketStatus
    status_label: str
    channel: Channel = Channel.WIDGET
    customer_ref: str
    customer_phone: str
    related_order_or_booking: str | None = None
    created_at: datetime
    updated_at: datetime


class StaffTicketListResponse(BaseSchema):
    tickets: list[StaffTicketSummary]
    total: int
    limit: int
    offset: int
    counts: dict[str, int] = Field(default_factory=dict)


class StaffTicketDetail(BaseSchema):
    ticket_id: str
    workspace_id: str
    category: str
    priority: Priority
    priority_reason: str
    summary: str
    details: str
    related_order_or_booking: str | None = None
    status: TicketStatus
    status_label: str
    channel: Channel = Channel.WIDGET
    customer_ref: str
    customer_phone: str
    verified_customer_info: dict[str, Any] = Field(default_factory=dict)
    conversation_id: str | None = None
    run_id: str | None = None
    created_at: datetime
    updated_at: datetime
    history: list[HistoryEntry] = Field(default_factory=list)


class StaffTicketDetailResponse(BaseSchema):
    """Ticket detail for the Staff Inbox.

    No agent trace here: traces / process logs are for the business owner only (Portal > Tiến trình,
    ``/portal/traces``). Staff work with tickets and review approvals; ``run_id`` on the ticket lets the
    owner open the matching trace in the portal.
    """

    ticket: StaffTicketDetail


class StaffTransitionRequest(BaseSchema):
    target_status: TicketStatus
    note: str | None = None
    notify_customer: bool = True


class StaffTransitionResponse(BaseSchema):
    ticket: StaffTicketDetail
    message: str


class StaffReplyRequest(BaseSchema):
    message: str = Field(..., min_length=1, max_length=2000, description="Nội dung phản hồi gửi khách")
    notify_customer: bool = True


def get_current_workspace_id(
    x_workspace_id: Annotated[str, Header(alias="X-Workspace-ID", description="Tenant workspace ID")],
) -> str:
    """Enforce workspace tenant isolation header (BizCare §6)."""
    ws = x_workspace_id.strip()
    if not ws:
        raise BadRequestError(detail="X-Workspace-ID header is required and cannot be empty")
    return ws


def get_service() -> TicketService:
    """Dependency injection helper for TicketService."""
    return default_ticket_service()


def _to_detail(ticket: Ticket) -> StaffTicketDetail:
    """Map the stored ticket to the staff response with unmasked contact info for authenticated staff.

    LLM-facing views (`ticket_view`) and traces still mask customer phones; authenticated staff
    working inside their own workspace need the real contact number/email to reach the customer.
    """
    verified_info = dict(ticket.verified_customer_info or {})
    verified_info["customer_phone"] = ticket.customer_ref
    if ticket.related_order_or_booking and "order_or_booking" not in verified_info:
        verified_info["order_or_booking"] = ticket.related_order_or_booking
    entities = ticket.entities or {}
    if not verified_info.get("customer_email"):
        email = entities.get("email")
        if not email:
            m = re.search(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b", ticket.summary or "")
            if m:
                email = m.group(0)
        if email:
            verified_info["customer_email"] = email
    if not verified_info.get("customer_name"):
        name = entities.get("customer_name") or entities.get("name")
        if name:
            verified_info["customer_name"] = name

    return StaffTicketDetail(
        ticket_id=ticket.ticket_id,
        workspace_id=ticket.workspace_id,
        category=ticket.category,
        priority=ticket.priority,
        priority_reason=ticket.priority_reason,
        summary=ticket.summary,
        details=ticket.details,
        related_order_or_booking=ticket.related_order_or_booking,
        status=ticket.status,
        status_label=STATUS_LABELS.get(ticket.status, str(ticket.status)),
        channel=ticket.channel,
        customer_ref=ticket.customer_ref,
        customer_phone=ticket.customer_ref,
        verified_customer_info=verified_info,
        conversation_id=ticket.conversation_id,
        run_id=ticket.run_id,
        created_at=ticket.created_at,
        updated_at=ticket.updated_at,
        history=ticket.history,
    )


@router.get("/staff/tickets", response_model=StaffTicketListResponse)
def list_staff_tickets(
    workspace_id: Annotated[str, Depends(get_current_workspace_id)],
    _staff: Annotated[User, Depends(require_staff)],
    service: Annotated[TicketService, Depends(get_service)],
    status: Annotated[TicketStatus | None, Query(description="Filter by ticket status")] = None,
    priority: Annotated[Priority | None, Query(description="Filter by ticket priority")] = None,
    search: Annotated[
        str | None,
        Query(description="Search term in summary, details, or customer phone"),
    ] = None,
    limit: Annotated[int, Query(ge=1, le=200, description="Items limit")] = 50,
    offset: Annotated[int, Query(ge=0, description="Items offset")] = 0,
) -> StaffTicketListResponse:
    """List and filter tickets for the staff queue (BizCare §5.3, item 1)."""
    # 1. Fetch matching tickets for this isolated workspace
    all_matching = service.store.list_for_workspace(
        workspace_id=workspace_id,
        status=status,
        priority=priority,
        search=search,
        limit=1000,
        offset=0,
    )
    # Most recently created first. The tab counts ignore the status filter but keep
    # the priority/search filters, so staff can see how many tickets sit behind each tab.
    all_matching.sort(key=lambda t: t.created_at, reverse=True)
    count_source = service.store.list_for_workspace(
        workspace_id=workspace_id,
        priority=priority,
        search=search,
        limit=1000,
        offset=0,
    )
    counts = Counter(t.status.value for t in count_source)
    total = len(all_matching)
    page_items = all_matching[offset : offset + limit]

    summaries = [
        StaffTicketSummary(
            ticket_id=t.ticket_id,
            workspace_id=t.workspace_id,
            category=t.category,
            priority=t.priority,
            priority_reason=t.priority_reason,
            summary=t.summary,
            status=t.status,
            status_label=STATUS_LABELS.get(t.status, str(t.status)),
            channel=t.channel,
            customer_ref=t.customer_ref,
            customer_phone=t.customer_ref,
            related_order_or_booking=t.related_order_or_booking,
            created_at=t.created_at,
            updated_at=t.updated_at,
        )
        for t in page_items
    ]

    return StaffTicketListResponse(
        tickets=summaries,
        total=total,
        limit=limit,
        offset=offset,
        counts=dict(counts),
    )


@router.get("/staff/tickets/{ticket_id}", response_model=StaffTicketDetailResponse)
def get_staff_ticket_detail(
    ticket_id: str,
    workspace_id: Annotated[str, Depends(get_current_workspace_id)],
    _staff: Annotated[User, Depends(require_staff)],
    service: Annotated[TicketService, Depends(get_service)],
) -> StaffTicketDetailResponse:
    """Get single ticket detail with verified customer info (BizCare §5.3, item 2).

    The agent trace is deliberately not returned: process logs are owner-only (Portal > Tiến trình).
    """
    ticket: Ticket | None = service.store.get(workspace_id, ticket_id)
    if ticket is None or ticket.workspace_id != workspace_id:
        raise NotFoundError(
            detail=f"Ticket '{ticket_id}' not found in workspace '{workspace_id}'",
        )
    return StaffTicketDetailResponse(ticket=_to_detail(ticket))


@router.post("/staff/tickets/{ticket_id}/transition", response_model=StaffTransitionResponse)
def transition_staff_ticket(
    ticket_id: str,
    payload: StaffTransitionRequest,
    workspace_id: Annotated[str, Depends(get_current_workspace_id)],
    _staff: Annotated[User, Depends(require_staff)],
    service: Annotated[TicketService, Depends(get_service)],
) -> StaffTransitionResponse:
    """Transition ticket status, add staff notes, and notify customer (BizCare §5.3, item 3; de_tai_03 UC-04)."""
    try:
        updated = service.staff_update(
            workspace_id=workspace_id,
            ticket_id=ticket_id,
            status=payload.target_status,
            note=payload.note,
            notify_customer=payload.notify_customer,
        )
    except KeyError:
        raise NotFoundError(
            detail=f"Ticket '{ticket_id}' not found in workspace '{workspace_id}'",
        ) from None
    except InvalidTransition as exc:
        logger.warning("Illegal status transition rejected for ticket %s: %s", ticket_id, exc)
        raise BadRequestError(
            detail=f"INVALID_TRANSITION: {exc}",
        ) from exc

    message = (
        f"Trạng thái ticket {updated.ticket_id} đã chuyển thành "
        f"'{updated.status.value}' ({STATUS_LABELS[updated.status]})."
    )
    return StaffTransitionResponse(ticket=_to_detail(updated), message=message)


@router.post("/staff/tickets/{ticket_id}/reply", response_model=StaffTransitionResponse)
def reply_staff_ticket(
    ticket_id: str,
    payload: StaffReplyRequest,
    workspace_id: Annotated[str, Depends(get_current_workspace_id)],
    _staff: Annotated[User, Depends(require_staff)],
    service: Annotated[TicketService, Depends(get_service)],
) -> StaffTransitionResponse:
    """Send a free-text reply to the customer on the ticket's channel (BizCare §5.3, item 3).

    Widget notifications are fetched by the widget; Messenger is sent immediately only inside the
    24-hour window (services/messenger.py). A closed ticket cannot be replied to.
    """
    try:
        updated, notification = service.staff_reply(
            workspace_id=workspace_id,
            ticket_id=ticket_id,
            message=payload.message,
            notify_customer=payload.notify_customer,
        )
    except KeyError:
        raise NotFoundError(
            detail=f"Ticket '{ticket_id}' not found in workspace '{workspace_id}'",
        ) from None
    except InvalidTransition as exc:
        logger.warning("Reply rejected for ticket %s: %s", ticket_id, exc)
        raise BadRequestError(detail=f"INVALID_TRANSITION: {exc}") from exc

    outcome = notification.status.value if notification else "skipped"
    if notification and notification.reason:
        outcome = f"{outcome} ({notification.reason})"
    return StaffTransitionResponse(
        ticket=_to_detail(updated),
        message=f"Đã gửi phản hồi cho ticket {updated.ticket_id} ({outcome}).",
    )
