"""Custom application exceptions and centralized RFC 9457 error handlers."""

import logging
from collections.abc import Callable, Mapping
from http import HTTPStatus
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from core.middleware import HEADER_REQUEST_ID
from schemas.common import ErrorEnvelope, RFC9457Error

logger = logging.getLogger(__name__)


class AppException(Exception):
    """Base exception for application-specific errors with RFC 9457 mapping."""

    def __init__(
        self,
        status_code: int = 500,
        title: str | None = None,
        detail: str | None = None,
        type_uri: str = "about:blank",
        invalid_params: list[dict[str, Any]] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        """Initialize application exception with RFC 9457 attributes."""
        self.status_code = status_code
        self.title = title or self._get_default_title(status_code)
        self.detail = detail
        self.type_uri = type_uri
        self.invalid_params = invalid_params
        self.headers = headers
        super().__init__(self.detail or self.title)

    @staticmethod
    def _get_default_title(status_code: int) -> str:
        """Derive standard HTTP phrase for status code."""
        try:
            return HTTPStatus(status_code).phrase
        except ValueError:
            return "Application Error"


class NotFoundError(AppException):
    """Raised when a requested resource does not exist."""

    def __init__(
        self,
        detail: str | None = "Resource not found",
        invalid_params: list[dict[str, Any]] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        """Initialize 404 Not Found exception."""
        super().__init__(
            status_code=404,
            title="Not Found",
            detail=detail,
            invalid_params=invalid_params,
            headers=headers,
        )


class BadRequestError(AppException):
    """Raised when client input or parameter validation fails."""

    def __init__(
        self,
        detail: str | None = "Bad Request",
        invalid_params: list[dict[str, Any]] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        """Initialize 400 Bad Request exception."""
        super().__init__(
            status_code=400,
            title="Bad Request",
            detail=detail,
            invalid_params=invalid_params,
            headers=headers,
        )


class UnauthorizedError(AppException):
    """Raised when authentication credentials are missing or invalid."""

    def __init__(
        self,
        detail: str | None = "Unauthorized",
        invalid_params: list[dict[str, Any]] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        """Initialize 401 Unauthorized exception."""
        super().__init__(
            status_code=401,
            title="Unauthorized",
            detail=detail,
            invalid_params=invalid_params,
            headers=headers,
        )


class ForbiddenError(AppException):
    """Raised when client lacks permissions for the target resource."""

    def __init__(
        self,
        detail: str | None = "Forbidden",
        invalid_params: list[dict[str, Any]] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        """Initialize 403 Forbidden exception."""
        super().__init__(
            status_code=403,
            title="Forbidden",
            detail=detail,
            invalid_params=invalid_params,
            headers=headers,
        )


class TooManyRequestsError(AppException):
    """Raised when admission capacity or rate limits are exceeded."""

    def __init__(
        self,
        detail: str | None = "Too Many Requests",
        invalid_params: list[dict[str, Any]] | None = None,
        headers: dict[str, str] | None = None,
        type_uri: str = "urn:problem:queue-full",
    ) -> None:
        """Initialize 429 Too Many Requests exception."""
        merged_headers = {"Retry-After": "5"}
        if headers:
            merged_headers.update(headers)
        super().__init__(
            status_code=429,
            title="Too Many Requests",
            detail=detail,
            invalid_params=invalid_params,
            headers=merged_headers,
            type_uri=type_uri,
        )


class PayloadTooLargeError(AppException):
    """Raised when an uploaded payload exceeds the configured maximum size."""

    def __init__(
        self,
        detail: str | None = "Payload Too Large",
        invalid_params: list[dict[str, Any]] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        """Initialize 413 Payload Too Large exception."""
        super().__init__(
            status_code=413,
            title="Payload Too Large",
            detail=detail,
            invalid_params=invalid_params,
            headers=headers,
        )


def _build_error_response(
    status_code: int,
    title: str,
    detail: str | None,
    instance: str | None,
    type_uri: str = "about:blank",
    invalid_params: list[dict[str, Any]] | None = None,
    headers: Mapping[str, str] | None = None,
) -> JSONResponse:
    """Helper to build RFC 9457 ErrorEnvelope JSONResponse."""
    error_obj = RFC9457Error(
        type=type_uri,
        title=title,
        status=status_code,
        detail=detail,
        instance=instance,
        invalid_params=invalid_params,
    )
    envelope = ErrorEnvelope(error=error_obj)
    return JSONResponse(
        status_code=status_code,
        content=envelope.model_dump(exclude_none=True),
        headers=headers,
    )


async def app_exception_handler(
    request: Request,
    exc: Any,
) -> JSONResponse:
    """Handle custom application exceptions."""
    app_exc: AppException = exc
    log_level = logging.ERROR if app_exc.status_code >= 500 else logging.WARNING
    logger.log(
        log_level,
        "Application error %d (%s) processing %s: %s",
        app_exc.status_code,
        app_exc.title,
        request.url.path,
        app_exc.detail or app_exc.title,
    )
    return _build_error_response(
        status_code=app_exc.status_code,
        title=app_exc.title,
        detail=app_exc.detail,
        instance=request.url.path,
        type_uri=app_exc.type_uri,
        invalid_params=app_exc.invalid_params,
        headers=app_exc.headers,
    )


async def http_exception_handler(
    request: Request,
    exc: Any,
) -> JSONResponse:
    """Handle standard Starlette/FastAPI HTTPExceptions."""
    http_exc: StarletteHTTPException = exc
    title = AppException._get_default_title(http_exc.status_code)
    if http_exc.status_code >= 500:
        logger.error(
            "HTTP error %d (%s) processing %s: %s",
            http_exc.status_code,
            title,
            request.url.path,
            http_exc.detail or title,
        )
    return _build_error_response(
        status_code=http_exc.status_code,
        title=title,
        detail=str(http_exc.detail) if http_exc.detail else None,
        instance=request.url.path,
        headers=http_exc.headers,
    )


async def validation_exception_handler(
    request: Request,
    exc: Any,
) -> JSONResponse:
    """Handle FastAPI/Pydantic request validation errors."""
    val_exc: RequestValidationError = exc
    invalid_params: list[dict[str, Any]] = []
    for err in val_exc.errors():
        loc = [str(x) for x in err.get("loc", [])]
        field_name = ".".join(loc) if loc else "body"
        invalid_params.append(
            {
                "name": field_name,
                "reason": err.get("msg", "Validation error"),
                "type": err.get("type", "value_error"),
            }
        )

    logger.warning(
        "Request validation error (422) processing %s: %d invalid param(s) fields=%s",
        request.url.path,
        len(invalid_params),
        [p["name"] for p in invalid_params],
    )
    return _build_error_response(
        status_code=422,
        title="Unprocessable Entity",
        detail="Request validation failed. Verify parameters.",
        instance=request.url.path,
        invalid_params=invalid_params,
    )


async def unhandled_exception_handler(
    request: Request,
    exc: Any,
) -> JSONResponse:
    """Catch-all handler for unexpected internal exceptions."""
    req_id = getattr(request.state, "request_id", None)
    ws_id = getattr(request.state, "workspace_id", None)
    log_extra: dict[str, Any] = {}
    if req_id is not None:
        log_extra["request_id"] = req_id
    if ws_id is not None:
        log_extra["workspace_id"] = ws_id

    logger.error(
        "Unhandled server error [%s] processing %s: %s",
        req_id or "unknown",
        request.url.path,
        exc,
        exc_info=(type(exc), exc, exc.__traceback__),
        extra=log_extra,
    )
    response_headers = {HEADER_REQUEST_ID: req_id} if req_id else None
    return _build_error_response(
        status_code=500,
        title="Internal Server Error",
        detail="An internal server error occurred.",
        instance=request.url.path,
        headers=response_headers,
    )


async def queue_full_exception_handler(
    request: Request,
    exc: Any,
) -> JSONResponse:
    """Handle domain QueueFullError mapping to HTTP 429 with RFC 9457 error envelope."""
    logger.warning(
        "Workspace queue full (429) processing %s (%s): %s",
        request.url.path,
        type(exc).__name__,
        exc,
    )
    return _build_error_response(
        status_code=429,
        title="Workspace Queue Full",
        detail=str(exc),
        instance=request.url.path,
        type_uri="urn:problem:queue-full",
        headers={"Retry-After": "5"},
    )


async def invalid_doc_id_exception_handler(
    request: Request,
    exc: Any,
) -> JSONResponse:
    """Handle domain InvalidDocIdError mapping to HTTP 400 with RFC 9457 error envelope."""
    logger.warning(
        "Invalid document ID rejected (400) processing %s (%s): %s",
        request.url.path,
        type(exc).__name__,
        exc,
    )
    return _build_error_response(
        status_code=400,
        title="Bad Request",
        detail=str(exc),
        instance=request.url.path,
    )


async def invalid_ingestion_path_exception_handler(
    request: Request,
    exc: Any,
) -> JSONResponse:
    """Handle domain InvalidIngestionPathError mapping to HTTP 400 with RFC 9457 error envelope."""
    logger.warning(
        "Invalid ingestion path rejected (400) processing %s (%s): %s",
        request.url.path,
        type(exc).__name__,
        exc,
    )
    return _build_error_response(
        status_code=400,
        title="Bad Request",
        detail=str(exc),
        instance=request.url.path,
    )


def register_exception_handlers(app: FastAPI) -> None:
    """Register all centralized RFC 9457 exception handlers on the app."""
    from services.knowledge.admission import QueueFullError
    from services.knowledge.document_store import InvalidDocIdError
    from services.knowledge.path_guard import InvalidIngestionPathError

    handler_map: dict[Any, Callable[..., Any]] = {
        AppException: app_exception_handler,
        StarletteHTTPException: http_exception_handler,
        RequestValidationError: validation_exception_handler,
        QueueFullError: queue_full_exception_handler,
        InvalidDocIdError: invalid_doc_id_exception_handler,
        InvalidIngestionPathError: invalid_ingestion_path_exception_handler,
        Exception: unhandled_exception_handler,
    }
    for exc_cls, handler in handler_map.items():
        app.add_exception_handler(exc_cls, handler)
