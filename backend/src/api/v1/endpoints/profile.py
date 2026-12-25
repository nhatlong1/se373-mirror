"""Customer Profile Management API endpoints for long-term memory view, deletion, and workspace isolation (UC-06)."""

from __future__ import annotations

import logging
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from pydantic import Field

from api.deps import get_tenant_context, require_staff
from core.base_schema import BaseSchema
from core.exceptions import ForbiddenError, NotFoundError
from memory.customer_profile import (
    DEFAULT_PROFILE_RETENTION_DAYS,
    CustomerProfile,
    CustomerProfileStore,
    default_profile_store,
    log_profile_audit_event,
)
from schemas.auth import User
from schemas.common import TenantContext

logger = logging.getLogger(__name__)
router = APIRouter()


class CustomerProfileResponse(BaseSchema):
    """API representation of a customer profile in long-term memory."""

    workspace_id: str = Field(..., description="Tenant workspace identifier")
    customer_id: str = Field(..., description="Customer phone number or ID")
    full_name: str | None = Field(default=None, description="Customer full name")
    salutation: str | None = Field(default=None, description="Customer preferred salutation")
    preferred_services: list[str] = Field(default_factory=list, description="Frequent services / preferences")
    ticket_history: list[str] = Field(default_factory=list, description="Associated support tickets")
    attributes: dict[str, Any] = Field(default_factory=dict, description="Allowlisted custom attributes")
    created_at: str = Field(..., description="Profile creation timestamp")
    updated_at: str = Field(..., description="Profile update timestamp")
    last_interaction_at: str = Field(..., description="Most recent interaction timestamp")
    retention_days: int = Field(..., description="Retention window in days")

    @classmethod
    def from_domain(cls, profile: CustomerProfile) -> CustomerProfileResponse:
        return cls(
            workspace_id=profile.workspace_id,
            customer_id=profile.customer_id,
            full_name=profile.full_name,
            salutation=profile.salutation,
            preferred_services=list(profile.preferred_services),
            ticket_history=list(profile.ticket_history),
            attributes=dict(profile.attributes),
            created_at=profile.created_at,
            updated_at=profile.updated_at,
            last_interaction_at=profile.last_interaction_at,
            retention_days=(
                profile.retention_days if profile.retention_days is not None else DEFAULT_PROFILE_RETENTION_DAYS
            ),
        )


class DeleteProfileResponse(BaseSchema):
    """Response payload after deleting a customer profile."""

    status: str = Field(default="deleted", description="Operation status")
    workspace_id: str = Field(..., description="Tenant workspace identifier")
    customer_id: str = Field(..., description="Deleted customer identifier")
    message: str = Field(..., description="Confirmation message")


def get_profile_store() -> CustomerProfileStore:
    """Dependency provider for CustomerProfileStore to support test overrides."""
    return default_profile_store()


@router.get(
    "/workspaces/{workspace_id}/customers/{customer_id}/profile",
    response_model=CustomerProfileResponse,
    summary="Get Customer Profile",
    description=(
        "Retrieve long-term customer profile for returning customer. "
        "Subject to 30-day retention and multi-tenant isolation."
    ),
)
def get_customer_profile(
    workspace_id: str,
    customer_id: str,
    tenant: Annotated[TenantContext, Depends(get_tenant_context)],
    user: Annotated[User, Depends(require_staff)],
    profile_store: Annotated[CustomerProfileStore, Depends(get_profile_store)],
) -> CustomerProfileResponse:
    """Retrieve long-term profile with workspace isolation and audit logging."""
    if tenant.workspace_id != workspace_id:
        logger.warning(
            "Cross-tenant profile read blocked: caller_workspace=%s target_workspace=%s user_id=%s",
            tenant.workspace_id,
            workspace_id,
            user.user_id,
        )
        raise ForbiddenError(
            detail=(
                f"Cross-tenant access forbidden: caller workspace '{tenant.workspace_id}' "
                f"cannot access workspace '{workspace_id}'."
            )
        )

    profile = profile_store.get_profile(workspace_id=workspace_id, customer_id=customer_id, check_retention=True)
    if profile is None:
        raise NotFoundError(
            detail=(
                f"Customer profile for '{customer_id}' was not found or has expired "
                f"after retention window in workspace '{workspace_id}'."
            )
        )

    # Log audit event for viewing profile (BizCare §3.7.a)
    log_profile_audit_event(
        workspace_id=workspace_id,
        customer_id=customer_id,
        event_type="VIEW_PROFILE",
        reason="api_request",
        operator=user.username,
        details={
            "operator": user.username,
            "user_id": user.user_id,
            "role": user.role.value,
        },
    )

    logger.debug("Customer profile retrieved workspace_id=%s operator_id=%s", workspace_id, user.user_id)
    return CustomerProfileResponse.from_domain(profile)


@router.delete(
    "/workspaces/{workspace_id}/customers/{customer_id}/profile",
    response_model=DeleteProfileResponse,
    summary="Delete Customer Profile",
    description="Erase long-term customer profile upon user/admin request. Emits audit log entry.",
)
def delete_customer_profile(
    workspace_id: str,
    customer_id: str,
    tenant: Annotated[TenantContext, Depends(get_tenant_context)],
    user: Annotated[User, Depends(require_staff)],
    profile_store: Annotated[CustomerProfileStore, Depends(get_profile_store)],
) -> DeleteProfileResponse:
    """Delete profile with workspace isolation, audit logging, and confirmation."""
    if tenant.workspace_id != workspace_id:
        logger.warning(
            "Cross-tenant profile delete blocked: caller_workspace=%s target_workspace=%s user_id=%s",
            tenant.workspace_id,
            workspace_id,
            user.user_id,
        )
        raise ForbiddenError(
            detail=(
                f"Cross-tenant access forbidden: caller workspace '{tenant.workspace_id}' "
                f"cannot access workspace '{workspace_id}'."
            )
        )

    deleted = profile_store.delete_profile(
        workspace_id=workspace_id,
        customer_id=customer_id,
        reason="api_request",
        operator=user.username,
    )
    if not deleted:
        raise NotFoundError(detail=f"Customer profile for '{customer_id}' was not found in workspace '{workspace_id}'.")

    logger.info("Customer profile deleted workspace_id=%s operator_id=%s", workspace_id, user.user_id)
    return DeleteProfileResponse(
        status="deleted",
        workspace_id=workspace_id,
        customer_id=customer_id,
        message=f"Hồ sơ của khách hàng '{customer_id}' đã được xóa hoàn toàn khỏi workspace '{workspace_id}'.",
    )
