"""Centralized FastAPI dependency injection providers."""

from __future__ import annotations

from typing import TYPE_CHECKING

from fastapi import Header, Request

from core.config import WORKSPACE_ID_RE
from core.exceptions import BadRequestError
from schemas.common import TenantContext

if TYPE_CHECKING:
    from services.knowledge.service import KnowledgeService

HEADER_WORKSPACE_ID = "X-Workspace-ID"


def _validate_workspace_id(raw_id: str) -> str:
    """Validate and clean tenant workspace ID format.

    Args:
        raw_id: Non-empty string containing workspace ID.

    Returns:
        Stripped valid workspace identifier.

    Raises:
        BadRequestError: If the format fails WORKSPACE_ID_RE validation.
    """
    cleaned_id = raw_id.strip()
    if not WORKSPACE_ID_RE.match(cleaned_id):
        raise BadRequestError(
            detail=(
                f"Invalid '{HEADER_WORKSPACE_ID}' format. "
                "Must be 3-60 characters, lowercase alphanumeric and hyphens only, "
                "starting and ending with alphanumeric."
            ),
            invalid_params=[
                {
                    "name": f"header.{HEADER_WORKSPACE_ID}",
                    "reason": f"Must match regex {WORKSPACE_ID_RE.pattern}",
                }
            ],
        )
    return cleaned_id


def get_tenant_context(
    x_workspace_id: str | None = Header(
        default=None,
        alias=HEADER_WORKSPACE_ID,
        description="Tenant workspace identifier header.",
    ),
) -> TenantContext:
    """Extract and validate tenant workspace context from HTTP headers.

    Args:
        x_workspace_id: Header value containing tenant workspace ID.

    Returns:
        Validated TenantContext instance.

    Raises:
        BadRequestError: If the header is missing, empty, or format is invalid.
    """
    if not x_workspace_id or not x_workspace_id.strip():
        raise BadRequestError(
            detail=(
                f"Missing required '{HEADER_WORKSPACE_ID}' header for "
                "multi-tenant workspace isolation."
            ),
            invalid_params=[
                {
                    "name": f"header.{HEADER_WORKSPACE_ID}",
                    "reason": "Header is required and cannot be empty",
                }
            ],
        )

    return TenantContext(workspace_id=_validate_workspace_id(x_workspace_id))


def get_optional_tenant_context(
    x_workspace_id: str | None = Header(
        default=None,
        alias=HEADER_WORKSPACE_ID,
        description="Optional tenant workspace identifier header.",
    ),
) -> TenantContext | None:
    """Extract optional tenant workspace context when not strictly required."""
    if not x_workspace_id or not x_workspace_id.strip():
        return None
    return TenantContext(workspace_id=_validate_workspace_id(x_workspace_id))


_knowledge_service_instance: KnowledgeService | None = None


def get_knowledge_service(request: Request) -> KnowledgeService:
    """Dependency provider returning singleton or app-state KnowledgeService instance."""
    global _knowledge_service_instance
    if hasattr(request.app.state, "knowledge_service"):
        svc = request.app.state.knowledge_service
        if svc is not None:
            return svc
    if _knowledge_service_instance is None:
        from services.knowledge.service import KnowledgeService

        _knowledge_service_instance = KnowledgeService()
    return _knowledge_service_instance
