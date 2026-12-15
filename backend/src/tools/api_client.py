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

import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import httpx

from core.config import load_agent_config

RETRYABLE_STATUS = {500, 502, 503, 504}


@dataclass
class ApiResponse:
    ok: bool
    status_code: int | None = None
    data: Any = None
    error_code: str | None = None
    message: str | None = None
    details: Any = None
    attempts: int = 1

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
        backoff_seconds: float = 0.3,
        http_client: httpx.Client | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        """timeout / max_retries left as None come from the agent config (.env, BizCare defaults)."""
        if timeout is None or max_retries is None:
            cfg = load_agent_config()
            timeout = cfg.tool_timeout_seconds if timeout is None else timeout
            max_retries = cfg.tool_max_retries if max_retries is None else max_retries
        # Contract v1 §1 (docs/business-api/README.md): the business's key travels in X-Api-Key, never in the URL.
        headers = {"X-Api-Key": token} if token else None
        self._http = http_client or httpx.Client(base_url=base_url, timeout=timeout, headers=headers)
        self.timeout = timeout
        self.max_retries = max_retries
        self.backoff_seconds = backoff_seconds
        self._sleep = sleep

    def get(self, path: str, params: dict | None = None) -> ApiResponse:
        return self.request("GET", path, params=params, idempotent=True)

    def post(self, path: str, json: dict, *, idempotent: bool) -> ApiResponse:
        return self.request("POST", path, json=json, idempotent=idempotent)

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
        attempt = 0
        while True:
            attempt += 1
            can_retry = attempt <= self.max_retries
            try:
                resp = self._http.request(method, path, params=params, json=json)
            except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
                # Request chưa tới server: retry an toàn kể cả với lời gọi ghi.
                if can_retry:
                    self._wait(attempt)
                    continue
                return _failure(
                    "API_UNREACHABLE",
                    "Không kết nối được hệ thống của doanh nghiệp.",
                    exc,
                    attempt,
                )
            except httpx.TimeoutException as exc:
                if can_retry and idempotent:
                    self._wait(attempt)
                    continue
                return _failure(
                    "API_TIMEOUT",
                    "Hệ thống của doanh nghiệp phản hồi quá lâu.",
                    exc,
                    attempt,
                )
            except httpx.TransportError as exc:
                if can_retry and idempotent:
                    self._wait(attempt)
                    continue
                return _failure(
                    "API_UNREACHABLE",
                    "Kết nối tới hệ thống của doanh nghiệp bị gián đoạn.",
                    exc,
                    attempt,
                )

            if resp.status_code in RETRYABLE_STATUS and can_retry and idempotent:
                self._wait(attempt)
                continue
            return _parse(resp, attempt)

    def close(self) -> None:
        self._http.close()

    def _wait(self, attempt: int) -> None:
        self._sleep(self.backoff_seconds * attempt)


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
