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
        def do_GET(self):  # noqa: N802
            hits.append(self.path)
            self.send_response(200)
            self.end_headers()

        def log_message(self, format, *args):  # noqa: A002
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
        def do_GET(self):  # noqa: N802
            body = json.dumps({"ok": True}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format, *args):  # noqa: A002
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
