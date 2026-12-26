"""Health and readiness probe endpoint handlers."""

import logging
from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter

from core.config import get_settings
from observability.langfuse_client import get_langfuse_status
from schemas.common import HealthResponse, LangfuseTelemetryStatus, ReadinessResponse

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
    description="Readiness probe returning application version, timestamp, and Langfuse telemetry status.",
)
def readiness_check() -> ReadinessResponse:
    """Return service readiness status, version, UTC timestamp, and sanitized Langfuse telemetry snapshot."""
    snapshot = get_langfuse_status()
    telemetry = LangfuseTelemetryStatus(
        enabled=bool(snapshot["enabled"]),
        auth_verified=snapshot["auth_verified"],
        error_count=int(snapshot["error_count"]),
        last_error=snapshot["last_error"],
    )
    is_degraded = bool(snapshot.get("degraded", False)) or (telemetry.enabled and telemetry.auth_verified is False)
    status: Literal["ok", "degraded"] = "degraded" if is_degraded else "ok"
    return ReadinessResponse(
        status=status,
        version=get_settings().app_version,
        timestamp=datetime.now(UTC),
        telemetry=telemetry,
    )
