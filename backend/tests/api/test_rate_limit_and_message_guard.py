"""Tests for ChatRequest.message max_length validation and backend sliding-window rate limiting."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.v1.endpoints.chat import CHAT_MESSAGE_MAX_CHARS, ChatRequest
from core.rate_limit import (
    HEADER_RATELIMIT_LIMIT,
    HEADER_RATELIMIT_REMAINING,
    HEADER_RATELIMIT_RESET,
    HEADER_RETRY_AFTER,
    RateLimitMiddleware,
    SlidingWindowRateLimiter,
    classify_bucket,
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
    mini.add_middleware(RateLimitMiddleware, limiter=limiter)

    @mini.get("/health")
    def health():
        return {"ok": True}

    @mini.post("/api/chat/message")
    def chat():
        return {"ok": True}

    client = TestClient(mini)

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
