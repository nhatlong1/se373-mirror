"""Health probe endpoint handler."""

import logging
from datetime import UTC, datetime

from fastapi import APIRouter

from core.config import get_settings
from schemas.common import HealthResponse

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
