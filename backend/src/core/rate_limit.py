"""In-memory sliding-window rate limiter middleware for the BizCare FastAPI backend.

Protects LLM-backed chat endpoints from spam/token exhaustion and auth endpoints from brute force,
while keeping normal polling and general API usage responsive.

- Thread-safe per-bucket sliding window (`collections.deque` + `threading.Lock`).
- Standard response headers: `X-RateLimit-Limit`, `X-RateLimit-Remaining`, `X-RateLimit-Reset`,
  and `Retry-After` on HTTP 429 responses formatted as RFC 9457 `ErrorEnvelope`.
"""

from __future__ import annotations

import ipaddress
import logging
import math
import threading
import time
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from fastapi.responses import JSONResponse
from starlette.datastructures import MutableHeaders
from starlette.requests import Request
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from schemas.common import ErrorEnvelope, RFC9457Error

logger = logging.getLogger(__name__)

HEADER_RATELIMIT_LIMIT = "X-RateLimit-Limit"
HEADER_RATELIMIT_REMAINING = "X-RateLimit-Remaining"
HEADER_RATELIMIT_RESET = "X-RateLimit-Reset"
HEADER_RETRY_AFTER = "Retry-After"

EXEMPT_PATHS = frozenset({"/health", "/health/ready", "/docs", "/redoc", "/openapi.json"})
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


IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address
IPNetwork = ipaddress.IPv4Network | ipaddress.IPv6Network

MAX_IP_TOKEN_LENGTH = 64
MAX_XFF_HOPS = 64


def parse_trusted_proxies(trusted_proxies: Sequence[str | IPNetwork] | None) -> tuple[IPNetwork, ...]:
    """Parse trusted reverse-proxy IP addresses or CIDR ranges into ip_network objects."""
    if not trusted_proxies:
        return ()
    networks: list[IPNetwork] = []
    for entry in trusted_proxies:
        if isinstance(entry, ipaddress.IPv4Network | ipaddress.IPv6Network):
            networks.append(entry)
        else:
            cleaned = str(entry).strip()
            if not cleaned:
                raise ValueError("Trusted proxy entries must not be empty")
            networks.append(ipaddress.ip_network(cleaned, strict=False))
    return tuple(networks)


def _parse_ip(raw: str) -> IPAddress | None:
    """Parse a single IP address token, returning None if empty, overly long, or malformed."""
    candidate = raw.strip()
    if not candidate or len(candidate) > MAX_IP_TOKEN_LENGTH:
        return None
    try:
        return ipaddress.ip_address(candidate)
    except ValueError:
        return None


def _is_trusted_proxy(ip: IPAddress, trusted_networks: Sequence[IPNetwork]) -> bool:
    """Return True if ip (or its IPv4-mapped form) belongs to any configured trusted proxy network."""
    ipv4_mapped = ip.ipv4_mapped if isinstance(ip, ipaddress.IPv6Address) else None
    for network in trusted_networks:
        if ip.version == network.version and ip in network:
            return True
        if ipv4_mapped is not None and network.version == 4 and ipv4_mapped in network:
            return True
    return False


def extract_client_ip(
    request: Request,
    trusted_proxies: Sequence[str | IPNetwork] | None = None,
) -> str:
    """Resolve client IP, honoring proxy headers only when the direct peer is a trusted proxy."""
    peer_host = (request.client.host or "").strip() if request.client and request.client.host else ""
    if not peer_host:
        return "unknown"

    if not trusted_proxies:
        return peer_host

    if isinstance(trusted_proxies, tuple) and all(
        isinstance(item, ipaddress.IPv4Network | ipaddress.IPv6Network) for item in trusted_proxies
    ):
        trusted_networks: tuple[IPNetwork, ...] = trusted_proxies
    else:
        trusted_networks = parse_trusted_proxies(trusted_proxies)

    peer_ip = _parse_ip(peer_host)
    if peer_ip is None or not _is_trusted_proxy(peer_ip, trusted_networks):
        return peer_host

    # Walk X-Forwarded-For from right to left (including across multiple header lines)
    # and return the rightmost valid IP that is not itself a trusted proxy.
    xff_headers = request.headers.getlist("x-forwarded-for")
    if xff_headers:
        inspected = 0
        for header_value in reversed(xff_headers):
            for raw_entry in reversed(header_value.split(",")):
                if inspected >= MAX_XFF_HOPS:
                    break
                inspected += 1
                candidate_ip = _parse_ip(raw_entry)
                if candidate_ip is None:
                    continue
                if not _is_trusted_proxy(candidate_ip, trusted_networks):
                    return str(candidate_ip)
            if inspected >= MAX_XFF_HOPS:
                break

    real_ip_raw = request.headers.get("x-real-ip") or ""
    real_ip = _parse_ip(real_ip_raw)
    if real_ip is not None and not _is_trusted_proxy(real_ip, trusted_networks):
        return str(real_ip)

    return str(peer_ip)


class RateLimitMiddleware:
    """Pure ASGI middleware enforcing tiered sliding-window rate limits."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        limiter: SlidingWindowRateLimiter,
        trusted_proxies: Sequence[str | IPNetwork] = (),
    ) -> None:
        self.app = app
        self.limiter = limiter
        self.trusted_proxies: tuple[IPNetwork, ...] = parse_trusted_proxies(trusted_proxies)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        method = scope.get("method", "")
        path = f"{scope.get('root_path', '')}{scope.get('path', '')}"
        bucket = classify_bucket(method, path)
        if bucket is None:
            await self.app(scope, receive, send)
            return

        request = Request(scope)
        client_ip = extract_client_ip(request, trusted_proxies=self.trusted_proxies)
        decision = self.limiter.check(bucket, client_ip)
        rate_headers = {
            HEADER_RATELIMIT_LIMIT: str(decision.limit),
            HEADER_RATELIMIT_REMAINING: str(decision.remaining),
            HEADER_RATELIMIT_RESET: str(decision.reset_seconds),
        }

        if not decision.allowed:
            state = scope.get("state") or {}
            req_id = state.get("request_id") or "unknown"
            logger.warning(
                "Rate limit exceeded: bucket=%s ip=%s path=%s retry_after=%ds [request_id=%s]",
                bucket,
                client_ip,
                path,
                decision.retry_after_seconds,
                req_id,
            )
            envelope = ErrorEnvelope(
                error=RFC9457Error(
                    type="about:blank",
                    title="Too Many Requests",
                    status=429,
                    detail=f"Bạn gửi yêu cầu quá nhanh. Vui lòng thử lại sau {decision.retry_after_seconds} giây.",
                    instance=path,
                )
            )
            headers = {**rate_headers, HEADER_RETRY_AFTER: str(decision.retry_after_seconds)}
            response = JSONResponse(
                status_code=429,
                content=envelope.model_dump(exclude_none=True),
                headers=headers,
            )
            await response(scope, receive, send)
            return

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                response_headers = MutableHeaders(scope=message)
                for header_name, header_val in rate_headers.items():
                    response_headers[header_name] = header_val
            await send(message)

        await self.app(scope, receive, send_wrapper)
