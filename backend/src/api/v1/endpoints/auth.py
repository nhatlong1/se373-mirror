"""Authentication and workspace management API endpoints.

Provides registration, login, session validation, and multi-tenant workspace provisioning.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Annotated

from fastapi import APIRouter, Depends, Request, status

from api.deps import get_auth_service_dep, get_current_user, require_bearer_token
from core.logging import bind_workspace_context
from schemas.auth import (
    AuthResponse,
    LoginRequest,
    LogoutResponse,
    RegisterRequest,
    RevokeSessionsRequest,
    RevokeSessionsResponse,
    SessionInfo,
    User,
    WorkspaceCreateRequest,
    WorkspaceInfo,
)
from services.auth import AuthService
from services.workspace_provisioning import WorkspaceProvisioner

logger = logging.getLogger(__name__)
router = APIRouter()


@router.post(
    "/register",
    response_model=AuthResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Register a new user account (owner, staff, or customer)",
)
async def register(
    payload: RegisterRequest,
    request: Request,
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
        with bind_workspace_context(created_workspace.workspace_id, request=request):
            provisioner = WorkspaceProvisioner()
            try:
                await provisioner.provision(
                    workspace_id=created_workspace.workspace_id,
                    name=created_workspace.name,
                    greeting=created_workspace.greeting,
                    hotline=created_workspace.hotline,
                )
            except Exception:
                logger.exception(
                    "Workspace provisioning failed for user_id=%s workspace_id=%s; rolling back registration",
                    user.user_id,
                    created_workspace.workspace_id,
                )
                try:
                    await asyncio.to_thread(
                        auth_service.rollback_registration,
                        user.user_id,
                        created_workspace.workspace_id,
                    )
                except Exception:
                    logger.exception(
                        "Registration rollback failed for user_id=%s workspace_id=%s",
                        user.user_id,
                        created_workspace.workspace_id,
                    )
                    raise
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


@router.post(
    "/logout",
    response_model=LogoutResponse,
    status_code=status.HTTP_200_OK,
    summary="Log out and revoke the calling bearer session token",
)
async def logout(
    token: Annotated[str, Depends(require_bearer_token)],
    auth_service: Annotated[AuthService, Depends(get_auth_service_dep)],
) -> LogoutResponse:
    """Revoke the calling session token. Idempotent: unknown tokens still return 200."""
    await asyncio.to_thread(auth_service.revoke_session, token)
    return LogoutResponse()


@router.get(
    "/sessions",
    response_model=list[SessionInfo],
    summary="List active sessions for the authenticated user",
)
async def list_sessions(
    current_user: Annotated[User, Depends(get_current_user)],
    token: Annotated[str, Depends(require_bearer_token)],
    auth_service: Annotated[AuthService, Depends(get_auth_service_dep)],
) -> list[SessionInfo]:
    """Return the caller's active sessions as non-reversible summaries, newest first."""
    return await asyncio.to_thread(
        auth_service.list_sessions,
        current_user.user_id,
        token,
    )


@router.post(
    "/sessions/revoke",
    response_model=RevokeSessionsResponse,
    status_code=status.HTTP_200_OK,
    summary="Revoke the authenticated user's sessions",
)
async def revoke_sessions(
    payload: RevokeSessionsRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    token: Annotated[str, Depends(require_bearer_token)],
    auth_service: Annotated[AuthService, Depends(get_auth_service_dep)],
) -> RevokeSessionsResponse:
    """Revoke every session of the caller, optionally keeping the calling session active."""
    keep_token = token if payload.keep_current else None
    revoked_count = await asyncio.to_thread(
        auth_service.revoke_all_sessions,
        current_user.user_id,
        keep_token,
    )
    return RevokeSessionsResponse(revoked_count=revoked_count)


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
    request: Request,
    current_user: Annotated[User, Depends(get_current_user)],
    auth_service: Annotated[AuthService, Depends(get_auth_service_dep)],
) -> WorkspaceInfo:
    """Provision a new workspace owned by the authenticated business owner."""
    workspace = await asyncio.to_thread(
        auth_service.create_workspace,
        user=current_user,
        payload=payload,
    )
    with bind_workspace_context(workspace.workspace_id, request=request):
        provisioner = WorkspaceProvisioner()
        try:
            await provisioner.provision(
                workspace_id=workspace.workspace_id,
                name=workspace.name,
                greeting=workspace.greeting,
                hotline=workspace.hotline,
            )
        except Exception:
            logger.exception(
                "Workspace provisioning failed for user_id=%s workspace_id=%s; rolling back workspace",
                current_user.user_id,
                workspace.workspace_id,
            )
            try:
                await asyncio.to_thread(
                    auth_service.delete_workspace,
                    workspace.workspace_id,
                )
            except Exception:
                logger.exception(
                    "Workspace rollback failed for user_id=%s workspace_id=%s",
                    current_user.user_id,
                    workspace.workspace_id,
                )
                raise
            raise
    return workspace


@workspaces_router.delete(
    "/{workspace_id}",
    status_code=status.HTTP_200_OK,
    summary="Delete a workspace owned by the authenticated business owner",
)
async def delete_workspace(
    workspace_id: str,
    request: Request,
    current_user: Annotated[User, Depends(get_current_user)],
    auth_service: Annotated[AuthService, Depends(get_auth_service_dep)],
) -> dict[str, str | bool]:
    """Delete a workspace owned by the current owner and clean up its provisioned files."""
    deleted_id = await asyncio.to_thread(
        auth_service.delete_workspace_for_owner,
        user=current_user,
        workspace_id=workspace_id,
    )
    with bind_workspace_context(deleted_id, request=request):
        provisioner = WorkspaceProvisioner()
        await provisioner.deprovision(deleted_id)
        logger.info("Deleted workspace workspace_id=%s user_id=%s", deleted_id, current_user.user_id)
    return {"deleted": True, "workspace_id": deleted_id}
