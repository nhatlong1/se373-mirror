"""Authentication and workspace management API endpoints.

Provides registration, login, session validation, and multi-tenant workspace provisioning.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Annotated

from fastapi import APIRouter, Depends, status

from api.deps import get_auth_service_dep, get_current_user
from schemas.auth import (
    AuthResponse,
    LoginRequest,
    RegisterRequest,
    User,
    WorkspaceCreateRequest,
    WorkspaceInfo,
)
from services.auth import AuthService
from services.workspace_provisioning import WorkspaceProvisioner

logger = logging.getLogger("bizcare.api.auth")
router = APIRouter()


@router.post(
    "/register",
    response_model=AuthResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Register a new user account (owner, staff, or customer)",
)
async def register(
    payload: RegisterRequest,
    auth_service: Annotated[AuthService, Depends(get_auth_service_dep)],
) -> AuthResponse:
    """Register a new user account, optionally provision an initial owner workspace, and return active session."""
    token, user, workspaces, created_workspace = await asyncio.to_thread(
        auth_service.register_user_with_workspace,
        username=payload.username,
        email=payload.email,
        password=payload.password,
        role=payload.role,
        full_name=payload.full_name,
        initial_workspace_id=payload.initial_workspace_id,
        initial_workspace_name=payload.initial_workspace_name,
    )

    if created_workspace is not None:
        provisioner = WorkspaceProvisioner()
        try:
            await provisioner.provision(
                workspace_id=created_workspace.workspace_id,
                name=created_workspace.name,
                greeting=created_workspace.greeting,
                hotline=created_workspace.hotline,
            )
        except Exception:
            await asyncio.to_thread(
                auth_service.rollback_registration,
                user.user_id,
                created_workspace.workspace_id,
            )
            raise

    return AuthResponse(token=token, user=user, workspaces=workspaces)


@router.post(
    "/login",
    response_model=AuthResponse,
    status_code=status.HTTP_200_OK,
    summary="Log in and issue a bearer session token",
)
async def login(
    payload: LoginRequest,
    auth_service: Annotated[AuthService, Depends(get_auth_service_dep)],
) -> AuthResponse:
    """Authenticate with username or email and return active session token and accessible workspaces."""
    token, user, workspaces = await asyncio.to_thread(
        auth_service.authenticate,
        username_or_email=payload.username_or_email,
        password=payload.password,
    )
    return AuthResponse(token=token, user=user, workspaces=workspaces)


@router.get(
    "/me",
    response_model=User,
    summary="Get current user profile from bearer token",
)
async def get_me(
    current_user: Annotated[User, Depends(get_current_user)],
) -> User:
    """Return profile details for the currently authenticated caller."""
    return current_user


# -----------------------------------------------------------------------------
# Workspace Endpoints
# -----------------------------------------------------------------------------
workspaces_router = APIRouter()


@workspaces_router.get(
    "",
    response_model=list[WorkspaceInfo],
    summary="List workspaces accessible to the authenticated user",
)
async def list_workspaces(
    current_user: Annotated[User, Depends(get_current_user)],
    auth_service: Annotated[AuthService, Depends(get_auth_service_dep)],
) -> list[WorkspaceInfo]:
    """List workspaces bound to the authenticated user."""
    return await asyncio.to_thread(
        auth_service.list_user_workspaces,
        current_user.user_id,
    )


@workspaces_router.post(
    "",
    response_model=WorkspaceInfo,
    status_code=status.HTTP_201_CREATED,
    summary="Create a new workspace (business owners only)",
)
async def create_workspace(
    payload: WorkspaceCreateRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    auth_service: Annotated[AuthService, Depends(get_auth_service_dep)],
) -> WorkspaceInfo:
    """Provision a new workspace owned by the authenticated business owner."""
    workspace = await asyncio.to_thread(
        auth_service.create_workspace,
        user=current_user,
        payload=payload,
    )
    provisioner = WorkspaceProvisioner()
    try:
        await provisioner.provision(
            workspace_id=workspace.workspace_id,
            name=workspace.name,
            greeting=workspace.greeting,
            hotline=workspace.hotline,
        )
    except Exception:
        await asyncio.to_thread(
            auth_service.delete_workspace,
            workspace.workspace_id,
        )
        raise
    return workspace
