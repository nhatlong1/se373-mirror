"""HTTP client gọi API nghiệp vụ giả lập (mock API) của từng doanh nghiệp.

Theo UC-03, mỗi lời gọi có timeout (mặc định 5 giây), retry có giới hạn (tối đa 2 lần) khi lỗi
tạm thời, và trả về kết quả đã chuẩn hoá để tool báo lỗi thân thiện thay vì văn bản lỗi thô.

Quy tắc retry: lời gọi chỉ đọc (GET, hoặc POST preview có dry_run=true) được thử lại khi timeout /
mất kết nối / lỗi 5xx. Lời gọi ghi thật (không có dry_run) chỉ thử lại khi chắc chắn request chưa
tới server (không kết nối được), vì nếu server đã nhận mà mình gửi lại thì có thể tạo lịch hai lần.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import httpx

DEFAULT_TIMEOUT_SECONDS = 5.0
DEFAULT_MAX_RETRIES = 2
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
        """API không dùng được (timeout, mất kết nối, lỗi 5xx) sau khi đã retry."""
        return not self.ok and (self.status_code is None or self.status_code >= 500)


class BusinessApiClient:
    def __init__(
        self,
        base_url: str,
        *,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
        max_retries: int = DEFAULT_MAX_RETRIES,
        backoff_seconds: float = 0.3,
        http_client: httpx.Client | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._http = http_client or httpx.Client(base_url=base_url, timeout=timeout)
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
                    "Không kết nối được hệ thống của tiệm.",
                    exc,
                    attempt,
                )
            except httpx.TimeoutException as exc:
                if can_retry and idempotent:
                    self._wait(attempt)
                    continue
                return _failure(
                    "API_TIMEOUT", "Hệ thống của tiệm phản hồi quá lâu.", exc, attempt
                )
            except httpx.TransportError as exc:
                if can_retry and idempotent:
                    self._wait(attempt)
                    continue
                return _failure(
                    "API_UNREACHABLE",
                    "Kết nối tới hệ thống của tiệm bị gián đoạn.",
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
        return ApiResponse(
            ok=True, status_code=resp.status_code, data=body, attempts=attempts
        )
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
    """Gom các dạng lỗi về (code, message, details).

    - API Mộc Miên và lỗi nghiệp vụ API gym: {"error": {"code", "message", "details"}}
    - Lỗi mặc định của FastAPI: {"detail": "..."} hoặc {"detail": [lỗi validate...]}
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
    return f"HTTP_{status}", f"Hệ thống của tiệm trả về lỗi {status}.", None
