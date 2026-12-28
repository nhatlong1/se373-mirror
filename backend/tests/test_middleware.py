"""Unit tests for Request-ID correlation and HTTP logging middleware."""

import inspect
import io
import json
import logging
import uuid
from types import SimpleNamespace
from typing import Annotated, Any
from unittest.mock import patch

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from starlette.middleware.base import BaseHTTPMiddleware
from widget_auth_helper import widget_session_headers

from api.deps import require_widget_session
from api.v1.endpoints import chat as chat_ep
from api.v1.endpoints import notifications as notifications_ep
from core.exceptions import register_exception_handlers
from core.logging import request_id_var, setup_logging, workspace_id_var
from core.middleware import (
    HEADER_REQUEST_ID,
    HEADER_WORKSPACE_ID,
    AccessLogMiddleware,
    RequestIDMiddleware,
)
from core.rate_limit import (
    HEADER_RATELIMIT_LIMIT,
    HEADER_RATELIMIT_REMAINING,
    HEADER_RETRY_AFTER,
    RateLimitMiddleware,
    SlidingWindowRateLimiter,
)
from services.widget_security import WidgetSessionClaims


def create_test_app() -> FastAPI:
    """Create a test FastAPI instance with middleware attached."""
    app = FastAPI()
    app.add_middleware(AccessLogMiddleware)
    app.add_middleware(RequestIDMiddleware)

    @app.get("/test")
    def test_endpoint():
        return {"status": "ok"}

    return app


@pytest.fixture
def capture_json_logs():
    """Configure root stdlib logging with JsonFormatter writing to an in-memory buffer."""
    root = logging.getLogger()
    orig_level = root.level
    orig_handlers = list(root.handlers)
    tracked_names = ("uvicorn", "uvicorn.error", "uvicorn.access", "httpx", "httpcore", "urllib3", "qdrant_client")
    orig_levels = {name: logging.getLogger(name).level for name in tracked_names}
    uvicorn_names = ("uvicorn", "uvicorn.error", "uvicorn.access")
    orig_uvicorn_propagate = {name: logging.getLogger(name).propagate for name in uvicorn_names}
    orig_uvicorn_handlers = {name: list(logging.getLogger(name).handlers) for name in uvicorn_names}

    buf = io.StringIO()
    with patch("sys.stdout", buf):
        setup_logging(level="INFO", log_format="json")
        try:
            yield buf
        finally:
            root.setLevel(orig_level)
            root.handlers.clear()
            for h in orig_handlers:
                root.addHandler(h)
            for name, lvl in orig_levels.items():
                logging.getLogger(name).setLevel(lvl)
            for name in uvicorn_names:
                uv_logger = logging.getLogger(name)
                uv_logger.propagate = orig_uvicorn_propagate[name]
                uv_logger.handlers.clear()
                for h in orig_uvicorn_handlers[name]:
                    uv_logger.addHandler(h)


def _parse_json_lines(buf: io.StringIO) -> list[dict[str, Any]]:
    return [json.loads(line) for line in buf.getvalue().splitlines() if line.strip()]


def test_custom_http_middlewares_are_pure_asgi():
    """Verify RequestIDMiddleware, AccessLogMiddleware, and RateLimitMiddleware do not inherit BaseHTTPMiddleware."""
    for middleware_cls in (RequestIDMiddleware, AccessLogMiddleware, RateLimitMiddleware):
        assert not issubclass(middleware_cls, BaseHTTPMiddleware)
        assert inspect.iscoroutinefunction(middleware_cls.__call__)


def test_request_id_generated_when_missing():
    """Verify that a UUID4 request ID is generated and returned in headers."""
    client = TestClient(create_test_app())
    response = client.get("/test")
    assert response.status_code == 200
    assert HEADER_REQUEST_ID in response.headers
    req_id = response.headers[HEADER_REQUEST_ID]
    # Check valid UUID
    parsed = uuid.UUID(req_id)
    assert str(parsed) == req_id


def test_request_id_preserved_when_provided():
    """Verify that a client-provided X-Request-ID is preserved and propagated."""
    client = TestClient(create_test_app())
    custom_id = "client-trace-12345"
    response = client.get("/test", headers={HEADER_REQUEST_ID: custom_id})
    assert response.status_code == 200
    assert response.headers.get(HEADER_REQUEST_ID) == custom_id


def test_request_id_regenerated_when_unsafe():
    """Verify that an unsafe/malformed X-Request-ID is discarded and replaced with UUID4."""
    client = TestClient(create_test_app())
    unsafe_id = "bad\r\nheader: injection; <script>"
    response = client.get("/test", headers={HEADER_REQUEST_ID: unsafe_id})
    assert response.status_code == 200
    assert HEADER_REQUEST_ID in response.headers
    generated_id = response.headers[HEADER_REQUEST_ID]
    assert generated_id != unsafe_id
    parsed = uuid.UUID(generated_id)
    assert str(parsed) == generated_id


def test_unhandled_500_preserves_request_id_workspace_id_and_response_header(capture_json_logs: io.StringIO):
    """Unhandled 500 emits correlated JSON error and access logs, returns X-Request-ID, and resets contextvars."""
    app = FastAPI()
    limiter = SlidingWindowRateLimiter(window_seconds=60, default_limit=100)
    app.add_middleware(RateLimitMiddleware, limiter=limiter)
    app.add_middleware(AccessLogMiddleware)
    app.add_middleware(RequestIDMiddleware)
    register_exception_handlers(app)

    @app.get("/boom")
    def boom():
        raise RuntimeError("database connection lost")

    client = TestClient(app, raise_server_exceptions=False)
    response = client.get(
        "/boom",
        headers={
            HEADER_REQUEST_ID: "req-500-header-01",
            HEADER_WORKSPACE_ID: "moc-mien-florist",
        },
    )

    assert response.status_code == 500
    assert response.headers.get(HEADER_REQUEST_ID) == "req-500-header-01"
    assert response.json()["error"]["status"] == 500
    assert request_id_var.get() is None
    assert workspace_id_var.get() is None

    records = _parse_json_lines(capture_json_logs)
    error_logs = [r for r in records if r["logger"] == "core.exceptions" and r["level"] == "ERROR"]
    assert len(error_logs) == 1
    assert error_logs[0]["request_id"] == "req-500-header-01"
    assert error_logs[0]["workspace_id"] == "moc-mien-florist"
    assert "RuntimeError: database connection lost" in error_logs[0]["exception"]

    access_logs = [r for r in records if r["logger"] == "core.middleware"]
    assert len(access_logs) == 1
    assert access_logs[0]["request_id"] == "req-500-header-01"
    assert access_logs[0]["workspace_id"] == "moc-mien-florist"
    assert "GET /boom -> 500" in access_logs[0]["message"]


def test_unhandled_500_on_widget_route_logs_verified_workspace_id(capture_json_logs: io.StringIO):
    """Unhandled 500 on a widget-authenticated route without X-Workspace-ID logs request_id and widget workspace_id."""
    app = FastAPI()
    limiter = SlidingWindowRateLimiter(window_seconds=60, default_limit=100)
    app.add_middleware(RateLimitMiddleware, limiter=limiter)
    app.add_middleware(AccessLogMiddleware)
    app.add_middleware(RequestIDMiddleware)
    register_exception_handlers(app)

    @app.get("/widget-boom")
    def widget_boom(
        _widget_session: Annotated[WidgetSessionClaims, Depends(require_widget_session)],
    ):
        raise RuntimeError("widget backend exploded")

    headers = {
        **widget_session_headers("moc-mien-florist", "sess-widget-boom-1"),
        HEADER_REQUEST_ID: "req-widget-500-01",
    }
    client = TestClient(app, raise_server_exceptions=False)
    response = client.get("/widget-boom", headers=headers)

    assert response.status_code == 500
    assert response.headers.get(HEADER_REQUEST_ID) == "req-widget-500-01"
    assert request_id_var.get() is None
    assert workspace_id_var.get() is None

    records = _parse_json_lines(capture_json_logs)
    error_logs = [r for r in records if r["logger"] == "core.exceptions" and r["level"] == "ERROR"]
    assert len(error_logs) == 1
    assert error_logs[0]["request_id"] == "req-widget-500-01"
    assert error_logs[0]["workspace_id"] == "moc-mien-florist"

    access_logs = [r for r in records if r["logger"] == "core.middleware"]
    assert len(access_logs) == 1
    assert access_logs[0]["request_id"] == "req-widget-500-01"
    assert access_logs[0]["workspace_id"] == "moc-mien-florist"
    assert "GET /widget-boom -> 500" in access_logs[0]["message"]


def test_widget_sync_and_async_routes_emit_verified_workspace_id_in_access_logs(
    capture_json_logs: io.StringIO,
    monkeypatch: pytest.MonkeyPatch,
):
    """Sync and async widget routes emit AccessLogMiddleware JSON logs with verified workspace_id without header."""
    app = FastAPI()
    limiter = SlidingWindowRateLimiter(window_seconds=60, chat_limit=50, default_limit=100)
    app.add_middleware(RateLimitMiddleware, limiter=limiter)
    app.add_middleware(AccessLogMiddleware)
    app.add_middleware(RequestIDMiddleware)
    register_exception_handlers(app)
    app.include_router(chat_ep.router, prefix="/api/v1")
    app.include_router(notifications_ep.router, prefix="/api/v1")

    class _FakeOrch:
        def handle(
            self,
            message: str,
            session_id: str,
            run_id: str | None = None,
            on_status: Any = None,
            on_part: Any = None,
        ) -> Any:
            return SimpleNamespace(
                reply="Xin chào quý khách.",
                run_id=run_id or "run-widget-test",
                handler="fast_reply",
                intent={"primary_intent": "greeting"},
                review_status=None,
                review_id=None,
                tool_calls_count=0,
                is_resumed=False,
                citations=[],
                awaiting_confirmation=False,
                confirmation_actions=[],
            )

    monkeypatch.setattr(chat_ep, "get_orchestrator", lambda _ws: _FakeOrch())
    fake_ticket_svc = SimpleNamespace(notifier=SimpleNamespace(fetch_pending=lambda _ws, _sid: []))
    monkeypatch.setattr(notifications_ep, "default_ticket_service", lambda: fake_ticket_svc)

    base_headers = widget_session_headers("moc-mien-florist", "sess-access-log-1")
    client = TestClient(app)

    # 1. Synchronous threadpool route: POST /api/v1/chat/message
    msg_resp = client.post(
        "/api/v1/chat/message",
        json={"workspace_id": "moc-mien-florist", "session_id": "sess-access-log-1", "message": "Xin chào"},
        headers={**base_headers, HEADER_REQUEST_ID: "req-widget-sync-chat"},
    )
    assert msg_resp.status_code == 200
    assert msg_resp.headers.get(HEADER_REQUEST_ID) == "req-widget-sync-chat"
    assert request_id_var.get() is None
    assert workspace_id_var.get() is None

    # 2. Synchronous threadpool route: GET /api/v1/chat/notifications
    notif_resp = client.get(
        "/api/v1/chat/notifications",
        headers={**base_headers, HEADER_REQUEST_ID: "req-widget-sync-notif"},
    )
    assert notif_resp.status_code == 200
    assert notif_resp.headers.get(HEADER_REQUEST_ID) == "req-widget-sync-notif"
    assert request_id_var.get() is None
    assert workspace_id_var.get() is None

    # 3. Asynchronous SSE route: POST /api/v1/chat/message/stream
    stream_resp = client.post(
        "/api/v1/chat/message/stream",
        json={"workspace_id": "moc-mien-florist", "session_id": "sess-access-log-1", "message": "Xin chào"},
        headers={**base_headers, HEADER_REQUEST_ID: "req-widget-async-stream"},
    )
    assert stream_resp.status_code == 200
    assert stream_resp.headers.get(HEADER_REQUEST_ID) == "req-widget-async-stream"
    assert "event: done" in stream_resp.text
    assert request_id_var.get() is None
    assert workspace_id_var.get() is None

    records = _parse_json_lines(capture_json_logs)
    access_by_req = {r["request_id"]: r for r in records if r["logger"] == "core.middleware"}
    for req_id, expected_path in (
        ("req-widget-sync-chat", "POST /api/v1/chat/message -> 200"),
        ("req-widget-sync-notif", "GET /api/v1/chat/notifications -> 200"),
        ("req-widget-async-stream", "POST /api/v1/chat/message/stream -> 200"),
    ):
        assert req_id in access_by_req
        assert access_by_req[req_id]["workspace_id"] == "moc-mien-florist"
        assert expected_path in access_by_req[req_id]["message"]


def test_rate_limit_429_preserves_request_id_headers_and_access_log(capture_json_logs: io.StringIO):
    """RateLimitMiddleware 429 responses include X-Request-ID, rate headers, RFC 9457 body, and access log."""
    app = FastAPI()
    limiter = SlidingWindowRateLimiter(window_seconds=60, default_limit=1)
    app.add_middleware(RateLimitMiddleware, limiter=limiter)
    app.add_middleware(AccessLogMiddleware)
    app.add_middleware(RequestIDMiddleware)

    @app.get("/limited")
    def limited():
        return {"ok": True}

    client = TestClient(app)
    r1 = client.get(
        "/limited",
        headers={HEADER_REQUEST_ID: "req-rl-1", HEADER_WORKSPACE_ID: "moc-mien-florist"},
    )
    r2 = client.get(
        "/limited",
        headers={HEADER_REQUEST_ID: "req-rl-2", HEADER_WORKSPACE_ID: "moc-mien-florist"},
    )

    assert r1.status_code == 200
    assert r1.headers[HEADER_REQUEST_ID] == "req-rl-1"
    assert r1.headers[HEADER_RATELIMIT_LIMIT] == "1"
    assert r1.headers[HEADER_RATELIMIT_REMAINING] == "0"

    assert r2.status_code == 429
    assert r2.headers[HEADER_REQUEST_ID] == "req-rl-2"
    assert int(r2.headers[HEADER_RETRY_AFTER]) >= 1
    assert r2.json()["error"]["status"] == 429
    assert request_id_var.get() is None
    assert workspace_id_var.get() is None

    records = _parse_json_lines(capture_json_logs)
    access_by_req = {r["request_id"]: r for r in records if r["logger"] == "core.middleware"}
    assert access_by_req["req-rl-2"]["workspace_id"] == "moc-mien-florist"
    assert "GET /limited -> 429" in access_by_req["req-rl-2"]["message"]


def test_access_log_downgrades_healthy_readiness_to_debug_and_keeps_503_at_info(caplog: pytest.LogCaptureFixture):
    """GET /health/ready logs at DEBUG for HTTP 200 and at INFO for HTTP 503."""
    from api.v1.endpoints.health import router as health_router

    app = FastAPI()
    app.add_middleware(AccessLogMiddleware)
    app.add_middleware(RequestIDMiddleware)
    app.include_router(health_router)
    client = TestClient(app)

    with caplog.at_level(logging.DEBUG, logger="core.middleware"):
        ok_resp = client.get("/health/ready")
        assert ok_resp.status_code == 200
        assert HEADER_REQUEST_ID in ok_resp.headers

        app.state.shutting_down = True
        unhealthy_resp = client.get("/health/ready")
        assert unhealthy_resp.status_code == 503
        assert HEADER_REQUEST_ID in unhealthy_resp.headers

    middleware_records = [r for r in caplog.records if r.name == "core.middleware"]
    ok_logs = [r for r in middleware_records if "GET /health/ready -> 200" in r.getMessage()]
    err_logs = [r for r in middleware_records if "GET /health/ready -> 503" in r.getMessage()]
    assert len(ok_logs) == 1
    assert ok_logs[0].levelno == logging.DEBUG
    assert len(err_logs) == 1
    assert err_logs[0].levelno == logging.INFO
