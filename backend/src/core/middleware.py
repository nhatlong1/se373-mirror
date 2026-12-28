"""Middleware components for request correlation and access logging."""

import logging
import re
import time
import uuid
from typing import Any
from urllib.parse import unquote

from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from core.logging import request_id_var, workspace_id_var

HEADER_REQUEST_ID = "X-Request-ID"
HEADER_WORKSPACE_ID = "X-Workspace-ID"
SAFE_REQUEST_ID_REGEX = re.compile(r"^[a-zA-Z0-9_\-]{1,64}$")
logger = logging.getLogger(__name__)


class RequestIDMiddleware:
    """Pure ASGI middleware ensuring every request has a unique correlation ID."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Process incoming HTTP request, bind shared state and contextvars, and inject X-Request-ID header."""
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers = Headers(scope=scope)
        raw_id = headers.get(HEADER_REQUEST_ID)
        cleaned_id = raw_id.strip() if raw_id else ""
        if cleaned_id and SAFE_REQUEST_ID_REGEX.match(cleaned_id):
            req_id = cleaned_id
        else:
            req_id = str(uuid.uuid4())

        raw_ws = headers.get(HEADER_WORKSPACE_ID)
        cleaned_ws = raw_ws.strip() if raw_ws else ""
        bound_ws = cleaned_ws if (cleaned_ws and SAFE_REQUEST_ID_REGEX.match(cleaned_ws)) else None

        # Attach to shared request state for downstream handlers, access logs, and 500 error logging
        state = scope.setdefault("state", {})
        state["request_id"] = req_id
        state["workspace_id"] = bound_ws

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                response_headers = MutableHeaders(scope=message)
                response_headers[HEADER_REQUEST_ID] = req_id
            await send(message)

        req_token = request_id_var.set(req_id)
        ws_token = workspace_id_var.set(bound_ws)
        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            workspace_id_var.reset(ws_token)
            request_id_var.reset(req_token)


class AccessLogMiddleware:
    """Pure ASGI middleware logging HTTP access metrics with request correlation."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Log request duration, path, status code, and correlation IDs from shared request state."""
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        start_time = time.perf_counter()
        status_code = 500

        async def send_wrapper(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = int(message["status"])
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            duration_ms = (time.perf_counter() - start_time) * 1000
            state = scope.get("state") or {}
            req_id = state.get("request_id")
            ws_id = state.get("workspace_id")
            method = scope.get("method", "")
            raw_path = f"{scope.get('root_path', '')}{scope.get('path', '')}"
            sanitized_path = self._sanitize_path(raw_path)

            log_extra: dict[str, Any] = {}
            if req_id is not None:
                log_extra["request_id"] = req_id
            if ws_id is not None:
                log_extra["workspace_id"] = ws_id

            log_level = (
                logging.DEBUG
                if method == "GET" and sanitized_path.rstrip("/") in ("/health", "/health/ready") and status_code < 400
                else logging.INFO
            )

            logger.log(
                log_level,
                "%s %s -> %d (%.2fms) [request_id=%s]",
                method,
                sanitized_path,
                status_code,
                duration_ms,
                req_id or "unknown",
                extra=log_extra,
            )

    @staticmethod
    def _sanitize_path(path: str) -> str:
        """Sanitize URI path for logging by stripping control chars and redacting PII segments."""
        if not path:
            return path
        from security.hook import mask_for_log

        cleaned = unquote(path).replace("\r", "").replace("\n", "")
        return str(mask_for_log(cleaned))
