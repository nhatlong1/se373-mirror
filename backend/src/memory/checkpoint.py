"""LangGraph native SqliteSaver checkpointer factory with workspace partitioning and lifecycle management."""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path
from typing import TYPE_CHECKING

from langgraph.checkpoint.sqlite import SqliteSaver

from memory.config import get_checkpoint_db_path

if TYPE_CHECKING:
    pass

_lock = threading.Lock()
_checkpointers: dict[str, SqliteSaver] = {}
_connections: dict[str, sqlite3.Connection] = {}


def get_checkpointer(
    workspace_id: str,
    db_path: Path | str | None = None,
    *,
    force_new: bool = False,
) -> SqliteSaver:
    """Get or create a native LangGraph SqliteSaver checkpointer partitioned by workspace.

    Args:
        workspace_id: Tenant workspace identifier.
        db_path: Optional explicit database file path (e.g., ':memory:' or temporary test path).
        force_new: If True, closes any existing connection and creates a new one.

    Returns:
        Initialized SqliteSaver checkpointer ready for LangGraph compilation and checkpoint storage.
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
            except Exception:
                pass
            _connections.pop(clean_ws, None)
            _checkpointers.pop(clean_ws, None)

        target_path = str(db_path) if db_path is not None else str(get_checkpoint_db_path(clean_ws))

        conn = sqlite3.connect(target_path, check_same_thread=False)
        saver = SqliteSaver(conn)
        # Ensure checkpoint tables are created
        saver.setup()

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
            except Exception:
                pass
            _connections.pop(clean_ws, None)
        _checkpointers.pop(clean_ws, None)


def close_all_checkpointers() -> None:
    """Close and release all open checkpointer connections (e.g. at shutdown)."""
    with _lock:
        for ws, conn in list(_connections.items()):
            try:
                conn.close()
            except Exception:
                pass
        _connections.clear()
        _checkpointers.clear()


def is_checkpointer_active(workspace_id: str) -> bool:
    """Check if an active checkpointer instance is currently held in cache for workspace."""
    clean_ws = (workspace_id or "").strip()
    with _lock:
        return clean_ws in _checkpointers
