"""Widget chat API: every message goes through the main workflow (agents/orchestrator).

- POST /chat/message : the customer sends a message and gets a reply (or a "waiting for staff review" message).
- GET  /chat/updates : the widget polls for replies staff have just approved.
- GET  /chat/widget-config : validate public key and domain allowlist (de_tai_03 §1.5, BizCare §6).
- POST /chat/tickets : create a support ticket via TicketService.create_ticket() (W4, BizCare §1.4.3).

STRICT CONSTRAINT: No regular expressions are used in this module.
"""

from __future__ import annotations

import asyncio
import json
import logging
import threading
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request, status
from fastapi.responses import StreamingResponse
from pydantic import Field, field_validator

from agents.orchestrator import BizCareOrchestrator
from api.deps import (
    HEADER_WIDGET_SESSION_TOKEN,
    require_widget_session,
    resolve_widget_session_scope,
)
from core.async_utils import acall_maybe_async
from core.base_schema import BaseSchema
from core.config import ConfigError, require_configured_workspace
from core.exceptions import AppException, BadRequestError, ForbiddenError
from core.logging import bind_workspace_context, trace_id_var, workspace_id_var
from memory.thread import assert_tenant_access, build_thread_id
from observability.middleware import supports_kwarg
from schemas.ticket import (
    Category,
    Channel,
    Priority,
    TicketDraft,
    TicketStatus,
)
from services.portal_settings import public_profile
from services.sse_delivery_worker import get_sse_delivery_worker
from services.sse_events import (
    SseEnvelope,
    StreamLimitExceededError,
    get_sse_event_hub,
    stream_sse_queue,
)
from services.widget_security import (
    WidgetSessionClaims,
    issue_widget_session_token,
    resolve_refreshable_session_id,
    verify_widget_access,
)
from tools.confirmation import CONFIRMATION_ACTION_LABELS, TurnContext
from tools.ticket_rules import SUMMARY_MAX_CHARS, SUMMARY_MIN_CHARS
from tools.ticket_service import default_ticket_service
from utils.text import mask_phone, mask_phones

logger = logging.getLogger(__name__)
router = APIRouter()

WIDGET_SUMMARY_MIN_INPUT_CHARS = 5
WIDGET_VALID_PHONE_LENGTHS = (10, 11)
CHAT_MESSAGE_MAX_CHARS = 2000


class ChatRequest(BaseSchema):
    """Payload matching frontend ChatRequestPayload."""

    workspace_id: str = Field(..., min_length=1, max_length=64, description="Target tenant workspace ID")
    session_id: str = Field(..., min_length=1, max_length=128, description="Client session identifier")
    message: str = Field(
        ...,
        min_length=1,
        max_length=CHAT_MESSAGE_MAX_CHARS,
        description="Customer message text (bounded to protect LLM token budget)",
    )

    @field_validator("message")
    @classmethod
    def _reject_blank_message(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Tin nhắn không được để trống.")
        return value


class ChatCitation(BaseSchema):
    """Structured document citation attached to an assistant reply."""

    index: int = Field(..., ge=1, description="1-based citation display index")
    doc_id: str = Field(..., description="Normalized knowledge base document identifier")
    title: str = Field(..., description="Customer-facing document title")
    section: str = Field("", description="Optional section breadcrumb within the document")
    quote: str = Field("", description="Verified verbatim excerpt from the cited chunk")
    source_url: str | None = Field(
        None,
        description="Optional business-configured public URL for opening the document",
    )
    show_quote: bool = Field(
        True,
        description="Whether verbatim excerpt (quote) is allowed to be shown to customers",
    )


class ChatResponse(BaseSchema):
    """Payload matching frontend ChatResponsePayload."""

    reply: str = Field(..., description="Agent response message")
    timestamp: str = Field(..., description="ISO 8601 UTC timestamp")
    run_id: str = Field(..., description="Execution trace or run identifier")
    tool_calls_count: int = Field(0, description="Number of tool calls executed during turn")
    thread_id: str | None = Field(None, description="Conversation thread identifier")
    is_resumed: bool = Field(False, description="Whether turn resumed from persisted checkpoint")
    handler: str = Field("", description="Use case that answered: uc01 | uc02 | uc03")
    intent: dict[str, Any] | None = Field(None, description="UC-01 classification result")
    review_status: str | None = Field(None, description="'pending' when the reply waits for staff review")
    review_id: str | None = Field(None, description="Staff review id when review_status is set")
    citations: list[ChatCitation] = Field(
        default_factory=list,
        description="Structured citations with optional business-configured URLs",
    )
    awaiting_confirmation: bool = Field(
        False,
        description="True when the assistant is waiting for customer confirmation on a proposed action",
    )
    confirmation_actions: list[str] = Field(
        default_factory=list,
        description="Action button labels shown on the widget when awaiting_confirmation is True",
    )


class ChatUpdate(BaseSchema):
    review_id: str
    reply: str
    status: str
    timestamp: str
    citations: list[ChatCitation] = Field(default_factory=list)


class ChatUpdatesResponse(BaseSchema):
    updates: list[ChatUpdate]


class WidgetConfigResponse(BaseSchema):
    workspace_id: str
    public_key: str
    allowed: bool
    allowed_domains: list[str]
    # Public profile set on the portal (S6/S7): brand_name, assistant_name, greeting, hotline, zalo.
    profile: dict[str, str] = Field(default_factory=dict)
    session_id: str = Field(..., description="Server-issued or refreshed widget session identifier")
    session_token: str = Field(..., description="Short-lived signed widget session token")
    session_expires_at: str = Field(..., description="ISO 8601 UTC expiration timestamp of session_token")


class CreateSupportTicketRequest(BaseSchema):
    workspace_id: str = Field(..., description="Target tenant workspace ID")
    session_id: str = Field(..., description="Client chat session ID")
    phone: str = Field(..., description="Customer contact phone number")
    customer_name: str | None = Field(None, description="Customer full name")
    summary: str = Field(..., description="Summary of the support issue")
    details: str | None = Field(None, description="Detailed problem description")
    category: Category = Field(Category.OTHER, description="Classification of the ticket category")


class CreateSupportTicketResponse(BaseSchema):
    ticket_id: str
    message: str
    status: TicketStatus
    created_at: str


_orchestrators: dict[str, BizCareOrchestrator] = {}
_registry_lock = threading.Lock()
_workspace_locks: dict[str, threading.Lock] = {}


def get_orchestrator(workspace_id: str) -> BizCareOrchestrator:
    """One orchestrator per workspace (graph compiled once). Tests can patch this function."""
    try:
        require_configured_workspace(workspace_id)
    except ConfigError as exc:
        raise ForbiddenError(detail=str(exc)) from exc
    with _registry_lock:
        existing = _orchestrators.get(workspace_id)
        if existing is not None:
            return existing
        ws_lock = _workspace_locks.setdefault(workspace_id, threading.Lock())
    with ws_lock:
        with _registry_lock:
            existing = _orchestrators.get(workspace_id)
            if existing is not None:
                return existing
        orchestrator = BizCareOrchestrator(workspace_id)
        with _registry_lock:
            _orchestrators[workspace_id] = orchestrator
        return orchestrator


def close_all_orchestrators() -> None:
    """Close and clear all cached workspace orchestrators on shutdown."""
    with _registry_lock:
        orchestrators = list(_orchestrators.values())
        _orchestrators.clear()
    for orch in orchestrators:
        if hasattr(orch, "close"):
            orch.close()


def _to_chat_citations(raw: list[dict[str, Any]] | None) -> list[ChatCitation]:
    out: list[ChatCitation] = []
    for idx, item in enumerate(raw or [], 1):
        if not isinstance(item, dict):
            continue
        doc_id = str(item.get("doc_id") or "")
        title = str(item.get("title") or doc_id)
        if not title:
            continue
        show_quote = True if item.get("show_quote") is None else bool(item.get("show_quote"))
        out.append(
            ChatCitation(
                index=int(item.get("index") or idx),
                doc_id=doc_id,
                title=title,
                section=str(item.get("section") or ""),
                quote=str(item.get("quote") or "") if show_quote else "",
                source_url=str(item["source_url"]) if item.get("source_url") else None,
                show_quote=show_quote,
            )
        )
    return out


def _build_chat_response(result: Any, thread_id: str) -> ChatResponse:
    awaiting = bool(getattr(result, "awaiting_confirmation", False))
    raw_actions = getattr(result, "confirmation_actions", None) or []
    actions = [str(label).strip() for label in raw_actions if str(label).strip()]
    if awaiting and not actions:
        actions = list(CONFIRMATION_ACTION_LABELS)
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
        citations=_to_chat_citations(getattr(result, "citations", None)),
        awaiting_confirmation=awaiting,
        confirmation_actions=actions if awaiting else [],
    )


def _format_sse(event: str, data: dict[str, Any]) -> str:
    payload = json.dumps(data, ensure_ascii=False)
    return f"event: {event}\ndata: {payload}\n\n"


@router.post("/chat/message", response_model=ChatResponse)
async def send_chat_message(
    payload: ChatRequest,
    widget_session: Annotated[WidgetSessionClaims, Depends(require_widget_session)],
) -> ChatResponse:
    workspace_id, session_id = resolve_widget_session_scope(
        widget_session,
        workspace_id=payload.workspace_id,
        session_id=payload.session_id,
    )
    run_id = f"run-{uuid.uuid4().hex[:12]}"
    trace_token = trace_id_var.set(run_id)
    try:
        thread_id = build_thread_id(workspace_id, session_id)
        assert_tenant_access(thread_id, workspace_id)
        logger.info("Chat message ws=%s thread=%s run=%s", workspace_id, thread_id, run_id)

        orchestrator = await asyncio.to_thread(get_orchestrator, workspace_id)
        result = await acall_maybe_async(
            getattr(orchestrator, "ahandle", None),
            orchestrator.handle,
            message=payload.message,
            session_id=session_id,
            run_id=run_id,
        )
        return _build_chat_response(result, thread_id)
    finally:
        trace_id_var.reset(trace_token)


@router.post("/chat/message/stream")
async def stream_chat_message(
    payload: ChatRequest,
    widget_session: Annotated[WidgetSessionClaims, Depends(require_widget_session)],
) -> StreamingResponse:
    """Stream live processing status updates via SSE, ending with a 'done' ChatResponse event."""
    workspace_id, session_id = resolve_widget_session_scope(
        widget_session,
        workspace_id=payload.workspace_id,
        session_id=payload.session_id,
    )
    run_id = f"run-{uuid.uuid4().hex[:12]}"
    trace_token = trace_id_var.set(run_id)
    try:
        thread_id = build_thread_id(workspace_id, session_id)
        assert_tenant_access(thread_id, workspace_id)
        orchestrator = await asyncio.to_thread(get_orchestrator, workspace_id)
        logger.info("Chat stream ws=%s thread=%s run=%s", workspace_id, thread_id, run_id)
    finally:
        trace_id_var.reset(trace_token)

    loop = asyncio.get_running_loop()
    queue: asyncio.Queue[tuple[str, dict[str, Any]] | None] = asyncio.Queue()

    def push_status(stage: str, message: str) -> None:
        loop.call_soon_threadsafe(
            queue.put_nowait,
            ("status", {"stage": stage, "message": message}),
        )

    def push_part(part: dict[str, Any]) -> None:
        text = str(part.get("text") or "").strip()
        if not text:
            return
        citations = [c.model_dump(mode="json") for c in _to_chat_citations(part.get("citations"))]
        loop.call_soon_threadsafe(
            queue.put_nowait,
            (
                "part",
                {
                    "index": int(part.get("index", 0)),
                    "handler": str(part.get("handler") or ""),
                    "text": text,
                    "citations": citations,
                },
            ),
        )

    async def run_turn_async() -> None:
        turn_trace_token = trace_id_var.set(run_id)
        turn_ws_token = workspace_id_var.set(workspace_id)
        try:
            ahandle = getattr(orchestrator, "ahandle", None)
            target = ahandle if ahandle is not None else orchestrator.handle
            handle_kwargs: dict[str, Any] = {
                "message": payload.message,
                "session_id": session_id,
                "run_id": run_id,
                "on_status": push_status,
            }
            if supports_kwarg(target, "on_part"):
                handle_kwargs["on_part"] = push_part
            result = await acall_maybe_async(ahandle, orchestrator.handle, **handle_kwargs)
            response = _build_chat_response(result, thread_id)
            loop.call_soon_threadsafe(
                queue.put_nowait,
                ("done", response.model_dump(mode="json")),
            )
        except AppException as exc:
            log_level = logging.ERROR if exc.status_code >= 500 else logging.WARNING
            logger.log(
                log_level,
                "Chat stream application error %d (%s) ws=%s run=%s: %s",
                exc.status_code,
                exc.title,
                workspace_id,
                run_id,
                exc.detail or exc.title,
                extra={
                    "workspace_id": workspace_id,
                    "run_id": run_id,
                    "status_code": exc.status_code,
                    "detail": exc.detail,
                },
            )
            loop.call_soon_threadsafe(
                queue.put_nowait,
                ("error", {"detail": exc.detail, "status_code": exc.status_code}),
            )
        except Exception:  # keep stream error payload safe for widget clients
            logger.exception("Chat stream failed ws=%s run=%s", workspace_id, run_id)
            loop.call_soon_threadsafe(
                queue.put_nowait,
                ("error", {"detail": "Chưa xử lý được tin nhắn. Vui lòng thử lại sau ít phút."}),
            )
        finally:
            workspace_id_var.reset(turn_ws_token)
            trace_id_var.reset(turn_trace_token)
            loop.call_soon_threadsafe(queue.put_nowait, None)

    async def event_generator() -> AsyncIterator[str]:
        worker = asyncio.create_task(run_turn_async())
        try:
            while True:
                try:
                    item = await asyncio.wait_for(queue.get(), timeout=10.0)
                except TimeoutError:
                    yield ": keep-alive\n\n"
                    continue
                if item is None:
                    break
                event_name, event_data = item
                yield _format_sse(event_name, event_data)
        finally:
            if not worker.done():
                worker.cancel()
            try:
                await asyncio.wait_for(worker, timeout=2.0)
            except asyncio.CancelledError:
                logger.debug("Chat stream worker cancelled ws=%s run=%s", workspace_id, run_id)
            except TimeoutError:
                logger.warning(
                    "Chat stream worker did not exit within 2.0s after cancellation ws=%s run=%s",
                    workspace_id,
                    run_id,
                )
            except Exception:
                logger.warning(
                    "Chat stream worker failed during disconnect cleanup ws=%s run=%s",
                    workspace_id,
                    run_id,
                    exc_info=True,
                )

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/chat/updates", response_model=ChatUpdatesResponse)
def get_chat_updates(
    widget_session: Annotated[WidgetSessionClaims, Depends(require_widget_session)],
    workspace_id: Annotated[str | None, Query(description="Tenant workspace ID")] = None,
    session_id: Annotated[str | None, Query(description="Client session identifier")] = None,
) -> ChatUpdatesResponse:
    resolved_ws, resolved_sid = resolve_widget_session_scope(
        widget_session,
        workspace_id=workspace_id,
        session_id=session_id,
    )
    assert_tenant_access(build_thread_id(resolved_ws, resolved_sid), resolved_ws)
    reviews = get_orchestrator(resolved_ws).take_updates(resolved_sid)
    return ChatUpdatesResponse(
        updates=[
            ChatUpdate(
                review_id=r.review_id,
                reply=r.final_reply,
                status=r.status,
                timestamp=r.decided_at,
                citations=_to_chat_citations(r.citations) if r.status != "rejected" else [],
            )
            for r in reviews
        ]
    )


@router.get("/chat/events", summary="Stream chat session notifications and review updates via SSE")
async def stream_chat_events(
    request: Request,
    widget_session: Annotated[WidgetSessionClaims, Depends(require_widget_session)],
    workspace_id: Annotated[str | None, Query(description="Tenant workspace ID")] = None,
    session_id: Annotated[str | None, Query(description="Client session identifier")] = None,
) -> StreamingResponse:
    """Persistent session-scoped SSE stream pushing ticket notifications and delivered review updates."""
    resolved_ws, resolved_sid = resolve_widget_session_scope(
        widget_session,
        workspace_id=workspace_id,
        session_id=session_id,
    )
    assert_tenant_access(build_thread_id(resolved_ws, resolved_sid), resolved_ws)

    try:
        queue, unsubscribe = get_sse_event_hub().subscribe_chat_session(resolved_ws, resolved_sid)
    except StreamLimitExceededError as exc:
        raise AppException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            title="Too Many Requests",
            detail=str(exc),
        ) from exc

    delivery_worker = get_sse_delivery_worker()

    def _on_yield(env: SseEnvelope) -> None:
        if env.event == "notification":
            note_id = env.data.get("notification_id")
            if isinstance(note_id, str) and note_id:
                delivery_worker.enqueue_notification(resolved_ws, resolved_sid, note_id)
        elif env.event == "review_update":
            rev_id = env.data.get("review_id")
            if isinstance(rev_id, str) and rev_id:
                delivery_worker.enqueue_review(resolved_ws, rev_id)

    initial = [
        SseEnvelope(
            event="connected",
            data={
                "type": "connected",
                "workspace_id": resolved_ws,
                "session_id": resolved_sid,
            },
        )
    ]

    return StreamingResponse(
        stream_sse_queue(
            queue,
            unsubscribe,
            request=request,
            initial_envelopes=initial,
            on_yield=_on_yield,
        ),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/chat/widget-config", response_model=WidgetConfigResponse)
def get_widget_config(
    request: Request,
    workspace_id: Annotated[str, Query(description="Tenant workspace ID")],
    public_key: Annotated[str | None, Query(description="Workspace public key")] = None,
    domain: Annotated[str | None, Query(description="Host website domain embedding widget")] = None,
) -> WidgetConfigResponse:
    """Enforce workspace public key and domain allowlist, and issue a signed widget session token."""
    cfg = verify_widget_access(
        workspace_id=workspace_id,
        public_key=public_key,
        host_domain=domain,
        origin_header=request.headers.get("origin"),
        referer_header=request.headers.get("referer"),
    )
    with bind_workspace_context(cfg.workspace_id, request=request):
        prior_token = request.headers.get(HEADER_WIDGET_SESSION_TOKEN)
        refresh_sid = resolve_refreshable_session_id(prior_token, cfg.workspace_id, workspace_config=cfg)
        issued = issue_widget_session_token(
            workspace_id=cfg.workspace_id,
            public_key=cfg.public_key,
            session_id=refresh_sid,
        )
        logger.info("Issued widget config for workspace_id=%s", cfg.workspace_id)
        return WidgetConfigResponse(
            workspace_id=cfg.workspace_id,
            public_key=cfg.public_key,
            allowed=True,
            allowed_domains=cfg.allowed_domains,
            profile=public_profile(cfg.workspace_id),
            session_id=issued.session_id,
            session_token=issued.token,
            session_expires_at=issued.expires_at,
        )


def _extract_digits(raw_phone: str) -> str:
    """Extract numeric digits from phone string without regular expressions."""
    digits: list[str] = []
    for ch in raw_phone:
        if ch.isdigit():
            digits.append(ch)
    return "".join(digits)


@router.post(
    "/chat/tickets",
    response_model=CreateSupportTicketResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create support ticket from widget button (W4)",
)
def create_support_ticket(
    payload: CreateSupportTicketRequest,
    widget_session: Annotated[WidgetSessionClaims, Depends(require_widget_session)],
) -> CreateSupportTicketResponse:
    """Customer creates a support ticket via 'Gặp nhân viên' (W4) button using UC-04 TicketService.

    BizCare §1.4.3: Support request handled as an asynchronous ticket, no direct handoff.
    Channel is strictly marked as Channel.WIDGET so staff see it in Inbox (P3-T14 I1).
    """
    clean_ws, resolved_sid = resolve_widget_session_scope(
        widget_session,
        workspace_id=payload.workspace_id,
        session_id=payload.session_id,
    )

    clean_phone = _extract_digits(payload.phone.strip())
    if len(clean_phone) not in WIDGET_VALID_PHONE_LENGTHS or not clean_phone.startswith("0"):
        raise BadRequestError(
            detail="Số điện thoại liên hệ không hợp lệ. "
            "Vui lòng nhập số điện thoại Việt Nam (10 chữ số bắt đầu bằng 0)."
        )

    clean_summary = payload.summary.strip()
    if len(clean_summary) < WIDGET_SUMMARY_MIN_INPUT_CHARS:
        raise BadRequestError(detail="Nội dung tóm tắt yêu cầu hỗ trợ quá ngắn hoặc đang để trống.")

    customer_label = (
        payload.customer_name.strip() if payload.customer_name and payload.customer_name.strip() else "Khách hàng"
    )
    safe_summary_input = mask_phones(clean_summary)
    if len(safe_summary_input) >= SUMMARY_MIN_CHARS:
        draft_summary = safe_summary_input[:SUMMARY_MAX_CHARS]
    else:
        draft_summary = (f"Yêu cầu hỗ trợ từ Widget ({customer_label}): {safe_summary_input}")[:SUMMARY_MAX_CHARS]

    raw_details = (payload.details or clean_summary).strip()
    is_health_safety = payload.category == Category.HEALTH_SAFETY
    priority = Priority.HIGH if is_health_safety else Priority.NORMAL
    priority_reason = (
        "Yêu cầu khẩn liên quan sức khỏe/an toàn gửi qua nút Gặp nhân viên (W4)"
        if is_health_safety
        else "Khách hàng gửi yêu cầu hỗ trợ qua nút Gặp nhân viên (W4)"
    )

    draft = TicketDraft(
        category=payload.category,
        priority=priority,
        priority_reason=priority_reason,
        summary=draft_summary,
        details=raw_details,
    )
    ctx = TurnContext(
        workspace_id=clean_ws,
        conversation_id=resolved_sid,
        turn_id=0,
        customer_message=clean_summary,
        run_id=f"widget-w4-{uuid.uuid4().hex[:12]}",
    )
    entities = {"customer_name": customer_label} if payload.customer_name and payload.customer_name.strip() else None

    ticket_service = default_ticket_service()
    res = ticket_service.create_ticket(
        ctx=ctx,
        phone=clean_phone,
        draft=draft,
        entities=entities,
        channel=Channel.WIDGET,
    )

    if res.status == "invalid_args":
        raise BadRequestError(detail=res.message)
    if res.status == "api_unavailable":
        raise AppException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            title="Service Unavailable",
            detail=res.message,
        )

    ticket_data = res.data.get("ticket", {})
    ticket_id = str(ticket_data.get("ticket_id", ""))
    ticket_status = TicketStatus(str(ticket_data.get("status", TicketStatus.OPEN)))
    created_at = str(ticket_data.get("created_at", datetime.now(UTC).isoformat()))
    deduplicated = bool(res.data.get("deduplicated", False))

    logger.info(
        "Support ticket created/updated from widget via TicketService: ticket_id=%s, ws=%s, phone=%s, dedup=%s",
        ticket_id,
        clean_ws,
        mask_phone(clean_phone),
        deduplicated,
    )

    msg = (
        f"Dạ, yêu cầu bổ sung của anh/chị đã được cập nhật vào phiếu hỗ trợ #{ticket_id}. "
        f"Nhân viên sẽ liên hệ lại qua SĐT {mask_phone(clean_phone)} trong thời gian sớm nhất ạ."
        if deduplicated
        else f"Dạ, yêu cầu hỗ trợ của anh/chị đã được ghi nhận với mã #{ticket_id}. "
        f"Nhân viên sẽ liên hệ lại qua SĐT {mask_phone(clean_phone)} trong thời gian sớm nhất ạ."
    )

    return CreateSupportTicketResponse(
        ticket_id=ticket_id,
        message=msg,
        status=ticket_status,
        created_at=created_at,
    )
