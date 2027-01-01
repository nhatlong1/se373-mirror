"""BusinessApiClient: timeout, bounded retries, never resends a write that may have reached the server."""

import httpx
import pytest

from tools.api_client import BusinessApiClient


def client_with(handler):
    calls = []

    def recording(request):
        calls.append(request)
        return handler(request, len(calls))

    http = httpx.Client(base_url="http://mock", transport=httpx.MockTransport(recording))
    return BusinessApiClient("http://mock", http_client=http, sleep=lambda _: None), calls


def test_read_retries_server_error_then_succeeds():
    api, calls = client_with(lambda req, n: httpx.Response(500) if n < 3 else httpx.Response(200, json={"ok": 1}))
    resp = api.get("/x")
    assert resp.ok and resp.attempts == 3 and len(calls) == 3


def test_read_gives_up_after_two_retries():
    api, calls = client_with(lambda req, n: httpx.Response(503))
    resp = api.get("/x")
    assert not resp.ok and resp.unavailable
    assert len(calls) == 3  # 1 lần gọi + 2 lần retry


def test_read_retries_timeout():
    def handler(req, n):
        if n == 1:
            raise httpx.ReadTimeout("chậm", request=req)
        return httpx.Response(200, json={})

    api, calls = client_with(handler)
    assert api.get("/x").ok and len(calls) == 2


def server_error(req):
    return httpx.Response(500)


def read_timeout(req):
    raise httpx.ReadTimeout("chậm", request=req)


@pytest.mark.parametrize("failure", [server_error, read_timeout])
def test_real_write_is_not_resent_when_server_may_have_received_it(failure):
    """A real write (no dry_run) is not resent when it may have reached the server."""
    api, calls = client_with(lambda req, n: failure(req))
    resp = api.post("/consultations", {}, idempotent=False)
    assert not resp.ok and resp.unavailable
    assert len(calls) == 1


def test_write_is_retried_when_connection_never_opened():
    def handler(req, n):
        if n < 3:
            raise httpx.ConnectError("refused", request=req)
        return httpx.Response(201, json={"booking_code": "BK1"})

    api, calls = client_with(handler)
    resp = api.post("/consultations", {}, idempotent=False)
    assert resp.ok and len(calls) == 3


def test_write_is_retried_on_connect_timeout():
    """ConnectTimeout subclasses TimeoutException and must still be retried as a pre-connect error on writes."""

    def handler(req, n):
        if n < 3:
            raise httpx.ConnectTimeout("connect timed out", request=req)
        return httpx.Response(201, json={"booking_code": "BK2"})

    api, calls = client_with(handler)
    resp = api.post("/consultations", {}, idempotent=False)
    assert resp.ok and resp.attempts == 3 and len(calls) == 3

    api_fail, fail_calls = client_with(lambda req, n: (_ for _ in ()).throw(httpx.ConnectTimeout("slow", request=req)))
    resp_fail = api_fail.post("/consultations", {}, idempotent=False)
    assert not resp_fail.ok and resp_fail.unavailable
    assert resp_fail.error_code == "API_UNREACHABLE"
    assert resp_fail.message == "Không kết nối được hệ thống của doanh nghiệp."
    assert resp_fail.attempts == 3 and len(fail_calls) == 3


def test_generic_transport_error_retries_reads_but_not_writes():
    """Generic TransportError (e.g. RemoteProtocolError) retries idempotent reads, not non-idempotent writes."""

    def read_handler(req, n):
        if n == 1:
            raise httpx.RemoteProtocolError("server disconnected", request=req)
        return httpx.Response(200, json={"ok": True})

    api_read, read_calls = client_with(read_handler)
    resp_read = api_read.get("/x")
    assert resp_read.ok and resp_read.attempts == 2 and len(read_calls) == 2

    api_read_fail, read_fail_calls = client_with(
        lambda req, n: (_ for _ in ()).throw(httpx.RemoteProtocolError("disconnected", request=req))
    )
    resp_read_fail = api_read_fail.get("/x")
    assert not resp_read_fail.ok and resp_read_fail.unavailable
    assert resp_read_fail.error_code == "API_UNREACHABLE"
    assert resp_read_fail.message == "Kết nối tới hệ thống của doanh nghiệp bị gián đoạn."
    assert resp_read_fail.attempts == 3 and len(read_fail_calls) == 3

    api_write, write_calls = client_with(
        lambda req, n: (_ for _ in ()).throw(httpx.RemoteProtocolError("disconnected", request=req))
    )
    resp_write = api_write.post("/consultations", {}, idempotent=False)
    assert not resp_write.ok and resp_write.unavailable
    assert resp_write.error_code == "API_UNREACHABLE"
    assert resp_write.message == "Kết nối tới hệ thống của doanh nghiệp bị gián đoạn."
    assert resp_write.attempts == 1 and len(write_calls) == 1


@pytest.mark.asyncio
async def test_async_connect_timeout_and_generic_transport_error_semantics():
    """arequest mirrors sync retry semantics for ConnectTimeout on writes and generic TransportError on reads/writes."""
    calls: list[httpx.Request] = []

    async def connect_timeout_handler(req: httpx.Request) -> httpx.Response:
        calls.append(req)
        if len(calls) < 3:
            raise httpx.ConnectTimeout("connect timed out", request=req)
        return httpx.Response(201, json={"booking_code": "BK3"})

    async def _no_sleep(_seconds: float) -> None:
        return None

    api_ct = BusinessApiClient(
        "http://mock",
        async_http_client=httpx.AsyncClient(
            base_url="http://mock",
            transport=httpx.MockTransport(connect_timeout_handler),
        ),
        async_sleep=_no_sleep,
    )
    try:
        resp = await api_ct.apost("/consultations", {}, idempotent=False)
        assert resp.ok and resp.attempts == 3 and len(calls) == 3
    finally:
        await api_ct.aclose()

    transport_calls: list[httpx.Request] = []

    async def transport_error_handler(req: httpx.Request) -> httpx.Response:
        transport_calls.append(req)
        raise httpx.RemoteProtocolError("disconnected", request=req)

    api_tr = BusinessApiClient(
        "http://mock",
        max_retries=1,
        async_http_client=httpx.AsyncClient(
            base_url="http://mock",
            transport=httpx.MockTransport(transport_error_handler),
        ),
        async_sleep=_no_sleep,
    )
    try:
        read_resp = await api_tr.aget("/x")
        assert not read_resp.ok and read_resp.error_code == "API_UNREACHABLE"
        assert read_resp.message == "Kết nối tới hệ thống của doanh nghiệp bị gián đoạn."
        assert read_resp.attempts == 2 and len(transport_calls) == 2

        transport_calls.clear()
        write_resp = await api_tr.apost("/consultations", {}, idempotent=False)
        assert not write_resp.ok and write_resp.error_code == "API_UNREACHABLE"
        assert write_resp.attempts == 1 and len(transport_calls) == 1
    finally:
        await api_tr.aclose()


def test_business_error_format_is_normalized():
    body = {"error": {"code": "SLOT_FULL", "message": "Lớp đã kín", "details": {"a": 1}}}
    api, calls = client_with(lambda req, n: httpx.Response(409, json=body))
    resp = api.post("/consultations", {"dry_run": True}, idempotent=True)
    assert (resp.error_code, resp.message, resp.details) == (
        "SLOT_FULL",
        "Lớp đã kín",
        {"a": 1},
    )
    assert not resp.unavailable and len(calls) == 1  # lỗi 4xx không retry


def test_fastapi_default_error_formats_are_normalized():
    api, _ = client_with(lambda req, n: httpx.Response(404, json={"detail": "Không tìm thấy"}))
    assert (api.get("/x").error_code, api.get("/x").message) == (
        "HTTP_404",
        "Không tìm thấy",
    )
    api, _ = client_with(lambda req, n: httpx.Response(422, json={"detail": [{"loc": ["phone"]}]}))
    assert api.get("/x").error_code == "VALIDATION_ERROR"


def test_none_params_are_dropped():
    api, calls = client_with(lambda req, n: httpx.Response(200, json={}))
    api.get("/x", {"date": "2026-10-26", "branch": None})
    assert str(calls[0].url) == "http://mock/x?date=2026-10-26"


def test_api_key_header_is_sent_when_token_given():
    """Contract v1 §1: the business's key travels in X-Api-Key, never in the URL or an Authorization header."""
    api = BusinessApiClient("http://mock", token="tok-secret-1")  # pragma: allowlist secret
    sent: list[httpx.Request] = []
    api._http._transport = httpx.MockTransport(lambda request: sent.append(request) or httpx.Response(200, json={}))
    try:
        assert api._http.headers["X-Api-Key"] == "tok-secret-1"
        assert "authorization" not in api._http.headers
        assert api.get("/meta").ok
        assert sent[0].headers["X-Api-Key"] == "tok-secret-1"
        assert "authorization" not in sent[0].headers
        assert "tok-secret-1" not in str(sent[0].url)
    finally:
        api.close()


def test_no_api_key_header_without_token():
    api = BusinessApiClient("http://mock")
    sent: list[httpx.Request] = []
    api._http._transport = httpx.MockTransport(lambda request: sent.append(request) or httpx.Response(200, json={}))
    try:
        assert api.get("/meta").ok
        assert "X-Api-Key" not in sent[0].headers
        assert "authorization" not in sent[0].headers
    finally:
        api.close()


def test_client_disables_redirects_by_default():
    api = BusinessApiClient("https://api.example.invalid")
    try:
        assert api._http.follow_redirects is False
    finally:
        api.close()


def test_client_blocks_loopback_before_opening_socket(monkeypatch):
    import http.server
    import threading

    hits: list[str] = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append(self.path)
            self.send_response(200)
            self.end_headers()

        def log_message(self, format, *args):
            return

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        monkeypatch.delenv("ALLOW_PRIVATE_BUSINESS_API_URLS", raising=False)
        api = BusinessApiClient(f"http://127.0.0.1:{port}", max_retries=2, backoff_seconds=0)
        try:
            resp = api.get("/meta")
            assert resp.ok is False
            assert resp.error_code == "API_URL_BLOCKED"
            assert resp.attempts == 1
            assert hits == []
        finally:
            api.close()
    finally:
        server.shutdown()
        server.server_close()


def test_client_blocks_dns_rebinding_at_connect_time(monkeypatch):
    import socket

    monkeypatch.delenv("ALLOW_PRIVATE_BUSINESS_API_URLS", raising=False)
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("169.254.169.254", port))
        ],
    )
    connect_called = False

    def fail_if_called(*args, **kwargs):
        nonlocal connect_called
        connect_called = True
        raise AssertionError("socket.create_connection must not be called for blocked IP")

    monkeypatch.setattr(socket, "create_connection", fail_if_called)

    api = BusinessApiClient("http://rebind.example.com", max_retries=1, backoff_seconds=0)
    try:
        resp = api.get("/meta")
        assert resp.ok is False
        assert resp.error_code == "API_URL_BLOCKED"
        assert resp.attempts == 1
        assert connect_called is False
    finally:
        api.close()


def test_client_pins_validated_public_ip_at_connect_time(monkeypatch):
    import socket

    import httpcore

    monkeypatch.delenv("ALLOW_PRIVATE_BUSINESS_API_URLS", raising=False)
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("93.184.216.34", port))
        ],
    )
    seen_targets: list[tuple[str, int]] = []

    def fake_connect_tcp(self, host, port, *args, **kwargs):
        seen_targets.append((host, port))
        raise httpcore.ConnectError("simulated connect failure after pinning")

    monkeypatch.setattr(httpcore.SyncBackend, "connect_tcp", fake_connect_tcp)

    api = BusinessApiClient("https://public-api.example.com", max_retries=0, backoff_seconds=0)
    try:
        resp = api.get("/meta")
        assert resp.ok is False
        assert resp.error_code == "API_UNREACHABLE"
        assert seen_targets == [("93.184.216.34", 443)]
    finally:
        api.close()


def test_client_allows_loopback_when_opt_in_enabled(monkeypatch):
    import http.server
    import json
    import threading

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            body = json.dumps({"ok": True}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format, *args):
            return

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        monkeypatch.setenv("ALLOW_PRIVATE_BUSINESS_API_URLS", "true")
        monkeypatch.setenv("APP_ENV", "development")
        api = BusinessApiClient(f"http://127.0.0.1:{port}", max_retries=0, backoff_seconds=0)
        try:
            resp = api.get("/meta")
            assert resp.ok is True
            assert resp.data == {"ok": True}
        finally:
            api.close()
    finally:
        server.shutdown()
        server.server_close()


def test_request_records_latency_ms_and_logs_2xx_and_4xx(caplog):
    import logging

    api_ok, _ = client_with(lambda req, n: httpx.Response(200, json={"status": "ok"}))
    with caplog.at_level(logging.INFO, logger="tools.api_client"):
        caplog.clear()
        resp_ok = api_ok.get("/meta")
    assert resp_ok.ok is True
    assert resp_ok.latency_ms is not None and resp_ok.latency_ms >= 0.0
    info_recs = [r for r in caplog.records if r.levelno == logging.INFO]
    assert any("HTTP 200" in r.getMessage() and "latency_ms=" in r.getMessage() for r in info_recs)
    assert any(getattr(r, "latency_ms", None) == resp_ok.latency_ms for r in info_recs)

    api_4xx, _ = client_with(
        lambda req, n: httpx.Response(401, json={"error": {"code": "UNAUTHORIZED", "message": "Invalid key"}})
    )
    with caplog.at_level(logging.INFO, logger="tools.api_client"):
        caplog.clear()
        resp_4xx = api_4xx.post("/get_order", {"order_code": "MM1"}, idempotent=True)
    assert resp_4xx.ok is False and resp_4xx.status_code == 401
    assert resp_4xx.latency_ms is not None and resp_4xx.latency_ms >= 0.0
    warn_recs = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert any(
        "HTTP 401" in r.getMessage() and "UNAUTHORIZED" in r.getMessage() and "latency_ms=" in r.getMessage()
        for r in warn_recs
    )


def test_request_creates_fail_open_langfuse_observation(monkeypatch):
    from contextlib import contextmanager

    started_spans: list[dict] = []
    updated_spans: list[dict] = []

    class FakeObservation:
        def update(self, **kwargs):
            updated_spans.append(kwargs)

    class FakeLangfuseClient:
        def get_current_trace_id(self):
            return "trace-123"

        @contextmanager
        def start_as_current_observation(self, **kwargs):
            started_spans.append(kwargs)
            yield FakeObservation()

    monkeypatch.setattr("observability.langfuse_client.get_langfuse_client", lambda: FakeLangfuseClient())

    api, _ = client_with(lambda req, n: httpx.Response(200, json={"ok": True}))
    resp = api.get("/meta")
    assert resp.ok is True
    assert len(started_spans) == 1
    assert started_spans[0]["name"] == "business_api.GET"
    assert started_spans[0]["as_type"] == "span"
    assert started_spans[0]["input"] == {"method": "GET", "path": "/meta"}
    assert len(updated_spans) == 1
    assert updated_spans[0]["output"]["ok"] is True
    assert updated_spans[0]["output"]["status_code"] == 200
    assert updated_spans[0]["output"]["attempts"] == 1
    assert updated_spans[0]["output"]["latency_ms"] == resp.latency_ms

    # Fail-open: Langfuse raising must not break BusinessApiClient.request
    class BrokenLangfuseClient:
        def get_current_trace_id(self):
            return "trace-123"

        def start_as_current_observation(self, **kwargs):
            raise RuntimeError("langfuse telemetry outage")

    monkeypatch.setattr("observability.langfuse_client.get_langfuse_client", lambda: BrokenLangfuseClient())
    resp2 = api.get("/meta")
    assert resp2.ok is True
    assert resp2.latency_ms is not None and resp2.latency_ms >= 0.0


def test_request_attaches_ambient_langfuse_trace_id_and_workspace_host_metadata(monkeypatch):
    from contextlib import contextmanager

    from core.logging import langfuse_trace_id_var, workspace_id_var

    started_spans: list[dict] = []
    updated_spans: list[dict] = []

    class FakeObservation:
        def update(self, **kwargs):
            updated_spans.append(kwargs)

    class FakeLangfuseClient:
        def get_current_trace_id(self):
            return None

        @contextmanager
        def start_as_current_observation(self, **kwargs):
            started_spans.append(kwargs)
            yield FakeObservation()

    monkeypatch.setattr("observability.langfuse_client.get_langfuse_client", lambda: FakeLangfuseClient())

    # 1. Explicit workspace_id + ambient langfuse_trace_id_var + token/query string must not leak
    http = httpx.Client(
        base_url="https://api.mocmien.example.com/v1?secret_q=1",
        headers={"X-Api-Key": "super-secret-api-key"},  # pragma: allowlist secret
        transport=httpx.MockTransport(lambda req: httpx.Response(200, json={"ok": True})),
    )
    api = BusinessApiClient(
        "https://api.mocmien.example.com/v1",
        workspace_id="moc-mien-florist",
        token="super-secret-api-key",  # pragma: allowlist secret
        http_client=http,
        sleep=lambda _: None,
    )
    trace_tok = langfuse_trace_id_var.set("0123456789abcdef0123456789abcdef")
    try:
        resp = api.get("/orders?phone=0901234567&token=abc", params={"phone": "0901234567"})
    finally:
        langfuse_trace_id_var.reset(trace_tok)
        api.close()

    assert resp.ok is True
    assert len(started_spans) == 1
    span = started_spans[0]
    assert span["trace_context"] == {"trace_id": "0123456789abcdef0123456789abcdef"}
    assert span["input"] == {"method": "GET", "path": "/orders"}
    assert span["metadata"]["workspace_id"] == "moc-mien-florist"
    assert span["metadata"]["host"] == "api.mocmien.example.com"
    serialized = str(span) + str(updated_spans)
    assert "super-secret-api-key" not in serialized
    assert "0901234567" not in serialized
    assert "secret_q" not in serialized
    assert "token=abc" not in serialized

    # 2. Fallback to workspace_id_var when client workspace_id is not set (inside an active trace)
    started_spans.clear()
    updated_spans.clear()
    api_no_ws, _ = client_with(lambda req, n: httpx.Response(200, json={"ok": True}))
    ws_tok = workspace_id_var.set("iron-viet-fitness")
    trace_tok2 = langfuse_trace_id_var.set("fedcba9876543210fedcba9876543210")
    try:
        resp2 = api_no_ws.get("/meta")
    finally:
        langfuse_trace_id_var.reset(trace_tok2)
        workspace_id_var.reset(ws_tok)
        api_no_ws.close()

    assert resp2.ok is True
    assert started_spans[0]["metadata"]["workspace_id"] == "iron-viet-fitness"
    assert started_spans[0]["metadata"]["host"] == "mock"

    # 3. Without an active trace or ambient trace_id, no observation is started
    started_spans.clear()
    updated_spans.clear()
    api_untraced, _ = client_with(lambda req, n: httpx.Response(200, json={"ok": True}))
    try:
        resp3 = api_untraced.get("/meta")
    finally:
        api_untraced.close()

    assert resp3.ok is True
    assert started_spans == []
    assert updated_spans == []


def test_request_finalizes_observation_on_unexpected_exception(monkeypatch):
    from contextlib import contextmanager

    updated_spans: list[dict] = []

    class FakeObservation:
        def update(self, **kwargs):
            updated_spans.append(kwargs)

    class FakeLangfuseClient:
        def get_current_trace_id(self):
            return "abcdef0123456789abcdef0123456789"  # pragma: allowlist secret

        @contextmanager
        def start_as_current_observation(self, **kwargs):
            yield FakeObservation()

    monkeypatch.setattr("observability.langfuse_client.get_langfuse_client", lambda: FakeLangfuseClient())

    def exploding_handler(req, n):
        raise RuntimeError("unexpected boom for 0901234567")

    api, _ = client_with(exploding_handler)
    api.workspace_id = "moc-mien-florist"
    with pytest.raises(RuntimeError, match="unexpected boom"):
        api.get("/orders")

    assert len(updated_spans) == 1
    upd = updated_spans[0]
    assert upd["level"] == "ERROR"
    assert "RuntimeError" in upd["status_message"]
    assert "0901234567" not in upd["status_message"]
    assert upd["output"]["ok"] is False
    assert upd["output"]["attempts"] == 1
    assert isinstance(upd["output"]["latency_ms"], float)
    assert upd["metadata"]["attempts"] == 1
    assert isinstance(upd["metadata"]["latency_ms"], float)
    assert upd["metadata"]["workspace_id"] == "moc-mien-florist"
    assert upd["metadata"]["host"] == "mock"


def test_api_client_for_sets_workspace_id(monkeypatch):
    from tools.workspace import api_client_for

    monkeypatch.setenv("ALLOW_PRIVATE_BUSINESS_API_URLS", "true")
    monkeypatch.setenv("APP_ENV", "development")
    client = api_client_for("moc-mien-florist", "http://127.0.0.1:9999")
    try:
        assert client.workspace_id == "moc-mien-florist"
    finally:
        client.close()


def test_sync_request_propagates_correlation_headers_without_mutating_client_defaults():
    from core.logging import CorrelationEnvelope

    calls: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(req)
        return httpx.Response(200, json={"ok": True})

    http = httpx.Client(
        base_url="http://mock",
        headers={"X-Api-Key": "biz-api-key-1"},  # pragma: allowlist secret
        transport=httpx.MockTransport(handler),
    )
    api = BusinessApiClient("http://mock", http_client=http, sleep=lambda _: None)

    with CorrelationEnvelope(
        request_id="req-sync-01",
        workspace_id="ws-ambient",
        trace_id="run-sync-01",
        langfuse_trace_id="lf-sync-01",
    ).bind():
        resp = api.get("/orders")
        assert resp.ok

    assert len(calls) == 1
    sent = calls[0].headers
    assert sent["X-Api-Key"] == "biz-api-key-1"  # pragma: allowlist secret
    assert sent["X-Request-ID"] == "req-sync-01"
    assert sent["X-Workspace-ID"] == "ws-ambient"
    assert sent["X-Trace-ID"] == "run-sync-01"
    assert sent["X-Langfuse-Trace-ID"] == "lf-sync-01"

    # Shared client default headers must never be mutated
    assert "X-Request-ID" not in http.headers
    assert "X-Workspace-ID" not in http.headers
    assert "X-Trace-ID" not in http.headers
    assert "X-Langfuse-Trace-ID" not in http.headers

    # Subsequent call with unset/blank ContextVars sends no correlation headers
    with CorrelationEnvelope(request_id="  ", workspace_id="", trace_id=None, langfuse_trace_id="").bind():
        resp2 = api.get("/orders")
        assert resp2.ok
    sent2 = calls[1].headers
    assert "X-Request-ID" not in sent2
    assert "X-Workspace-ID" not in sent2
    assert "X-Trace-ID" not in sent2
    assert "X-Langfuse-Trace-ID" not in sent2

    # Explicit client workspace_id overrides ambient workspace_id_var
    api.workspace_id = "ws-explicit"
    with CorrelationEnvelope(request_id="req-sync-02", workspace_id="ws-ambient").bind():
        assert api.get("/orders").ok
    assert calls[2].headers["X-Request-ID"] == "req-sync-02"
    assert calls[2].headers["X-Workspace-ID"] == "ws-explicit"
    assert "X-Trace-ID" not in calls[2].headers
    assert "X-Langfuse-Trace-ID" not in calls[2].headers


@pytest.mark.asyncio
async def test_async_arequest_propagates_correlation_headers_without_mutating_defaults():
    from core.logging import CorrelationEnvelope

    calls: list[httpx.Request] = []

    async def handler(req: httpx.Request) -> httpx.Response:
        calls.append(req)
        return httpx.Response(200, json={"ok": True})

    async_http = httpx.AsyncClient(
        base_url="http://mock",
        headers={"X-Api-Key": "biz-async-key-1"},  # pragma: allowlist secret
        transport=httpx.MockTransport(handler),
    )
    api = BusinessApiClient(
        "http://mock",
        workspace_id="ws-async-explicit",
        async_http_client=async_http,
    )
    try:
        with CorrelationEnvelope(
            request_id="req-async-01",
            workspace_id="ws-ambient",
            trace_id="run-async-01",
            langfuse_trace_id="lf-async-01",
        ).bind():
            resp = await api.aget("/orders")
            assert resp.ok

        assert len(calls) == 1
        sent = calls[0].headers
        assert sent["X-Api-Key"] == "biz-async-key-1"  # pragma: allowlist secret
        assert sent["X-Request-ID"] == "req-async-01"
        assert sent["X-Workspace-ID"] == "ws-async-explicit"
        assert sent["X-Trace-ID"] == "run-async-01"
        assert sent["X-Langfuse-Trace-ID"] == "lf-async-01"

        # Shared async client default headers must remain untouched
        assert "X-Request-ID" not in async_http.headers
        assert "X-Workspace-ID" not in async_http.headers
        assert "X-Trace-ID" not in async_http.headers
        assert "X-Langfuse-Trace-ID" not in async_http.headers

        # Unset ContextVars omit request/trace headers while preserving explicit workspace_id
        resp2 = await api.aget("/orders")
        assert resp2.ok
        sent2 = calls[1].headers
        assert "X-Request-ID" not in sent2
        assert sent2["X-Workspace-ID"] == "ws-async-explicit"
        assert "X-Trace-ID" not in sent2
        assert "X-Langfuse-Trace-ID" not in sent2
    finally:
        await api.aclose()
