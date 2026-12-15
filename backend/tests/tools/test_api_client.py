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
