"""Widget chat API: every message goes through the main workflow (agents/orchestrator).

- POST /chat/message : the customer sends a message and gets a reply (or a "waiting for staff review" message).
- GET  /chat/updates : the widget polls for replies staff have just approved.
- GET  /chat/widget-config : validate public key and domain allowlist (de_tai_03 §1.5, BizCare §6).
- POST /chat/tickets : create a support ticket from widget button (W4, BizCare §1.4.3).

STRICT CONSTRAINT: No regular expressions are used in this module.
"""

from __future__ import annotations

import logging
import threading
import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Query, status
from pydantic import Field

from agents.orchestrator import BizCareOrchestrator
from core.exceptions import BadRequestError
from memory.thread import assert_tenant_access, build_thread_id
from schemas.base import BaseSchema
from schemas.ticket import (
    Actor,
    Category,
    Channel,
    HistoryEntry,
    Priority,
    Ticket,
    TicketStatus,
)
from services.widget_security import verify_widget_access
from tools.ticket_service import default_ticket_service
from utils.text import mask_phone

logger = logging.getLogger("bizcare.api.chat")
router = APIRouter()


class ChatRequest(BaseSchema):
    """Payload matching frontend ChatRequestPayload."""

    workspace_id: str = Field(..., description="Target tenant workspace ID")
    session_id: str = Field(..., description="Client session identifier")
    message: str = Field(..., description="Customer message text")


class ChatResponse(BaseSchema):
    """Payload matching frontend ChatResponsePayload."""

    reply: str = Field(..., description="Agent response message")
    timestamp: str = Field(..., description="ISO 8601 UTC timestamp")
    run_id: str = Field(..., description="Execution trace or run identifier")
    tool_calls_count: int = Field(
        0, description="Number of tool calls executed during turn"
    )
    thread_id: str | None = Field(None, description="Conversation thread identifier")
    is_resumed: bool = Field(
        False, description="Whether turn resumed from persisted checkpoint"
    )
    handler: str = Field("", description="Use case that answered: uc01 | uc02 | uc03")
    intent: dict[str, Any] | None = Field(
        None, description="UC-01 classification result"
    )
    review_status: str | None = Field(
        None, description="'pending' when the reply waits for staff review"
    )
    review_id: str | None = Field(
        None, description="Staff review id when review_status is set"
    )


class ChatUpdate(BaseSchema):
    review_id: str
    reply: str
    status: str
    timestamp: str


class ChatUpdatesResponse(BaseSchema):
    updates: list[ChatUpdate]


class WidgetConfigResponse(BaseSchema):
    workspace_id: str
    public_key: str
    allowed: bool
    allowed_domains: list[str]


class CreateSupportTicketRequest(BaseSchema):
    workspace_id: str = Field(..., description="Target tenant workspace ID")
    session_id: str = Field(..., description="Client chat session ID")
    phone: str = Field(..., description="Customer contact phone number")
    customer_name: str | None = Field(None, description="Customer full name")
    summary: str = Field(..., description="Summary of the support issue")
    details: str | None = Field(None, description="Detailed problem description")
    category: Category = Field(
        Category.OTHER, description="Classification of the ticket category"
    )


class CreateSupportTicketResponse(BaseSchema):
    ticket_id: str
    message: str
    status: TicketStatus
    created_at: str


_orchestrators: dict[str, BizCareOrchestrator] = {}
_lock = threading.Lock()


def get_orchestrator(workspace_id: str) -> BizCareOrchestrator:
    """One orchestrator per workspace (graph compiled once). Tests can patch this function."""
    with _lock:
        if workspace_id not in _orchestrators:
            _orchestrators[workspace_id] = BizCareOrchestrator(workspace_id)
        return _orchestrators[workspace_id]


@router.post("/chat/message", response_model=ChatResponse)
def send_chat_message(payload: ChatRequest) -> ChatResponse:
    run_id = f"run-{uuid.uuid4().hex[:12]}"
    thread_id = build_thread_id(payload.workspace_id, payload.session_id)
    assert_tenant_access(thread_id, payload.workspace_id)
    logger.info(
        "Chat message ws=%s thread=%s run=%s", payload.workspace_id, thread_id, run_id
    )

    result = get_orchestrator(payload.workspace_id).handle(
        message=payload.message,
        session_id=payload.session_id,
        run_id=run_id,
    )
    return ChatResponse(
        reply=result.reply or "Dạ, em đã nhận được tin nhắn của anh/chị ạ.",
        timestamp=datetime.now(UTC).isoformat(),
        run_id=result.run_id,
        tool_calls_count=result.tool_calls_count,
        thread_id=thread_id,
        is_resumed=result.is_resumed,
        handler=result.handler,
        intent=result.intent,
        review_status=result.review_status,
        review_id=result.review_id,
    )


@router.get("/chat/updates", response_model=ChatUpdatesResponse)
def get_chat_updates(
    workspace_id: str = Query(..., description="Tenant workspace ID"),
    session_id: str = Query(..., description="Client session identifier"),
) -> ChatUpdatesResponse:
    assert_tenant_access(build_thread_id(workspace_id, session_id), workspace_id)
    reviews = get_orchestrator(workspace_id).take_updates(session_id)
    return ChatUpdatesResponse(
        updates=[
            ChatUpdate(
                review_id=r.review_id,
                reply=r.final_reply,
                status=r.status,
                timestamp=r.decided_at,
            )
            for r in reviews
        ]
    )


@router.get("/chat/widget-config", response_model=WidgetConfigResponse)
def get_widget_config(
    workspace_id: str = Query(..., description="Tenant workspace ID"),
    public_key: str | None = Query(None, description="Workspace public key"),
    domain: str | None = Query(
        None, description="Host website domain embedding widget"
    ),
) -> WidgetConfigResponse:
    """Enforce workspace public key and domain allowlist before allowing widget embed (de_tai_03 §1.5, BizCare §6)."""
    cfg = verify_widget_access(
        workspace_id=workspace_id,
        public_key=public_key,
        host_domain=domain,
    )
    return WidgetConfigResponse(
        workspace_id=cfg.workspace_id,
        public_key=cfg.public_key,
        allowed=True,
        allowed_domains=cfg.allowed_domains,
    )


@router.post(
    "/chat/tickets",
    response_model=CreateSupportTicketResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create support ticket from widget button (W4)",
)
def create_support_ticket(
    payload: CreateSupportTicketRequest,
) -> CreateSupportTicketResponse:
    """Customer creates a support ticket via 'Gặp nhân viên' (W4) button.

    BizCare §1.4.3: Support request handled as an asynchronous ticket, no direct handoff.
    Channel is strictly marked as Channel.WIDGET so staff see it in Inbox (P3-T14 I1).
    """
    clean_ws = payload.workspace_id.strip()
    if not clean_ws:
        raise BadRequestError(detail="workspace_id không được để trống")

    # Pure string validation without regex
    raw_phone = payload.phone.strip()
    digits = []
    for ch in raw_phone:
        if ch.isdigit():
            digits.append(ch)
    clean_phone = "".join(digits)

    if len(clean_phone) not in (10, 11) or not clean_phone.startswith("0"):
        raise BadRequestError(
            detail="Số điện thoại liên hệ không hợp lệ. Vui lòng nhập số điện thoại Việt Nam (10 chữ số bắt đầu bằng 0)."
        )

    clean_summary = payload.summary.strip()
    if not clean_summary:
        raise BadRequestError(
            detail="Nội dung tóm tắt yêu cầu hỗ trợ không được để trống."
        )

    now = datetime.now(UTC)
    ticket_id = f"TICK-{uuid.uuid4().hex[:8].upper()}"
    customer_label = (
        payload.customer_name.strip() if payload.customer_name else "Khách hàng"
    )

    ticket = Ticket(
        ticket_id=ticket_id,
        workspace_id=clean_ws,
        category=payload.category,
        priority=Priority.NORMAL,
        priority_reason="Khách hàng gửi yêu cầu hỗ trợ qua nút Gặp nhân viên (W4)",
        summary=clean_summary,
        details=(payload.details or clean_summary).strip(),
        customer_ref=clean_phone,
        status=TicketStatus.OPEN,
        created_at=now,
        updated_at=now,
        channel=Channel.WIDGET,
        conversation_id=payload.session_id,
        history=[
            HistoryEntry(
                at=now,
                actor=Actor.AGENT,
                action="created",
                note=f"{customer_label} gửi yêu cầu hỗ trợ từ widget trên website doanh nghiệp",
            )
        ],
    )

    ticket_service = default_ticket_service()
    ticket_service.store.save(ticket)

    logger.info(
        "Support ticket created from widget: ticket_id=%s, ws=%s, phone=%s",
        ticket_id,
        clean_ws,
        mask_phone(clean_phone),
    )

    return CreateSupportTicketResponse(
        ticket_id=ticket_id,
        message=(
            f"Dạ, yêu cầu hỗ trợ của anh/chị đã được ghi nhận với mã #{ticket_id}. "
            f"Nhân viên sẽ liên hệ lại qua SĐT {mask_phone(clean_phone)} trong thời gian sớm nhất ạ."
        ),
        status=TicketStatus.OPEN,
        created_at=now.isoformat(),
    )
