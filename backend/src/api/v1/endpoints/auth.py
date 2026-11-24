"""Authentication and workspace management API endpoints.

Provides registration, login, session validation, and multi-tenant workspace provisioning.
"""

from __future__ import annotations

import logging
from typing import Annotated

from fastapi import APIRouter, Depends, status

from api.deps import get_auth_service_dep, get_current_user
from schemas.auth import (
    AuthResponse,
    LoginRequest,
    RegisterRequest,
    User,
    UserRole,
    WorkspaceCreateRequest,
    WorkspaceInfo,
)
from services.auth import AuthService, slugify_workspace_name

logger = logging.getLogger("bizcare.api.auth")
router = APIRouter()


@router.post(
    "/register",
    response_model=AuthResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Đăng ký tài khoản người dùng mới (chủ DN / nhân viên / khách)",
)
async def register(
    payload: RegisterRequest,
    auth_service: Annotated[AuthService, Depends(get_auth_service_dep)],
) -> AuthResponse:
    """Register a new user account, optionally provision an initial owner workspace, and return active session."""
    user = auth_service.register_user(
        username=payload.username,
        email=payload.email,
        password=payload.password,
        role=payload.role,
        full_name=payload.full_name,
    )

    if user.role == UserRole.OWNER and (
        payload.initial_workspace_name or payload.initial_workspace_id
    ):
        ws_name = (
            payload.initial_workspace_name or payload.initial_workspace_id or ""
        ).strip()
        ws_id = payload.initial_workspace_id or slugify_workspace_name(ws_name)
        auth_service.create_workspace(
            user=user,
            payload=WorkspaceCreateRequest(
                workspace_id=ws_id,
                name=ws_name,
            ),
        )

    token, _, workspaces = auth_service.authenticate(
        username_or_email=payload.username,
        password=payload.password,
    )
    return AuthResponse(token=token, user=user, workspaces=workspaces)


@router.post(
    "/login",
    response_model=AuthResponse,
    status_code=status.HTTP_200_OK,
    summary="Đăng nhập tài khoản và nhận bearer token",
)
async def login(
    payload: LoginRequest,
    auth_service: Annotated[AuthService, Depends(get_auth_service_dep)],
) -> AuthResponse:
    """Authenticate with username or email and return active session token and accessible workspaces."""
    token, user, workspaces = auth_service.authenticate(
        username_or_email=payload.username_or_email,
        password=payload.password,
    )
    return AuthResponse(token=token, user=user, workspaces=workspaces)


@router.get(
    "/me",
    response_model=User,
    summary="Lấy thông tin tài khoản hiện tại từ bearer token",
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
    summary="Liệt kê các workspace mà tài khoản có quyền truy cập",
)
async def list_workspaces(
    current_user: Annotated[User, Depends(get_current_user)],
    auth_service: Annotated[AuthService, Depends(get_auth_service_dep)],
) -> list[WorkspaceInfo]:
    """List workspaces bound to the authenticated user."""
    return auth_service.list_user_workspaces(current_user.user_id)


@workspaces_router.post(
    "",
    response_model=WorkspaceInfo,
    status_code=status.HTTP_201_CREATED,
    summary="Tạo workspace mới (chỉ dành cho Chủ doanh nghiệp)",
)
async def create_workspace(
    payload: WorkspaceCreateRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    auth_service: Annotated[AuthService, Depends(get_auth_service_dep)],
) -> WorkspaceInfo:
    """Provision a new workspace owned by the authenticated business owner."""
    return auth_service.create_workspace(user=current_user, payload=payload)
