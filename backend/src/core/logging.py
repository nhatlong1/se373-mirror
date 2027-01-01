"""Structured stdlib logging configuration with JSON output, contextvars, and PII redaction."""

from __future__ import annotations

import contextvars
import json
import logging
import sys
import traceback
from collections.abc import Callable, Generator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

# Ambient correlation context bound per request / trace
request_id_var: ContextVar[str | None] = ContextVar("request_id", default=None)
workspace_id_var: ContextVar[str | None] = ContextVar("workspace_id", default=None)
trace_id_var: ContextVar[str | None] = ContextVar("trace_id", default=None)
langfuse_trace_id_var: ContextVar[str | None] = ContextVar("langfuse_trace_id", default=None)

HEADER_REQUEST_ID = "X-Request-ID"
HEADER_WORKSPACE_ID = "X-Workspace-ID"
HEADER_TRACE_ID = "X-Trace-ID"
HEADER_LANGFUSE_TRACE_ID = "X-Langfuse-Trace-ID"


@dataclass(frozen=True, slots=True)
class CorrelationEnvelope:
    """Immutable snapshot of correlation identifiers propagated across async, thread, and queue boundaries."""

    request_id: str | None = None
    workspace_id: str | None = None
    trace_id: str | None = None
    langfuse_trace_id: str | None = None

    @staticmethod
    def _normalize(value: Any) -> str | None:
        if not isinstance(value, str):
            return None
        cleaned = value.strip()
        return cleaned or None

    @classmethod
    def capture(
        cls,
        *,
        request_id: str | None = None,
        workspace_id: str | None = None,
        trace_id: str | None = None,
        langfuse_trace_id: str | None = None,
    ) -> CorrelationEnvelope:
        """Capture ambient correlation ContextVars with optional explicit overrides."""
        return cls(
            request_id=cls._normalize(request_id if request_id is not None else request_id_var.get()),
            workspace_id=cls._normalize(workspace_id if workspace_id is not None else workspace_id_var.get()),
            trace_id=cls._normalize(trace_id if trace_id is not None else trace_id_var.get()),
            langfuse_trace_id=cls._normalize(
                langfuse_trace_id if langfuse_trace_id is not None else langfuse_trace_id_var.get()
            ),
        )

    def to_dict(self) -> dict[str, str]:
        """Serialize correlation fields to string values (empty string when unset)."""
        return {
            "request_id": self._normalize(self.request_id) or "",
            "workspace_id": self._normalize(self.workspace_id) or "",
            "trace_id": self._normalize(self.trace_id) or "",
            "langfuse_trace_id": self._normalize(self.langfuse_trace_id) or "",
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any] | None) -> CorrelationEnvelope:
        """Deserialize a CorrelationEnvelope from a mapping, normalizing missing or blank values to None."""
        if not data:
            return cls()
        return cls(
            request_id=cls._normalize(data.get("request_id")),
            workspace_id=cls._normalize(data.get("workspace_id")),
            trace_id=cls._normalize(data.get("trace_id")),
            langfuse_trace_id=cls._normalize(data.get("langfuse_trace_id")),
        )

    @contextmanager
    def bind(self) -> Generator[CorrelationEnvelope, None, None]:
        """Set all four correlation ContextVars for the block and reset them cleanly on exit."""
        req_token = request_id_var.set(self._normalize(self.request_id))
        ws_token = workspace_id_var.set(self._normalize(self.workspace_id))
        trace_token = trace_id_var.set(self._normalize(self.trace_id))
        lf_token = langfuse_trace_id_var.set(self._normalize(self.langfuse_trace_id))
        try:
            yield self
        finally:
            langfuse_trace_id_var.reset(lf_token)
            trace_id_var.reset(trace_token)
            workspace_id_var.reset(ws_token)
            request_id_var.reset(req_token)


def build_correlation_headers(
    *,
    workspace_id: str | None = None,
    include_trace_headers: bool = True,
) -> dict[str, str]:
    """Build outbound HTTP correlation headers from ambient ContextVars.

    Maps non-empty ambient values to ``X-Request-ID``, ``X-Workspace-ID``, ``X-Trace-ID``,
    and ``X-Langfuse-Trace-ID``. Accepts an explicit ``workspace_id`` override (falling back
    to ``workspace_id_var`` when omitted or blank). Omitted or blank values produce no header.
    """
    headers: dict[str, str] = {}
    resolved_request_id = CorrelationEnvelope._normalize(request_id_var.get())
    if resolved_request_id:
        headers[HEADER_REQUEST_ID] = resolved_request_id

    resolved_workspace_id = CorrelationEnvelope._normalize(workspace_id) or CorrelationEnvelope._normalize(
        workspace_id_var.get()
    )
    if resolved_workspace_id:
        headers[HEADER_WORKSPACE_ID] = resolved_workspace_id

    if include_trace_headers:
        resolved_trace_id = CorrelationEnvelope._normalize(trace_id_var.get())
        if resolved_trace_id:
            headers[HEADER_TRACE_ID] = resolved_trace_id

        resolved_langfuse_trace_id = CorrelationEnvelope._normalize(langfuse_trace_id_var.get())
        if resolved_langfuse_trace_id:
            headers[HEADER_LANGFUSE_TRACE_ID] = resolved_langfuse_trace_id

    return headers


def with_current_context[T](
    fn: Callable[..., T],
    *args: Any,
    **kwargs: Any,
) -> Callable[[], T]:
    """Capture the current contextvars.Context and return a zero-arg callable executing ``fn`` inside it."""
    ctx = contextvars.copy_context()

    def _wrapped() -> T:
        return ctx.run(fn, *args, **kwargs)

    return _wrapped


@contextmanager
def bind_workspace_context(
    workspace_id: str | None,
    request: Any | None = None,
) -> Generator[str | None, None, None]:
    """Bind a validated workspace_id to workspace_id_var and request.state.workspace_id.

    Resets workspace_id_var cleanly on exit while preserving request.state.workspace_id so
    AccessLogMiddleware can emit the resolved tenant on the HTTP access log.
    """
    cleaned = workspace_id.strip() if isinstance(workspace_id, str) else ""
    bound = cleaned or None
    if request is not None and bound is not None:
        state = getattr(request, "state", None)
        if isinstance(state, dict):
            state["workspace_id"] = bound
        elif state is not None:
            state.workspace_id = bound

    token = workspace_id_var.set(bound)
    try:
        yield bound
    finally:
        workspace_id_var.reset(token)


# Re-entrancy guard preventing recursive logging loops during PII redaction
_in_pii_redaction: ContextVar[bool] = ContextVar("_in_pii_redaction", default=False)

# Sentinel attribute marking handlers owned by setup_logging() for idempotent reconfiguration
_MANAGED_HANDLER_ATTR = "_bizcare_managed_handler"

# Third-party loggers clamped to WARNING unless root LOG_LEVEL is DEBUG
_NOISY_THIRD_PARTY_LOGGERS: tuple[str, ...] = (
    "httpx",
    "httpcore",
    "urllib3",
    "qdrant_client",
)

_STANDARD_RECORD_ATTRS: frozenset[str] = frozenset(logging.LogRecord("", 0, "", 0, "", (), None).__dict__.keys()) | {
    "message",
    "asctime",
    "request_id",
    "workspace_id",
    "trace_id",
    "langfuse_trace_id",
}


class CorrelationFilter(logging.Filter):
    """Attach ambient contextvars (request_id, workspace_id, trace_id, langfuse_trace_id) to every LogRecord."""

    def filter(self, record: logging.LogRecord) -> bool:
        if not getattr(record, "request_id", None):
            record.request_id = request_id_var.get()
        if not getattr(record, "workspace_id", None):
            record.workspace_id = workspace_id_var.get()
        if not getattr(record, "trace_id", None):
            record.trace_id = trace_id_var.get()
        if not getattr(record, "langfuse_trace_id", None):
            record.langfuse_trace_id = langfuse_trace_id_var.get()
        return True


class PiiRedactionFilter(logging.Filter):
    """Sanitize LogRecord messages, args, exception text, and extra fields locally via PiiSecurityHook."""

    def filter(self, record: logging.LogRecord) -> bool:
        if _in_pii_redaction.get():
            return True

        token = _in_pii_redaction.set(True)
        try:
            from security.hook import mask_for_log

            try:
                rendered = record.getMessage()
            except Exception:  # noqa: BLE001
                rendered = str(record.msg)

            record.msg = mask_for_log(rendered)
            record.args = None

            if isinstance(record.exc_text, str) and record.exc_text:
                record.exc_text = mask_for_log(record.exc_text)
            elif record.exc_info and record.exc_info != (None, None, None) and isinstance(record.exc_info, tuple):
                formatted_exc = "".join(traceback.format_exception(*record.exc_info)).rstrip("\n")
                record.exc_text = mask_for_log(formatted_exc)

            if isinstance(record.stack_info, str) and record.stack_info:
                record.stack_info = mask_for_log(record.stack_info)

            extra_keys = [k for k in record.__dict__ if k not in _STANDARD_RECORD_ATTRS]
            if extra_keys:
                extra_payload = {k: record.__dict__[k] for k in extra_keys}
                masked_extra = mask_for_log(extra_payload)
                if isinstance(masked_extra, dict):
                    for k, v in masked_extra.items():
                        record.__dict__[k] = v
                else:
                    for k in extra_keys:
                        record.__dict__.pop(k, None)
        except Exception as exc:  # noqa: BLE001
            # Fail closed: never emit unredacted message, args, traceback, stack_info, or extra fields
            record.msg = f"[REDACTED: pii redaction error ({type(exc).__name__})]"
            record.args = None
            record.exc_info = None
            record.exc_text = None
            record.stack_info = None
            for k in [k for k in record.__dict__ if k not in _STANDARD_RECORD_ATTRS]:
                record.__dict__.pop(k, None)
            try:
                sys.stderr.write(f"PiiRedactionFilter failed: {type(exc).__name__}\n")
            except Exception:  # noqa: BLE001, S110 - stderr fallback must never recurse or crash logging
                pass
        finally:
            _in_pii_redaction.reset(token)

        return True


def _format_utc_timestamp(created: float) -> str:
    """Format a POSIX timestamp as an ISO-8601 UTC string with millisecond precision."""
    return datetime.fromtimestamp(created, tz=UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


class JsonFormatter(logging.Formatter):
    """Emit valid single-line JSON log records with correlation metadata."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": _format_utc_timestamp(record.created),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "request_id": getattr(record, "request_id", None),
            "workspace_id": getattr(record, "workspace_id", None),
            "trace_id": getattr(record, "trace_id", None),
            "langfuse_trace_id": getattr(record, "langfuse_trace_id", None),
        }

        if record.exc_text:
            payload["exception"] = record.exc_text
        elif record.exc_info and record.exc_info != (None, None, None):
            payload["exception"] = self.formatException(record.exc_info)

        if record.stack_info:
            payload["stack_info"] = self.formatStack(record.stack_info)

        for key, value in record.__dict__.items():
            if key not in _STANDARD_RECORD_ATTRS and key not in payload:
                payload[key] = value

        return json.dumps(payload, ensure_ascii=False, default=str)


def _json_default(obj: Any) -> Any:
    if isinstance(obj, Mapping):
        return dict(obj)
    if isinstance(obj, set):
        return sorted(obj, key=str)
    return str(obj)


def _format_extra_value(value: Any) -> str:
    """Serialize an extra log field value into a compact, single-line text representation."""
    if isinstance(value, (Mapping, list, tuple, set)):
        normalized: Any
        if isinstance(value, Mapping) and not isinstance(value, dict):
            normalized = dict(value)
        elif isinstance(value, set):
            normalized = sorted(value, key=str)
        else:
            normalized = value
        return json.dumps(
            normalized,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            default=_json_default,
        )
    if isinstance(value, bool) or value is None or isinstance(value, (int, float)):
        return str(value)
    text = str(value)
    if not text or any(ch.isspace() or ord(ch) < 32 for ch in text):
        return json.dumps(text, ensure_ascii=False)
    return text


class TextFormatter(logging.Formatter):
    """Emit concise, human-readable text logs with correlation IDs and extra fields for local development."""

    def format(self, record: logging.LogRecord) -> str:
        timestamp = _format_utc_timestamp(record.created)
        message = record.getMessage()

        ctx_parts: list[str] = []
        for field in ("request_id", "workspace_id", "trace_id", "langfuse_trace_id"):
            val = getattr(record, field, None)
            if val:
                ctx_parts.append(f"{field}={val}")
        ctx_segment = f" [{' '.join(ctx_parts)}]" if ctx_parts else ""

        extra_parts = [
            f"{key}={_format_extra_value(record.__dict__[key])}"
            for key in sorted(record.__dict__)
            if key not in _STANDARD_RECORD_ATTRS
        ]
        extra_segment = f" | {' '.join(extra_parts)}" if extra_parts else ""

        line = (
            f"{timestamp} [{record.levelname}] {record.name} "
            f"[{record.filename}:{record.lineno}]{ctx_segment} - {message}{extra_segment}"
        )

        exc_text = record.exc_text
        if not exc_text and record.exc_info and record.exc_info != (None, None, None):
            exc_text = self.formatException(record.exc_info)
        if exc_text:
            line = f"{line}\n{exc_text}"

        if record.stack_info:
            line = f"{line}\n{self.formatStack(record.stack_info)}"

        return line


def _resolve_log_level(level: str | int | None, debug: bool) -> int:
    """Resolve effective numeric logging level from explicit level or debug fallback."""
    if level is None:
        return logging.DEBUG if debug else logging.INFO
    if isinstance(level, int):
        return level
    normalized = str(level).strip().upper()
    if normalized == "WARN":
        normalized = "WARNING"
    resolved = logging.getLevelNamesMapping().get(normalized)
    if resolved is None:
        return logging.DEBUG if debug else logging.INFO
    return resolved


def setup_logging(
    debug: bool = False,
    *,
    level: str | int | None = None,
    log_format: str = "text",
) -> None:
    """Configure root stdlib logging idempotently with correlation and PII redaction filters.

    Preserves non-managed test capture handlers (such as pytest's LogCaptureHandler) while
    ensuring only a single BizCare StreamHandler(sys.stdout) is attached across restarts.
    """
    effective_level = _resolve_log_level(level, debug)
    fmt_name = str(log_format).strip().lower()

    root_logger = logging.getLogger()
    root_logger.setLevel(effective_level)

    # Remove previously attached BizCare handlers or plain stdout/stderr StreamHandlers
    # without touching test harness handlers (e.g. pytest LogCaptureHandler).
    for existing in list(root_logger.handlers):
        if getattr(existing, _MANAGED_HANDLER_ATTR, False) or type(existing) is logging.StreamHandler:
            root_logger.removeHandler(existing)

    handler = logging.StreamHandler(sys.stdout)
    setattr(handler, _MANAGED_HANDLER_ATTR, True)
    handler.setLevel(effective_level)
    handler.setFormatter(JsonFormatter() if fmt_name == "json" else TextFormatter())
    handler.addFilter(CorrelationFilter())
    handler.addFilter(PiiRedactionFilter())
    root_logger.addHandler(handler)

    # Route uvicorn and uvicorn.error through the root handler (JSON formatting, correlation, PII redaction)
    for uvicorn_name in ("uvicorn", "uvicorn.error"):
        uvicorn_logger = logging.getLogger(uvicorn_name)
        uvicorn_logger.handlers.clear()
        uvicorn_logger.setLevel(logging.NOTSET)
        uvicorn_logger.propagate = True

    # Prevent duplicate access logs from uvicorn.access (AccessLogMiddleware owns HTTP access logs)
    uvicorn_access = logging.getLogger("uvicorn.access")
    uvicorn_access.handlers.clear()
    uvicorn_access.propagate = False

    # Clamp noisy third-party loggers to WARNING unless root LOG_LEVEL is DEBUG
    third_party_level = logging.NOTSET if effective_level == logging.DEBUG else logging.WARNING
    for noisy_name in _NOISY_THIRD_PARTY_LOGGERS:
        logging.getLogger(noisy_name).setLevel(third_party_level)
