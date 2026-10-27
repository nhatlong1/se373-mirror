"""Chat API endpoint connecting the web application / widget directly to the agent."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
import uuid

from fastapi import APIRouter
from pydantic import Field

from agents.uc01_intent_extraction.workflow import UC01Workflow
from schemas.base import BaseSchema

logger = logging.getLogger("bizcare.api.chat")
router = APIRouter()

# Single workflow instance reused across requests
_workflow = UC01Workflow()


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


@router.post("/chat/message", response_model=ChatResponse)
async def send_chat_message(payload: ChatRequest) -> ChatResponse:
    """Process incoming customer message through the agent workflow."""
    run_id = f"run-{uuid.uuid4().hex[:12]}"
    logger.info(
        "Received chat message for workspace '%s', session '%s', run '%s'",
        payload.workspace_id,
        payload.session_id,
        run_id,
    )

    result = _workflow.invoke(payload.message, workspace=payload.workspace_id)
    reply = result.get("response") or "Dạ, em đã nhận được tin nhắn của anh/chị ạ."

    return ChatResponse(
        reply=reply,
        timestamp=datetime.now(timezone.utc).isoformat(),
        run_id=run_id,
    )
