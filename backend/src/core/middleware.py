"""Middleware components for request correlation and access logging."""

import logging
import re
import time
import uuid
from collections.abc import Awaitable, Callable

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

HEADER_REQUEST_ID = "X-Request-ID"
SAFE_REQUEST_ID_REGEX = re.compile(r"^[a-zA-Z0-9_\-]{1,64}$")
logger = logging.getLogger("bizcare.access")


class RequestIDMiddleware(BaseHTTPMiddleware):
    """Middleware ensuring every request has a unique correlation ID."""

    async def dispatch(
        self,
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        """Process incoming request and inject X-Request-ID header."""
        raw_id = request.headers.get(HEADER_REQUEST_ID)
        cleaned_id = raw_id.strip() if raw_id else ""
        if cleaned_id and SAFE_REQUEST_ID_REGEX.match(cleaned_id):
            req_id = cleaned_id
        else:
            req_id = str(uuid.uuid4())

        # Attach to request state for downstream handlers and logging
        request.state.request_id = req_id

        response = await call_next(request)
        response.headers[HEADER_REQUEST_ID] = req_id
        return response


class AccessLogMiddleware(BaseHTTPMiddleware):
    """Middleware logging HTTP access metrics with request correlation."""

    async def dispatch(
        self,
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        """Log request duration, path, status code, and correlation ID."""
        start_time = time.perf_counter()
        response = await call_next(request)
        duration_ms = (time.perf_counter() - start_time) * 1000

        req_id = getattr(request.state, "request_id", "unknown")
        sanitized_path = self._sanitize_path(request.url.path)

        logger.info(
            "%s %s -> %d (%.2fms) [request_id=%s]",
            request.method,
            sanitized_path,
            response.status_code,
            duration_ms,
            req_id,
        )
        return response

    @staticmethod
    def _sanitize_path(path: str) -> str:
        """Sanitize URI path for logging; hook for future PII masking."""
        return path
