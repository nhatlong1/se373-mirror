"""Common and shared Pydantic models for API responses and context."""

from datetime import datetime
from typing import Any, Literal

from pydantic import Field

from core.base_schema import BaseSchema


class HealthResponse(BaseSchema):
    """Payload schema for the /health liveness probe."""

    status: str = Field(default="ok", description="Service health status.")
    version: str = Field(..., description="Application version.")
    timestamp: datetime = Field(..., description="Timestamp in UTC.")


class LangfuseTelemetryStatus(BaseSchema):
    """Sanitized Langfuse telemetry health snapshot (never contains secrets, PII, or stack traces)."""

    enabled: bool = Field(..., description="Whether Langfuse tracing is enabled and configured with credentials.")
    auth_verified: bool | None = Field(
        default=None,
        description="Boolean result of startup Langfuse auth_check(), or None if not yet evaluated.",
    )
    error_count: int = Field(default=0, ge=0, description="Total runtime Langfuse telemetry errors recorded.")
    last_error: str | None = Field(
        default=None,
        description="Sanitized summary of the most recent telemetry error (category and exception type only).",
    )


class SseDeliveryWorkerStatus(BaseSchema):
    """Sanitized runtime counter snapshot for the SSE delivery bookkeeping worker."""

    enqueued: int = Field(default=0, ge=0, description="Total SSE delivery items enqueued.")
    flushed: int = Field(default=0, ge=0, description="Total SSE delivery items committed.")
    dropped: int = Field(default=0, ge=0, description="Total SSE delivery items dropped due to full queue.")
    batches_flushed: int = Field(default=0, ge=0, description="Total batches committed.")
    errors: int = Field(default=0, ge=0, description="Total batch commit errors.")
    pending: int = Field(default=0, ge=0, description="Current queued items awaiting commit.")
    running: bool = Field(default=False, description="Whether the worker thread is currently running.")


class MessengerQueueStatus(BaseSchema):
    """Sanitized runtime counter snapshot for the Messenger async job queue."""

    mode: str = Field(default="in_process", description="Active queue backend mode ('valkey' or 'in_process').")
    running: bool = Field(default=False, description="Whether the queue worker pool is currently running.")
    enqueued: int = Field(default=0, ge=0, description="Total jobs enqueued.")
    succeeded: int = Field(default=0, ge=0, description="Total jobs completed without unhandled error.")
    retried: int = Field(default=0, ge=0, description="Total jobs re-enqueued for retry.")
    dead_lettered: int = Field(default=0, ge=0, description="Total jobs routed to the dead-letter stream.")
    dropped: int = Field(default=0, ge=0, description="Total jobs dropped due to bounded in-process capacity.")
    pending: int = Field(default=0, ge=0, description="Current queued and in-flight local jobs.")
    failed: int = Field(default=0, ge=0, description="Total jobs that raised an unhandled execution error.")


class TraceWriterStatus(BaseSchema):
    """Sanitized runtime counter snapshot for the managed local trace writer."""

    submitted: int = Field(default=0, ge=0, description="Total trace write tasks submitted.")
    completed: int = Field(default=0, ge=0, description="Total trace write tasks completed successfully.")
    failed: int = Field(default=0, ge=0, description="Total trace write tasks that failed with an error.")
    dropped: int = Field(default=0, ge=0, description="Total trace write tasks dropped before execution.")
    pending: int = Field(default=0, ge=0, description="Current queued or in-flight trace write tasks.")
    sync_mode: bool = Field(default=False, description="Whether synchronous trace writing mode is active.")
    last_error: str | None = Field(
        default=None,
        description="Sanitized summary of the most recent trace write error (category and exception type only).",
    )


class DependencyHealth(BaseSchema):
    """Sanitized health probe result for a single dependency (never contains secrets, URLs, PII, or stack traces)."""

    status: Literal["ok", "degraded", "unhealthy"] = Field(
        ...,
        description="Probe status for this dependency ('ok', 'degraded', or 'unhealthy').",
    )
    latency_ms: float | None = Field(
        default=None,
        ge=0.0,
        description="Observed probe latency in milliseconds, or None if not measured.",
    )
    error: str | None = Field(
        default=None,
        description="Sanitized error category (category and exception type only; never raw messages or secrets).",
    )


class ReadinessResponse(BaseSchema):
    """Payload schema for the /health/ready readiness probe."""

    status: Literal["ok", "degraded", "unhealthy"] = Field(
        default="ok",
        description=(
            "Readiness status ('ok' when healthy, 'degraded' when optional telemetry exports are failing, "
            "'unhealthy' when a required datastore or background worker is unavailable)."
        ),
    )
    version: str = Field(..., description="Application version.")
    timestamp: datetime = Field(..., description="Timestamp in UTC.")
    telemetry: LangfuseTelemetryStatus = Field(
        ...,
        description="Structured Langfuse telemetry health snapshot.",
    )
    sse_delivery_worker: SseDeliveryWorkerStatus | None = Field(
        default=None,
        description="Sanitized runtime counter snapshot for the SSE delivery worker.",
    )
    messenger_queue: MessengerQueueStatus | None = Field(
        default=None,
        description="Sanitized runtime counter snapshot for the Messenger job queue.",
    )
    trace_writer: TraceWriterStatus | None = Field(
        default=None,
        description="Sanitized runtime counter snapshot for the managed local trace writer.",
    )
    dependencies: dict[str, DependencyHealth] = Field(
        default_factory=dict,
        description="Sanitized health probe results for core datastores and runtime dependencies.",
    )


class RFC9457Error(BaseSchema):
    """RFC 9457 Problem Details for HTTP APIs error object."""

    type: str = Field(
        default="about:blank",
        description="A URI reference that identifies the problem type.",
    )
    title: str = Field(
        ...,
        description="A short, human-readable summary of the problem type.",
    )
    status: int = Field(
        ...,
        description="The HTTP status code generated by the origin server.",
    )
    detail: str | None = Field(
        default=None,
        description="A human-readable explanation specific to this occurrence.",
    )
    instance: str | None = Field(
        default=None,
        description="A URI reference that identifies the specific occurrence.",
    )
    invalid_params: list[dict[str, Any]] | None = Field(
        default=None,
        description="List of invalid parameter details for validation errors.",
    )


class ErrorEnvelope(BaseSchema):
    """RFC 9457 compliant error envelope wrapping problem details."""

    error: RFC9457Error = Field(
        ...,
        description="RFC 9457 problem detail error payload.",
    )


class TenantContext(BaseSchema):
    """Resolved tenant workspace context for multi-tenant isolation."""

    workspace_id: str = Field(
        ...,
        min_length=1,
        description="Tenant workspace identifier (non-empty string).",
    )
