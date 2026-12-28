"""Tests for ChatRequest.message max_length validation and backend sliding-window rate limiting."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.requests import Request

from api.v1.endpoints.chat import CHAT_MESSAGE_MAX_CHARS, ChatRequest
from core.rate_limit import (
    HEADER_RATELIMIT_LIMIT,
    HEADER_RATELIMIT_REMAINING,
    HEADER_RATELIMIT_RESET,
    HEADER_RETRY_AFTER,
    RateLimitMiddleware,
    SlidingWindowRateLimiter,
    classify_bucket,
    extract_client_ip,
)
from main import app

# ------------------------------------------------------------------ 1. ChatRequest.message bounds


def test_chat_request_accepts_message_up_to_max_length():
    req = ChatRequest(
        workspace_id="moc-mien-florist",
        session_id="sess-1",
        message="a" * CHAT_MESSAGE_MAX_CHARS,
    )
    assert len(req.message) == CHAT_MESSAGE_MAX_CHARS


@pytest.mark.parametrize(
    "bad_message",
    [
        "",
        "   \n\t  ",
        "x" * (CHAT_MESSAGE_MAX_CHARS + 1),
        "x" * 100_000,
    ],
    ids=["empty", "whitespace", "just_over_max", "100k_chars"],
)
def test_chat_request_rejects_empty_blank_and_oversized_messages(bad_message):
    with pytest.raises(ValueError):
        ChatRequest(
            workspace_id="moc-mien-florist",
            session_id="sess-1",
            message=bad_message,
        )


def test_chat_endpoints_reject_100k_char_payload_with_422():
    from widget_auth_helper import widget_session_headers

    client = TestClient(app)
    payload = {
        "workspace_id": "moc-mien-florist",
        "session_id": "sess-oversize-1",
        "message": "A" * 100_000,
    }
    headers = widget_session_headers("moc-mien-florist", "sess-oversize-1")
    for path in ("/api/chat/message", "/api/chat/message/stream"):
        res = client.post(path, json=payload, headers=headers)
        assert res.status_code == 422, f"{path} returned {res.status_code}: {res.text}"
        body = res.json()
        assert body["error"]["status"] == 422


# ------------------------------------------------------------------ 2. SlidingWindowRateLimiter unit tests


class FakeClock:
    def __init__(self, start: float = 1000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def test_sliding_window_enforces_limit_and_recovers_after_window():
    clock = FakeClock()
    limiter = SlidingWindowRateLimiter(window_seconds=60, chat_limit=3, clock=clock)

    d1 = limiter.check("chat", "1.2.3.4")
    d2 = limiter.check("chat", "1.2.3.4")
    d3 = limiter.check("chat", "1.2.3.4")
    d4 = limiter.check("chat", "1.2.3.4")

    assert (d1.allowed, d1.remaining) == (True, 2)
    assert (d2.allowed, d2.remaining) == (True, 1)
    assert (d3.allowed, d3.remaining) == (True, 0)
    assert (d4.allowed, d4.remaining) == (False, 0)
    assert d4.retry_after_seconds == 60

    # Other client IP is unaffected
    other = limiter.check("chat", "5.6.7.8")
    assert other.allowed is True and other.remaining == 2

    # Advance past the 60s window -> allowed again
    clock.advance(61.0)
    after = limiter.check("chat", "1.2.3.4")
    assert after.allowed is True and after.remaining == 2


def test_bucket_classification():
    assert classify_bucket("OPTIONS", "/api/chat/message") is None
    assert classify_bucket("GET", "/health") is None
    assert classify_bucket("GET", "/health/ready") is None
    assert classify_bucket("POST", "/api/chat/message") == "chat"
    assert classify_bucket("POST", "/api/v1/chat/message/stream") == "chat"
    assert classify_bucket("POST", "/api/v1/auth/login") == "auth"
    assert classify_bucket("POST", "/api/auth/register") == "auth"
    assert classify_bucket("GET", "/api/v1/portal/business") == "default"


# ------------------------------------------------------------------ 3. Middleware HTTP 429 + headers


def test_rate_limit_middleware_returns_429_rfc9457_and_headers():
    clock = FakeClock()
    limiter = SlidingWindowRateLimiter(
        window_seconds=60,
        chat_limit=2,
        auth_limit=2,
        default_limit=5,
        clock=clock,
    )
    mini = FastAPI()
    mini.add_middleware(RateLimitMiddleware, limiter=limiter, trusted_proxies=["127.0.0.1"])

    @mini.get("/health")
    def health():
        return {"ok": True}

    @mini.post("/api/chat/message")
    def chat():
        return {"ok": True}

    client = TestClient(mini, client=("127.0.0.1", 50000))

    # /health is exempt even past limit
    for _ in range(10):
        assert client.get("/health").status_code == 200

    # First 2 chat messages allowed with X-RateLimit-* headers
    r1 = client.post("/api/chat/message", headers={"X-Forwarded-For": "10.0.0.1"})
    r2 = client.post("/api/chat/message", headers={"X-Forwarded-For": "10.0.0.1"})
    assert r1.status_code == 200 and r1.headers[HEADER_RATELIMIT_LIMIT] == "2"
    assert r1.headers[HEADER_RATELIMIT_REMAINING] == "1"
    assert r2.status_code == 200 and r2.headers[HEADER_RATELIMIT_REMAINING] == "0"

    # 3rd chat message from same IP -> 429 with RFC 9457 body + Retry-After
    r3 = client.post("/api/chat/message", headers={"X-Forwarded-For": "10.0.0.1"})
    assert r3.status_code == 429
    assert int(r3.headers[HEADER_RETRY_AFTER]) >= 1
    assert r3.headers[HEADER_RATELIMIT_REMAINING] == "0"
    assert int(r3.headers[HEADER_RATELIMIT_RESET]) >= 1
    body = r3.json()
    assert body["error"]["status"] == 429
    assert body["error"]["title"] == "Too Many Requests"
    assert "thử lại sau" in body["error"]["detail"]

    # Different client IP still gets 200
    r_other = client.post("/api/chat/message", headers={"X-Forwarded-For": "10.0.0.2"})
    assert r_other.status_code == 200


# ------------------------------------------------------------------ 4. Trusted proxy enforcement


def _make_request(
    peer_host: str | None,
    headers: list[tuple[bytes, bytes]] | None = None,
) -> Request:
    scope = {
        "type": "http",
        "method": "POST",
        "path": "/api/v1/auth/login",
        "headers": headers or [],
        "client": (peer_host, 50000) if peer_host is not None else None,
    }
    return Request(scope)


def test_untrusted_peer_cannot_bypass_rate_limit_by_rotating_proxy_headers():
    clock = FakeClock()
    limiter = SlidingWindowRateLimiter(window_seconds=60, auth_limit=2, clock=clock)
    mini = FastAPI()
    # Default trusted_proxies=() -> direct peer IP is always used
    mini.add_middleware(RateLimitMiddleware, limiter=limiter)

    @mini.post("/api/v1/auth/login")
    def login():
        return {"ok": True}

    client = TestClient(mini, client=("127.0.0.1", 50000))

    r1 = client.post(
        "/api/v1/auth/login",
        headers={"X-Forwarded-For": "198.51.100.1", "X-Real-IP": "198.51.100.101"},
    )
    r2 = client.post(
        "/api/v1/auth/login",
        headers={"X-Forwarded-For": "198.51.100.2", "X-Real-IP": "198.51.100.102"},
    )
    r3 = client.post(
        "/api/v1/auth/login",
        headers={"X-Forwarded-For": "198.51.100.3", "X-Real-IP": "198.51.100.103"},
    )
    assert r1.status_code == 200 and r1.headers[HEADER_RATELIMIT_REMAINING] == "1"
    assert r2.status_code == 200 and r2.headers[HEADER_RATELIMIT_REMAINING] == "0"
    assert r3.status_code == 429


def test_non_matching_trusted_proxy_ignores_spoofed_headers():
    clock = FakeClock()
    limiter = SlidingWindowRateLimiter(window_seconds=60, auth_limit=2, clock=clock)
    mini = FastAPI()
    mini.add_middleware(RateLimitMiddleware, limiter=limiter, trusted_proxies=["10.0.0.0/8"])

    @mini.post("/api/v1/auth/login")
    def login():
        return {"ok": True}

    # Peer is 203.0.113.9, not in 10.0.0.0/8
    client = TestClient(mini, client=("203.0.113.9", 50000))
    assert client.post("/api/v1/auth/login", headers={"X-Forwarded-For": "198.51.100.1"}).status_code == 200
    assert client.post("/api/v1/auth/login", headers={"X-Real-IP": "198.51.100.2"}).status_code == 200
    assert client.post("/api/v1/auth/login", headers={"X-Forwarded-For": "198.51.100.3"}).status_code == 429


def test_multi_hop_xff_selects_rightmost_untrusted_client():
    clock = FakeClock()
    limiter = SlidingWindowRateLimiter(window_seconds=60, auth_limit=2, clock=clock)
    mini = FastAPI()
    mini.add_middleware(RateLimitMiddleware, limiter=limiter, trusted_proxies=["10.0.0.0/8"])

    @mini.post("/api/v1/auth/login")
    def login():
        return {"ok": True}

    # Proxy 10.0.0.1 forwards: spoofed_left, real_client, upstream_trusted_proxy
    client = TestClient(mini, client=("10.0.0.1", 50000))
    r1 = client.post("/api/v1/auth/login", headers={"X-Forwarded-For": "198.51.100.1, 203.0.113.5, 10.0.0.2"})
    r2 = client.post("/api/v1/auth/login", headers={"X-Forwarded-For": "198.51.100.2, 203.0.113.5, 10.0.0.3"})
    r3 = client.post("/api/v1/auth/login", headers={"X-Forwarded-For": "198.51.100.3, 203.0.113.5, 10.0.0.4"})
    assert r1.status_code == 200 and r1.headers[HEADER_RATELIMIT_REMAINING] == "1"
    assert r2.status_code == 200 and r2.headers[HEADER_RATELIMIT_REMAINING] == "0"
    assert r3.status_code == 429

    # Different real_client behind the same proxy still succeeds
    r_other = client.post("/api/v1/auth/login", headers={"X-Forwarded-For": "198.51.100.1, 203.0.113.6, 10.0.0.2"})
    assert r_other.status_code == 200


def test_extract_client_ip_edge_cases():
    trusted = ["10.0.0.0/8", "2001:db8::/32"]

    # Malformed, empty, and overly long entries are ignored while walking right to left
    req_malformed = _make_request(
        "10.0.0.1",
        headers=[(b"x-forwarded-for", f"198.51.100.1, 203.0.113.7, {'a' * 100}, , not-an-ip, 10.0.0.2".encode())],
    )
    assert extract_client_ip(req_malformed, trusted_proxies=trusted) == "203.0.113.7"

    # All X-Forwarded-For entries belong to trusted proxies -> fall back to immediate peer IP
    req_all_trusted = _make_request(
        "10.0.0.1",
        headers=[(b"x-forwarded-for", b"10.0.0.9, 10.0.0.2")],
    )
    assert extract_client_ip(req_all_trusted, trusted_proxies=trusted) == "10.0.0.1"

    # Valid X-Real-IP fallback when X-Forwarded-For is absent or entirely malformed
    req_real_ip = _make_request(
        "10.0.0.1",
        headers=[(b"x-forwarded-for", b"not-an-ip"), (b"x-real-ip", b"203.0.113.42")],
    )
    assert extract_client_ip(req_real_ip, trusted_proxies=trusted) == "203.0.113.42"

    # Malformed X-Real-IP falls back to immediate peer IP
    req_bad_real_ip = _make_request(
        "10.0.0.1",
        headers=[(b"x-real-ip", b"garbage-value")],
    )
    assert extract_client_ip(req_bad_real_ip, trusted_proxies=trusted) == "10.0.0.1"

    # Multiple X-Forwarded-For header lines: rightmost header line wins
    req_multi_header = _make_request(
        "10.0.0.1",
        headers=[
            (b"x-forwarded-for", b"198.51.100.1"),
            (b"x-forwarded-for", b"203.0.113.8, 10.0.0.2"),
        ],
    )
    assert extract_client_ip(req_multi_header, trusted_proxies=trusted) == "203.0.113.8"

    # IPv6 trusted proxy normalizes client IPv6 representation
    req_ipv6 = _make_request(
        "2001:db8::1",
        headers=[(b"x-forwarded-for", b"2001:0db9:0000::0001")],
    )
    assert extract_client_ip(req_ipv6, trusted_proxies=trusted) == "2001:db9::1"

    # Missing client host returns "unknown"
    req_no_client = _make_request(None, headers=[(b"x-forwarded-for", b"203.0.113.1")])
    assert extract_client_ip(req_no_client, trusted_proxies=trusted) == "unknown"


def test_app_auth_login_blocks_rotating_xff_bypass():
    """Verify the real FastAPI app blocks rotating X-Forwarded-For bypass on /api/v1/auth/login."""
    client = TestClient(app, client=("127.0.0.1", 50000))
    auth_limit = app.state.rate_limiter.limits["auth"]
    statuses = []
    for idx in range(1, auth_limit + 4):
        resp = client.post(
            "/api/v1/auth/login",
            json={
                "username_or_email": "nonexistent@example.invalid",
                "password": "test-password",  # pragma: allowlist secret
            },
            headers={"X-Forwarded-For": f"198.51.100.{idx}"},
        )
        statuses.append(resp.status_code)

    assert all(code != 429 for code in statuses[:auth_limit]), statuses
    assert all(code == 429 for code in statuses[auth_limit:]), statuses


def test_readiness_endpoint_exempt_from_default_rate_limit():
    """Sending more than 120 GET /health/ready requests within one window never triggers HTTP 429."""
    from core.middleware import HEADER_REQUEST_ID

    client = TestClient(app, client=("127.0.0.1", 50000))
    default_limit = app.state.rate_limiter.limits["default"]
    assert default_limit <= 120

    total_requests = max(125, default_limit + 10)
    statuses = []
    for _ in range(total_requests):
        resp = client.get("/health/ready")
        statuses.append(resp.status_code)
        assert HEADER_REQUEST_ID in resp.headers
        assert HEADER_RATELIMIT_LIMIT not in resp.headers

    assert all(code != 429 for code in statuses)
    assert all(code == 200 for code in statuses)
