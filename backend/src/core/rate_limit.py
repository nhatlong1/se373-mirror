"""In-memory sliding-window rate limiter middleware for the BizCare FastAPI backend.

Protects LLM-backed chat endpoints from spam/token exhaustion and auth endpoints from brute force,
while keeping normal polling and general API usage responsive.

- Thread-safe per-bucket sliding window (`collections.deque` + `threading.Lock`).
- Standard response headers: `X-RateLimit-Limit`, `X-RateLimit-Remaining`, `X-RateLimit-Reset`,
  and `Retry-After` on HTTP 429 responses formatted as RFC 9457 `ErrorEnvelope`.
"""

from __future__ import annotations

import logging
import math
import threading
import time
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

from schemas.common import ErrorEnvelope, RFC9457Error

logger = logging.getLogger("bizcare.rate_limit")

HEADER_RATELIMIT_LIMIT = "X-RateLimit-Limit"
HEADER_RATELIMIT_REMAINING = "X-RateLimit-Remaining"
HEADER_RATELIMIT_RESET = "X-RateLimit-Reset"
HEADER_RETRY_AFTER = "Retry-After"

EXEMPT_PATHS = frozenset({"/health", "/docs", "/redoc", "/openapi.json"})
CHAT_PATHS = frozenset(
    {
        "/api/chat/message",
        "/api/chat/message/stream",
        "/api/v1/chat/message",
        "/api/v1/chat/message/stream",
    }
)
AUTH_PATHS = frozenset(
    {
        "/api/auth/login",
        "/api/auth/register",
        "/api/v1/auth/login",
        "/api/v1/auth/register",
    }
)


@dataclass(frozen=True)
class RateLimitDecision:
    """Result of evaluating one request against a sliding-window bucket."""

    allowed: bool
    limit: int
    remaining: int
    reset_seconds: int
    retry_after_seconds: int


class SlidingWindowRateLimiter:
    """Thread-safe in-memory sliding-window rate limiter with bounded bucket cleanup."""

    def __init__(
        self,
        *,
        window_seconds: int = 60,
        chat_limit: int = 20,
        auth_limit: int = 15,
        default_limit: int = 120,
        enabled: bool = True,
        clock: Callable[[], float] = time.monotonic,
        prune_every: int = 500,
    ) -> None:
        self.window_seconds = max(1, int(window_seconds))
        self.limits: dict[str, int] = {
            "chat": max(1, int(chat_limit)),
            "auth": max(1, int(auth_limit)),
            "default": max(1, int(default_limit)),
        }
        self.enabled = enabled
        self._clock = clock
        self._prune_every = max(10, int(prune_every))
        self._lock = threading.Lock()
        self._buckets: dict[tuple[str, str], deque[float]] = {}
        self._ops = 0

    def reset(self) -> None:
        """Clear all recorded request timestamps (used by tests)."""
        with self._lock:
            self._buckets.clear()
            self._ops = 0

    def check(self, bucket: str, client_key: str) -> RateLimitDecision:
        """Record a request if within quota, or return a denied decision with Retry-After."""
        limit = self.limits.get(bucket, self.limits["default"])
        if not self.enabled:
            return RateLimitDecision(
                allowed=True,
                limit=limit,
                remaining=limit,
                reset_seconds=self.window_seconds,
                retry_after_seconds=0,
            )

        now = self._clock()
        cutoff = now - self.window_seconds
        key = (bucket, client_key)

        with self._lock:
            self._ops += 1
            if self._ops >= self._prune_every:
                self._prune_locked(cutoff)
                self._ops = 0

            timestamps = self._buckets.get(key)
            if timestamps is None:
                timestamps = deque()
                self._buckets[key] = timestamps

            while timestamps and timestamps[0] <= cutoff:
                timestamps.popleft()

            if len(timestamps) >= limit:
                oldest = timestamps[0]
                retry_after = max(1, math.ceil(oldest + self.window_seconds - now))
                return RateLimitDecision(
                    allowed=False,
                    limit=limit,
                    remaining=0,
                    reset_seconds=retry_after,
                    retry_after_seconds=retry_after,
                )

            timestamps.append(now)
            remaining = max(0, limit - len(timestamps))
            reset_seconds = max(1, math.ceil(timestamps[0] + self.window_seconds - now))
            return RateLimitDecision(
                allowed=True,
                limit=limit,
                remaining=remaining,
                reset_seconds=reset_seconds,
                retry_after_seconds=0,
            )

    def _prune_locked(self, cutoff: float) -> None:
        """Remove completely expired keys so memory stays bounded under high IP churn."""
        stale = [k for k, dq in self._buckets.items() if not dq or dq[-1] <= cutoff]
        for k in stale:
            del self._buckets[k]


def classify_bucket(method: str, path: str) -> str | None:
    """Return the rate-limit bucket name for (method, path), or None if exempt."""
    upper = method.upper()
    if upper == "OPTIONS":
        return None
    normalized = path.rstrip("/") or "/"
    if normalized in EXEMPT_PATHS:
        return None
    if upper == "POST" and normalized in CHAT_PATHS:
        return "chat"
    if upper == "POST" and normalized in AUTH_PATHS:
        return "auth"
    return "default"


def extract_client_ip(request: Request) -> str:
    """Resolve client IP from reverse-proxy headers or direct peer address."""
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        first = forwarded.split(",", 1)[0].strip()
        if first:
            return first
    real_ip = (request.headers.get("x-real-ip") or "").strip()
    if real_ip:
        return real_ip
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


class RateLimitMiddleware(BaseHTTPMiddleware):
    """FastAPI/Starlette middleware enforcing tiered sliding-window rate limits."""

    def __init__(self, app, *, limiter: SlidingWindowRateLimiter) -> None:
        super().__init__(app)
        self.limiter = limiter

    async def dispatch(
        self,
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        bucket = classify_bucket(request.method, request.url.path)
        if bucket is None:
            return await call_next(request)

        client_ip = extract_client_ip(request)
        decision = self.limiter.check(bucket, client_ip)
        rate_headers = {
            HEADER_RATELIMIT_LIMIT: str(decision.limit),
            HEADER_RATELIMIT_REMAINING: str(decision.remaining),
            HEADER_RATELIMIT_RESET: str(decision.reset_seconds),
        }

        if not decision.allowed:
            req_id = getattr(request.state, "request_id", "unknown")
            logger.warning(
                "Rate limit exceeded: bucket=%s ip=%s path=%s retry_after=%ds [request_id=%s]",
                bucket,
                client_ip,
                request.url.path,
                decision.retry_after_seconds,
                req_id,
            )
            envelope = ErrorEnvelope(
                error=RFC9457Error(
                    type="about:blank",
                    title="Too Many Requests",
                    status=429,
                    detail=f"Bạn gửi yêu cầu quá nhanh. Vui lòng thử lại sau {decision.retry_after_seconds} giây.",
                    instance=request.url.path,
                )
            )
            headers = {**rate_headers, HEADER_RETRY_AFTER: str(decision.retry_after_seconds)}
            return JSONResponse(
                status_code=429,
                content=envelope.model_dump(exclude_none=True),
                headers=headers,
            )

        response = await call_next(request)
        for header_name, header_val in rate_headers.items():
            response.headers[header_name] = header_val
        return response
