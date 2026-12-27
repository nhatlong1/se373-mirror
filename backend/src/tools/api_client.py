"""HTTP client for each business's simulated business API (mock API).

Per UC-03, every call has a timeout and bounded retries on transient errors (TOOL_TIMEOUT_SECONDS /
TOOL_MAX_RETRIES, defaults in core/config.py), and returns a normalised result so tools can report friendly
errors instead of raw error text.

Retry rule: read-only calls (GET, or a POST preview with dry_run=true) are retried on timeout /
connection loss / 5xx errors. Real writes (no dry_run) are retried only when the request certainly never
reached the server (could not connect), because resending a request the server already received could
create the booking twice.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from typing import Any

import httpcore
import httpx

from core.config import load_agent_config
from core.logging import workspace_id_var
from core.url_validation import (
    UnsafeUrlError,
    allow_private_business_api_urls,
    resolve_and_validate_host,
    validate_outbound_url,
)
from observability.langfuse_client import langfuse_observation, update_langfuse_observation

logger = logging.getLogger(__name__)

RETRYABLE_STATUS = {500, 502, 503, 504}


class SafeNetworkBackend(httpcore.SyncBackend):
    """Sync network backend that validates DNS and pins the validated IP before opening a TCP socket."""

    def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Iterable[Any] | None = None,
    ) -> httpcore.NetworkStream:
        allow_private = allow_private_business_api_urls()
        if allow_private:
            return super().connect_tcp(
                host,
                port,
                timeout=timeout,
                local_address=local_address,
                socket_options=socket_options,
            )

        validated_ips = resolve_and_validate_host(host, port, allow_private=False, require_dns=True)
        last_exc: Exception | None = None
        for ip in validated_ips:
            try:
                return super().connect_tcp(
                    ip,
                    port,
                    timeout=timeout,
                    local_address=local_address,
                    socket_options=socket_options,
                )
            except (httpcore.ConnectError, httpcore.ConnectTimeout) as exc:
                last_exc = exc
        if last_exc is not None:
            raise last_exc
        raise UnsafeUrlError("business_api_url host did not resolve to any valid IP address")


class SafeBusinessApiTransport(httpx.HTTPTransport):
    """httpx transport enforcing URL validation and IP pinning on every outbound Business API request."""

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        ssl_context = getattr(self._pool, "_ssl_context", None)
        max_connections = getattr(self._pool, "_max_connections", None)
        max_keepalive_connections = getattr(self._pool, "_max_keepalive_connections", None)
        keepalive_expiry = getattr(self._pool, "_keepalive_expiry", 5.0)
        http1 = getattr(self._pool, "_http1", True)
        http2 = getattr(self._pool, "_http2", False)
        local_address = getattr(self._pool, "_local_address", None)
        retries = getattr(self._pool, "_retries", 0)
        socket_options = getattr(self._pool, "_socket_options", None)
        self._pool = httpcore.ConnectionPool(
            ssl_context=ssl_context,
            max_connections=max_connections,
            max_keepalive_connections=max_keepalive_connections,
            keepalive_expiry=keepalive_expiry,
            http1=http1,
            http2=http2,
            local_address=local_address,
            retries=retries,
            socket_options=socket_options,
            network_backend=SafeNetworkBackend(),
        )

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        validate_outbound_url(str(request.url), resolve_dns=False)
        return super().handle_request(request)


class AsyncSafeNetworkBackend(httpcore.AnyIOBackend):  # ty: ignore[unsupported-base]
    """Async network backend that validates DNS off-loop and pins the validated IP before opening a TCP socket."""

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Iterable[Any] | None = None,
    ) -> httpcore.AsyncNetworkStream:
        allow_private = allow_private_business_api_urls()
        if allow_private:
            return await super().connect_tcp(
                host,
                port,
                timeout=timeout,
                local_address=local_address,
                socket_options=socket_options,
            )

        validated_ips = await asyncio.to_thread(
            resolve_and_validate_host, host, port, allow_private=False, require_dns=True
        )
        last_exc: Exception | None = None
        for ip in validated_ips:
            try:
                return await super().connect_tcp(
                    ip,
                    port,
                    timeout=timeout,
                    local_address=local_address,
                    socket_options=socket_options,
                )
            except (httpcore.ConnectError, httpcore.ConnectTimeout) as exc:
                last_exc = exc
        if last_exc is not None:
            raise last_exc
        raise UnsafeUrlError("business_api_url host did not resolve to any valid IP address")


class SafeAsyncBusinessApiTransport(httpx.AsyncHTTPTransport):
    """Async httpx transport enforcing URL validation and IP pinning on every outbound Business API request."""

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        ssl_context = getattr(self._pool, "_ssl_context", None)
        max_connections = getattr(self._pool, "_max_connections", None)
        max_keepalive_connections = getattr(self._pool, "_max_keepalive_connections", None)
        keepalive_expiry = getattr(self._pool, "_keepalive_expiry", 5.0)
        http1 = getattr(self._pool, "_http1", True)
        http2 = getattr(self._pool, "_http2", False)
        local_address = getattr(self._pool, "_local_address", None)
        retries = getattr(self._pool, "_retries", 0)
        socket_options = getattr(self._pool, "_socket_options", None)
        self._pool = httpcore.AsyncConnectionPool(
            ssl_context=ssl_context,
            max_connections=max_connections,
            max_keepalive_connections=max_keepalive_connections,
            keepalive_expiry=keepalive_expiry,
            http1=http1,
            http2=http2,
            local_address=local_address,
            retries=retries,
            socket_options=socket_options,
            network_backend=AsyncSafeNetworkBackend(),
        )

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        validate_outbound_url(str(request.url), resolve_dns=False)
        return await super().handle_async_request(request)


@dataclass
class ApiResponse:
    ok: bool
    status_code: int | None = None
    data: Any = None
    error_code: str | None = None
    message: str | None = None
    details: Any = None
    attempts: int = 1
    latency_ms: float | None = None

    @property
    def unavailable(self) -> bool:
        """The API is unusable (timeout, connection loss, 5xx error) after retrying."""
        return not self.ok and (self.status_code is None or self.status_code >= 500)


class BusinessApiClient:
    def __init__(
        self,
        base_url: str,
        *,
        timeout: float | None = None,
        max_retries: int | None = None,
        token: str | None = None,
        workspace_id: str | None = None,
        backoff_seconds: float = 0.3,
        http_client: httpx.Client | None = None,
        async_http_client: httpx.AsyncClient | None = None,
        sleep: Callable[[float], None] = time.sleep,
        async_sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        """timeout / max_retries left as None come from the agent config (.env, BizCare defaults)."""
        if timeout is None or max_retries is None:
            cfg = load_agent_config()
            timeout = cfg.tool_timeout_seconds if timeout is None else timeout
            max_retries = cfg.tool_max_retries if max_retries is None else max_retries
        # Contract v1 §1 (docs/business-api/README.md): the business's key travels in X-Api-Key, never in the URL.
        headers = {"X-Api-Key": token} if token else None
        self._base_url = base_url
        self._headers = headers
        self._injected_sync_http = http_client is not None
        self._injected_async_http = async_http_client is not None
        self._http = http_client or httpx.Client(
            base_url=base_url,
            timeout=timeout,
            headers=headers,
            follow_redirects=False,
            trust_env=False,
            transport=SafeBusinessApiTransport(),
        )
        self._async_http: httpx.AsyncClient | None = async_http_client
        self._async_http_loop: asyncio.AbstractEventLoop | None = None
        self.workspace_id = workspace_id
        self.timeout = timeout
        self.max_retries = max_retries
        self.backoff_seconds = backoff_seconds
        self._sleep = sleep
        self._async_sleep = async_sleep

    def _ensure_async_http(self) -> httpx.AsyncClient:
        if self._injected_async_http and self._async_http is not None:
            return self._async_http
        current_loop = asyncio.get_running_loop()
        if (
            self._async_http is None
            or self._async_http.is_closed
            or self._async_http_loop is not current_loop
            or self._async_http_loop.is_closed()
        ):
            self._async_http = httpx.AsyncClient(
                base_url=self._base_url,
                timeout=self.timeout,
                headers=self._headers,
                follow_redirects=False,
                trust_env=False,
                transport=SafeAsyncBusinessApiTransport(),
            )
            self._async_http_loop = current_loop
        return self._async_http

    def get(self, path: str, params: dict | None = None) -> ApiResponse:
        return self.request("GET", path, params=params, idempotent=True)

    def post(self, path: str, json: dict, *, idempotent: bool) -> ApiResponse:
        return self.request("POST", path, json=json, idempotent=idempotent)

    async def aget(self, path: str, params: dict | None = None) -> ApiResponse:
        return await self.arequest("GET", path, params=params, idempotent=True)

    async def apost(self, path: str, json: dict, *, idempotent: bool) -> ApiResponse:
        return await self.arequest("POST", path, json=json, idempotent=idempotent)

    def request(
        self,
        method: str,
        path: str,
        *,
        params: dict | None = None,
        json: dict | None = None,
        idempotent: bool = True,
    ) -> ApiResponse:
        params = {k: v for k, v in (params or {}).items() if v is not None}
        method_upper = method.upper()
        clean_path = path.split("?", 1)[0]
        started = time.perf_counter()
        resolved_workspace_id = self.workspace_id or workspace_id_var.get()
        target_host = getattr(getattr(self._http, "base_url", None), "host", None) or None
        obs_metadata: dict[str, Any] = {
            "idempotent": idempotent,
            "max_retries": self.max_retries,
        }
        if resolved_workspace_id:
            obs_metadata["workspace_id"] = resolved_workspace_id
        if target_host:
            obs_metadata["host"] = target_host
        finalized = False

        def _finalize(result: ApiResponse, obs: Any | None) -> ApiResponse:
            nonlocal finalized
            latency_ms = round((time.perf_counter() - started) * 1000, 1)
            result.latency_ms = latency_ms
            level = "ERROR" if result.unavailable else ("WARNING" if not result.ok else "DEFAULT")
            update_langfuse_observation(
                obs,
                output={
                    "ok": result.ok,
                    "status_code": result.status_code,
                    "error_code": result.error_code,
                    "attempts": result.attempts,
                    "latency_ms": latency_ms,
                },
                metadata={
                    **obs_metadata,
                    "attempts": result.attempts,
                    "latency_ms": latency_ms,
                },
                level=level,
                status_message=result.error_code if not result.ok else None,
            )
            finalized = True
            return result

        with langfuse_observation(
            f"business_api.{method_upper}",
            as_type="span",
            input={"method": method_upper, "path": clean_path},
            metadata=obs_metadata,
        ) as obs:
            attempt = 0
            try:
                while True:
                    attempt += 1
                    can_retry = attempt <= self.max_retries
                    try:
                        resp = self._http.request(method, path, params=params, json=json)
                    except UnsafeUrlError as exc:
                        result = _finalize(
                            _failure(
                                "API_URL_BLOCKED",
                                "Địa chỉ Business API không được phép truy cập.",
                                exc,
                                attempt,
                            ),
                            obs,
                        )
                        logger.warning(
                            "Business API request blocked by URL guard: method=%s path=%s error=%s latency_ms=%.1f",
                            method_upper,
                            path,
                            type(exc).__name__,
                            result.latency_ms,
                            extra={
                                "http_method": method_upper,
                                "http_path": path,
                                "error_code": result.error_code,
                                "attempts": attempt,
                                "latency_ms": result.latency_ms,
                            },
                        )
                        return result
                    except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
                        # Request chưa tới server: retry an toàn kể cả với lời gọi ghi.
                        if can_retry:
                            logger.warning(
                                "Business API connect error on attempt %d/%d (%s %s): %s; retrying",
                                attempt,
                                self.max_retries + 1,
                                method_upper,
                                path,
                                type(exc).__name__,
                            )
                            self._wait(attempt)
                            continue
                        result = _finalize(
                            _failure(
                                "API_UNREACHABLE",
                                "Không kết nối được hệ thống của doanh nghiệp.",
                                exc,
                                attempt,
                            ),
                            obs,
                        )
                        logger.error(
                            "Business API unreachable after %d attempt(s) (%s %s, latency_ms=%.1f): %s",
                            attempt,
                            method_upper,
                            path,
                            result.latency_ms,
                            type(exc).__name__,
                            extra={
                                "http_method": method_upper,
                                "http_path": path,
                                "error_code": result.error_code,
                                "attempts": attempt,
                                "latency_ms": result.latency_ms,
                            },
                        )
                        return result
                    except httpx.TimeoutException as exc:
                        if can_retry and idempotent:
                            logger.warning(
                                "Business API timeout on attempt %d/%d (%s %s): %s; retrying",
                                attempt,
                                self.max_retries + 1,
                                method_upper,
                                path,
                                type(exc).__name__,
                            )
                            self._wait(attempt)
                            continue
                        result = _finalize(
                            _failure(
                                "API_TIMEOUT",
                                "Hệ thống của doanh nghiệp phản hồi quá lâu.",
                                exc,
                                attempt,
                            ),
                            obs,
                        )
                        logger.error(
                            "Business API timed out after %d attempt(s) (%s %s, latency_ms=%.1f): %s",
                            attempt,
                            method_upper,
                            path,
                            result.latency_ms,
                            type(exc).__name__,
                            extra={
                                "http_method": method_upper,
                                "http_path": path,
                                "error_code": result.error_code,
                                "attempts": attempt,
                                "latency_ms": result.latency_ms,
                            },
                        )
                        return result
                    except httpx.TransportError as exc:
                        if can_retry and idempotent:
                            logger.warning(
                                "Business API transport error on attempt %d/%d (%s %s): %s; retrying",
                                attempt,
                                self.max_retries + 1,
                                method_upper,
                                path,
                                type(exc).__name__,
                            )
                            self._wait(attempt)
                            continue
                        result = _finalize(
                            _failure(
                                "API_UNREACHABLE",
                                "Kết nối tới hệ thống của doanh nghiệp bị gián đoạn.",
                                exc,
                                attempt,
                            ),
                            obs,
                        )
                        logger.error(
                            "Business API transport failed after %d attempt(s) (%s %s, latency_ms=%.1f): %s",
                            attempt,
                            method_upper,
                            path,
                            result.latency_ms,
                            type(exc).__name__,
                            extra={
                                "http_method": method_upper,
                                "http_path": path,
                                "error_code": result.error_code,
                                "attempts": attempt,
                                "latency_ms": result.latency_ms,
                            },
                        )
                        return result

                    if resp.status_code in RETRYABLE_STATUS and can_retry and idempotent:
                        logger.warning(
                            "Business API returned HTTP %d on attempt %d/%d (%s %s); retrying",
                            resp.status_code,
                            attempt,
                            self.max_retries + 1,
                            method_upper,
                            path,
                        )
                        self._wait(attempt)
                        continue

                    result = _finalize(_parse(resp, attempt), obs)
                    log_extra = {
                        "http_method": method_upper,
                        "http_path": path,
                        "status_code": resp.status_code,
                        "error_code": result.error_code,
                        "attempts": attempt,
                        "latency_ms": result.latency_ms,
                    }
                    if resp.is_success:
                        logger.info(
                            "Business API %s %s -> HTTP %d (attempts=%d latency_ms=%.1f)",
                            method_upper,
                            path,
                            resp.status_code,
                            attempt,
                            result.latency_ms,
                            extra=log_extra,
                        )
                    elif resp.status_code >= 500:
                        logger.error(
                            "Business API returned HTTP %d after %d attempt(s) (%s %s, latency_ms=%.1f)",
                            resp.status_code,
                            attempt,
                            method_upper,
                            path,
                            result.latency_ms,
                            extra=log_extra,
                        )
                    else:
                        logger.warning(
                            "Business API %s %s -> HTTP %d error_code=%s (attempts=%d latency_ms=%.1f)",
                            method_upper,
                            path,
                            resp.status_code,
                            result.error_code,
                            attempt,
                            result.latency_ms,
                            extra=log_extra,
                        )
                    return result
            except Exception as exc:
                if not finalized:
                    latency_ms = round((time.perf_counter() - started) * 1000, 1)
                    err_text = str(exc).strip()
                    status_msg = f"{type(exc).__name__}: {err_text}" if err_text else type(exc).__name__
                    update_langfuse_observation(
                        obs,
                        output={
                            "ok": False,
                            "status_code": None,
                            "error_code": type(exc).__name__,
                            "attempts": attempt,
                            "latency_ms": latency_ms,
                        },
                        metadata={
                            **obs_metadata,
                            "attempts": attempt,
                            "latency_ms": latency_ms,
                        },
                        level="ERROR",
                        status_message=status_msg,
                    )
                raise

    async def arequest(
        self,
        method: str,
        path: str,
        *,
        params: dict | None = None,
        json: dict | None = None,
        idempotent: bool = True,
    ) -> ApiResponse:
        """Execute a non-blocking Business API request using httpx.AsyncClient with identical retry semantics."""
        if self._injected_sync_http and not self._injected_async_http:
            return await asyncio.to_thread(
                self.request,
                method,
                path,
                params=params,
                json=json,
                idempotent=idempotent,
            )

        async_http = self._ensure_async_http()
        params = {k: v for k, v in (params or {}).items() if v is not None}
        method_upper = method.upper()
        clean_path = path.split("?", 1)[0]
        started = time.perf_counter()
        resolved_workspace_id = self.workspace_id or workspace_id_var.get()
        target_host = getattr(getattr(async_http, "base_url", None), "host", None) or None
        obs_metadata: dict[str, Any] = {
            "idempotent": idempotent,
            "max_retries": self.max_retries,
        }
        if resolved_workspace_id:
            obs_metadata["workspace_id"] = resolved_workspace_id
        if target_host:
            obs_metadata["host"] = target_host
        finalized = False

        def _finalize(result: ApiResponse, obs: Any | None) -> ApiResponse:
            nonlocal finalized
            latency_ms = round((time.perf_counter() - started) * 1000, 1)
            result.latency_ms = latency_ms
            level = "ERROR" if result.unavailable else ("WARNING" if not result.ok else "DEFAULT")
            update_langfuse_observation(
                obs,
                output={
                    "ok": result.ok,
                    "status_code": result.status_code,
                    "error_code": result.error_code,
                    "attempts": result.attempts,
                    "latency_ms": latency_ms,
                },
                metadata={
                    **obs_metadata,
                    "attempts": result.attempts,
                    "latency_ms": latency_ms,
                },
                level=level,
                status_message=result.error_code if not result.ok else None,
            )
            finalized = True
            return result

        with langfuse_observation(
            f"business_api.{method_upper}",
            as_type="span",
            input={"method": method_upper, "path": clean_path},
            metadata=obs_metadata,
        ) as obs:
            attempt = 0
            try:
                while True:
                    attempt += 1
                    can_retry = attempt <= self.max_retries
                    try:
                        resp = await async_http.request(method, path, params=params, json=json)
                    except UnsafeUrlError as exc:
                        result = _finalize(
                            _failure(
                                "API_URL_BLOCKED",
                                "Địa chỉ Business API không được phép truy cập.",
                                exc,
                                attempt,
                            ),
                            obs,
                        )
                        logger.warning(
                            "Business API request blocked by URL guard: method=%s path=%s error=%s latency_ms=%.1f",
                            method_upper,
                            path,
                            type(exc).__name__,
                            result.latency_ms,
                            extra={
                                "http_method": method_upper,
                                "http_path": path,
                                "error_code": result.error_code,
                                "attempts": attempt,
                                "latency_ms": result.latency_ms,
                            },
                        )
                        return result
                    except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
                        if can_retry:
                            logger.warning(
                                "Business API connect error on attempt %d/%d (%s %s): %s; retrying",
                                attempt,
                                self.max_retries + 1,
                                method_upper,
                                path,
                                type(exc).__name__,
                            )
                            await self._await_backoff(attempt)
                            continue
                        result = _finalize(
                            _failure(
                                "API_UNREACHABLE",
                                "Không kết nối được hệ thống của doanh nghiệp.",
                                exc,
                                attempt,
                            ),
                            obs,
                        )
                        logger.error(
                            "Business API unreachable after %d attempt(s) (%s %s, latency_ms=%.1f): %s",
                            attempt,
                            method_upper,
                            path,
                            result.latency_ms,
                            type(exc).__name__,
                            extra={
                                "http_method": method_upper,
                                "http_path": path,
                                "error_code": result.error_code,
                                "attempts": attempt,
                                "latency_ms": result.latency_ms,
                            },
                        )
                        return result
                    except httpx.TimeoutException as exc:
                        if can_retry and idempotent:
                            logger.warning(
                                "Business API timeout on attempt %d/%d (%s %s): %s; retrying",
                                attempt,
                                self.max_retries + 1,
                                method_upper,
                                path,
                                type(exc).__name__,
                            )
                            await self._await_backoff(attempt)
                            continue
                        result = _finalize(
                            _failure(
                                "API_TIMEOUT",
                                "Hệ thống của doanh nghiệp phản hồi quá lâu.",
                                exc,
                                attempt,
                            ),
                            obs,
                        )
                        logger.error(
                            "Business API timed out after %d attempt(s) (%s %s, latency_ms=%.1f): %s",
                            attempt,
                            method_upper,
                            path,
                            result.latency_ms,
                            type(exc).__name__,
                            extra={
                                "http_method": method_upper,
                                "http_path": path,
                                "error_code": result.error_code,
                                "attempts": attempt,
                                "latency_ms": result.latency_ms,
                            },
                        )
                        return result
                    except httpx.TransportError as exc:
                        if can_retry and idempotent:
                            logger.warning(
                                "Business API transport error on attempt %d/%d (%s %s): %s; retrying",
                                attempt,
                                self.max_retries + 1,
                                method_upper,
                                path,
                                type(exc).__name__,
                            )
                            await self._await_backoff(attempt)
                            continue
                        result = _finalize(
                            _failure(
                                "API_UNREACHABLE",
                                "Kết nối tới hệ thống của doanh nghiệp bị gián đoạn.",
                                exc,
                                attempt,
                            ),
                            obs,
                        )
                        logger.error(
                            "Business API transport failed after %d attempt(s) (%s %s, latency_ms=%.1f): %s",
                            attempt,
                            method_upper,
                            path,
                            result.latency_ms,
                            type(exc).__name__,
                            extra={
                                "http_method": method_upper,
                                "http_path": path,
                                "error_code": result.error_code,
                                "attempts": attempt,
                                "latency_ms": result.latency_ms,
                            },
                        )
                        return result

                    if resp.status_code in RETRYABLE_STATUS and can_retry and idempotent:
                        logger.warning(
                            "Business API returned HTTP %d on attempt %d/%d (%s %s); retrying",
                            resp.status_code,
                            attempt,
                            self.max_retries + 1,
                            method_upper,
                            path,
                        )
                        await self._await_backoff(attempt)
                        continue

                    result = _finalize(_parse(resp, attempt), obs)
                    log_extra = {
                        "http_method": method_upper,
                        "http_path": path,
                        "status_code": resp.status_code,
                        "error_code": result.error_code,
                        "attempts": attempt,
                        "latency_ms": result.latency_ms,
                    }
                    if resp.is_success:
                        logger.info(
                            "Business API %s %s -> HTTP %d (attempts=%d latency_ms=%.1f)",
                            method_upper,
                            path,
                            resp.status_code,
                            attempt,
                            result.latency_ms,
                            extra=log_extra,
                        )
                    elif resp.status_code >= 500:
                        logger.error(
                            "Business API returned HTTP %d after %d attempt(s) (%s %s, latency_ms=%.1f)",
                            resp.status_code,
                            attempt,
                            method_upper,
                            path,
                            result.latency_ms,
                            extra=log_extra,
                        )
                    else:
                        logger.warning(
                            "Business API %s %s -> HTTP %d error_code=%s (attempts=%d latency_ms=%.1f)",
                            method_upper,
                            path,
                            resp.status_code,
                            result.error_code,
                            attempt,
                            result.latency_ms,
                            extra=log_extra,
                        )
                    return result
            except Exception as exc:
                if not finalized:
                    latency_ms = round((time.perf_counter() - started) * 1000, 1)
                    err_text = str(exc).strip()
                    status_msg = f"{type(exc).__name__}: {err_text}" if err_text else type(exc).__name__
                    update_langfuse_observation(
                        obs,
                        output={
                            "ok": False,
                            "status_code": None,
                            "error_code": type(exc).__name__,
                            "attempts": attempt,
                            "latency_ms": latency_ms,
                        },
                        metadata={
                            **obs_metadata,
                            "attempts": attempt,
                            "latency_ms": latency_ms,
                        },
                        level="ERROR",
                        status_message=status_msg,
                    )
                raise

    def close(self) -> None:
        self._http.close()

    async def aclose(self) -> None:
        if self._async_http is not None and not self._async_http.is_closed:
            await self._async_http.aclose()

    def _wait(self, attempt: int) -> None:
        self._sleep(self.backoff_seconds * attempt)

    async def _await_backoff(self, attempt: int) -> None:
        await self._async_sleep(self.backoff_seconds * attempt)


def _failure(code: str, message: str, exc: Exception, attempts: int) -> ApiResponse:
    return ApiResponse(
        ok=False,
        error_code=code,
        message=message,
        details=type(exc).__name__,
        attempts=attempts,
    )


def _parse(resp: httpx.Response, attempts: int) -> ApiResponse:
    try:
        body = resp.json()
    except ValueError:
        body = None
    if resp.is_success:
        return ApiResponse(ok=True, status_code=resp.status_code, data=body, attempts=attempts)
    code, message, details = _error_fields(resp.status_code, body)
    return ApiResponse(
        ok=False,
        status_code=resp.status_code,
        data=body,
        error_code=code,
        message=message,
        details=details,
        attempts=attempts,
    )


def _error_fields(status: int, body: Any) -> tuple[str, str, Any]:
    """Normalise the various error shapes into (code, message, details).

    - Business API errors (the standard contract): {"error": {"code", "message", "details"}}
    - FastAPI default errors: {"detail": "..."} or {"detail": [validation errors...]}
    """
    if isinstance(body, dict) and isinstance(body.get("error"), dict):
        err = body["error"]
        return (
            err.get("code") or f"HTTP_{status}",
            err.get("message") or "",
            err.get("details"),
        )
    if isinstance(body, dict) and "detail" in body:
        detail = body["detail"]
        if isinstance(detail, list):
            return "VALIDATION_ERROR", "Dữ liệu gửi lên không hợp lệ.", detail
        return f"HTTP_{status}", str(detail), None
    return f"HTTP_{status}", f"Hệ thống của doanh nghiệp trả về lỗi {status}.", None
