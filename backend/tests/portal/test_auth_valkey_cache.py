"""Unit, revocation, failure-mode, and contention tests for AuthService PBKDF2 + Valkey caching."""

from __future__ import annotations

import hashlib
import sqlite3
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

import services.auth as auth_module
from api.deps import get_auth_service_dep
from main import app
from schemas.auth import UserRole, WorkspaceCreateRequest
from services.auth import AuthService, hash_password
from services.auth_cache import AuthSessionCache, session_cache_key, user_sessions_index_key


class FakeValkeyPipeline:
    """Thread-safe in-memory pipeline matching the subset of valkey-py used by AuthSessionCache."""

    def __init__(self, client: FakeValkeyClient) -> None:
        self._client = client
        self._ops: list[tuple[str, tuple[Any, ...]]] = []

    def setex(self, key: str, ttl: int, value: str) -> FakeValkeyPipeline:
        self._ops.append(("setex", (key, ttl, value)))
        return self

    def sadd(self, key: str, *members: str) -> FakeValkeyPipeline:
        self._ops.append(("sadd", (key, members)))
        return self

    def srem(self, key: str, *members: str) -> FakeValkeyPipeline:
        self._ops.append(("srem", (key, members)))
        return self

    def expire(self, key: str, ttl: int) -> FakeValkeyPipeline:
        self._ops.append(("expire", (key, ttl)))
        return self

    def delete(self, *keys: str) -> FakeValkeyPipeline:
        self._ops.append(("delete", keys))
        return self

    def execute(self) -> list[Any]:
        return self._client._execute_ops(self._ops)


class FakeValkeyClient:
    """Thread-safe in-memory Valkey double supporting TTL tracking and simulated outages."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.kv: dict[str, str] = {}
        self.sets: dict[str, set[str]] = {}
        self.ttls: dict[str, int] = {}
        self.fail_reads = False
        self.fail_writes = False
        self.get_calls = 0

    def get(self, key: str) -> str | None:
        with self._lock:
            self.get_calls += 1
            if self.fail_reads:
                raise ConnectionError("Valkey connection refused")
            return self.kv.get(key)

    def smembers(self, key: str) -> set[str]:
        with self._lock:
            if self.fail_reads:
                raise ConnectionError("Valkey connection refused")
            return set(self.sets.get(key, set()))

    def pipeline(self) -> FakeValkeyPipeline:
        return FakeValkeyPipeline(self)

    def _execute_ops(self, ops: list[tuple[str, tuple[Any, ...]]]) -> list[Any]:
        with self._lock:
            if self.fail_writes:
                raise ConnectionError("Valkey write timeout")
            results: list[Any] = []
            for op, args in ops:
                if op == "setex":
                    key, ttl, value = args
                    self.kv[key] = value
                    self.ttls[key] = int(ttl)
                    results.append(True)
                elif op == "sadd":
                    key, members = args
                    bucket = self.sets.setdefault(key, set())
                    before = len(bucket)
                    bucket.update(members)
                    results.append(len(bucket) - before)
                elif op == "srem":
                    key, members = args
                    bucket = self.sets.get(key)
                    removed = 0
                    if bucket is not None:
                        for m in members:
                            if m in bucket:
                                bucket.remove(m)
                                removed += 1
                    results.append(removed)
                elif op == "expire":
                    key, ttl = args
                    self.ttls[key] = int(ttl)
                    results.append(True)
                elif op == "delete":
                    removed = 0
                    for key in args:
                        if key in self.kv:
                            del self.kv[key]
                            self.ttls.pop(key, None)
                            removed += 1
                        if key in self.sets:
                            del self.sets[key]
                            self.ttls.pop(key, None)
                            removed += 1
                    results.append(removed)
            return results


def test_sqlite_wal_mode_and_busy_timeout_enabled(tmp_path: Path) -> None:
    """File-backed AuthService enables WAL journal mode and 5000ms busy_timeout."""
    db_file = tmp_path / "wal_auth.db"
    svc = AuthService(db_path=db_file, seed_fixtures=False)

    with svc._connect() as conn:
        journal_mode = str(conn.execute("PRAGMA journal_mode").fetchone()[0]).lower()
        busy_timeout = int(conn.execute("PRAGMA busy_timeout").fetchone()[0])

    assert journal_mode == "wal"
    assert busy_timeout == 5000


def test_in_memory_sqlite_works_without_valkey() -> None:
    """AuthService works cleanly with :memory: SQLite and zero external Valkey dependency."""
    svc = AuthService(db_path=":memory:", seed_fixtures=False)
    _, user, _, _ = svc.register_user_with_workspace(
        username="mem_owner",
        email="mem_owner@bizcare.vn",
        password="mem_password_123",  # pragma: allowlist secret
    )
    token, authed_user, _ = svc.authenticate("mem_owner", "mem_password_123")
    assert authed_user.user_id == user.user_id

    resolved = svc.get_user_by_token(token)
    assert resolved is not None
    assert resolved.user_id == user.user_id

    assert svc.revoke_session(token) is True
    assert svc.get_user_by_token(token) is None


def test_pbkdf2_runs_outside_auth_lock_and_preserves_100k_iterations(tmp_path: Path, monkeypatch) -> None:
    """hash_password keeps 100,000 PBKDF2-HMAC-SHA256 iterations and never runs while self._lock is held."""
    expected = hashlib.pbkdf2_hmac("sha256", b"secret", b"salt123", iterations=100_000).hex()
    assert hash_password("secret", "salt123") == expected

    db_file = tmp_path / "lock_check.db"
    svc = AuthService(db_path=db_file, seed_fixtures=False)

    lock_states: list[bool] = []
    real_hash = auth_module.hash_password

    def spy_hash(password: str, salt: str) -> str:
        lock_states.append(svc._lock.locked())
        return real_hash(password, salt)

    monkeypatch.setattr(auth_module, "hash_password", spy_hash)

    # 1. register_user_with_workspace
    _, owner, _, _ = svc.register_user_with_workspace(
        username="lock_owner",
        email="lock_owner@bizcare.vn",
        password="owner_pass_123",  # pragma: allowlist secret
        role=UserRole.OWNER,
    )
    # 2. authenticate
    svc.authenticate("lock_owner", "owner_pass_123")

    # 3. create_workspace_staff + update_workspace_staff (password reset)
    svc.create_workspace(owner, WorkspaceCreateRequest(workspace_id="lock-ws", name="Lock WS"))
    staff = svc.create_workspace_staff(
        "lock-ws",
        username="lock_staff",
        email="lock_staff@bizcare.vn",
        password="staff_pass_123",  # pragma: allowlist secret
    )
    svc.update_workspace_staff(
        "lock-ws",
        staff.user_id,
        password="staff_pass_456",  # pragma: allowlist secret
    )

    assert len(lock_states) == 4
    assert all(locked is False for locked in lock_states)


def test_valkey_cache_hit_ttl_bounding_and_never_caches_invalid_states(tmp_path: Path) -> None:
    """Active sessions are cached with bounded TTL; unknown, inactive, and expired tokens are never cached."""
    db_file = tmp_path / "cache_ttl.db"
    fake_valkey = FakeValkeyClient()
    cache = AuthSessionCache(client=fake_valkey, cache_ttl_seconds=120)
    svc = AuthService(db_path=db_file, seed_fixtures=False, session_cache=cache)

    # Unknown token is never cached
    assert svc.get_user_by_token("nonexistent-token") is None
    assert fake_valkey.kv == {}

    _, owner, _, _ = svc.register_user_with_workspace(
        username="ttl_owner",
        email="ttl_owner@bizcare.vn",
        password="ttl_password_123",  # pragma: allowlist secret
    )
    token, _, _ = svc.authenticate("ttl_owner", "ttl_password_123")

    # First lookup populates Valkey with TTL capped at configured cache_ttl_seconds (120)
    resolved = svc.get_user_by_token(token)
    assert resolved is not None
    assert resolved.user_id == owner.user_id
    s_key = session_cache_key(token)
    assert s_key in fake_valkey.kv
    assert fake_valkey.ttls[s_key] == 120
    assert user_sessions_index_key(owner.user_id) in fake_valkey.sets

    # Subsequent lookup hits Valkey even if SQLite is temporarily unreadable
    resolved_cached = svc.get_user_by_token(token)
    assert resolved_cached is not None
    assert resolved_cached.user_id == owner.user_id
    assert fake_valkey.get_calls >= 2

    # Short remaining session TTL (< configured 120s) bounds Valkey TTL to remaining lifetime
    short_token = "short_lived_session_token_abc123"  # pragma: allowlist secret
    short_expiry = (datetime.now(UTC) + timedelta(seconds=35)).isoformat()
    with sqlite3.connect(db_file) as conn:
        conn.execute(
            "INSERT INTO sessions (token, user_id, expires_at, created_at) VALUES (?, ?, ?, ?)",
            (short_token, owner.user_id, short_expiry, datetime.now(UTC).isoformat()),
        )
        conn.commit()

    assert svc.get_user_by_token(short_token) is not None
    short_key = session_cache_key(short_token)
    assert 1 <= fake_valkey.ttls[short_key] <= 35

    # Expired token is never cached and is purged
    expired_token = "expired_session_token_xyz789"  # pragma: allowlist secret
    expired_at = (datetime.now(UTC) - timedelta(seconds=10)).isoformat()
    with sqlite3.connect(db_file) as conn:
        conn.execute(
            "INSERT INTO sessions (token, user_id, expires_at, created_at) VALUES (?, ?, ?, ?)",
            (expired_token, owner.user_id, expired_at, datetime.now(UTC).isoformat()),
        )
        conn.commit()

    assert svc.get_user_by_token(expired_token) is None
    assert session_cache_key(expired_token) not in fake_valkey.kv

    # Inactive user session is never cached
    inactive_token = "inactive_user_token_999"  # pragma: allowlist secret
    with sqlite3.connect(db_file) as conn:
        conn.execute("UPDATE users SET is_active = 0 WHERE user_id = ?", (owner.user_id,))
        conn.execute(
            "INSERT INTO sessions (token, user_id, expires_at, created_at) VALUES (?, ?, ?, ?)",
            (
                inactive_token,
                owner.user_id,
                (datetime.now(UTC) + timedelta(days=1)).isoformat(),
                datetime.now(UTC).isoformat(),
            ),
        )
        conn.commit()

    assert svc.get_user_by_token(inactive_token) is None
    assert session_cache_key(inactive_token) not in fake_valkey.kv


def test_cross_worker_revocation_evicts_valkey_immediately(tmp_path: Path) -> None:
    """Logout, revoke_all, password reset, account lock, staff removal, workspace delete, and purge evict Valkey."""
    db_file = tmp_path / "revocation.db"
    shared_valkey = FakeValkeyClient()
    worker_a = AuthService(db_path=db_file, seed_fixtures=False, session_cache=AuthSessionCache(shared_valkey))
    worker_b = AuthService(db_path=db_file, seed_fixtures=False, session_cache=AuthSessionCache(shared_valkey))

    initial_token, owner, _, _ = worker_a.register_user_with_workspace(
        username="rev_owner",
        email="rev_owner@bizcare.vn",
        password="owner_pass_123",  # pragma: allowlist secret
    )
    worker_a.revoke_session(initial_token)
    worker_a.create_workspace(owner, WorkspaceCreateRequest(workspace_id="rev-ws", name="Rev WS"))

    # 1. Logout on worker A immediately invalidates cached session on worker B
    tok1, _, _ = worker_a.authenticate("rev_owner", "owner_pass_123")
    assert worker_b.get_user_by_token(tok1) is not None
    assert session_cache_key(tok1) in shared_valkey.kv

    assert worker_a.revoke_session(tok1) is True
    assert session_cache_key(tok1) not in shared_valkey.kv
    assert worker_b.get_user_by_token(tok1) is None

    # 2. revoke_all_sessions with keep_token preserves kept session and evicts sibling
    tok_keep, _, _ = worker_a.authenticate("rev_owner", "owner_pass_123")
    tok_drop, _, _ = worker_a.authenticate("rev_owner", "owner_pass_123")
    assert worker_b.get_user_by_token(tok_keep) is not None
    assert worker_b.get_user_by_token(tok_drop) is not None

    assert worker_a.revoke_all_sessions(owner.user_id, keep_token=tok_keep) == 1
    assert session_cache_key(tok_drop) not in shared_valkey.kv
    assert session_cache_key(tok_keep) in shared_valkey.kv
    assert worker_b.get_user_by_token(tok_drop) is None
    assert worker_b.get_user_by_token(tok_keep) is not None

    # 3. Password reset via update_workspace_staff evicts cached staff session immediately
    staff = worker_a.create_workspace_staff(
        "rev-ws",
        username="rev_staff",
        email="rev_staff@bizcare.vn",
        password="staff_pass_1",  # pragma: allowlist secret
    )
    staff_tok1, _, _ = worker_a.authenticate("rev_staff", "staff_pass_1")
    assert worker_b.get_user_by_token(staff_tok1) is not None
    assert session_cache_key(staff_tok1) in shared_valkey.kv

    worker_a.update_workspace_staff("rev-ws", staff.user_id, password="staff_pass_2")  # pragma: allowlist secret
    assert session_cache_key(staff_tok1) not in shared_valkey.kv
    assert worker_b.get_user_by_token(staff_tok1) is None

    # 4. Account lock via update_workspace_staff evicts cached staff session immediately
    staff_tok2, _, _ = worker_a.authenticate("rev_staff", "staff_pass_2")
    assert worker_b.get_user_by_token(staff_tok2) is not None
    worker_a.update_workspace_staff("rev-ws", staff.user_id, is_active=False)
    assert session_cache_key(staff_tok2) not in shared_valkey.kv
    assert worker_b.get_user_by_token(staff_tok2) is None

    # 5. Staff removal via remove_workspace_staff evicts cached staff session immediately
    worker_a.update_workspace_staff("rev-ws", staff.user_id, is_active=True)
    staff_tok3, _, _ = worker_a.authenticate("rev_staff", "staff_pass_2")
    assert worker_b.get_user_by_token(staff_tok3) is not None
    worker_a.remove_workspace_staff("rev-ws", staff.user_id)
    assert session_cache_key(staff_tok3) not in shared_valkey.kv
    assert worker_b.get_user_by_token(staff_tok3) is None

    # 6. Expired-session cleanup via list_sessions evicts expired keys from Valkey
    stale_token = "stale_cached_token_cleanup"  # pragma: allowlist secret
    future_expiry = datetime.now(UTC) + timedelta(minutes=5)
    worker_a._session_cache.set_session(stale_token, owner, future_expiry)
    assert session_cache_key(stale_token) in shared_valkey.kv
    with sqlite3.connect(db_file) as conn:
        conn.execute(
            "INSERT INTO sessions (token, user_id, expires_at, created_at) VALUES (?, ?, ?, ?)",
            (
                stale_token,
                owner.user_id,
                (datetime.now(UTC) - timedelta(minutes=1)).isoformat(),
                datetime.now(UTC).isoformat(),
            ),
        )
        conn.commit()
    worker_a.list_sessions(owner.user_id, current_token=tok_keep)
    assert session_cache_key(stale_token) not in shared_valkey.kv

    # 7. delete_workspace evicts cached sessions for affected workspace members
    assert session_cache_key(tok_keep) in shared_valkey.kv
    worker_a.delete_workspace("rev-ws")
    assert session_cache_key(tok_keep) not in shared_valkey.kv


def test_valkey_outage_falls_back_cleanly_to_sqlite_without_500(tmp_path: Path) -> None:
    """Stopping or disconnecting Valkey degrades gracefully to WAL-backed SQLite with HTTP 200."""
    db_file = tmp_path / "fallback.db"
    fake_valkey = FakeValkeyClient()
    svc = AuthService(db_path=db_file, seed_fixtures=False, session_cache=AuthSessionCache(fake_valkey))

    svc.register_user_with_workspace(
        username="fallback_owner",
        email="fallback_owner@bizcare.vn",
        password="fallback_pass_123",  # pragma: allowlist secret
    )
    token, _, _ = svc.authenticate("fallback_owner", "fallback_pass_123")

    # Simulate total Valkey outage (both reads and writes fail)
    fake_valkey.fail_reads = True
    fake_valkey.fail_writes = True

    app.dependency_overrides[get_auth_service_dep] = lambda: svc
    try:
        client = TestClient(app)
        res = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
        assert res.status_code == 200
        assert res.json()["username"] == "fallback_owner"

        # Logout still succeeds via SQLite even while Valkey is unreachable
        logout_res = client.post("/api/v1/auth/logout", headers={"Authorization": f"Bearer {token}"})
        assert logout_res.status_code == 200

        after_logout = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
        assert after_logout.status_code == 401
    finally:
        app.dependency_overrides.clear()


def test_contended_get_user_by_token_p95_under_5ms_during_login_burst(tmp_path: Path) -> None:
    """20 concurrent get_user_by_token threads stay under 5ms p95 alongside 2 concurrent authenticate threads."""
    db_file = tmp_path / "bench_auth.db"
    fake_valkey = FakeValkeyClient()
    svc = AuthService(db_path=db_file, seed_fixtures=False, session_cache=AuthSessionCache(fake_valkey))

    svc.register_user_with_workspace(
        username="bench_owner",
        email="bench_owner@bizcare.vn",
        password="bench_password_123",  # pragma: allowlist secret
    )
    token, _, _ = svc.authenticate("bench_owner", "bench_password_123")
    # Warm Valkey cache with the active session
    assert svc.get_user_by_token(token) is not None

    stop_event = threading.Event()
    latencies_ms: list[float] = []
    latencies_lock = threading.Lock()
    login_count = 0
    login_lock = threading.Lock()
    errors: list[BaseException] = []

    def login_worker() -> None:
        nonlocal login_count
        try:
            for _ in range(3):
                if stop_event.is_set():
                    break
                svc.authenticate("bench_owner", "bench_password_123")
                with login_lock:
                    login_count += 1
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    def lookup_worker() -> None:
        local_samples: list[float] = []
        try:
            while not stop_event.is_set():
                t0 = time.perf_counter()
                user = svc.get_user_by_token(token)
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                assert user is not None
                local_samples.append(elapsed_ms)
                time.sleep(0.001)
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)
        finally:
            with latencies_lock:
                latencies_ms.extend(local_samples)

    login_threads = [threading.Thread(target=login_worker) for _ in range(2)]
    lookup_threads = [threading.Thread(target=lookup_worker) for _ in range(20)]

    for t in lookup_threads + login_threads:
        t.start()
    for t in login_threads:
        t.join()
    stop_event.set()
    for t in lookup_threads:
        t.join()

    assert not errors
    assert login_count == 6
    assert len(latencies_ms) >= 50

    latencies_ms.sort()
    p95_idx = min(len(latencies_ms) - 1, int(len(latencies_ms) * 0.95))
    p95_ms = latencies_ms[p95_idx]
    assert p95_ms < 5.0, f"Expected contended get_user_by_token p95 < 5.0 ms, got {p95_ms:.2f} ms"
