"""Conversation Memory Manager orchestrating state persistence, retrieval, and LangGraph checkpointer interaction."""

from __future__ import annotations

import datetime
import hashlib
import json
import logging
import uuid
from pathlib import Path
from typing import Any, cast

from langchain_core.messages import BaseMessage
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import ChannelVersions, Checkpoint, CheckpointMetadata, CheckpointTuple
from langgraph.checkpoint.sqlite import SqliteSaver

from memory.checkpoint import get_checkpointer
from memory.sanitizer import apply_extra_patterns_backstop
from memory.state import ConversationState
from memory.thread import build_thread_id
from security.hook import mask_for_checkpoint

logger = logging.getLogger(__name__)

_SANITIZED_DIGESTS_META_KEY = "sanitized_message_digests"


def _compute_message_digest(msg: Any) -> str:
    """Compute a deterministic SHA-256 digest covering a message's type, content, kwargs, and tool calls."""
    if isinstance(msg, BaseMessage):
        payload: dict[str, Any] = {
            "cls": type(msg).__name__,
            "id": msg.id,
            "content": msg.content,
            "additional_kwargs": msg.additional_kwargs or {},
            "response_metadata": getattr(msg, "response_metadata", None) or {},
        }
        tool_calls = getattr(msg, "tool_calls", None)
        if tool_calls:
            payload["tool_calls"] = tool_calls
        tool_call_id = getattr(msg, "tool_call_id", None)
        if tool_call_id is not None:
            payload["tool_call_id"] = tool_call_id
    else:
        payload = {"cls": type(msg).__name__, "value": msg}

    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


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
        self._persisted_message_digests: dict[str, set[str]] = {}

    @property
    def checkpointer(self) -> SqliteSaver:
        return self._checkpointer

    def get_config(self, conversation_id: str) -> RunnableConfig:
        """Generate the RunnableConfig dictionary with isolated thread_id."""
        thread_id = build_thread_id(self.workspace_id, conversation_id)
        return {"configurable": {"thread_id": thread_id, "checkpoint_ns": ""}}

    def _get_persisted_digests(self, thread_id: str, config: RunnableConfig) -> set[str]:
        """Return known SHA-256 digests of already-sanitized persisted messages for ``thread_id``."""
        cached = self._persisted_message_digests.get(thread_id)
        if cached is not None:
            return cached
        checkpoint_tuple: CheckpointTuple | None = self._checkpointer.get_tuple(config)
        digests: set[str] = set()
        if checkpoint_tuple and checkpoint_tuple.metadata:
            raw_digests = checkpoint_tuple.metadata.get(_SANITIZED_DIGESTS_META_KEY)
            if isinstance(raw_digests, list):
                digests = {d for d in raw_digests if isinstance(d, str)}
        self._persisted_message_digests[thread_id] = digests
        return digests

    def _sanitize_checkpoint_message(self, msg: Any) -> Any:
        """Run a single unified checkpoint sanitization pass on a single new or modified message."""
        return mask_for_checkpoint(apply_extra_patterns_backstop(msg), workspace_id=self.workspace_id)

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
        thread_id = str((config.get("configurable") or {}).get("thread_id", ""))
        checkpoint_tuple: CheckpointTuple | None = self._checkpointer.get_tuple(config)
        if not checkpoint_tuple:
            logger.debug(
                "No checkpoint messages found for workspace_id=%s conversation_id=%s",
                self.workspace_id,
                conversation_id,
            )
            self._persisted_message_digests[thread_id] = set()
            return []

        raw_digests = (checkpoint_tuple.metadata or {}).get(_SANITIZED_DIGESTS_META_KEY)
        if isinstance(raw_digests, list):
            self._persisted_message_digests[thread_id] = {d for d in raw_digests if isinstance(d, str)}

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
        """Persist conversation state and messages into SQLite checkpointer with single-pass sanitization."""
        config = self.get_config(conversation_id)
        thread_id = str((config.get("configurable") or {}).get("thread_id", ""))

        state_dict: dict[str, Any]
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

        raw_messages: list[Any] | None = messages
        if raw_messages is None and isinstance(state_dict.get("messages"), list):
            raw_messages = state_dict.pop("messages")
        else:
            state_dict.pop("messages", None)

        # Single unified checkpoint sanitization pass on non-message channels
        clean_channels: dict[str, Any] = mask_for_checkpoint(
            apply_extra_patterns_backstop(state_dict),
            workspace_id=self.workspace_id,
        )

        # Incremental single-pass message sanitization: skip unchanged persisted messages by SHA-256 digest
        message_digests: list[str] | None = None
        if raw_messages is not None:
            persisted_digests = self._get_persisted_digests(thread_id, config)
            clean_messages: list[Any] = []
            message_digests = []
            for msg in raw_messages:
                digest = _compute_message_digest(msg)
                if digest in persisted_digests:
                    clean_messages.append(msg)
                    message_digests.append(digest)
                else:
                    clean_msg = self._sanitize_checkpoint_message(msg)
                    clean_messages.append(clean_msg)
                    message_digests.append(_compute_message_digest(clean_msg))
            clean_channels["messages"] = clean_messages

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
        if message_digests is not None:
            metadata[_SANITIZED_DIGESTS_META_KEY] = message_digests

        self._checkpointer.put(config, checkpoint, cast(CheckpointMetadata, metadata), channel_versions)
        if message_digests is not None:
            self._persisted_message_digests[thread_id] = set(message_digests)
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
