"""State definitions for UC-06 short-term memory and checkpointer persistence."""

from __future__ import annotations

from typing import Annotated, Any

from pydantic import BaseModel, Field
from typing_extensions import TypedDict


class ConversationState(BaseModel):
    """Pydantic model representing persisted multi-turn conversation state.

    Meets UC-06 specification:
    - messages: recent conversation turns
    - primary_intent: currently tracked intent (order_status, booking_inquiry, etc.)
    - verified_info: dictionary of confirmed identity & entity details (e.g., order_code, phone_masked, customer_name)
    - next_step: pending action or awaiting confirmation state
    - turn_count: total turns processed
    - summary: optional compaction summary retaining the 5 required items
    """

    workspace_id: str = Field(default="", description="Tenant workspace identifier")
    conversation_id: str = Field(
        default="", description="Session/conversation identifier"
    )
    primary_intent: str | None = Field(
        default=None, description="Active intent detected in conversation"
    )
    verified_info: dict[str, Any] = Field(
        default_factory=dict,
        description="Verified customer information that must not be re-asked",
    )
    next_step: str | None = Field(
        default=None, description="Next expected step or pending action"
    )
    turn_count: int = Field(
        default=0, description="Number of completed conversation turns"
    )
    summary: str | None = Field(
        default=None, description="Context summary after compaction"
    )
    metadata: dict[str, Any] = Field(
        default_factory=dict, description="Additional context metadata"
    )

    def update_verified_info(self, key: str, value: Any) -> None:
        """Update or add a verified piece of information."""
        self.verified_info[key] = value

    def clear_verified_info(self) -> None:
        """Clear verified info upon session completion or user erasure request."""
        self.verified_info.clear()


def _merge_dicts(left: dict[str, Any], right: dict[str, Any]) -> dict[str, Any]:
    """Reducer for merging dictionary channels in LangGraph."""
    res = dict(left)
    res.update(right)
    return res


class LangGraphConversationState(TypedDict, total=False):
    """TypedDict schema suitable for LangGraph StateGraph channel definitions."""

    messages: Annotated[list[Any], "Messages channel"]
    primary_intent: Annotated[str | None, "Primary intent"]
    verified_info: Annotated[dict[str, Any], _merge_dicts]
    next_step: Annotated[str | None, "Next step or pending action"]
    turn_count: Annotated[int, "Turn counter"]
    workspace_id: Annotated[str, "Tenant workspace"]
    conversation_id: Annotated[str, "Conversation ID"]
    summary: Annotated[str | None, "Compacted summary"]
