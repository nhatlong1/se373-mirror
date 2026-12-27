"""Tests for AuthService thread-local SQLite read connection reuse and session expiry indexing."""

from __future__ import annotations

import sqlite3
import threading
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest

from schemas.auth import UserRole, WorkspaceCreateRequest
from services.auth import AuthService
from services.auth_cache import AuthSessionCache


def _make_service(db_path: str) -> AuthService:
    """Create an isolated AuthService with Valkey cache disabled."""
    return AuthService(db_path=db_path, seed_fixtures=False, session_cache=AuthSessionCache(client=None))


def test_rbac_reads_reuse_single_thread_local_connection(tmp_path):
    """Repeated check_workspace_access and workspace_role calls on one thread reuse one connection."""
    db_file = tmp_path / "reuse.db"
    svc = _make_service(str(db_file))
    try:
        _, owner, _, _ = svc.register_user_with_workspace(
            username="reuse_owner",
            email="reuse_owner@bizcare.vn",
            password="secure_password_123",  # pragma: allowlist secret
            role=UserRole.OWNER,
            full_name="Reuse Owner",
        )
        svc.create_workspace(
            owner,
            WorkspaceCreateRequest(workspace_id="reuse-ws", name="Reuse WS"),
        )

        connect_calls = 0
        real_connect = sqlite3.connect

        def counting_connect(*args, **kwargs):
            nonlocal connect_calls
            connect_calls += 1
            return real_connect(*args, **kwargs)

        with patch("services.auth.sqlite3.connect", side_effect=counting_connect):
            for _ in range(10):
                assert svc.check_workspace_access(owner, "reuse-ws") is True
                assert svc.workspace_role(owner, "reuse-ws") == "owner"

        assert connect_calls == 1
        assert len(svc._read_connections) == 1

        cached_conn = next(iter(svc._read_connections))
        assert cached_conn.in_transaction is False

        # Idle read connection must not block WAL checkpoints.
        with sqlite3.connect(db_file) as check_conn:
            busy, _log, _checkpointed = check_conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
            assert busy == 0
    finally:
        svc.close()


def test_close_closes_cached_connections_and_allows_reopen(tmp_path):
    """close() closes all tracked thread-local read connections and allows fresh connections afterward."""
    db_file = tmp_path / "close_test.db"
    svc = _make_service(str(db_file))
    _, owner, _, _ = svc.register_user_with_workspace(
        username="close_owner",
        email="close_owner@bizcare.vn",
        password="secure_password_123",  # pragma: allowlist secret
        role=UserRole.OWNER,
    )
    svc.create_workspace(owner, WorkspaceCreateRequest(workspace_id="close-ws", name="Close WS"))

    assert svc.check_workspace_access(owner, "close-ws") is True
    tracked = list(svc._read_connections)
    assert len(tracked) == 1

    svc.close()
    assert len(svc._read_connections) == 0

    # Closed connection should reject further queries.
    with pytest.raises(sqlite3.ProgrammingError):
        tracked[0].execute("SELECT 1")

    # Calling close() again is idempotent.
    svc.close()

    # Subsequent reads lazily open a fresh connection.
    assert svc.check_workspace_access(owner, "close-ws") is True
    assert len(svc._read_connections) == 1
    svc.close()


def test_read_connection_discards_broken_connection_on_sqlite_error(tmp_path):
    """OperationalError or DatabaseError inside _read_connection discards the cached connection."""
    db_file = tmp_path / "error_recovery.db"
    svc = _make_service(str(db_file))
    try:
        with svc._read_connection() as first_conn:
            assert first_conn.execute("SELECT 1").fetchone()[0] == 1

        with pytest.raises(sqlite3.OperationalError):
            with svc._read_connection() as conn:
                assert conn is first_conn
                raise sqlite3.OperationalError("simulated read failure")

        assert first_conn not in svc._read_connections
        with pytest.raises(sqlite3.ProgrammingError):
            first_conn.execute("SELECT 1")

        with svc._read_connection() as second_conn:
            assert second_conn is not first_conn
            assert second_conn.execute("SELECT 1").fetchone()[0] == 1
    finally:
        svc.close()


def test_cross_thread_wal_visibility_on_staff_revocation_and_workspace_delete(tmp_path):
    """Revoking staff membership or deleting a workspace on one thread is immediately visible to another."""
    db_file = tmp_path / "visibility.db"
    svc = _make_service(str(db_file))
    try:
        _, owner, _, _ = svc.register_user_with_workspace(
            username="vis_owner",
            email="vis_owner@bizcare.vn",
            password="secure_password_123",  # pragma: allowlist secret
            role=UserRole.OWNER,
        )
        svc.create_workspace(owner, WorkspaceCreateRequest(workspace_id="vis-ws", name="Visibility WS"))
        staff = svc.create_workspace_staff(
            "vis-ws",
            username="vis_staff",
            email="vis_staff@bizcare.vn",
            password="staff_password_123",  # pragma: allowlist secret
            full_name="Visibility Staff",
        )
        _, staff_user, _ = svc.authenticate("vis_staff", "staff_password_123")  # pragma: allowlist secret

        reader_ready = threading.Event()
        staff_revoked = threading.Event()
        staff_checked_after_revoke = threading.Event()
        workspace_deleted = threading.Event()
        results: dict[str, object] = {}

        def reader_worker() -> None:
            results["staff_before"] = svc.check_workspace_access(staff_user, "vis-ws")
            results["staff_role_before"] = svc.workspace_role(staff_user, "vis-ws")
            results["owner_before"] = svc.workspace_role(owner, "vis-ws")
            conn_before = getattr(svc._read_local, "conn", None)
            reader_ready.set()

            assert staff_revoked.wait(timeout=5.0)
            results["staff_after_revoke"] = svc.check_workspace_access(staff_user, "vis-ws")
            results["staff_role_after_revoke"] = svc.workspace_role(staff_user, "vis-ws")
            results["same_conn_1"] = getattr(svc._read_local, "conn", None) is conn_before
            staff_checked_after_revoke.set()

            assert workspace_deleted.wait(timeout=5.0)
            results["owner_after_delete"] = svc.workspace_role(owner, "vis-ws")
            results["owner_access_after_delete"] = svc.check_workspace_access(owner, "vis-ws")
            results["same_conn_2"] = getattr(svc._read_local, "conn", None) is conn_before

        t = threading.Thread(target=reader_worker)
        t.start()

        assert reader_ready.wait(timeout=5.0)
        svc.remove_workspace_staff("vis-ws", staff.user_id)
        staff_revoked.set()

        assert staff_checked_after_revoke.wait(timeout=5.0)
        svc.delete_workspace("vis-ws")
        workspace_deleted.set()

        t.join(timeout=5.0)
        assert not t.is_alive()

        assert results["staff_before"] is True
        assert results["staff_role_before"] == "staff"
        assert results["owner_before"] == "owner"
        assert results["staff_after_revoke"] is False
        assert results["staff_role_after_revoke"] is None
        assert results["owner_after_delete"] is None
        assert results["owner_access_after_delete"] is False
        assert results["same_conn_1"] is True
        assert results["same_conn_2"] is True
    finally:
        svc.close()


def test_sessions_expires_at_index_and_delete_returning_query_plan(tmp_path):
    """AUTH_SCHEMA creates idx_sessions_expires_at and purge uses indexed DELETE ... RETURNING."""
    db_file = tmp_path / "index_plan.db"
    svc = _make_service(str(db_file))
    try:
        initial_token, owner, _, _ = svc.register_user_with_workspace(
            username="idx_owner",
            email="idx_owner@bizcare.vn",
            password="secure_password_123",  # pragma: allowlist secret
            role=UserRole.OWNER,
        )
        svc.revoke_session(initial_token)

        now = datetime.now(UTC)
        past = (now - timedelta(hours=2)).isoformat()
        future = (now + timedelta(days=7)).isoformat()
        created = (now - timedelta(days=1)).isoformat()

        with sqlite3.connect(db_file) as conn:
            indexes = {
                row[0]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'index' AND tbl_name = 'sessions'"
                ).fetchall()
            }
            assert "idx_sessions_expires_at" in indexes

            plan_rows = conn.execute(
                "EXPLAIN QUERY PLAN DELETE FROM sessions WHERE expires_at < ? RETURNING token, user_id",
                (now.isoformat(),),
            ).fetchall()
            plan_details = [str(row[-1]) for row in plan_rows]
            assert any("SEARCH sessions USING" in d and "INDEX idx_sessions_expires_at" in d for d in plan_details), (
                plan_details
            )
            assert not any("SCAN sessions" in d for d in plan_details), plan_details

            conn.executemany(
                "INSERT INTO sessions (token, user_id, expires_at, created_at) VALUES (?, ?, ?, ?)",
                [
                    ("tok_exp_1", owner.user_id, past, created),
                    ("tok_exp_2", owner.user_id, past, created),
                    ("tok_active_1", owner.user_id, future, created),
                ],
            )
            conn.commit()

        with svc._lock:
            with svc._connect() as conn:
                purged = svc._purge_expired_sessions_with_tokens(conn.cursor(), now)
                conn.commit()

        assert sorted(purged) == [
            ("tok_exp_1", owner.user_id),
            ("tok_exp_2", owner.user_id),
        ]

        remaining = svc.list_sessions(owner.user_id)
        assert len(remaining) == 1
    finally:
        svc.close()


def test_memory_database_preserves_shared_connection_and_close():
    """In-memory AuthService keeps using _memory_conn protected by _lock and closes cleanly."""
    svc = _make_service(":memory:")
    _, owner, _, _ = svc.register_user_with_workspace(
        username="mem_owner",
        email="mem_owner@bizcare.vn",
        password="secure_password_123",  # pragma: allowlist secret
        role=UserRole.OWNER,
    )
    svc.create_workspace(owner, WorkspaceCreateRequest(workspace_id="mem-ws", name="Mem WS"))

    assert svc._memory_conn is not None
    assert len(svc._read_connections) == 0
    assert svc.check_workspace_access(owner, "mem-ws") is True
    assert svc.workspace_role(owner, "mem-ws") == "owner"
    assert len(svc._read_connections) == 0

    svc.close()
    assert svc._memory_conn is None
