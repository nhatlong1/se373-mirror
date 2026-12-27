"""LangGraph native SqliteSaver checkpointer factory with workspace partitioning and lifecycle management."""

from __future__ import annotations

import asyncio
import logging
import sqlite3
import threading
from collections.abc import AsyncIterator, Sequence
from pathlib import Path
from typing import Any, cast

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import ChannelVersions, Checkpoint, CheckpointMetadata, CheckpointTuple
from langgraph.checkpoint.sqlite import SqliteSaver

from memory.config import get_checkpoint_db_path
from security.pii_mask import mask_payload_local

_lock = threading.Lock()
_checkpointers: dict[str, SqliteSaver] = {}
_connections: dict[str, sqlite3.Connection] = {}
_SANITIZED_DIGESTS_META_KEY = "sanitized_message_digests"
logger = logging.getLogger(__name__)


class RedactingSqliteSaver(SqliteSaver):
    """SqliteSaver subclass that deterministically redacts PII and secrets before SQLite persistence.

    Uses fast local deterministic masking (`mask_payload_local`) so persistence never blocks on
    remote PII-Tracer calls. Preserves `ConversationMemoryManager`'s top-level
    `verified_info["phone"]` channel (when `metadata["source"] == "memory_manager"`) while
    redacting all orchestrator `TurnState` fields, metadata, and pending writes.
    """

    def __init__(self, conn: sqlite3.Connection, *, workspace_id: str) -> None:
        super().__init__(conn)
        self._workspace_id = workspace_id

    def _sanitize_checkpoint_inputs(
        self,
        config: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
    ) -> tuple[RunnableConfig, Checkpoint, CheckpointMetadata]:
        is_memory_manager = isinstance(metadata, dict) and metadata.get("source") == "memory_manager"

        safe_checkpoint = dict(checkpoint)
        channel_values = safe_checkpoint.get("channel_values")
        if isinstance(channel_values, dict):
            safe_checkpoint["channel_values"] = mask_payload_local(
                channel_values,
                workspace_id=self._workspace_id,
                preserve_verified_phone=is_memory_manager,
            )
        if "pending_sends" in safe_checkpoint and safe_checkpoint["pending_sends"]:
            safe_checkpoint["pending_sends"] = mask_payload_local(
                safe_checkpoint["pending_sends"],
                workspace_id=self._workspace_id,
                preserve_verified_phone=False,
            )

        safe_metadata: Any = metadata
        if isinstance(metadata, dict):
            cleaned_meta: dict[str, Any] = {}
            for k, v in metadata.items():
                if k == _SANITIZED_DIGESTS_META_KEY:
                    cleaned_meta[k] = v
                else:
                    cleaned_meta[k] = mask_payload_local(
                        v,
                        workspace_id=self._workspace_id,
                        preserve_verified_phone=False,
                    )
            safe_metadata = cleaned_meta

        safe_config: RunnableConfig = config
        if isinstance(config, dict) and isinstance(config.get("metadata"), dict):
            copied_cfg = dict(config)
            copied_cfg["metadata"] = mask_payload_local(
                config["metadata"],
                workspace_id=self._workspace_id,
                preserve_verified_phone=False,
            )
            safe_config = cast(RunnableConfig, copied_cfg)

        return (
            safe_config,
            cast(Checkpoint, safe_checkpoint),
            cast(CheckpointMetadata, safe_metadata),
        )

    def _sanitize_writes(self, writes: Sequence[tuple[str, Any]]) -> list[tuple[str, Any]]:
        return [
            (
                channel,
                mask_payload_local(
                    value,
                    workspace_id=self._workspace_id,
                    preserve_verified_phone=False,
                ),
            )
            for channel, value in writes
        ]

    def put(
        self,
        config: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: ChannelVersions,
    ) -> RunnableConfig:
        safe_config, safe_checkpoint, safe_metadata = self._sanitize_checkpoint_inputs(
            config,
            checkpoint,
            metadata,
        )
        return super().put(safe_config, safe_checkpoint, safe_metadata, new_versions)

    def put_writes(
        self,
        config: RunnableConfig,
        writes: Sequence[tuple[str, Any]],
        task_id: str,
        task_path: str = "",
    ) -> None:
        super().put_writes(config, self._sanitize_writes(writes), task_id, task_path)

    async def aget_tuple(self, config: RunnableConfig) -> CheckpointTuple | None:
        return await asyncio.to_thread(self.get_tuple, config)

    async def alist(
        self,
        config: RunnableConfig | None,
        *,
        filter: dict[str, Any] | None = None,
        before: RunnableConfig | None = None,
        limit: int | None = None,
    ) -> AsyncIterator[CheckpointTuple]:
        items = await asyncio.to_thread(lambda: list(self.list(config, filter=filter, before=before, limit=limit)))
        for item in items:
            yield item

    async def aput(
        self,
        config: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: ChannelVersions,
    ) -> RunnableConfig:
        return await asyncio.to_thread(self.put, config, checkpoint, metadata, new_versions)

    async def aput_writes(
        self,
        config: RunnableConfig,
        writes: Sequence[tuple[str, Any]],
        task_id: str,
        task_path: str = "",
    ) -> None:
        await asyncio.to_thread(self.put_writes, config, writes, task_id, task_path)

    async def adelete_thread(self, thread_id: str) -> None:
        await asyncio.to_thread(self.delete_thread, thread_id)


def get_checkpointer(
    workspace_id: str,
    db_path: Path | str | None = None,
    *,
    force_new: bool = False,
) -> SqliteSaver:
    """Get or create a redacting LangGraph SqliteSaver checkpointer partitioned by workspace.

    Args:
        workspace_id: Tenant workspace identifier.
        db_path: Optional explicit database file path (e.g., ':memory:' or temporary test path).
        force_new: If True, closes any existing connection and creates a new one.

    Returns:
        Initialized RedactingSqliteSaver checkpointer ready for LangGraph compilation and checkpoint storage.
    """
    if not workspace_id or not workspace_id.strip():
        raise ValueError("workspace_id cannot be empty")
    clean_ws = workspace_id.strip()

    with _lock:
        if not force_new and clean_ws in _checkpointers and db_path is None:
            return _checkpointers[clean_ws]

        # Close existing if force_new or path change
        if clean_ws in _connections:
            try:
                _connections[clean_ws].close()
            except sqlite3.Error:
                logger.warning(
                    "Failed to close previous SQLite checkpointer connection (workspace_id=%s)",
                    clean_ws,
                    exc_info=True,
                )
            _connections.pop(clean_ws, None)
            _checkpointers.pop(clean_ws, None)

        target_path = str(db_path) if db_path is not None else str(get_checkpoint_db_path(clean_ws))

        try:
            conn = sqlite3.connect(target_path, check_same_thread=False)
            saver: SqliteSaver = RedactingSqliteSaver(conn, workspace_id=clean_ws)
            # Ensure checkpoint tables are created
            saver.setup()
        except sqlite3.Error:
            logger.error(
                "Failed to open or initialize SQLite checkpointer (workspace_id=%s, path=%s)",
                clean_ws,
                target_path,
                exc_info=True,
            )
            raise

        logger.info(
            "Opened SQLite checkpointer (workspace_id=%s, path=%s, force_new=%s)",
            clean_ws,
            target_path,
            force_new,
        )

        if db_path is None or db_path != ":memory:":
            _connections[clean_ws] = conn
            _checkpointers[clean_ws] = saver

        return saver


def close_checkpointer(workspace_id: str) -> None:
    """Close and release the checkpointer connection for a specific workspace."""
    clean_ws = (workspace_id or "").strip()
    with _lock:
        if clean_ws in _connections:
            try:
                _connections[clean_ws].close()
            except sqlite3.Error:
                logger.warning(
                    "Failed to close SQLite checkpointer connection (workspace_id=%s)",
                    clean_ws,
                    exc_info=True,
                )
            _connections.pop(clean_ws, None)
            logger.info("Closed SQLite checkpointer (workspace_id=%s)", clean_ws)
        _checkpointers.pop(clean_ws, None)


def close_all_checkpointers() -> None:
    """Close and release all open checkpointer connections (e.g. at shutdown)."""
    with _lock:
        closed_count = len(_connections)
        for ws_id, conn in list(_connections.items()):
            try:
                conn.close()
            except sqlite3.Error:
                logger.warning(
                    "Failed to close SQLite checkpointer during shutdown cleanup (workspace_id=%s)",
                    ws_id,
                    exc_info=True,
                )
        _connections.clear()
        _checkpointers.clear()
        if closed_count:
            logger.info("Closed %d SQLite checkpointer connection(s) during cleanup", closed_count)


def is_checkpointer_active(workspace_id: str) -> bool:
    """Check if an active checkpointer instance is currently held in cache for workspace."""
    clean_ws = (workspace_id or "").strip()
    with _lock:
        return clean_ws in _checkpointers
