"""Centralized FastAPI dependency injection providers."""

import re
from typing import Optional

from fastapi import Header

from core.exceptions import BadRequestError
from schemas.common import TenantContext

HEADER_WORKSPACE_ID = "X-Workspace-ID"
WORKSPACE_ID_REGEX = re.compile(r"^[a-zA-Z0-9_\-]{1,64}$")


def get_tenant_context(
    x_workspace_id: Optional[str] = Header(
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

    cleaned_id = x_workspace_id.strip()
    if not WORKSPACE_ID_REGEX.match(cleaned_id):
        raise BadRequestError(
            detail=(
                f"Invalid '{HEADER_WORKSPACE_ID}' format. "
                "Must be 1-64 alphanumeric, dash, or underscore characters."
            ),
            invalid_params=[
                {
                    "name": f"header.{HEADER_WORKSPACE_ID}",
                    "reason": "Must match regex ^[a-zA-Z0-9_-]{1,64}$",
                }
            ],
        )

    return TenantContext(workspace_id=cleaned_id)


def get_optional_tenant_context(
    x_workspace_id: Optional[str] = Header(
        default=None,
        alias=HEADER_WORKSPACE_ID,
        description="Optional tenant workspace identifier header.",
    ),
) -> Optional[TenantContext]:
    """Extract optional tenant workspace context when not strictly required."""
    if not x_workspace_id or not x_workspace_id.strip():
        return None
    cleaned_id = x_workspace_id.strip()
    if not WORKSPACE_ID_REGEX.match(cleaned_id):
        raise BadRequestError(
            detail=(
                f"Invalid '{HEADER_WORKSPACE_ID}' format. "
                "Must be 1-64 alphanumeric, dash, or underscore characters."
            ),
            invalid_params=[
                {
                    "name": f"header.{HEADER_WORKSPACE_ID}",
                    "reason": "Must match regex ^[a-zA-Z0-9_-]{1,64}$",
                }
            ],
        )
    return TenantContext(workspace_id=cleaned_id)
