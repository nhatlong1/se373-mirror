"""Conversation Memory Manager orchestrating state persistence, retrieval, and LangGraph checkpointer interaction."""

from __future__ import annotations

import datetime
import hashlib
import json
import logging
import uuid
from collections.abc import Generator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

from langchain_core.messages import BaseMessage
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import ChannelVersions, Checkpoint, CheckpointMetadata, CheckpointTuple
from langgraph.checkpoint.sqlite import SqliteSaver

from memory.checkpoint import _SANITIZED_DIGESTS_META_KEY, get_checkpointer
from memory.sanitizer import apply_extra_patterns_backstop
from memory.state import ConversationState
from memory.thread import build_thread_id
from observability.storage_telemetry import sqlite_operation_span
from security.hook import mask_for_checkpoint

logger = logging.getLogger(__name__)


@dataclass
class ConversationSnapshot:
    """Point-in-time deserialized checkpoint snapshot for a single conversation."""

    state: ConversationState
    messages: list[BaseMessage]
    has_state: bool


@dataclass
class _SessionScopeEntry:
    """Mutable turn-scoped cache slot for one (manager instance, thread_id) pair."""

    snapshot: ConversationSnapshot | None = None
    checkpoint_exists: bool = False
    depth: int = 0


_SESSION_SCOPES: ContextVar[dict[tuple[int, str], _SessionScopeEntry] | None] = ContextVar(
    "conversation_memory_session_scopes",
    default=None,
)


def _clone_snapshot(snapshot: ConversationSnapshot) -> ConversationSnapshot:
    """Return a defensive copy of a snapshot so caller mutations cannot corrupt cached data."""
    return ConversationSnapshot(
        state=snapshot.state.model_copy(deep=True),
        messages=list(snapshot.messages),
        has_state=snapshot.has_state,
    )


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
        with sqlite_operation_span(
            "conversation_memory",
            "get_persisted_digests",
            workspace_id=self.workspace_id,
            op_logger=logger,
        ) as telemetry:
            checkpoint_tuple: CheckpointTuple | None = self._checkpointer.get_tuple(config)
            telemetry.set_output(found=checkpoint_tuple is not None)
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

    def _scope_key(self, thread_id: str) -> tuple[int, str]:
        return (id(self), thread_id)

    def _get_active_scope_entry(self, thread_id: str) -> _SessionScopeEntry | None:
        scopes = _SESSION_SCOPES.get()
        if not scopes:
            return None
        return scopes.get(self._scope_key(thread_id))

    @contextmanager
    def session_scope(self, conversation_id: str) -> Generator[None, None, None]:
        """Re-entrant turn-scoped cache for a single conversation within this execution context.

        Within an active scope, `load_snapshot`, `load_state`, `load_messages`, and `has_state`
        share a single deserialized checkpoint snapshot, and `save_state` / `clear_state` update
        that snapshot in place after SQLite persistence succeeds.
        """
        thread_id = build_thread_id(self.workspace_id, conversation_id)
        scope_key = self._scope_key(thread_id)
        current = _SESSION_SCOPES.get()
        if current is not None and scope_key in current:
            entry = current[scope_key]
            entry.depth += 1
            try:
                yield
            finally:
                entry.depth -= 1
            return

        updated = dict(current) if current is not None else {}
        entry = _SessionScopeEntry(snapshot=None, depth=1)
        updated[scope_key] = entry
        token = _SESSION_SCOPES.set(updated)
        try:
            yield
        finally:
            entry.depth -= 1
            entry.snapshot = None
            entry.checkpoint_exists = False
            _SESSION_SCOPES.reset(token)

    def invalidate_scope(self, conversation_id: str) -> None:
        """Clear the cached snapshot for an active session_scope so the next read refreshes from SQLite."""
        thread_id = build_thread_id(self.workspace_id, conversation_id)
        entry = self._get_active_scope_entry(thread_id)
        if entry is not None:
            entry.snapshot = None
            entry.checkpoint_exists = False

    def _load_snapshot_from_store(
        self,
        conversation_id: str,
        thread_id: str,
        config: RunnableConfig,
    ) -> tuple[ConversationSnapshot, bool]:
        """Read and deserialize a single checkpoint tuple into (ConversationSnapshot, checkpoint_exists)."""
        with sqlite_operation_span(
            "conversation_memory",
            "load_snapshot",
            workspace_id=self.workspace_id,
            op_logger=logger,
        ) as telemetry:
            checkpoint_tuple: CheckpointTuple | None = self._checkpointer.get_tuple(config)
            telemetry.set_output(found=checkpoint_tuple is not None)
        if not checkpoint_tuple:
            logger.debug(
                "No checkpoint found for workspace_id=%s conversation_id=%s; returning initial snapshot",
                self.workspace_id,
                conversation_id,
            )
            self._persisted_message_digests[thread_id] = set()
            return (
                ConversationSnapshot(
                    state=ConversationState(
                        workspace_id=self.workspace_id,
                        conversation_id=conversation_id,
                        turn_count=0,
                    ),
                    messages=[],
                    has_state=False,
                ),
                False,
            )

        metadata = checkpoint_tuple.metadata or {}
        raw_digests = metadata.get(_SANITIZED_DIGESTS_META_KEY)
        if isinstance(raw_digests, list):
            self._persisted_message_digests[thread_id] = {d for d in raw_digests if isinstance(d, str)}
        else:
            self._persisted_message_digests[thread_id] = set()

        channel_values = checkpoint_tuple.checkpoint.get("channel_values", {})
        turn_count = channel_values.get("turn_count")
        if turn_count is None:
            turn_count = metadata.get("turn_count", 0)

        raw_messages = channel_values.get("messages", [])
        messages: list[BaseMessage] = list(raw_messages) if isinstance(raw_messages, list) else []

        has_state = bool(
            (channel_values.get("turn_count") or 0) > 0
            or channel_values.get("primary_intent")
            or channel_values.get("verified_info")
            or channel_values.get("messages")
        )

        logger.debug(
            "Loaded checkpoint snapshot for workspace_id=%s conversation_id=%s turn_count=%s messages=%d",
            self.workspace_id,
            conversation_id,
            turn_count,
            len(messages),
        )
        return (
            ConversationSnapshot(
                state=ConversationState(
                    workspace_id=self.workspace_id,
                    conversation_id=conversation_id,
                    primary_intent=channel_values.get("primary_intent"),
                    verified_info=channel_values.get("verified_info") or {},
                    next_step=channel_values.get("next_step"),
                    turn_count=turn_count,
                    summary=channel_values.get("summary"),
                    metadata=channel_values.get("metadata") or {},
                ),
                messages=messages,
                has_state=has_state,
            ),
            True,
        )

    def _get_or_load_snapshot(self, conversation_id: str) -> tuple[ConversationSnapshot, bool, bool]:
        """Return (snapshot, is_cached, checkpoint_exists) using active session_scope if present."""
        config = self.get_config(conversation_id)
        thread_id = str((config.get("configurable") or {}).get("thread_id", ""))
        entry = self._get_active_scope_entry(thread_id)
        if entry is not None:
            if entry.snapshot is None:
                entry.snapshot, entry.checkpoint_exists = self._load_snapshot_from_store(
                    conversation_id,
                    thread_id,
                    config,
                )
            return entry.snapshot, True, entry.checkpoint_exists
        snapshot, checkpoint_exists = self._load_snapshot_from_store(conversation_id, thread_id, config)
        return snapshot, False, checkpoint_exists

    def load_snapshot(self, conversation_id: str) -> ConversationSnapshot:
        """Load ConversationState, messages, and has_state in a single checkpoint read.

        When called inside `session_scope(conversation_id)`, populates the turn-scoped cache on
        the first read and returns defensive copies on every call.
        """
        snapshot, is_cached, _ = self._get_or_load_snapshot(conversation_id)
        return _clone_snapshot(snapshot) if is_cached else snapshot

    def load_state(self, conversation_id: str) -> ConversationState:
        """Load conversation state from the latest checkpoint for the given conversation_id."""
        snapshot, is_cached, checkpoint_exists = self._get_or_load_snapshot(conversation_id)
        if not checkpoint_exists:
            logger.debug(
                "No checkpoint found for workspace_id=%s conversation_id=%s; returning initial state",
                self.workspace_id,
                conversation_id,
            )
        else:
            logger.debug(
                "Loaded checkpoint state for workspace_id=%s conversation_id=%s turn_count=%s",
                self.workspace_id,
                conversation_id,
                snapshot.state.turn_count,
            )
        return snapshot.state.model_copy(deep=True) if is_cached else snapshot.state

    def load_messages(self, conversation_id: str) -> list[BaseMessage]:
        """Load message history from the latest checkpoint for the given conversation_id."""
        snapshot, is_cached, checkpoint_exists = self._get_or_load_snapshot(conversation_id)
        if not checkpoint_exists:
            logger.debug(
                "No checkpoint messages found for workspace_id=%s conversation_id=%s",
                self.workspace_id,
                conversation_id,
            )
        else:
            logger.debug(
                "Loaded %d checkpoint message(s) for workspace_id=%s conversation_id=%s",
                len(snapshot.messages),
                self.workspace_id,
                conversation_id,
            )
        return list(snapshot.messages) if is_cached else snapshot.messages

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

        saved_state = ConversationState(
            workspace_id=self.workspace_id,
            conversation_id=conversation_id,
            primary_intent=clean_channels.get("primary_intent"),
            verified_info=clean_channels.get("verified_info") or {},
            next_step=clean_channels.get("next_step"),
            turn_count=clean_channels.get("turn_count", 0),
            summary=clean_channels.get("summary"),
            metadata=clean_channels.get("metadata") or {},
        )

        entry = self._get_active_scope_entry(thread_id)
        if entry is not None:
            if raw_messages is not None:
                snapshot_messages: list[BaseMessage] = list(clean_channels.get("messages") or [])
            elif entry.snapshot is not None:
                snapshot_messages = list(entry.snapshot.messages)
            else:
                snapshot_messages = []
            snapshot_has_state = bool(
                saved_state.turn_count > 0
                or saved_state.primary_intent
                or saved_state.verified_info
                or snapshot_messages
            )
            entry.snapshot = ConversationSnapshot(
                state=saved_state.model_copy(deep=True),
                messages=snapshot_messages,
                has_state=snapshot_has_state,
            )
            entry.checkpoint_exists = True

        logger.debug(
            "Saved checkpoint %s for workspace_id=%s conversation_id=%s turn_count=%s messages=%d",
            checkpoint_id,
            self.workspace_id,
            conversation_id,
            clean_channels.get("turn_count", 0),
            len(clean_channels.get("messages", [])) if isinstance(clean_channels.get("messages"), list) else 0,
        )

        return saved_state

    def has_state(self, conversation_id: str) -> bool:
        """Check whether an active conversation state exists for conversation_id."""
        snapshot, _, _ = self._get_or_load_snapshot(conversation_id)
        return snapshot.has_state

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
