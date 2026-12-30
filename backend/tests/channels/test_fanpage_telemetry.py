"""Unit and integration tests for fanpage Graph API telemetry, header isolation, and webhook self-test correlation."""

from __future__ import annotations

import json
import logging
from contextlib import contextmanager
from typing import Any, cast

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.v1.endpoints import webhook as webhook_ep
from core.exceptions import BadRequestError
from core.logging import (
    HEADER_LANGFUSE_TRACE_ID,
    HEADER_REQUEST_ID,
    HEADER_TRACE_ID,
    HEADER_WORKSPACE_ID,
    CorrelationEnvelope,
)
from core.middleware import RequestIDMiddleware
from schemas.portal_config import FanpageUpdate
from services import fanpage

WORKSPACE_ID = "moc-mien-florist"
PAGE_ID = "100200300400"
PAGE_TOKEN = "EAA_SECRET_PAGE_TOKEN_TEST_999"  # pragma: allowlist secret
VERIFY_TOKEN = "SECRET_VERIFY_TOKEN_TEST_777"  # pragma: allowlist secret

INTERNAL_CORRELATION_HEADERS = (
    HEADER_REQUEST_ID,
    HEADER_WORKSPACE_ID,
    HEADER_TRACE_ID,
    HEADER_LANGFUSE_TRACE_ID,
)


@pytest.fixture
def isolated_fanpage_env(tmp_path, monkeypatch):
    """Isolate fanpage SQLite store, Fernet key, and webhook settings per test."""
    from cryptography.fernet import Fernet

    monkeypatch.setenv("CHANNELS_DB_PATH", str(tmp_path / "channels.db"))
    monkeypatch.setenv("PENDING_ACTION_KEY", Fernet.generate_key().decode("ascii"))
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://bizcare-test.example")
    monkeypatch.setenv("MESSENGER_VERIFY_TOKEN", VERIFY_TOKEN)
    monkeypatch.setenv("MESSENGER_APP_SECRET", "app-secret-test")  # pragma: allowlist secret
    from core.config import get_settings

    get_settings.cache_clear()
    try:
        fanpage.save(
            WORKSPACE_ID,
            FanpageUpdate(
                page_id=PAGE_ID,
                page_name="Mộc Miên Test Page",
                page_access_token=PAGE_TOKEN,
            ),
        )
        yield
    finally:
        get_settings.cache_clear()


class _FakeLangfuseRecorder:
    """In-memory Langfuse client double capturing started and updated spans."""

    def __init__(self) -> None:
        self.started: list[dict[str, Any]] = []
        self.updated: list[dict[str, Any]] = []

    def get_current_trace_id(self) -> str:
        return "0123456789abcdef0123456789abcdef"  # pragma: allowlist secret

    @contextmanager
    def start_as_current_observation(self, **kwargs: Any):
        self.started.append(kwargs)
        recorder = self

        class _Obs:
            def update(self, **upd: Any) -> None:
                recorder.updated.append(upd)

        yield _Obs()


@pytest.fixture
def langfuse_recorder(monkeypatch) -> _FakeLangfuseRecorder:
    recorder = _FakeLangfuseRecorder()
    monkeypatch.setattr("observability.langfuse_client.get_langfuse_client", lambda: recorder)
    return recorder


def test_graph_api_calls_exclude_internal_correlation_headers(isolated_fanpage_env, langfuse_recorder):
    """Meta Graph API calls in check_connection and subscribe_page must never send internal correlation headers."""
    captured_requests: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        captured_requests.append(req)
        if req.url.path.endswith("/me"):
            return httpx.Response(200, json={"id": PAGE_ID, "name": "Mộc Miên"})
        if req.url.path.endswith("/subscribed_apps") and req.method == "POST":
            return httpx.Response(200, json={"success": True})
        if req.url.path.endswith("/subscribed_apps"):
            return httpx.Response(
                200,
                json={"data": [{"id": "1", "name": "BizCare", "subscribed_fields": ["messages"]}]},
            )
        return httpx.Response(404)

    http = httpx.Client(base_url="https://graph.test/v24.0", transport=httpx.MockTransport(handler))
    try:
        with CorrelationEnvelope(
            request_id="req-graph-01",
            workspace_id=WORKSPACE_ID,
            trace_id="run-graph-01",
            langfuse_trace_id="lf-graph-01",
        ).bind():
            fanpage.subscribe_page(WORKSPACE_ID, client=http)
    finally:
        http.close()

    # 1 POST subscribe + 2 GETs in check_connection
    assert len(captured_requests) == 3
    for req in captured_requests:
        assert req.headers.get("Authorization") == f"Bearer {PAGE_TOKEN}"
        for internal_header in INTERNAL_CORRELATION_HEADERS:
            assert internal_header not in req.headers
            assert internal_header.lower() not in req.headers

    # All 3 calls produced finalized Langfuse spans with DEFAULT level and no raw token
    assert [s["name"] for s in langfuse_recorder.started] == [
        "meta_graph.POST",
        "meta_graph.GET",
        "meta_graph.GET",
    ]
    assert len(langfuse_recorder.updated) == 3
    assert all(u["level"] == "DEFAULT" for u in langfuse_recorder.updated)
    assert PAGE_TOKEN not in json.dumps({"started": langfuse_recorder.started, "updated": langfuse_recorder.updated})


def test_check_connection_logs_warning_and_finalizes_span_on_non_200_and_http_error(
    isolated_fanpage_env,
    langfuse_recorder,
    caplog,
):
    """Non-200 and httpx.HTTPError in check_connection emit structured warnings and finalized spans without secrets."""

    # Case 1: Non-200 response from Meta Graph API
    def non_200_handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            401,
            json={"error": {"message": f"Invalid token {PAGE_TOKEN}"}},
        )

    http_401 = httpx.Client(base_url="https://graph.test/v24.0", transport=httpx.MockTransport(non_200_handler))
    try:
        with caplog.at_level(logging.WARNING, logger="services.fanpage"):
            res = fanpage.check_connection(WORKSPACE_ID, client=http_401)
    finally:
        http_401.close()

    assert res.ok is False
    warning_records = [r for r in caplog.records if r.name == "services.fanpage" and r.levelno == logging.WARNING]
    assert len(warning_records) == 2
    for rec in warning_records:
        assert getattr(rec, "status_code", None) == 401
        assert getattr(rec, "error_class", None) == "HTTPStatusError"
        assert getattr(rec, "workspace_id", None) == WORKSPACE_ID
        assert isinstance(getattr(rec, "latency_ms", None), float)
        assert PAGE_TOKEN not in rec.getMessage()

    assert len(langfuse_recorder.updated) == 2
    assert all(u["level"] == "WARNING" and u["output"]["status_code"] == 401 for u in langfuse_recorder.updated)
    assert PAGE_TOKEN not in json.dumps({"started": langfuse_recorder.started, "updated": langfuse_recorder.updated})

    # Case 2: httpx.HTTPError (ReadTimeout)
    caplog.clear()
    langfuse_recorder.started.clear()
    langfuse_recorder.updated.clear()

    def timeout_handler(req: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout(f"timeout for {PAGE_TOKEN}", request=req)

    http_timeout = httpx.Client(base_url="https://graph.test/v24.0", transport=httpx.MockTransport(timeout_handler))
    try:
        with caplog.at_level(logging.WARNING, logger="services.fanpage"):
            res_err = fanpage.check_connection(WORKSPACE_ID, client=http_timeout)
    finally:
        http_timeout.close()

    assert res_err.ok is False
    timeout_warnings = [r for r in caplog.records if r.name == "services.fanpage" and r.levelno == logging.WARNING]
    assert len(timeout_warnings) == 1
    rec = timeout_warnings[0]
    assert getattr(rec, "status_code", "missing") is None
    assert getattr(rec, "error_class", None) == "ReadTimeout"
    assert getattr(rec, "workspace_id", None) == WORKSPACE_ID
    assert isinstance(getattr(rec, "latency_ms", None), float)
    assert PAGE_TOKEN not in rec.getMessage()

    assert len(langfuse_recorder.updated) == 1
    upd = langfuse_recorder.updated[0]
    assert upd["level"] == "ERROR"
    assert upd["output"]["error_class"] == "ReadTimeout"
    assert upd["output"]["status_code"] is None
    assert PAGE_TOKEN not in json.dumps({"started": langfuse_recorder.started, "updated": langfuse_recorder.updated})


def test_subscribe_page_logs_warning_and_finalizes_span_on_non_200_and_http_error(
    isolated_fanpage_env,
    langfuse_recorder,
    caplog,
):
    """Non-200 and httpx.HTTPError in subscribe_page emit structured warnings and finalized spans without secrets."""
    # Case 1: Non-200
    http_403 = httpx.Client(
        base_url="https://graph.test/v24.0",
        transport=httpx.MockTransport(
            lambda _req: httpx.Response(403, json={"error": {"message": f"Forbidden {PAGE_TOKEN}"}})
        ),
    )
    try:
        with caplog.at_level(logging.WARNING, logger="services.fanpage"), pytest.raises(BadRequestError):
            fanpage.subscribe_page(WORKSPACE_ID, client=http_403)
    finally:
        http_403.close()

    warnings_403 = [r for r in caplog.records if r.name == "services.fanpage" and r.levelno == logging.WARNING]
    assert len(warnings_403) == 1
    rec = warnings_403[0]
    assert getattr(rec, "status_code", None) == 403
    assert getattr(rec, "error_class", None) == "HTTPStatusError"
    assert getattr(rec, "workspace_id", None) == WORKSPACE_ID
    assert isinstance(getattr(rec, "latency_ms", None), float)
    assert PAGE_TOKEN not in rec.getMessage()
    assert len(langfuse_recorder.updated) == 1
    assert langfuse_recorder.updated[0]["level"] == "WARNING"
    assert langfuse_recorder.updated[0]["output"]["status_code"] == 403

    # Case 2: httpx.ConnectError
    caplog.clear()
    langfuse_recorder.started.clear()
    langfuse_recorder.updated.clear()

    def connect_fail(req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"cannot reach graph with {PAGE_TOKEN}", request=req)

    http_err = httpx.Client(base_url="https://graph.test/v24.0", transport=httpx.MockTransport(connect_fail))
    try:
        with caplog.at_level(logging.WARNING, logger="services.fanpage"), pytest.raises(BadRequestError):
            fanpage.subscribe_page(WORKSPACE_ID, client=http_err)
    finally:
        http_err.close()

    warnings_err = [r for r in caplog.records if r.name == "services.fanpage" and r.levelno == logging.WARNING]
    assert len(warnings_err) == 1
    rec = warnings_err[0]
    assert getattr(rec, "status_code", "missing") is None
    assert getattr(rec, "error_class", None) == "ConnectError"
    assert getattr(rec, "workspace_id", None) == WORKSPACE_ID
    assert isinstance(getattr(rec, "latency_ms", None), float)
    assert PAGE_TOKEN not in rec.getMessage()
    assert len(langfuse_recorder.updated) == 1
    assert langfuse_recorder.updated[0]["level"] == "ERROR"
    assert langfuse_recorder.updated[0]["output"]["error_class"] == "ConnectError"
    assert PAGE_TOKEN not in json.dumps({"started": langfuse_recorder.started, "updated": langfuse_recorder.updated})


def test_self_test_webhook_preserves_request_id_through_request_id_middleware(
    isolated_fanpage_env,
    langfuse_recorder,
):
    """self_test_webhook forwards X-Request-ID and X-Workspace-ID, and RequestIDMiddleware reuses the request ID."""
    observed_middleware_state: dict[str, Any] = {}

    app = FastAPI()

    @app.middleware("http")
    async def capture_correlation(request, call_next):
        observed_middleware_state["request_id"] = request.state.request_id
        observed_middleware_state["workspace_id"] = request.state.workspace_id
        observed_middleware_state["incoming_headers"] = dict(request.headers)
        return await call_next(request)

    app.add_middleware(RequestIDMiddleware)
    app.include_router(webhook_ep.router, prefix="/api")

    loopback_client = TestClient(app, base_url="https://bizcare-test.example")
    with CorrelationEnvelope(
        request_id="req-selftest-loop-42",
        workspace_id=WORKSPACE_ID,
        trace_id="run-selftest-42",
        langfuse_trace_id="lf-selftest-42",
    ).bind():
        result = fanpage.self_test_webhook(client=cast(Any, loopback_client))

    assert result.ok is True
    assert observed_middleware_state["request_id"] == "req-selftest-loop-42"
    assert observed_middleware_state["workspace_id"] == WORKSPACE_ID
    assert HEADER_TRACE_ID.lower() not in observed_middleware_state["incoming_headers"]
    assert HEADER_LANGFUSE_TRACE_ID.lower() not in observed_middleware_state["incoming_headers"]

    # Shared client default headers must not be mutated
    assert HEADER_REQUEST_ID not in loopback_client.headers
    assert HEADER_WORKSPACE_ID not in loopback_client.headers

    # Span finalized and verify token never leaked
    assert len(langfuse_recorder.started) == 1
    assert langfuse_recorder.started[0]["name"] == "fanpage.webhook_self_test"
    assert len(langfuse_recorder.updated) == 1
    assert langfuse_recorder.updated[0]["level"] == "DEFAULT"
    assert VERIFY_TOKEN not in json.dumps({"started": langfuse_recorder.started, "updated": langfuse_recorder.updated})


def test_self_test_webhook_logs_warning_and_finalizes_span_on_non_200_and_http_error(
    isolated_fanpage_env,
    langfuse_recorder,
    caplog,
):
    """Non-200 and httpx.HTTPError in self_test_webhook emit structured warnings and finalized spans without secrets."""
    # Case 1: Non-200 response
    http_502 = httpx.Client(transport=httpx.MockTransport(lambda _req: httpx.Response(502, text="Bad Gateway")))
    try:
        with (
            CorrelationEnvelope(request_id="req-st-502", workspace_id=WORKSPACE_ID).bind(),
            caplog.at_level(logging.WARNING, logger="services.fanpage"),
        ):
            res = fanpage.self_test_webhook(client=http_502)
    finally:
        http_502.close()

    assert res.ok is False
    warnings_502 = [r for r in caplog.records if r.name == "services.fanpage" and r.levelno == logging.WARNING]
    assert len(warnings_502) == 1
    rec = warnings_502[0]
    assert getattr(rec, "status_code", None) == 502
    assert getattr(rec, "error_class", None) == "HTTPStatusError"
    assert getattr(rec, "workspace_id", None) == WORKSPACE_ID
    assert isinstance(getattr(rec, "latency_ms", None), float)
    assert VERIFY_TOKEN not in rec.getMessage()
    assert len(langfuse_recorder.updated) == 1
    assert langfuse_recorder.updated[0]["level"] == "WARNING"
    assert langfuse_recorder.updated[0]["output"]["status_code"] == 502
    assert VERIFY_TOKEN not in json.dumps({"started": langfuse_recorder.started, "updated": langfuse_recorder.updated})

    # Case 2: httpx.ConnectTimeout
    caplog.clear()
    langfuse_recorder.started.clear()
    langfuse_recorder.updated.clear()

    def timeout_handler(req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout(f"timed out calling {req.url}", request=req)

    http_timeout = httpx.Client(transport=httpx.MockTransport(timeout_handler))
    try:
        with (
            CorrelationEnvelope(request_id="req-st-timeout", workspace_id=WORKSPACE_ID).bind(),
            caplog.at_level(logging.WARNING, logger="services.fanpage"),
        ):
            res_err = fanpage.self_test_webhook(client=http_timeout)
    finally:
        http_timeout.close()

    assert res_err.ok is False
    warnings_err = [r for r in caplog.records if r.name == "services.fanpage" and r.levelno == logging.WARNING]
    assert len(warnings_err) == 1
    rec = warnings_err[0]
    assert getattr(rec, "status_code", "missing") is None
    assert getattr(rec, "error_class", None) == "ConnectTimeout"
    assert getattr(rec, "workspace_id", None) == WORKSPACE_ID
    assert isinstance(getattr(rec, "latency_ms", None), float)
    assert VERIFY_TOKEN not in rec.getMessage()
    assert len(langfuse_recorder.updated) == 1
    assert langfuse_recorder.updated[0]["level"] == "ERROR"
    assert langfuse_recorder.updated[0]["output"]["error_class"] == "ConnectTimeout"
    assert VERIFY_TOKEN not in json.dumps({"started": langfuse_recorder.started, "updated": langfuse_recorder.updated})
