"""Health and readiness probe endpoint handlers."""

import logging
from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, Request, Response, status

from core.config import get_settings
from observability.langfuse_client import get_langfuse_status
from observability.readiness import ReadinessProbeRegistry
from observability.trace_writer import get_trace_writer_stats
from schemas.common import (
    DependencyHealth,
    HealthResponse,
    LangfuseTelemetryStatus,
    MessengerQueueStatus,
    ReadinessResponse,
    SseDeliveryWorkerStatus,
    TraceWriterStatus,
)
from services.messenger_queue import get_messenger_queue
from services.sse_delivery_worker import get_sse_delivery_worker

logger = logging.getLogger(__name__)
router = APIRouter(tags=["health"])


@router.get(
    "/health",
    summary="Health Check Probe",
    description="Liveness probe returning application health and version.",
)
def health_check() -> HealthResponse:
    """Return service liveness status, version, and current UTC timestamp."""
    version = get_settings().app_version
    logger.debug("Health probe checked version=%s", version)
    return HealthResponse(
        status="ok",
        version=version,
        timestamp=datetime.now(UTC),
    )


@router.get(
    "/health/ready",
    summary="Readiness Check Probe",
    description=(
        "Readiness probe returning application version, timestamp, Langfuse telemetry status, "
        "background worker snapshots, and cached datastore dependency probe results. "
        "Returns HTTP 200 for 'ok' or 'degraded' and HTTP 503 for 'unhealthy'."
    ),
    responses={
        status.HTTP_503_SERVICE_UNAVAILABLE: {
            "model": ReadinessResponse,
            "description": "One or more critical datastores or background workers are unhealthy.",
        },
    },
)
async def readiness_check(request: Request, response: Response) -> ReadinessResponse:
    """Return service readiness status, version, UTC timestamp, telemetry, workers, and dependencies."""
    snapshot = get_langfuse_status()
    telemetry = LangfuseTelemetryStatus(
        enabled=bool(snapshot["enabled"]),
        auth_verified=snapshot["auth_verified"],
        error_count=int(snapshot["error_count"]),
        last_error=snapshot["last_error"],
    )
    sse_stats = get_sse_delivery_worker().stats()
    sse_worker_status = SseDeliveryWorkerStatus(
        enqueued=sse_stats.enqueued,
        flushed=sse_stats.flushed,
        dropped=sse_stats.dropped,
        batches_flushed=sse_stats.batches_flushed,
        errors=sse_stats.errors,
        pending=sse_stats.pending,
        running=sse_stats.running,
    )
    mq_stats = get_messenger_queue().stats()
    messenger_queue_status = MessengerQueueStatus(
        mode=mq_stats.mode,
        running=mq_stats.running,
        enqueued=mq_stats.enqueued,
        succeeded=mq_stats.succeeded,
        retried=mq_stats.retried,
        dead_lettered=mq_stats.dead_lettered,
        dropped=mq_stats.dropped,
        pending=mq_stats.pending,
        failed=mq_stats.failed,
    )
    tw_stats = get_trace_writer_stats()
    trace_writer_status = TraceWriterStatus(
        submitted=tw_stats.submitted,
        completed=tw_stats.completed,
        failed=tw_stats.failed,
        dropped=tw_stats.dropped,
        pending=tw_stats.pending,
        sync_mode=tw_stats.sync_mode,
        last_error=tw_stats.last_error,
    )

    dependencies: dict[str, DependencyHealth] = {}
    registry: ReadinessProbeRegistry | None = getattr(request.app.state, "readiness_registry", None)
    if registry is not None:
        probe_results = await registry.check_all()
        for dep_name, probe_result in probe_results.items():
            dependencies[dep_name] = DependencyHealth(
                status=probe_result.status,
                latency_ms=probe_result.latency_ms,
                error=probe_result.error,
            )

    workers_required = bool(getattr(request.app.state, "workers_started", False))
    worker_unhealthy = False
    if workers_required:
        dependencies["sse_delivery_worker"] = DependencyHealth(
            status="ok" if sse_worker_status.running else "unhealthy",
            latency_ms=0.0,
            error=None if sse_worker_status.running else "worker_not_running",
        )
        dependencies["messenger_queue"] = DependencyHealth(
            status="ok" if messenger_queue_status.running else "unhealthy",
            latency_ms=0.0,
            error=None if messenger_queue_status.running else "worker_not_running",
        )
        worker_unhealthy = (not sse_worker_status.running) or (not messenger_queue_status.running)

    shutting_down = bool(getattr(request.app.state, "shutting_down", False))
    any_unhealthy = shutting_down or worker_unhealthy or any(dep.status == "unhealthy" for dep in dependencies.values())
    telemetry_degraded = bool(snapshot.get("degraded", False)) or (
        telemetry.enabled and telemetry.auth_verified is False
    )
    trace_writer_degraded = trace_writer_status.failed > 0 or trace_writer_status.dropped > 0
    any_degraded = (
        telemetry_degraded or trace_writer_degraded or any(dep.status == "degraded" for dep in dependencies.values())
    )

    readiness_status: Literal["ok", "degraded", "unhealthy"]
    if any_unhealthy:
        readiness_status = "unhealthy"
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    elif any_degraded:
        readiness_status = "degraded"
        response.status_code = status.HTTP_200_OK
    else:
        readiness_status = "ok"
        response.status_code = status.HTTP_200_OK

    return ReadinessResponse(
        status=readiness_status,
        version=get_settings().app_version,
        timestamp=datetime.now(UTC),
        telemetry=telemetry,
        sse_delivery_worker=sse_worker_status,
        messenger_queue=messenger_queue_status,
        trace_writer=trace_writer_status,
        dependencies=dependencies,
    )
