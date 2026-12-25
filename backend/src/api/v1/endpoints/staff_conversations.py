"""Staff Inbox read-only conversation context endpoint.

Endpoints:
- GET /api/v1/staff/conversations/{session_id}: Read recent customer/AI turns from
  ConversationMemoryManager checkpoints with workspace isolation and staff auth.
  Internal agent traces, tool calls, and system messages are never exposed.
"""

from __future__ import annotations

import logging
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from pydantic import Field

from api.deps import require_staff
from api.v1.endpoints.staff_tickets import get_current_workspace_id
from core.base_schema import BaseSchema
from core.exceptions import BadRequestError
from memory.manager import ConversationMemoryManager
from schemas.auth import User

logger = logging.getLogger(__name__)
router = APIRouter()

MAX_CONTEXT_TURNS = 20


class ConversationTurn(BaseSchema):
    """Single customer-facing turn in a staff conversation transcript."""

    role: Literal["customer", "assistant"]
    content: str
    timestamp: str | None = None


class StaffConversationContextResponse(BaseSchema):
    """Recent conversation turns for a session, scoped to the staff workspace."""

    session_id: str
    workspace_id: str
    turns: list[ConversationTurn] = Field(default_factory=list)
    total_turns: int = 0
    has_more: bool = False


def get_conversation_memory(
    workspace_id: Annotated[str, Depends(get_current_workspace_id)],
) -> ConversationMemoryManager:
    """Dependency injection helper for workspace-scoped ConversationMemoryManager."""
    return ConversationMemoryManager(workspace_id)


def _extract_text(content: Any) -> str:
    """Extract plain text from a LangChain message content field."""
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, str) and item.strip():
                parts.append(item.strip())
            elif isinstance(item, dict):
                text = item.get("text")
                if isinstance(text, str) and text.strip():
                    parts.append(text.strip())
        return "\n".join(parts).strip()
    return ""


def _extract_timestamp(message: BaseMessage) -> str | None:
    """Extract an optional ISO timestamp if attached to message metadata."""
    for source in (
        getattr(message, "additional_kwargs", None),
        getattr(message, "response_metadata", None),
    ):
        if isinstance(source, dict):
            ts = source.get("timestamp") or source.get("created_at")
            if isinstance(ts, str) and ts.strip():
                return ts.strip()
    return None


def _to_public_turns(messages: list[BaseMessage]) -> list[ConversationTurn]:
    """Convert checkpoint messages to customer-facing turns, stripping internal traces/tools."""
    turns: list[ConversationTurn] = []
    for msg in messages:
        if isinstance(msg, HumanMessage):
            text = _extract_text(msg.content)
            if text:
                turns.append(
                    ConversationTurn(
                        role="customer",
                        content=text,
                        timestamp=_extract_timestamp(msg),
                    )
                )
        elif isinstance(msg, AIMessage):
            # Never expose internal tool-call messages or execution traces to staff.
            if getattr(msg, "tool_calls", None):
                continue
            text = _extract_text(msg.content)
            if text:
                turns.append(
                    ConversationTurn(
                        role="assistant",
                        content=text,
                        timestamp=_extract_timestamp(msg),
                    )
                )
    return turns


@router.get(
    "/staff/conversations/{session_id}",
    response_model=StaffConversationContextResponse,
)
def get_staff_conversation_context(
    session_id: str,
    workspace_id: Annotated[str, Depends(get_current_workspace_id)],
    _staff: Annotated[User, Depends(require_staff)],
    memory: Annotated[ConversationMemoryManager, Depends(get_conversation_memory)],
    limit: Annotated[
        int,
        Query(ge=1, le=MAX_CONTEXT_TURNS, description="Maximum recent turns to return (capped at 20)"),
    ] = MAX_CONTEXT_TURNS,
) -> StaffConversationContextResponse:
    """Return up to the latest 20 customer and AI turns for a session in the staff workspace."""
    clean_session = session_id.strip()
    if not clean_session:
        logger.warning(
            "Rejected staff conversation context request with empty session_id workspace_id=%s",
            workspace_id,
        )
        raise BadRequestError(detail="session_id is required and cannot be empty")

    raw_messages = memory.load_messages(clean_session)
    all_turns = _to_public_turns(raw_messages)
    total_turns = len(all_turns)
    recent_turns = all_turns[-limit:] if total_turns > limit else all_turns

    logger.debug(
        "Loaded staff conversation context workspace_id=%s session_id=%s returned=%d total=%d",
        workspace_id,
        clean_session,
        len(recent_turns),
        total_turns,
    )
    return StaffConversationContextResponse(
        session_id=clean_session,
        workspace_id=workspace_id,
        turns=recent_turns,
        total_turns=total_turns,
        has_more=total_turns > len(recent_turns),
    )
