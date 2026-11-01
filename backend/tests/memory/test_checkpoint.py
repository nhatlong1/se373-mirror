"""Unit tests for LangGraph native SqliteSaver checkpointer setup and multi-tenant partitioning."""

import sqlite3

import pytest

from memory.checkpoint import (
    close_all_checkpointers,
    close_checkpointer,
    get_checkpointer,
    is_checkpointer_active,
)
from memory.config import get_checkpoint_db_path, get_checkpoint_dir


def test_get_checkpointer_creates_sqlite_tables(tmp_path):
    test_db = tmp_path / "test_checkpoints.db"
    get_checkpointer("test-ws", db_path=test_db, force_new=True)

    # Verify tables created by LangGraph SqliteSaver
    conn = sqlite3.connect(str(test_db))
    cursor = conn.cursor()
    cursor.execute("SELECT name FROM sqlite_master WHERE type='table'")
    tables = {row[0] for row in cursor.fetchall()}
    conn.close()

    assert "checkpoints" in tables
    assert "writes" in tables
    close_checkpointer("test-ws")


def test_get_checkpointer_empty_workspace_raises():
    with pytest.raises(ValueError, match="workspace_id cannot be empty"):
        get_checkpointer("")
    with pytest.raises(ValueError, match="workspace_id cannot be empty"):
        get_checkpointer("   ")


def test_workspace_checkpoint_directory_partitioning(tmp_path):
    ws1 = "moc-mien-florist"
    ws2 = "iron-viet-fitness"

    dir1 = get_checkpoint_dir(ws1, base_dir=tmp_path)
    dir2 = get_checkpoint_dir(ws2, base_dir=tmp_path)

    assert dir1 != dir2
    assert dir1.name == ws1
    assert dir2.name == ws2

    db1 = get_checkpoint_db_path(ws1, base_dir=tmp_path)
    db2 = get_checkpoint_db_path(ws2, base_dir=tmp_path)

    assert db1.parent == dir1
    assert db2.parent == dir2
    assert db1 != db2


def test_close_and_reopen_checkpointer_persists_data(tmp_path):
    test_db = tmp_path / "persist_test.db"
    saver1 = get_checkpointer("persist-ws", db_path=test_db, force_new=True)

    # Put a checkpoint into saver1
    config = {"configurable": {"thread_id": "persist-ws:conv-1", "checkpoint_ns": ""}}
    checkpoint = {
        "v": 1,
        "ts": "2026-11-01T00:00:00Z",
        "id": "chk-1",
        "channel_values": {"messages": ["hello"], "turn_count": 1},
        "channel_versions": {"messages": 1, "turn_count": 1},
        "versions_seen": {},
        "pending_sends": [],
    }
    saver1.put(config, checkpoint, {}, {})

    # Verify active
    assert is_checkpointer_active("persist-ws")

    # Close
    close_checkpointer("persist-ws")
    assert not is_checkpointer_active("persist-ws")

    # Reopen
    saver2 = get_checkpointer("persist-ws", db_path=test_db, force_new=True)
    loaded = saver2.get(config)
    assert loaded is not None
    assert loaded["channel_values"]["messages"] == ["hello"]
    assert loaded["channel_values"]["turn_count"] == 1

    close_checkpointer("persist-ws")


def test_close_all_checkpointers(tmp_path):
    get_checkpointer("ws-a", db_path=tmp_path / "a.db", force_new=True)
    get_checkpointer("ws-b", db_path=tmp_path / "b.db", force_new=True)

    assert is_checkpointer_active("ws-a")
    assert is_checkpointer_active("ws-b")

    close_all_checkpointers()

    assert not is_checkpointer_active("ws-a")
    assert not is_checkpointer_active("ws-b")
