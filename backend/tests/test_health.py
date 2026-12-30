"""Unit tests for the /health and /health/ready probe endpoints."""

from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.v1.endpoints.health import router as health_router
from core.middleware import HEADER_REQUEST_ID, RequestIDMiddleware
from observability.langfuse_client import (
    record_langfuse_error,
    reset_langfuse_client,
    set_langfuse_auth_verified,
)


def test_health_endpoint():
    """Verify /health returns 200 with status ok and version."""
    app = FastAPI()
    app.add_middleware(RequestIDMiddleware)
    app.include_router(health_router)

    client = TestClient(app)
    response = client.get("/health")
    assert response.status_code == 200
    data = response.json()
    assert set(data.keys()) == {"status", "version", "timestamp"}
    assert data["status"] == "ok"
    assert "version" in data
    assert "timestamp" in data
    assert HEADER_REQUEST_ID in response.headers


def test_readiness_endpoint_reports_telemetry_status_and_never_leaks_secrets(monkeypatch):
    """Verify /health/ready exposes sanitized Langfuse status and degrades on auth/runtime errors."""
    reset_langfuse_client()
    for key in ("LANGFUSE_ENABLED", "LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY", "LANGFUSE_HOST"):
        monkeypatch.delenv(key, raising=False)

    app = FastAPI()
    app.add_middleware(RequestIDMiddleware)
    app.include_router(health_router)
    client = TestClient(app)

    try:
        # 1. Disabled & healthy
        set_langfuse_auth_verified(False)
        resp = client.get("/health/ready")
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "ok"
        assert "version" in data
        assert "timestamp" in data
        assert data["telemetry"] == {
            "enabled": False,
            "auth_verified": False,
            "error_count": 0,
            "last_error": None,
        }

        # 2. Enabled + auth verified -> ok
        secret = "sk-lf-super-secret-value-99999"  # pragma: allowlist secret
        monkeypatch.setenv("LANGFUSE_ENABLED", "true")
        monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-lf-ready-123456")  # pragma: allowlist secret
        monkeypatch.setenv("LANGFUSE_SECRET_KEY", secret)
        set_langfuse_auth_verified(True)

        resp_ok = client.get("/health/ready")
        assert resp_ok.status_code == 200
        data_ok = resp_ok.json()
        assert data_ok["status"] == "ok"
        assert data_ok["telemetry"]["enabled"] is True
        assert data_ok["telemetry"]["auth_verified"] is True
        assert data_ok["telemetry"]["error_count"] == 0
        assert data_ok["telemetry"]["last_error"] is None

        # 3. Runtime error with secret/PII in exception message -> degraded, sanitized summary only
        record_langfuse_error(
            "observation_update",
            RuntimeError(f"Export failed with key {secret} and phone 0901234567"),
            message="Langfuse observation update failed",
        )
        resp_deg = client.get("/health/ready")
        assert resp_deg.status_code == 200
        data_deg = resp_deg.json()
        assert data_deg["status"] == "degraded"
        assert data_deg["telemetry"]["error_count"] == 1
        assert data_deg["telemetry"]["last_error"] == "observation_update: RuntimeError"
        raw_body = resp_deg.text
        assert secret not in raw_body
        assert "0901234567" not in raw_body
        assert "Traceback" not in raw_body
    finally:
        reset_langfuse_client()


def test_readiness_endpoint_exposes_sanitized_worker_stats_snapshots():
    """Verify /health/ready returns live sse_delivery_worker and messenger_queue counters."""
    from services.messenger_queue import MessengerJobQueue, set_messenger_queue
    from services.sse_delivery_worker import get_sse_delivery_worker

    reset_langfuse_client()
    set_langfuse_auth_verified(False)

    sse_worker = get_sse_delivery_worker()
    sse_worker.reset(drain=False)
    sse_worker.reset(drain=True)

    queue = MessengerJobQueue(valkey_url=None, worker_concurrency=1)
    set_messenger_queue(queue)

    app = FastAPI()
    app.add_middleware(RequestIDMiddleware)
    app.include_router(health_router)
    client = TestClient(app)

    try:
        resp = client.get("/health/ready")
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "ok"
        assert "version" in data
        assert "timestamp" in data
        assert "telemetry" in data
        assert data["sse_delivery_worker"] == {
            "enqueued": 0,
            "flushed": 0,
            "dropped": 0,
            "batches_flushed": 0,
            "errors": 0,
            "pending": 0,
            "running": False,
        }
        assert data["messenger_queue"] == {
            "mode": "in_process",
            "running": False,
            "enqueued": 0,
            "succeeded": 0,
            "retried": 0,
            "dead_lettered": 0,
            "dropped": 0,
            "pending": 0,
            "failed": 0,
        }
    finally:
        set_messenger_queue(None)
        sse_worker.reset(drain=False)
        reset_langfuse_client()


def test_readiness_recovers_after_sliding_window_expiry_and_preserves_error_count(monkeypatch):
    """Verify /health/ready returns to ok when transient errors age out while keeping lifetime error_count."""
    import observability.langfuse_client as lf_mod
    from observability.langfuse_client import set_langfuse_health_policy

    reset_langfuse_client()
    clock = [1000.0]
    monkeypatch.setattr(lf_mod.time, "monotonic", lambda: clock[0])
    monkeypatch.setenv("LANGFUSE_ENABLED", "true")
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-lf-window-123456")  # pragma: allowlist secret
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk-lf-window-654321")  # pragma: allowlist secret

    app = FastAPI()
    app.add_middleware(RequestIDMiddleware)
    app.include_router(health_router)
    client = TestClient(app)

    try:
        set_langfuse_auth_verified(True)
        set_langfuse_health_policy(error_window_seconds=300.0, recovery_success_streak=3)

        record_langfuse_error(
            "observation_update",
            RuntimeError("transient network blip"),
            message="Langfuse observation update failed",
        )
        resp_deg = client.get("/health/ready")
        assert resp_deg.status_code == 200
        assert resp_deg.json()["status"] == "degraded"
        assert resp_deg.json()["telemetry"]["error_count"] == 1

        # Still degraded before window expires
        clock[0] += 299.0
        resp_still_deg = client.get("/health/ready")
        assert resp_still_deg.status_code == 200
        assert resp_still_deg.json()["status"] == "degraded"
        assert resp_still_deg.json()["telemetry"]["error_count"] == 1

        # Recovers automatically once window expires, keeping lifetime error_count intact
        clock[0] += 1.0
        resp_ok = client.get("/health/ready")
        assert resp_ok.status_code == 200
        data_ok = resp_ok.json()
        assert data_ok["status"] == "ok"
        assert data_ok["telemetry"] == {
            "enabled": True,
            "auth_verified": True,
            "error_count": 1,
            "last_error": "observation_update: RuntimeError",
        }
    finally:
        reset_langfuse_client()


def test_readiness_recovers_after_consecutive_healthy_operations(monkeypatch):
    """Verify /health/ready recovers after the configured streak of consecutive healthy operations."""
    from observability.langfuse_client import record_langfuse_success, set_langfuse_health_policy

    reset_langfuse_client()
    monkeypatch.setenv("LANGFUSE_ENABLED", "true")
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-lf-streak-123456")  # pragma: allowlist secret
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk-lf-streak-654321")  # pragma: allowlist secret

    app = FastAPI()
    app.add_middleware(RequestIDMiddleware)
    app.include_router(health_router)
    client = TestClient(app)

    try:
        set_langfuse_auth_verified(True)
        set_langfuse_health_policy(error_window_seconds=300.0, recovery_success_streak=3)

        record_langfuse_error(
            "trace_update",
            RuntimeError("transient timeout"),
            message="Langfuse trace update failed",
        )
        assert client.get("/health/ready").json()["status"] == "degraded"

        # 2 healthy operations are below the streak threshold -> still degraded
        record_langfuse_success()
        record_langfuse_success()
        assert client.get("/health/ready").json()["status"] == "degraded"

        # A new error resets the healthy streak
        record_langfuse_error(
            "trace_update",
            RuntimeError("second blip"),
            message="Langfuse trace update failed",
        )
        assert client.get("/health/ready").json()["status"] == "degraded"

        record_langfuse_success()
        record_langfuse_success()
        assert client.get("/health/ready").json()["status"] == "degraded"

        # 3rd consecutive healthy operation clears degradation while preserving lifetime error_count
        record_langfuse_success()
        resp_ok = client.get("/health/ready")
        assert resp_ok.status_code == 200
        data_ok = resp_ok.json()
        assert data_ok["status"] == "ok"
        assert data_ok["telemetry"]["error_count"] == 2
        assert data_ok["telemetry"]["last_error"] == "trace_update: RuntimeError"
    finally:
        reset_langfuse_client()


def test_readiness_endpoint_reports_in_process_messenger_queue_failures():
    """Verify /health/ready exposes incremented messenger_queue.failed after IN_PROCESS job failures."""
    from services.messenger import EventKind, InboundEvent
    from services.messenger_queue import MessengerJobQueue, QueueMode, set_messenger_queue

    reset_langfuse_client()
    set_langfuse_auth_verified(False)

    def failing_handler(_ws: str, _event: InboundEvent, _orch_for: object) -> None:
        raise RuntimeError("in-process delivery crash")

    queue = MessengerJobQueue(
        valkey_url=None,
        worker_concurrency=1,
        webhook_handler=failing_handler,
    )
    queue.start_sync()
    set_messenger_queue(queue)

    app = FastAPI()
    app.add_middleware(RequestIDMiddleware)
    app.include_router(health_router)
    client = TestClient(app)

    try:
        assert queue.mode == QueueMode.IN_PROCESS
        event = InboundEvent("page-1", "psid-1", EventKind.TEXT, "hello", "mid-ready-fail-1")
        assert queue.enqueue_webhook_batch([("moc-mien-florist", event)]) == 1
        assert queue.wait_idle(timeout=2.0)

        resp = client.get("/health/ready")
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "ok"
        assert data["messenger_queue"]["mode"] == "in_process"
        assert data["messenger_queue"]["enqueued"] == 1
        assert data["messenger_queue"]["succeeded"] == 0
        assert data["messenger_queue"]["failed"] == 1
        assert data["messenger_queue"]["retried"] == 0
        assert data["messenger_queue"]["dead_lettered"] == 0
    finally:
        queue.stop_sync()
        set_messenger_queue(None)
        reset_langfuse_client()


def test_readiness_returns_503_on_datastore_outage_and_sanitizes_errors():
    """Verify /health/ready returns HTTP 503 with sanitized dependency diagnostics and never leaks secrets."""
    from observability.readiness import ReadinessProbeRegistry

    reset_langfuse_client()
    set_langfuse_auth_verified(False)

    secret_token = "valkey-super-secret-password-999"  # pragma: allowlist secret
    pii_phone = "0909876543"

    def _failing_qdrant() -> None:
        raise ConnectionError(f"Qdrant failed auth with api_key={secret_token} for {pii_phone}")

    def _failing_valkey() -> None:
        raise RuntimeError(f"Connection refused to valkey://default:{secret_token}@10.0.0.5:6379/0")

    registry = ReadinessProbeRegistry(cache_ttl_seconds=5.0, probe_timeout_seconds=1.0)
    registry.register("qdrant", _failing_qdrant, critical=True)
    registry.register("s3", lambda: None, critical=True)
    registry.register("sqlite", lambda: None, critical=True)
    registry.register("valkey", _failing_valkey, critical=True)

    app = FastAPI()
    app.add_middleware(RequestIDMiddleware)
    app.include_router(health_router)
    app.state.readiness_registry = registry
    client = TestClient(app)

    try:
        # Liveness /health remains HTTP 200 without invoking datastore probes
        liveness_resp = client.get("/health")
        assert liveness_resp.status_code == 200
        assert liveness_resp.json()["status"] == "ok"

        resp = client.get("/health/ready")
        assert resp.status_code == 503
        data = resp.json()
        assert data["status"] == "unhealthy"
        assert data["dependencies"]["qdrant"]["status"] == "unhealthy"
        assert data["dependencies"]["qdrant"]["error"] == "probe_failed: ConnectionError"
        assert data["dependencies"]["qdrant"]["latency_ms"] >= 0.0
        assert data["dependencies"]["s3"]["status"] == "ok"
        assert data["dependencies"]["s3"]["error"] is None
        assert data["dependencies"]["sqlite"]["status"] == "ok"
        assert data["dependencies"]["valkey"]["status"] == "unhealthy"
        assert data["dependencies"]["valkey"]["error"] == "probe_failed: RuntimeError"

        raw_body = resp.text
        assert secret_token not in raw_body
        assert pii_phone not in raw_body
        assert "10.0.0.5" not in raw_body
        assert "Traceback" not in raw_body
    finally:
        reset_langfuse_client()


def test_readiness_returns_503_when_lifespan_workers_stop():
    """Verify /health/ready returns HTTP 503 when sse_delivery_worker or messenger_queue stops after startup."""
    from services.messenger_queue import MessengerJobQueue, set_messenger_queue
    from services.sse_delivery_worker import get_sse_delivery_worker

    reset_langfuse_client()
    set_langfuse_auth_verified(False)

    sse_worker = get_sse_delivery_worker()
    sse_worker.reset(drain=False)
    queue = MessengerJobQueue(valkey_url=None, worker_concurrency=1)
    set_messenger_queue(queue)

    app = FastAPI()
    app.add_middleware(RequestIDMiddleware)
    app.include_router(health_router)
    app.state.workers_started = True
    client = TestClient(app)

    try:
        # Both workers stopped while workers_started=True -> HTTP 503 unhealthy
        resp_down = client.get("/health/ready")
        assert resp_down.status_code == 503
        data_down = resp_down.json()
        assert data_down["status"] == "unhealthy"
        assert data_down["dependencies"]["sse_delivery_worker"]["status"] == "unhealthy"
        assert data_down["dependencies"]["sse_delivery_worker"]["error"] == "worker_not_running"
        assert data_down["dependencies"]["messenger_queue"]["status"] == "unhealthy"
        assert data_down["dependencies"]["messenger_queue"]["error"] == "worker_not_running"

        # Start only sse_delivery_worker -> still 503 because messenger_queue is stopped
        sse_worker.start()
        resp_partial = client.get("/health/ready")
        assert resp_partial.status_code == 503
        data_partial = resp_partial.json()
        assert data_partial["status"] == "unhealthy"
        assert data_partial["dependencies"]["sse_delivery_worker"]["status"] == "ok"
        assert data_partial["dependencies"]["messenger_queue"]["status"] == "unhealthy"
    finally:
        sse_worker.stop()
        sse_worker.reset(drain=False)
        set_messenger_queue(None)
        reset_langfuse_client()


def test_readiness_default_probes_detect_sqlite_and_valkey_failures(tmp_path, monkeypatch):
    """Verify build_default_readiness_registry checks SQLite corruption and configured Valkey failures."""
    from unittest.mock import MagicMock, patch

    from core.config import get_settings
    from observability.readiness import build_default_readiness_registry

    reset_langfuse_client()
    set_langfuse_auth_verified(False)

    corrupted_db = tmp_path / "corrupted_auth.db"
    corrupted_db.write_bytes(b"not-a-valid-sqlite-database-header")
    monkeypatch.setenv("AUTH_DB_PATH", str(corrupted_db))
    monkeypatch.setenv("VALKEY_URL", "valkey://:secret-valkey-pass@127.0.0.1:6399/0")  # pragma: allowlist secret
    get_settings.cache_clear()

    fake_kb = MagicMock()
    settings = get_settings()
    registry = build_default_readiness_registry(settings, knowledge_service=fake_kb)
    assert set(registry.registered_names()) == {"qdrant", "s3", "sqlite", "local_trace_store", "valkey"}

    app = FastAPI()
    app.include_router(health_router)
    app.state.readiness_registry = registry
    client = TestClient(app)

    try:
        with patch("observability.readiness.valkey.Valkey.from_url", side_effect=ConnectionError("valkey down")):
            resp = client.get("/health/ready")
        assert resp.status_code == 503
        data = resp.json()
        assert data["status"] == "unhealthy"
        assert data["dependencies"]["qdrant"]["status"] == "ok"
        assert data["dependencies"]["s3"]["status"] == "ok"
        assert data["dependencies"]["sqlite"]["status"] == "unhealthy"
        assert data["dependencies"]["sqlite"]["error"] == "probe_failed: DatabaseError"
        assert data["dependencies"]["valkey"]["status"] == "unhealthy"
        assert data["dependencies"]["valkey"]["error"] == "probe_failed: ConnectionError"
        assert "secret-valkey-pass" not in resp.text
    finally:
        get_settings.cache_clear()
        reset_langfuse_client()


def test_readiness_probe_timeout_and_cache_single_flight_deduplication():
    """Verify concurrent /health/ready polls deduplicate probes within TTL and enforce per-probe timeouts."""
    import asyncio
    import threading
    import time

    from observability.readiness import ProbeResult, ReadinessProbeRegistry

    clock = [100.0]
    probe_calls = {"qdrant": 0}
    release_probe = threading.Event()

    def _slow_shared_qdrant() -> None:
        probe_calls["qdrant"] += 1
        release_probe.wait(timeout=2.0)

    def _hanging_s3() -> None:
        time.sleep(0.5)

    registry = ReadinessProbeRegistry(
        cache_ttl_seconds=5.0,
        probe_timeout_seconds=0.1,
        clock=lambda: clock[0],
    )
    registry.register("qdrant", _slow_shared_qdrant, critical=True, timeout_seconds=1.0)
    registry.register("s3", _hanging_s3, critical=True, timeout_seconds=0.08)

    async def _run_concurrent() -> list[dict[str, ProbeResult]]:
        tasks = [asyncio.create_task(registry.check_all()) for _ in range(5)]
        await asyncio.sleep(0.02)
        release_probe.set()
        return await asyncio.gather(*tasks)

    results = asyncio.run(_run_concurrent())
    assert len(results) == 5
    # Single-flight deduplication: 5 concurrent callers triggered exactly 1 underlying qdrant probe
    assert probe_calls["qdrant"] == 1
    for res in results:
        assert res["qdrant"].status == "ok"
        assert res["s3"].status == "unhealthy"
        assert res["s3"].error == "probe_timeout: TimeoutError"

    # Subsequent calls within TTL hit cache without invoking qdrant probe again
    clock[0] += 4.9
    cached_res = asyncio.run(registry.check_one("qdrant"))
    assert cached_res.status == "ok"
    assert probe_calls["qdrant"] == 1

    # Advancing past TTL triggers a fresh probe
    clock[0] += 0.2
    fresh_res = asyncio.run(registry.check_one("qdrant"))
    assert fresh_res.status == "ok"
    assert probe_calls["qdrant"] == 2


def test_langfuse_startup_failure_recovers_automatically_via_background_loop(monkeypatch):
    """Verify simulated startup Langfuse failure degrades readiness (HTTP 200) and auto-recovers once auth succeeds."""
    import threading
    from unittest.mock import AsyncMock, MagicMock, patch

    import main as main_mod
    from core.config import get_settings

    reset_langfuse_client()
    monkeypatch.setenv("LANGFUSE_ENABLED", "true")
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-lf-recover-123456")  # pragma: allowlist secret
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk-lf-recover-654321")  # pragma: allowlist secret
    monkeypatch.setenv("LANGFUSE_RECOVERY_INITIAL_BACKOFF_SECONDS", "0.02")
    monkeypatch.setenv("LANGFUSE_RECOVERY_MAX_BACKOFF_SECONDS", "0.05")
    get_settings.cache_clear()

    attempts = {"count": 0}
    allow_recovery = threading.Event()

    class _RecoveringLangfuse:
        def __init__(self, **kwargs):
            pass

        def auth_check(self) -> bool:
            attempts["count"] += 1
            if not allow_recovery.is_set():
                raise ConnectionError("Langfuse temporarily unreachable")
            return True

        def flush(self) -> None:
            return None

        def shutdown(self) -> None:
            return None

    fake_kb = MagicMock()
    fake_kb.startup = AsyncMock()
    fake_kb.close = AsyncMock()

    app = main_mod.create_app()
    app.state.knowledge_service = fake_kb

    try:
        with patch("langfuse.Langfuse", _RecoveringLangfuse):
            with TestClient(app) as client:
                # Startup auth failed -> HTTP 200 degraded with auth_verified=False
                resp_deg = client.get("/health/ready")
                assert resp_deg.status_code == 200
                data_deg = resp_deg.json()
                assert data_deg["status"] == "degraded"
                assert data_deg["telemetry"]["enabled"] is True
                assert data_deg["telemetry"]["auth_verified"] is False
                assert data_deg["telemetry"]["error_count"] >= 1

                # Allow Langfuse to become reachable; background retry loop should recover automatically
                allow_recovery.set()
                wait_ev = threading.Event()
                recovered_data = None
                for _ in range(100):
                    resp_now = client.get("/health/ready")
                    body_now = resp_now.json()
                    if body_now["status"] == "ok" and body_now["telemetry"]["auth_verified"] is True:
                        recovered_data = body_now
                        break
                    wait_ev.wait(0.02)

                assert recovered_data is not None, "Langfuse background recovery loop did not restore readiness to ok"
                assert recovered_data["status"] == "ok"
                assert recovered_data["telemetry"]["auth_verified"] is True
                assert attempts["count"] >= 2
    finally:
        get_settings.cache_clear()
        reset_langfuse_client()


def test_readiness_leader_cancellation_does_not_fail_concurrent_waiter():
    """Cancelling the leader coroutine in check_one must not fail concurrent waiters with RuntimeError."""
    import asyncio
    import threading

    from observability.readiness import ProbeResult, ReadinessProbeRegistry

    probe_started = threading.Event()
    release_probe = threading.Event()
    probe_calls = {"count": 0}

    def _slow_probe() -> None:
        probe_calls["count"] += 1
        probe_started.set()
        release_probe.wait(timeout=2.0)

    registry = ReadinessProbeRegistry(cache_ttl_seconds=5.0, probe_timeout_seconds=1.0)
    registry.register("qdrant", _slow_probe, critical=True, timeout_seconds=1.0)

    async def _run() -> ProbeResult:
        leader = asyncio.create_task(registry.check_one("qdrant"), name="leader")
        # Wait until leader has started the underlying probe
        for _ in range(100):
            if probe_started.is_set():
                break
            await asyncio.sleep(0.005)
        assert probe_started.is_set()

        waiter = asyncio.create_task(registry.check_one("qdrant"), name="waiter")
        await asyncio.sleep(0.01)

        # Cancel the leader while the waiter is still awaiting the same in-flight probe
        leader.cancel()
        try:
            await leader
        except asyncio.CancelledError:
            pass
        else:
            raise AssertionError("Expected leader coroutine to raise CancelledError")

        release_probe.set()
        return await waiter

    waiter_result = asyncio.run(_run())
    assert probe_calls["count"] == 1
    assert waiter_result.status == "ok"
    assert waiter_result.error is None


def test_probe_sqlite_checks_default_paths_when_env_vars_unset(tmp_path, monkeypatch):
    """_probe_sqlite resolves the four default SQLite paths when env vars are unset and never creates directories."""
    import pytest

    import core.config as config_mod
    from observability.readiness import SQLITE_DB_ENV_VARS, _probe_sqlite
    from services import auth as auth_mod
    from tools import ticket_store as ticket_store_mod

    for env_var in SQLITE_DB_ENV_VARS:
        monkeypatch.delenv(env_var, raising=False)

    missing_dir = tmp_path / "missing_data_dir"
    missing_chk_dir = tmp_path / "missing_checkpoints_dir"
    assert not missing_dir.exists()
    assert not missing_chk_dir.exists()

    monkeypatch.setattr(auth_mod, "DEFAULT_AUTH_DB", missing_dir / "auth.db")
    monkeypatch.setattr(ticket_store_mod, "DEFAULT_DB", missing_dir / "tickets.db")
    monkeypatch.setattr(config_mod, "DEFAULT_CHANNELS_DB", missing_dir / "channels.db")
    monkeypatch.setenv("CHECKPOINT_DIR", str(missing_chk_dir))

    with pytest.raises(FileNotFoundError):
        _probe_sqlite(timeout=1.0)

    # Probe must not create missing directories or empty DB files as a side effect
    assert not missing_dir.exists()
    assert not missing_chk_dir.exists()


def test_readiness_returns_503_during_graceful_shutdown_drain():
    """GET /health/ready returns HTTP 503 unhealthy when app.state.shutting_down is True, even during drain."""
    from unittest.mock import AsyncMock, MagicMock

    import main as main_mod
    from observability.readiness import ReadinessProbeRegistry

    reset_langfuse_client()
    set_langfuse_auth_verified(False)

    registry = ReadinessProbeRegistry(cache_ttl_seconds=5.0, probe_timeout_seconds=1.0)
    registry.register("qdrant", lambda: None, critical=True)
    registry.register("s3", lambda: None, critical=True)
    registry.register("sqlite", lambda: None, critical=True)

    app = FastAPI()
    app.add_middleware(RequestIDMiddleware)
    app.include_router(health_router)
    app.state.readiness_registry = registry
    app.state.workers_started = False
    app.state.shutting_down = True
    client = TestClient(app)

    try:
        resp = client.get("/health/ready")
        assert resp.status_code == 503
        data = resp.json()
        assert data["status"] == "unhealthy"

        # Liveness probe stays HTTP 200 ok
        liveness = client.get("/health")
        assert liveness.status_code == 200
        assert liveness.json()["status"] == "ok"

        # Lifespan sets shutting_down=False while running and True on shutdown
        fake_kb = MagicMock()
        fake_kb.startup = AsyncMock()
        fake_kb.close = AsyncMock()
        full_app = main_mod.create_app()
        full_app.state.knowledge_service = fake_kb
        full_app.state.readiness_registry = registry
        with TestClient(full_app) as full_client:
            assert full_app.state.shutting_down is False
            ok_resp = full_client.get("/health/ready")
            assert ok_resp.status_code == 200
            assert ok_resp.json()["status"] == "ok"
        assert full_app.state.shutting_down is True
    finally:
        reset_langfuse_client()


def test_get_checkpoint_base_dir_anchored_to_repo_root_from_any_cwd(tmp_path, monkeypatch):
    """get_checkpoint_base_dir resolves to REPO_ROOT/data/checkpoints regardless of working directory."""
    from core.config import REPO_ROOT
    from memory.config import get_checkpoint_base_dir

    monkeypatch.delenv("CHECKPOINT_DIR", raising=False)
    other_cwd = tmp_path / "unrelated_cwd"
    other_cwd.mkdir()
    monkeypatch.chdir(other_cwd)

    assert get_checkpoint_base_dir() == (REPO_ROOT / "data" / "checkpoints").resolve()


def test_lifespan_precreates_checkpoints_dir_for_fresh_boot_readiness(tmp_path, monkeypatch):
    """Lifespan creates missing checkpoints dir so GET /health/ready returns HTTP 200 on fresh boot."""
    from unittest.mock import AsyncMock, MagicMock

    import core.config as config_mod
    import main as main_mod
    import observability.readiness as readiness_mod
    from services import auth as auth_mod
    from tools import ticket_store as ticket_store_mod

    reset_langfuse_client()
    set_langfuse_auth_verified(False)

    for env_var in readiness_mod.SQLITE_DB_ENV_VARS:
        monkeypatch.delenv(env_var, raising=False)
    monkeypatch.delenv("VALKEY_URL", raising=False)

    data_dir = tmp_path / "data"
    data_dir.mkdir()
    fresh_chk_dir = data_dir / "checkpoints"
    assert not fresh_chk_dir.exists()

    monkeypatch.setattr(auth_mod, "DEFAULT_AUTH_DB", data_dir / "auth.db")
    monkeypatch.setattr(ticket_store_mod, "DEFAULT_DB", data_dir / "tickets.db")
    monkeypatch.setattr(config_mod, "DEFAULT_CHANNELS_DB", data_dir / "channels.db")
    monkeypatch.setenv("CHECKPOINT_DIR", str(fresh_chk_dir))
    monkeypatch.setattr(readiness_mod, "_probe_qdrant", lambda *args, **kwargs: None)
    monkeypatch.setattr(readiness_mod, "_probe_s3", lambda *args, **kwargs: None)
    monkeypatch.setattr(main_mod, "verify_langfuse_auth", lambda *args, **kwargs: False)

    fake_kb = MagicMock()
    fake_kb.startup = AsyncMock()
    fake_kb.close = AsyncMock()

    full_app = main_mod.create_app()
    full_app.state.knowledge_service = fake_kb

    try:
        with TestClient(full_app) as client:
            assert fresh_chk_dir.is_dir()
            resp = client.get("/health/ready")
            assert resp.status_code == 200
            data = resp.json()
            assert data["status"] == "ok"
            assert data["dependencies"]["sqlite"]["status"] == "ok"
    finally:
        reset_langfuse_client()


def test_lifespan_handles_unwritable_checkpoints_dir_gracefully(tmp_path, monkeypatch, caplog):
    """Lifespan logs a warning on OSError so /health stays 200 while /health/ready returns 503."""
    import logging
    from unittest.mock import AsyncMock, MagicMock

    import core.config as config_mod
    import main as main_mod
    import observability.readiness as readiness_mod
    from services import auth as auth_mod
    from tools import ticket_store as ticket_store_mod

    reset_langfuse_client()
    set_langfuse_auth_verified(False)

    for env_var in readiness_mod.SQLITE_DB_ENV_VARS:
        monkeypatch.delenv(env_var, raising=False)
    monkeypatch.delenv("VALKEY_URL", raising=False)

    data_dir = tmp_path / "data"
    data_dir.mkdir()
    blocker_file = tmp_path / "not_a_directory"
    blocker_file.write_text("blocker", encoding="utf-8")
    blocked_chk_dir = blocker_file / "checkpoints"

    monkeypatch.setattr(auth_mod, "DEFAULT_AUTH_DB", data_dir / "auth.db")
    monkeypatch.setattr(ticket_store_mod, "DEFAULT_DB", data_dir / "tickets.db")
    monkeypatch.setattr(config_mod, "DEFAULT_CHANNELS_DB", data_dir / "channels.db")
    monkeypatch.setenv("CHECKPOINT_DIR", str(blocked_chk_dir))
    monkeypatch.setattr(readiness_mod, "_probe_qdrant", lambda *args, **kwargs: None)
    monkeypatch.setattr(readiness_mod, "_probe_s3", lambda *args, **kwargs: None)
    monkeypatch.setattr(main_mod, "verify_langfuse_auth", lambda *args, **kwargs: False)

    fake_kb = MagicMock()
    fake_kb.startup = AsyncMock()
    fake_kb.close = AsyncMock()

    full_app = main_mod.create_app()
    full_app.state.knowledge_service = fake_kb

    try:
        with (
            caplog.at_level(logging.WARNING, logger="main"),
            TestClient(full_app) as client,
        ):
            liveness = client.get("/health")
            assert liveness.status_code == 200
            assert liveness.json()["status"] == "ok"

            readiness = client.get("/health/ready")
            assert readiness.status_code == 503
            data = readiness.json()
            assert data["status"] == "unhealthy"
            assert data["dependencies"]["sqlite"]["status"] == "unhealthy"

        assert any("Unable to create SQLite checkpoints directory" in rec.message for rec in caplog.records)
    finally:
        reset_langfuse_client()


def test_managed_trace_writer_stats_counters_and_sanitized_errors(monkeypatch):
    """Verify ManagedTraceWriter.stats() tracks success, failure, sync, and drop paths with sanitized errors."""
    import sys
    from unittest.mock import MagicMock

    import pytest

    from observability.trace_writer import ManagedTraceWriter

    secret_val = "sk-trace-super-secret-token-777"  # pragma: allowlist secret
    pii_phone = "0912345678"

    writer = ManagedTraceWriter(max_workers=1, thread_name_prefix="test-tw-stats")
    try:
        initial = writer.stats()
        assert initial.submitted == 0
        assert initial.completed == 0
        assert initial.failed == 0
        assert initial.dropped == 0
        assert initial.pending == 0
        assert initial.last_error is None

        # 1. Async success
        assert writer.submit(lambda: "ok") is True
        assert writer.flush(timeout=2.0) is True
        after_ok = writer.stats()
        assert after_ok.submitted == 1
        assert after_ok.completed == 1
        assert after_ok.failed == 0
        assert after_ok.dropped == 0
        assert after_ok.pending == 0
        assert after_ok.last_error is None

        # 2. Async exception with secret + PII -> sanitized last_error
        def _boom_async() -> None:
            raise RuntimeError(f"disk write error token={secret_val} phone={pii_phone}")

        assert writer.submit(_boom_async) is True
        assert writer.flush(timeout=2.0) is True
        after_err = writer.stats()
        assert after_err.submitted == 2
        assert after_err.completed == 1
        assert after_err.failed == 1
        assert after_err.pending == 0
        assert after_err.last_error == "trace_write: RuntimeError"
        assert secret_val not in (after_err.last_error or "")
        assert pii_phone not in (after_err.last_error or "")

        # 3. Sync mode success and exception (updates counters before re-raising)
        writer.set_sync_mode(True)
        assert writer.stats().sync_mode is True
        assert writer.submit(lambda: "sync-ok") is True
        after_sync_ok = writer.stats()
        assert after_sync_ok.submitted == 3
        assert after_sync_ok.completed == 2
        assert after_sync_ok.failed == 1

        def _boom_sync() -> None:
            raise ValueError(f"bad payload secret={secret_val} phone={pii_phone}")

        with pytest.raises(ValueError, match="bad payload"):
            writer.submit(_boom_sync)

        after_sync_err = writer.stats()
        assert after_sync_err.submitted == 4
        assert after_sync_err.completed == 2
        assert after_sync_err.failed == 2
        assert after_sync_err.last_error == "trace_write: ValueError"

        # 4. Drop paths: sys.is_finalizing() and executor.submit RuntimeError
        writer.set_sync_mode(False)
        monkeypatch.setattr(sys, "is_finalizing", lambda: True)
        assert writer.submit(lambda: None) is False
        monkeypatch.setattr(sys, "is_finalizing", lambda: False)
        assert writer.stats().dropped == 1
        assert writer.stats().submitted == 4

        broken_executor = MagicMock()
        broken_executor.submit.side_effect = RuntimeError(f"pool shutdown secret={secret_val}")
        monkeypatch.setattr(writer, "_get_or_create_executor", lambda: broken_executor)
        assert writer.submit(lambda: None) is False
        after_drop = writer.stats()
        assert after_drop.dropped == 2
        assert after_drop.submitted == 4
        assert after_drop.last_error == "trace_write: RuntimeError"
        assert secret_val not in (after_drop.last_error or "")

        # 5. reset_stats clears cumulative counters and last_error
        writer.reset_stats()
        reset_snap = writer.stats()
        assert reset_snap.submitted == 0
        assert reset_snap.completed == 0
        assert reset_snap.failed == 0
        assert reset_snap.dropped == 0
        assert reset_snap.last_error is None
    finally:
        writer.shutdown(timeout=2.0)


def test_readiness_endpoint_degrades_on_trace_writer_errors_and_drops(monkeypatch):
    """Verify /health/ready exposes trace_writer stats and degrades (HTTP 200) on failures or drops."""
    import sys

    from observability.trace_writer import (
        flush_trace_writer,
        reset_trace_writer_stats,
        submit_trace_task,
    )

    reset_langfuse_client()
    set_langfuse_auth_verified(False)
    reset_trace_writer_stats()

    app = FastAPI()
    app.add_middleware(RequestIDMiddleware)
    app.include_router(health_router)
    client = TestClient(app)

    secret_val = "sk-tw-ready-secret-12345"  # pragma: allowlist secret
    pii_phone = "0988776655"

    try:
        # 1. Clean state -> HTTP 200 ok
        resp_ok = client.get("/health/ready")
        assert resp_ok.status_code == 200
        data_ok = resp_ok.json()
        assert data_ok["status"] == "ok"
        assert data_ok["trace_writer"] == {
            "submitted": 0,
            "completed": 0,
            "failed": 0,
            "dropped": 0,
            "pending": 0,
            "sync_mode": False,
            "last_error": None,
        }

        # 2. Background write failure -> HTTP 200 degraded (not 503), sanitized error only
        def _failing_write() -> None:
            raise OSError(f"write failed key={secret_val} phone={pii_phone}")

        assert submit_trace_task(_failing_write) is True
        assert flush_trace_writer(timeout=2.0) is True

        resp_err = client.get("/health/ready")
        assert resp_err.status_code == 200
        data_err = resp_err.json()
        assert data_err["status"] == "degraded"
        assert data_err["trace_writer"]["submitted"] == 1
        assert data_err["trace_writer"]["completed"] == 0
        assert data_err["trace_writer"]["failed"] == 1
        assert data_err["trace_writer"]["dropped"] == 0
        assert data_err["trace_writer"]["last_error"] == "trace_write: OSError"
        assert secret_val not in resp_err.text
        assert pii_phone not in resp_err.text

        # 3. Dropped task -> HTTP 200 degraded (not 503)
        reset_trace_writer_stats()
        monkeypatch.setattr(sys, "is_finalizing", lambda: True)
        assert submit_trace_task(lambda: None) is False
        monkeypatch.setattr(sys, "is_finalizing", lambda: False)

        resp_drop = client.get("/health/ready")
        assert resp_drop.status_code == 200
        data_drop = resp_drop.json()
        assert data_drop["status"] == "degraded"
        assert data_drop["trace_writer"]["dropped"] == 1
        assert data_drop["trace_writer"]["failed"] == 0
    finally:
        reset_trace_writer_stats()
        reset_langfuse_client()


def test_probe_local_trace_store_and_readiness_degradation(tmp_path, monkeypatch):
    """Verify local_trace_store probe handles missing dirs without creating them and degrades on errors without 503."""
    import sqlite3
    from unittest.mock import MagicMock

    import observability.readiness as readiness_mod
    from core.config import get_settings
    from observability.readiness import _probe_local_trace_store, build_default_readiness_registry
    from observability.trace_writer import reset_trace_writer_stats

    reset_langfuse_client()
    set_langfuse_auth_verified(False)
    reset_trace_writer_stats()

    # 1. Fresh deployment: missing nested LOCAL_TRACE_DIR checks nearest writable parent without creating folders
    fresh_trace_dir = tmp_path / "fresh" / "nested" / "traces"
    assert not fresh_trace_dir.exists()
    monkeypatch.setenv("LOCAL_TRACE_DIR", str(fresh_trace_dir))
    _probe_local_trace_store(timeout=1.0)
    assert not fresh_trace_dir.exists()
    assert not (tmp_path / "fresh").exists()

    # 2. Valid workspace trace_index.db -> ok
    ws_dir = tmp_path / "traces_ok" / "ws-alpha"
    ws_dir.mkdir(parents=True)
    valid_db = ws_dir / "trace_index.db"
    conn = sqlite3.connect(str(valid_db))
    try:
        conn.execute("CREATE TABLE trace_records (seq INTEGER PRIMARY KEY)")
        conn.commit()
    finally:
        conn.close()
    monkeypatch.setenv("LOCAL_TRACE_DIR", str(tmp_path / "traces_ok"))
    _probe_local_trace_store(timeout=1.0)

    # Prepare default registry with stubbed critical probes so only local_trace_store varies
    monkeypatch.delenv("VALKEY_URL", raising=False)
    monkeypatch.setattr(readiness_mod, "_probe_qdrant", lambda *args, **kwargs: None)
    monkeypatch.setattr(readiness_mod, "_probe_s3", lambda *args, **kwargs: None)
    monkeypatch.setattr(readiness_mod, "_probe_sqlite", lambda *args, **kwargs: None)
    get_settings.cache_clear()

    fake_kb = MagicMock()
    settings = get_settings()
    registry = build_default_readiness_registry(settings, knowledge_service=fake_kb)

    app = FastAPI()
    app.add_middleware(RequestIDMiddleware)
    app.include_router(health_router)
    app.state.readiness_registry = registry
    client = TestClient(app)

    try:
        # Healthy trace store -> HTTP 200 ok
        resp_ok = client.get("/health/ready")
        assert resp_ok.status_code == 200
        data_ok = resp_ok.json()
        assert data_ok["status"] == "ok"
        assert data_ok["dependencies"]["local_trace_store"]["status"] == "ok"
        assert data_ok["dependencies"]["local_trace_store"]["error"] is None

        # 3. Corrupted workspace trace_index.db -> HTTP 200 degraded (NOT 503)
        corrupt_ws = tmp_path / "traces_corrupt" / "ws-broken"
        corrupt_ws.mkdir(parents=True)
        (corrupt_ws / "trace_index.db").write_bytes(b"corrupted-sqlite-header")
        monkeypatch.setenv("LOCAL_TRACE_DIR", str(tmp_path / "traces_corrupt"))
        registry.clear_cache()

        resp_corrupt = client.get("/health/ready")
        assert resp_corrupt.status_code == 200
        data_corrupt = resp_corrupt.json()
        assert data_corrupt["status"] == "degraded"
        assert data_corrupt["dependencies"]["local_trace_store"]["status"] == "degraded"
        assert data_corrupt["dependencies"]["local_trace_store"]["error"] == "probe_failed: DatabaseError"

        # 4. Unreadable/unwritable LOCAL_TRACE_DIR -> HTTP 200 degraded (NOT 503)
        unreadable_dir = tmp_path / "traces_unreadable"
        unreadable_dir.mkdir()
        monkeypatch.setenv("LOCAL_TRACE_DIR", str(unreadable_dir))
        orig_access = readiness_mod.os.access
        monkeypatch.setattr(
            readiness_mod.os,
            "access",
            lambda path, mode: False if str(path) == str(unreadable_dir) else orig_access(path, mode),
        )
        registry.clear_cache()

        resp_perm = client.get("/health/ready")
        assert resp_perm.status_code == 200
        data_perm = resp_perm.json()
        assert data_perm["status"] == "degraded"
        assert data_perm["dependencies"]["local_trace_store"]["status"] == "degraded"
        assert data_perm["dependencies"]["local_trace_store"]["error"] == "probe_failed: PermissionError"
    finally:
        get_settings.cache_clear()
        reset_trace_writer_stats()
        reset_langfuse_client()
