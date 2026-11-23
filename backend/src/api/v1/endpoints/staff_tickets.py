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
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, Header, Query
from pydantic import Field

from core.exceptions import BadRequestError, NotFoundError
from observability.storage import get_run_trace
from core.base_schema import BaseSchema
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
    ticket: StaffTicketDetail
    agent_trace: dict[str, Any] | None = None


class StaffTransitionRequest(BaseSchema):
    target_status: TicketStatus
    note: str | None = None
    notify_customer: bool = True


class StaffTransitionResponse(BaseSchema):
    ticket: StaffTicketDetail
    message: str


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
    )


@router.get("/staff/tickets/{ticket_id}", response_model=StaffTicketDetailResponse)
def get_staff_ticket_detail(
    ticket_id: str,
    workspace_id: str = Depends(get_current_workspace_id),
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

    # 2. Prepare verified customer info ensuring masked phone is included
    verified_info = dict(ticket.verified_customer_info or {})
    if "phone" not in verified_info and "customer_phone" not in verified_info:
        verified_info["customer_phone"] = mask_phone(ticket.customer_ref)
    if ticket.related_order_or_booking and "order_or_booking" not in verified_info:
        verified_info["order_or_booking"] = ticket.related_order_or_booking

    detail = StaffTicketDetail(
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
        customer_phone=mask_phone(ticket.customer_ref),
        verified_customer_info=verified_info,
        conversation_id=ticket.conversation_id,
        run_id=ticket.run_id,
        created_at=ticket.created_at,
        updated_at=ticket.updated_at,
        history=ticket.history,
    )

    return StaffTicketDetailResponse(
        ticket=detail,
        agent_trace=trace_data,
    )


@router.post(
    "/staff/tickets/{ticket_id}/transition", response_model=StaffTransitionResponse
)
def transition_staff_ticket(
    ticket_id: str,
    payload: StaffTransitionRequest,
    workspace_id: str = Depends(get_current_workspace_id),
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
        )
    except InvalidTransition as exc:
        logger.warning(
            "Illegal status transition rejected for ticket %s: %s", ticket_id, exc
        )
        raise BadRequestError(
            detail=f"INVALID_TRANSITION: {exc}",
        )

    verified_info = dict(updated.verified_customer_info or {})
    if "customer_phone" not in verified_info:
        verified_info["customer_phone"] = mask_phone(updated.customer_ref)
    if updated.related_order_or_booking and "order_or_booking" not in verified_info:
        verified_info["order_or_booking"] = updated.related_order_or_booking

    detail = StaffTicketDetail(
        ticket_id=updated.ticket_id,
        workspace_id=updated.workspace_id,
        category=updated.category,
        priority=updated.priority,
        priority_reason=updated.priority_reason,
        summary=updated.summary,
        details=updated.details,
        related_order_or_booking=updated.related_order_or_booking,
        status=updated.status,
        status_label=STATUS_LABELS.get(updated.status, str(updated.status)),
        channel=updated.channel,
        customer_ref=updated.customer_ref,
        customer_phone=mask_phone(updated.customer_ref),
        verified_customer_info=verified_info,
        conversation_id=updated.conversation_id,
        run_id=updated.run_id,
        created_at=updated.created_at,
        updated_at=updated.updated_at,
        history=updated.history,
    )

    return StaffTransitionResponse(
        ticket=detail,
        message=f"Trạng thái ticket {updated.ticket_id} đã chuyển thành '{updated.status.value}' ({STATUS_LABELS[updated.status]}).",
    )
