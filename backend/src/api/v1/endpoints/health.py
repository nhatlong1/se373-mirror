"""Health probe endpoint handler."""

from datetime import UTC, datetime

from fastapi import APIRouter

from core.config import get_settings
from schemas.common import HealthResponse

router = APIRouter(tags=["health"])


@router.get(
    "/health",
    response_model=HealthResponse,
    summary="Health Check Probe",
    description="Liveness probe returning application health and version.",
)
def health_check() -> HealthResponse:
    """Return service liveness status, version, and current UTC timestamp."""
    return HealthResponse(
        status="ok",
        version=get_settings().app_version,
        timestamp=datetime.now(UTC),
    )
