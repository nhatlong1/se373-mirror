"""Widget chat API: every message goes through the main workflow (agents/orchestrator).

- POST /chat/message : the customer sends a message and gets a reply (or a "waiting for staff review" message).
- GET  /chat/updates : the widget polls for replies staff have just approved.
"""

from __future__ import annotations

import logging
import threading
import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Query
from pydantic import Field

from agents.orchestrator import BizCareOrchestrator
from memory.thread import assert_tenant_access, build_thread_id
from schemas.base import BaseSchema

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
