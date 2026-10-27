"""Chat API endpoint connecting the web application / widget directly to the UC-03 agent."""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter
from pydantic import Field

from agents.uc03_agent.agent import UC03Agent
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


def get_agent(workspace_id: str) -> UC03Agent:
    """Factory function for UC03Agent to allow lazy instantiation and test mocking."""
    return UC03Agent(workspace_id=workspace_id)


@router.post("/chat/message", response_model=ChatResponse)
async def send_chat_message(payload: ChatRequest) -> ChatResponse:
    """Process incoming customer message through the UC-03 agent loop."""
    run_id = f"run-{uuid.uuid4().hex[:12]}"
    logger.info(
        "Received chat message for workspace '%s', session '%s', run '%s'",
        payload.workspace_id,
        payload.session_id,
        run_id,
    )

    agent = get_agent(payload.workspace_id)
    result: dict[str, Any] = agent.run(
        message=payload.message,
        session_id=payload.session_id,
        run_id=run_id,
    )

    reply = result.get("reply") or "Dạ, em đã nhận được tin nhắn của anh/chị ạ."
    tool_calls_count = result.get("tool_calls_count", 0)

    return ChatResponse(
        reply=reply,
        timestamp=datetime.now(timezone.utc).isoformat(),
        run_id=run_id,
        tool_calls_count=tool_calls_count,
    )
