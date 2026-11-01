"""Conversation memory manager orchestrating LangGraph checkpointer persistence with strict tenant isolation and PII sanitization."""

from __future__ import annotations

import datetime
import uuid
from pathlib import Path
from typing import Any

from langchain_core.messages import BaseMessage
from langgraph.checkpoint.sqlite import SqliteSaver

from memory.checkpoint import get_checkpointer
from memory.sanitizer import sanitize_message, sanitize_state_dict
from memory.state import ConversationState
from memory.thread import assert_tenant_access, build_thread_id
from security.hook import mask_for_checkpoint


class ConversationMemoryManager:
    """High-level conversation memory manager backed by LangGraph native SqliteSaver checkpointer.

    Guarantees:
    1. Multi-tenant isolation: threads are partitioned and validated per workspace.
    2. Zero PII / secret leakage: all state and messages are sanitized prior to checkpoint persistence via centralized security hook.
    3. Server restart resilience: state survives across process restarts via SQLite.
    """

    def __init__(
        self,
        workspace_id: str,
        db_path: Path | str | None = None,
        checkpointer: SqliteSaver | None = None,
    ) -> None:
        if not workspace_id or not workspace_id.strip():
            raise ValueError("workspace_id cannot be empty")
        self.workspace_id = workspace_id.strip()
        self.db_path = db_path
        self._checkpointer = checkpointer or get_checkpointer(self.workspace_id, db_path=db_path)

    @property
    def checkpointer(self) -> SqliteSaver:
        return self._checkpointer

    def get_config(self, conversation_id: str) -> dict[str, Any]:
        """Generate LangGraph RunnableConfig with thread_id and tenant metadata."""
        thread_id = build_thread_id(self.workspace_id, conversation_id)
        assert_tenant_access(thread_id, self.workspace_id)
        return {
            "configurable": {
                "thread_id": thread_id,
                "checkpoint_ns": "",
                "workspace_id": self.workspace_id,
                "conversation_id": conversation_id,
            }
        }

    def load_state(self, conversation_id: str) -> ConversationState:
        """Load conversation state from the workspace's checkpointer.

        Returns an empty ConversationState if no previous checkpoint exists.
        """
        config = self.get_config(conversation_id)
        checkpoint = self._checkpointer.get(config)
        if not checkpoint or not checkpoint.get("channel_values"):
            return ConversationState(
                workspace_id=self.workspace_id,
                conversation_id=conversation_id,
            )

        channel_values = checkpoint["channel_values"]
        return ConversationState(
            workspace_id=self.workspace_id,
            conversation_id=conversation_id,
            primary_intent=channel_values.get("primary_intent"),
            verified_info=channel_values.get("verified_info") or {},
            next_step=channel_values.get("next_step"),
            turn_count=channel_values.get("turn_count", 0),
            summary=channel_values.get("summary"),
            metadata=channel_values.get("metadata") or {},
        )

    def load_messages(self, conversation_id: str) -> list[BaseMessage]:
        """Load serialized messages from the checkpointer for this conversation."""
        config = self.get_config(conversation_id)
        checkpoint = self._checkpointer.get(config)
        if not checkpoint or not checkpoint.get("channel_values"):
            return []
        msgs = checkpoint["channel_values"].get("messages") or []
        return [m for m in msgs if isinstance(m, BaseMessage)]

    def save_state(
        self,
        conversation_id: str,
        state: ConversationState | dict[str, Any],
        messages: list[Any] | None = None,
        run_id: str | None = None,
    ) -> ConversationState:
        """Sanitize and persist conversation state + messages to the checkpointer."""
        config = self.get_config(conversation_id)

        if isinstance(state, ConversationState):
            state_dict = {
                "primary_intent": state.primary_intent,
                "verified_info": dict(state.verified_info),
                "next_step": state.next_step,
                "turn_count": state.turn_count,
                "summary": state.summary,
                "metadata": dict(state.metadata),
                "workspace_id": self.workspace_id,
                "conversation_id": conversation_id,
            }
        else:
            state_dict = dict(state)
            state_dict["workspace_id"] = self.workspace_id
            state_dict["conversation_id"] = conversation_id

        if messages is not None:
            state_dict["messages"] = [sanitize_message(m) for m in messages]

        # Enforce centralized security hook on state channels before persisting to SQLite
        clean_channels = mask_for_checkpoint(sanitize_state_dict(state_dict))

        now = datetime.datetime.now(datetime.timezone.utc)
        now_iso = now.isoformat()
        # Strictly monotonic checkpoint_id for SqliteSaver descending order query
        checkpoint_id = f"chk-{now.strftime('%Y%m%d%H%M%S%f')}-{uuid.uuid4().hex[:6]}"

        channel_versions = {k: 1 for k in clean_channels}

        checkpoint = {
            "v": 1,
            "ts": now_iso,
            "id": checkpoint_id,
            "channel_values": clean_channels,
            "channel_versions": channel_versions,
            "versions_seen": {},
            "pending_sends": [],
        }

        metadata = {
            "source": "memory_manager",
            "run_id": run_id or f"run-{uuid.uuid4().hex[:8]}",
            "workspace_id": self.workspace_id,
            "conversation_id": conversation_id,
            "turn_count": clean_channels.get("turn_count", 0),
        }

        self._checkpointer.put(config, checkpoint, metadata, channel_versions)

        return ConversationState(
            workspace_id=self.workspace_id,
            conversation_id=conversation_id,
            primary_intent=clean_channels.get("primary_intent"),
            verified_info=clean_channels.get("verified_info") or {},
            next_step=clean_channels.get("next_step"),
            turn_count=clean_channels.get("turn_count", 0),
            summary=clean_channels.get("summary"),
            metadata=clean_channels.get("metadata") or {},
        )

    def has_state(self, conversation_id: str) -> bool:
        """Check if an existing checkpoint exists for conversation_id."""
        config = self.get_config(conversation_id)
        cp = self._checkpointer.get(config)
        return cp is not None and bool(cp.get("channel_values"))

    def clear_state(self, conversation_id: str) -> None:
        """Clear conversation state by overwriting with an empty checkpoint."""
        empty_state = ConversationState(
            workspace_id=self.workspace_id,
            conversation_id=conversation_id,
        )
        self.save_state(conversation_id, empty_state, messages=[])
