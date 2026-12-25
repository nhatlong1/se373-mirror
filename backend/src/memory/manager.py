"""Conversation Memory Manager orchestrating state persistence, retrieval, and LangGraph checkpointer interaction."""

from __future__ import annotations

import datetime
import logging
import uuid
from pathlib import Path
from typing import Any, cast

from langchain_core.messages import BaseMessage
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import ChannelVersions, Checkpoint, CheckpointMetadata, CheckpointTuple
from langgraph.checkpoint.sqlite import SqliteSaver

from memory.checkpoint import get_checkpointer
from memory.sanitizer import (
    sanitize_conversation_state,
    sanitize_message,
    sanitize_state_dict,
)
from memory.state import ConversationState
from memory.thread import build_thread_id
from security.hook import mask_for_checkpoint

logger = logging.getLogger(__name__)


class ConversationMemoryManager:
    """High-level conversation memory manager backed by LangGraph native SqliteSaver checkpointer.

    Guarantees:
    1. Multi-tenant isolation: threads are partitioned and validated per workspace.
    2. Zero PII / secret leakage: all state and messages are sanitized prior to checkpoint persistence
       via centralized security hook.
    3. Server restart resilience: state survives across process restarts via SQLite.
    """

    def __init__(
        self,
        workspace_id: str,
        checkpointer: SqliteSaver | None = None,
        db_path: Path | str | None = None,
    ) -> None:
        self.workspace_id = workspace_id
        self._checkpointer = checkpointer or get_checkpointer(workspace_id, db_path=db_path)

    @property
    def checkpointer(self) -> SqliteSaver:
        return self._checkpointer

    def get_config(self, conversation_id: str) -> RunnableConfig:
        """Generate the RunnableConfig dictionary with isolated thread_id."""
        thread_id = build_thread_id(self.workspace_id, conversation_id)
        return {"configurable": {"thread_id": thread_id, "checkpoint_ns": ""}}

    def load_state(self, conversation_id: str) -> ConversationState:
        """Load conversation state from the latest checkpoint for the given conversation_id."""
        config = self.get_config(conversation_id)
        checkpoint_tuple: CheckpointTuple | None = self._checkpointer.get_tuple(config)

        if not checkpoint_tuple:
            logger.debug(
                "No checkpoint found for workspace_id=%s conversation_id=%s; returning initial state",
                self.workspace_id,
                conversation_id,
            )
            return ConversationState(
                workspace_id=self.workspace_id,
                conversation_id=conversation_id,
                turn_count=0,
            )

        channel_values = checkpoint_tuple.checkpoint.get("channel_values", {})
        metadata = checkpoint_tuple.metadata or {}

        turn_count = channel_values.get("turn_count")
        if turn_count is None:
            turn_count = metadata.get("turn_count", 0)

        logger.debug(
            "Loaded checkpoint state for workspace_id=%s conversation_id=%s turn_count=%s",
            self.workspace_id,
            conversation_id,
            turn_count,
        )
        return ConversationState(
            workspace_id=self.workspace_id,
            conversation_id=conversation_id,
            primary_intent=channel_values.get("primary_intent"),
            verified_info=channel_values.get("verified_info") or {},
            next_step=channel_values.get("next_step"),
            turn_count=turn_count,
            summary=channel_values.get("summary"),
            metadata=channel_values.get("metadata") or {},
        )

    def load_messages(self, conversation_id: str) -> list[BaseMessage]:
        """Load message history from the latest checkpoint for the given conversation_id."""
        config = self.get_config(conversation_id)
        checkpoint_tuple: CheckpointTuple | None = self._checkpointer.get_tuple(config)
        if not checkpoint_tuple:
            logger.debug(
                "No checkpoint messages found for workspace_id=%s conversation_id=%s",
                self.workspace_id,
                conversation_id,
            )
            return []

        channel_values = checkpoint_tuple.checkpoint.get("channel_values", {})
        messages = channel_values.get("messages", [])
        result = list(messages) if isinstance(messages, list) else []
        logger.debug(
            "Loaded %d checkpoint message(s) for workspace_id=%s conversation_id=%s",
            len(result),
            self.workspace_id,
            conversation_id,
        )
        return result

    def save_state(
        self,
        conversation_id: str,
        state: ConversationState | dict[str, Any],
        messages: list[BaseMessage] | None = None,
        run_id: str | None = None,
    ) -> ConversationState:
        """Persist conversation state and messages into SQLite checkpointer with pre-sanitization."""
        config = self.get_config(conversation_id)

        state_dict: dict[str, Any]
        if isinstance(state, ConversationState):
            clean_state = sanitize_conversation_state(state)
            state_dict = {
                "primary_intent": clean_state.primary_intent,
                "verified_info": clean_state.verified_info,
                "next_step": clean_state.next_step,
                "turn_count": clean_state.turn_count,
                "summary": clean_state.summary,
                "metadata": clean_state.metadata,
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

        now = datetime.datetime.now(datetime.UTC)
        now_iso = now.isoformat()
        # Strictly monotonic checkpoint_id for SqliteSaver descending order query
        checkpoint_id = f"chk-{now.strftime('%Y%m%d%H%M%S%f')}-{uuid.uuid4().hex[:6]}"

        channel_versions: ChannelVersions = {str(k): 1 for k in clean_channels}

        checkpoint: Checkpoint = {
            "v": 1,
            "ts": now_iso,
            "id": checkpoint_id,
            "channel_values": clean_channels,
            "channel_versions": channel_versions,
            "versions_seen": {},
            "updated_channels": None,
        }

        metadata: dict[str, Any] = {
            "source": "memory_manager",
            "run_id": run_id or f"run-{uuid.uuid4().hex[:8]}",
            "workspace_id": self.workspace_id,
            "conversation_id": conversation_id,
            "turn_count": clean_channels.get("turn_count", 0),
        }

        self._checkpointer.put(config, checkpoint, cast(CheckpointMetadata, metadata), channel_versions)
        logger.debug(
            "Saved checkpoint %s for workspace_id=%s conversation_id=%s turn_count=%s messages=%d",
            checkpoint_id,
            self.workspace_id,
            conversation_id,
            clean_channels.get("turn_count", 0),
            len(clean_channels.get("messages", [])) if isinstance(clean_channels.get("messages"), list) else 0,
        )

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
        """Check whether an active conversation state exists for conversation_id."""
        config = self.get_config(conversation_id)
        checkpoint = self._checkpointer.get(config)
        if not checkpoint:
            return False
        channels = checkpoint.get("channel_values", {})
        return bool(
            channels.get("turn_count", 0) > 0
            or channels.get("primary_intent")
            or channels.get("verified_info")
            or channels.get("messages")
        )

    def clear_state(self, conversation_id: str) -> None:
        """Clear conversation state by overwriting with an empty checkpoint."""
        logger.info(
            "Clearing conversation checkpoint state for workspace_id=%s conversation_id=%s",
            self.workspace_id,
            conversation_id,
        )
        empty_state = ConversationState(
            workspace_id=self.workspace_id,
            conversation_id=conversation_id,
            primary_intent=None,
            turn_count=0,
        )
        self.save_state(conversation_id, empty_state, messages=[])
