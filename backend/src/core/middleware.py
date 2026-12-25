"""Middleware components for request correlation and access logging."""

import logging
import re
import time
import uuid
from collections.abc import Awaitable, Callable
from urllib.parse import unquote

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

from core.logging import request_id_var, workspace_id_var

HEADER_REQUEST_ID = "X-Request-ID"
HEADER_WORKSPACE_ID = "X-Workspace-ID"
SAFE_REQUEST_ID_REGEX = re.compile(r"^[a-zA-Z0-9_\-]{1,64}$")
logger = logging.getLogger(__name__)


class RequestIDMiddleware(BaseHTTPMiddleware):
    """Middleware ensuring every request has a unique correlation ID."""

    async def dispatch(
        self,
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        """Process incoming request, bind correlation contextvars, and inject X-Request-ID header."""
        raw_id = request.headers.get(HEADER_REQUEST_ID)
        cleaned_id = raw_id.strip() if raw_id else ""
        if cleaned_id and SAFE_REQUEST_ID_REGEX.match(cleaned_id):
            req_id = cleaned_id
        else:
            req_id = str(uuid.uuid4())

        raw_ws = request.headers.get(HEADER_WORKSPACE_ID)
        cleaned_ws = raw_ws.strip() if raw_ws else ""
        bound_ws = cleaned_ws if (cleaned_ws and SAFE_REQUEST_ID_REGEX.match(cleaned_ws)) else None

        # Attach to request state for downstream handlers and logging
        request.state.request_id = req_id

        req_token = request_id_var.set(req_id)
        ws_token = workspace_id_var.set(bound_ws)
        try:
            response = await call_next(request)
            response.headers[HEADER_REQUEST_ID] = req_id
            return response
        finally:
            workspace_id_var.reset(ws_token)
            request_id_var.reset(req_token)


class AccessLogMiddleware(BaseHTTPMiddleware):
    """Middleware logging HTTP access metrics with request correlation."""

    async def dispatch(
        self,
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        """Log request duration, path, status code, and correlation ID."""
        start_time = time.perf_counter()
        status_code = 500
        try:
            response = await call_next(request)
            status_code = response.status_code
            return response
        finally:
            duration_ms = (time.perf_counter() - start_time) * 1000
            req_id = getattr(request.state, "request_id", "unknown")
            sanitized_path = self._sanitize_path(request.url.path)
            log_level = (
                logging.DEBUG
                if request.method == "GET" and sanitized_path == "/health" and status_code < 400
                else logging.INFO
            )

            logger.log(
                log_level,
                "%s %s -> %d (%.2fms) [request_id=%s]",
                request.method,
                sanitized_path,
                status_code,
                duration_ms,
                req_id,
            )

    @staticmethod
    def _sanitize_path(path: str) -> str:
        """Sanitize URI path for logging by stripping control chars and redacting PII segments."""
        if not path:
            return path
        from security.hook import mask_for_log

        cleaned = unquote(path).replace("\r", "").replace("\n", "")
        return str(mask_for_log(cleaned))
