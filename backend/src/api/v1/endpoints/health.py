"""Health and readiness probe endpoint handlers."""

import logging
from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter

from core.config import get_settings
from observability.langfuse_client import get_langfuse_status
from schemas.common import (
    HealthResponse,
    LangfuseTelemetryStatus,
    MessengerQueueStatus,
    ReadinessResponse,
    SseDeliveryWorkerStatus,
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
        "and in-memory background worker counter snapshots."
    ),
)
def readiness_check() -> ReadinessResponse:
    """Return service readiness status, version, UTC timestamp, telemetry, and worker snapshots."""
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
    is_degraded = bool(snapshot.get("degraded", False)) or (telemetry.enabled and telemetry.auth_verified is False)
    status: Literal["ok", "degraded"] = "degraded" if is_degraded else "ok"
    return ReadinessResponse(
        status=status,
        version=get_settings().app_version,
        timestamp=datetime.now(UTC),
        telemetry=telemetry,
        sse_delivery_worker=sse_worker_status,
        messenger_queue=messenger_queue_status,
    )
