"""Shared SQLite storage telemetry: Langfuse spans, latency timing, and structured retry/error logs."""

from __future__ import annotations

import logging
import sqlite3
import time
from collections.abc import Generator
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, field
from typing import Any

from core.logging import langfuse_trace_id_var, workspace_id_var
from observability.langfuse_client import (
    has_active_langfuse_trace,
    langfuse_observation,
    update_langfuse_observation,
)

logger = logging.getLogger(__name__)


def is_sqlite_lock_error(exc: BaseException) -> bool:
    """Return True when ``exc`` is a SQLite locked/busy OperationalError."""
    if not isinstance(exc, sqlite3.OperationalError):
        return False
    msg = str(exc).lower()
    return "locked" in msg or "busy" in msg


@dataclass
class SqliteOperationTelemetry:
    """Mutable telemetry state exposed inside ``sqlite_operation_span``."""

    store: str
    operation: str
    workspace_id: str | None = None
    attempts: int = 1
    retries: int = 0
    output: dict[str, Any] = field(default_factory=dict)

    def set_output(self, **fields: Any) -> None:
        """Attach safe, non-PII scalar metadata to the span output."""
        for key, value in fields.items():
            if value is not None:
                self.output[key] = value

    def record_retry(
        self,
        *,
        attempt: int,
        max_retries: int,
        backoff_seconds: float,
        exc: BaseException,
        op_logger: logging.Logger | None = None,
    ) -> None:
        """Record a retryable SQLite lock/busy error and emit a structured warning log."""
        self.retries += 1
        self.attempts = max(self.attempts, attempt + 1)
        log_sqlite_retry(
            store=self.store,
            operation=self.operation,
            attempt=attempt,
            max_retries=max_retries,
            backoff_seconds=backoff_seconds,
            exc=exc,
            workspace_id=self.workspace_id,
            op_logger=op_logger,
        )


def log_sqlite_retry(
    *,
    store: str,
    operation: str,
    attempt: int,
    max_retries: int,
    backoff_seconds: float,
    exc: BaseException,
    workspace_id: str | None = None,
    op_logger: logging.Logger | None = None,
) -> None:
    """Emit a structured WARNING log for a SQLite lock/busy retry."""
    resolved_ws = workspace_id or workspace_id_var.get()
    log = op_logger or logger
    extra: dict[str, Any] = {
        "store": store,
        "operation": operation,
        "attempt": attempt,
        "max_retries": max_retries,
        "backoff_seconds": round(backoff_seconds, 4),
        "error_type": type(exc).__name__,
        "is_lock_error": is_sqlite_lock_error(exc),
    }
    if resolved_ws:
        extra["workspace_id"] = resolved_ws
    log.warning(
        "SQLite %s.%s lock contention on attempt %d/%d (%s); retrying in %.3fs",
        store,
        operation,
        attempt,
        max_retries + 1,
        type(exc).__name__,
        backoff_seconds,
        extra=extra,
    )


def _has_trace_context() -> bool:
    """Return True when an ambient or active Langfuse trace exists for child spans."""
    ambient_trace_id = langfuse_trace_id_var.get()
    if isinstance(ambient_trace_id, str) and ambient_trace_id.strip():
        return True
    return has_active_langfuse_trace()


@contextmanager
def sqlite_operation_span(
    store: str,
    operation: str,
    *,
    workspace_id: str | None = None,
    metadata: dict[str, Any] | None = None,
    op_logger: logging.Logger | None = None,
    emit_span: bool = True,
) -> Generator[SqliteOperationTelemetry, None, None]:
    """Wrap a SQLite operation with a Langfuse span, latency timing, and structured logging."""
    resolved_ws = workspace_id or workspace_id_var.get()
    log = op_logger or logger
    telemetry = SqliteOperationTelemetry(
        store=store,
        operation=operation,
        workspace_id=resolved_ws,
    )
    obs_metadata: dict[str, Any] = {
        "store": store,
        "operation": operation,
        **(metadata or {}),
    }
    if resolved_ws:
        obs_metadata["workspace_id"] = resolved_ws

    started = time.perf_counter()
    span_cm = (
        langfuse_observation(
            f"sqlite.{store}.{operation}",
            as_type="span",
            input={"store": store, "operation": operation},
            metadata=obs_metadata,
        )
        if emit_span and _has_trace_context()
        else nullcontext(None)
    )
    with span_cm as obs:
        try:
            yield telemetry
        except Exception as exc:
            latency_ms = round((time.perf_counter() - started) * 1000, 1)
            error_type = type(exc).__name__
            lock_error = is_sqlite_lock_error(exc) or (
                exc.__cause__ is not None and is_sqlite_lock_error(exc.__cause__)
            )
            err_extra: dict[str, Any] = {
                "store": store,
                "operation": operation,
                "attempts": telemetry.attempts,
                "retries": telemetry.retries,
                "latency_ms": latency_ms,
                "error_type": error_type,
                "is_lock_error": lock_error,
            }
            if telemetry.workspace_id:
                err_extra["workspace_id"] = telemetry.workspace_id
            log.error(
                "SQLite %s.%s failed after %d attempt(s) (retries=%d latency_ms=%.1f lock_error=%s): %s",
                store,
                operation,
                telemetry.attempts,
                telemetry.retries,
                latency_ms,
                lock_error,
                error_type,
                exc_info=True,
                extra=err_extra,
            )
            err_metadata: dict[str, Any] = {
                **obs_metadata,
                "attempts": telemetry.attempts,
                "retries": telemetry.retries,
                "latency_ms": latency_ms,
            }
            if telemetry.workspace_id:
                err_metadata["workspace_id"] = telemetry.workspace_id
            update_langfuse_observation(
                obs,
                output={
                    **telemetry.output,
                    "ok": False,
                    "attempts": telemetry.attempts,
                    "retries": telemetry.retries,
                    "latency_ms": latency_ms,
                    "error_type": error_type,
                    "is_lock_error": lock_error,
                },
                metadata=err_metadata,
                level="ERROR",
                status_message=error_type,
            )
            raise

        latency_ms = round((time.perf_counter() - started) * 1000, 1)
        done_extra: dict[str, Any] = {
            "store": store,
            "operation": operation,
            "attempts": telemetry.attempts,
            "retries": telemetry.retries,
            "latency_ms": latency_ms,
        }
        if telemetry.workspace_id:
            done_extra["workspace_id"] = telemetry.workspace_id
        log.debug(
            "SQLite %s.%s completed (attempts=%d retries=%d latency_ms=%.1f)",
            store,
            operation,
            telemetry.attempts,
            telemetry.retries,
            latency_ms,
            extra=done_extra,
        )
        done_metadata: dict[str, Any] = {
            **obs_metadata,
            "attempts": telemetry.attempts,
            "retries": telemetry.retries,
            "latency_ms": latency_ms,
        }
        if telemetry.workspace_id:
            done_metadata["workspace_id"] = telemetry.workspace_id
        update_langfuse_observation(
            obs,
            output={
                **telemetry.output,
                "ok": True,
                "attempts": telemetry.attempts,
                "retries": telemetry.retries,
                "latency_ms": latency_ms,
            },
            metadata=done_metadata,
            level="WARNING" if telemetry.retries > 0 else "DEFAULT",
        )
