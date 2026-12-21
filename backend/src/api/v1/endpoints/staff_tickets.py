"""Staff Inbox API Endpoints (BizCare §5.3, §1.3, §6; de_tai_03 §5.c, UC-04).

Endpoints:
- GET  /api/v1/staff/tickets: Queue filtering by status and priority, text search, pagination.
- GET  /api/v1/staff/tickets/{ticket_id}: Ticket detail with verified customer info (masked phone) and agent trace.
- POST /api/v1/staff/tickets/{ticket_id}/transition: Status transitions strictly enforced by ticket state machine,
  customer notification logging (P2-T9), and staff notes.
"""

from __future__ import annotations

# ruff: noqa: B008
import logging
from collections import Counter
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, Header, Query
from pydantic import Field

from api.deps import require_staff
from core.base_schema import BaseSchema
from core.exceptions import BadRequestError, NotFoundError
from observability.storage import get_run_trace
from schemas.auth import User
from schemas.ticket import (
    PRIORITY_RANK,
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
from utils.text import mask_phone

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
    """Ticket detail plus the selected ticket's own run trace.

    Staff cannot browse workspace-wide traces (``/staff/traces`` was removed). ``agent_trace`` is
    limited to the run that created/updated this ticket, so staff can resolve the ticket without
    access to other conversations.
    """

    ticket: StaffTicketDetail
    agent_trace: dict[str, Any] | None = None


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
    x_workspace_id: str = Header(
        ..., alias="X-Workspace-ID", description="Tenant workspace ID"
    ),
) -> str:
    """Enforce workspace tenant isolation header (BizCare §6)."""
    ws = x_workspace_id.strip()
    if not ws:
        raise BadRequestError(
            detail="X-Workspace-ID header is required and cannot be empty"
        )
    return ws


def get_service() -> TicketService:
    """Dependency injection helper for TicketService."""
    return default_ticket_service()


def _to_detail(ticket: Ticket) -> StaffTicketDetail:
    """Map the stored ticket to the staff response, always masking the customer phone."""
    verified_info = dict(ticket.verified_customer_info or {})
    if "phone" not in verified_info and "customer_phone" not in verified_info:
        verified_info["customer_phone"] = mask_phone(ticket.customer_ref)
    if ticket.related_order_or_booking and "order_or_booking" not in verified_info:
        verified_info["order_or_booking"] = ticket.related_order_or_booking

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
        customer_ref=mask_phone(ticket.customer_ref),
        customer_phone=mask_phone(ticket.customer_ref),
        verified_customer_info=verified_info,
        conversation_id=ticket.conversation_id,
        run_id=ticket.run_id,
        created_at=ticket.created_at,
        updated_at=ticket.updated_at,
        history=ticket.history,
    )


@router.get("/staff/tickets", response_model=StaffTicketListResponse)
def list_staff_tickets(
    status: TicketStatus | None = Query(None, description="Filter by ticket status"),
    priority: Priority | None = Query(None, description="Filter by ticket priority"),
    search: str | None = Query(
        None, description="Search term in summary, details, or customer phone"
    ),
    limit: int = Query(50, ge=1, le=200, description="Items limit"),
    offset: int = Query(0, ge=0, description="Items offset"),
    workspace_id: str = Depends(get_current_workspace_id),
    _staff: User = Depends(require_staff),
    service: TicketService = Depends(get_service),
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
    # Urgency first, then most recently updated. The tab counts ignore the status filter but keep
    # the priority/search filters, so staff can see how many tickets sit behind each tab.
    all_matching.sort(key=lambda t: (PRIORITY_RANK[t.priority], t.updated_at), reverse=True)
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
            customer_ref=mask_phone(t.customer_ref),
            customer_phone=mask_phone(t.customer_ref),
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
    workspace_id: str = Depends(get_current_workspace_id),
    _staff: User = Depends(require_staff),
    service: TicketService = Depends(get_service),
) -> StaffTicketDetailResponse:
    """Get single ticket detail with verified customer info and agent trace (BizCare §5.3, item 2)."""
    ticket: Ticket | None = service.store.get(workspace_id, ticket_id)
    if ticket is None or ticket.workspace_id != workspace_id:
        raise NotFoundError(
            detail=f"Ticket '{ticket_id}' not found in workspace '{workspace_id}'",
        )

    # 1. Load agent trace if ticket was created or updated during an agent run
    trace_data: dict[str, Any] | None = None
    if ticket.run_id:
        try:
            trace_data = get_run_trace(
                requester_workspace_id=workspace_id,
                target_workspace_id=ticket.workspace_id,
                run_id=ticket.run_id,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("Could not load trace for run %s: %s", ticket.run_id, exc)

    return StaffTicketDetailResponse(
        ticket=_to_detail(ticket),
        agent_trace=trace_data,
    )


@router.post(
    "/staff/tickets/{ticket_id}/transition", response_model=StaffTransitionResponse
)
def transition_staff_ticket(
    ticket_id: str,
    payload: StaffTransitionRequest,
    workspace_id: str = Depends(get_current_workspace_id),
    _staff: User = Depends(require_staff),
    service: TicketService = Depends(get_service),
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
        logger.warning(
            "Illegal status transition rejected for ticket %s: %s", ticket_id, exc
        )
        raise BadRequestError(
            detail=f"INVALID_TRANSITION: {exc}",
        ) from exc

    message = (
        f"Trạng thái ticket {updated.ticket_id} đã chuyển thành "
        f"'{updated.status.value}' ({STATUS_LABELS[updated.status]})."
    )
    return StaffTransitionResponse(ticket=_to_detail(updated), message=message)


@router.post(
    "/staff/tickets/{ticket_id}/reply", response_model=StaffTransitionResponse
)
def reply_staff_ticket(
    ticket_id: str,
    payload: StaffReplyRequest,
    workspace_id: str = Depends(get_current_workspace_id),
    _staff: User = Depends(require_staff),
    service: TicketService = Depends(get_service),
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
