"""Centralized FastAPI dependency injection providers.

STRICT CONSTRAINT: No regular expressions are used in this file.
"""

from __future__ import annotations

import string
from typing import TYPE_CHECKING

from fastapi import Depends, Header, Request

from core.exceptions import BadRequestError, ForbiddenError, UnauthorizedError
from schemas.auth import User, UserRole
from schemas.common import TenantContext
from schemas.ticket import Channel, conversation_channel
from services.auth import AuthService, get_auth_service

if TYPE_CHECKING:
    from services.knowledge.service import KnowledgeService

HEADER_WORKSPACE_ID = "X-Workspace-ID"
HEADER_SESSION_TOKEN = "X-Session-Token"
VALID_WORKSPACE_CHARS = set(string.ascii_letters + string.digits + "-_")


def _validate_workspace_id(raw_id: str) -> str:
    """Validate and clean tenant workspace ID format without regular expressions.

    Args:
        raw_id: Non-empty string containing workspace ID.

    Returns:
        Stripped valid workspace identifier.

    Raises:
        BadRequestError: If the format fails character set or length bounds.
    """
    cleaned_id = raw_id.strip()
    if not (1 <= len(cleaned_id) <= 64) or any(
        c not in VALID_WORKSPACE_CHARS for c in cleaned_id
    ):
        raise BadRequestError(
            detail=(
                f"Invalid '{HEADER_WORKSPACE_ID}' format. "
                "Must be 1-64 alphanumeric, dash, or underscore characters."
            ),
            invalid_params=[
                {
                    "name": f"header.{HEADER_WORKSPACE_ID}",
                    "reason": "Must be 1-64 alphanumeric, dash, or underscore characters",
                }
            ],
        )
    return cleaned_id


def validate_widget_session_id(session_id: str) -> str:
    """Widget endpoints take the session id from the browser. A Messenger conversation id
    ("messenger-<PSID>", created only by the verified webhook) is refused, so a browser can never read or
    take over a Messenger customer's conversation, replies or tickets (P3-T12)."""
    if conversation_channel(session_id.strip()) != Channel.WIDGET:
        raise BadRequestError(
            detail="session_id này thuộc kênh Messenger, widget không được dùng.",
            invalid_params=[
                {"name": "session_id", "reason": "Reserved for the Messenger channel"}
            ],
        )
    return session_id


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


def get_auth_service_dep() -> AuthService:
    """Provide AuthService instance for route dependencies."""
    return get_auth_service()


def get_current_user_optional(
    authorization: str | None = Header(default=None, description="Bearer token"),
    x_session_token: str | None = Header(default=None, alias=HEADER_SESSION_TOKEN),
    auth_service: AuthService = Depends(get_auth_service_dep),
) -> User | None:
    """Extract authenticated user from Bearer or session token without mock bypasses."""
    token: str | None = None
    if authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
    elif x_session_token:
        token = x_session_token.strip()

    if not token:
        return None

    return auth_service.get_user_by_token(token)


def get_current_user(
    user: User | None = Depends(get_current_user_optional),
) -> User:
    """Require an authenticated user context."""
    if user is None:
        raise UnauthorizedError(
            detail="Yêu cầu đăng nhập. Vui lòng cung cấp Authorization Bearer token."
        )
    return user


def require_portal_owner(
    tenant: TenantContext = Depends(get_tenant_context),
    user: User = Depends(get_current_user),
    auth_service: AuthService = Depends(get_auth_service_dep),
) -> User:
    """Ensure caller is an authenticated business owner with access to the workspace.

    Enforces DoD:
    - Chặn truy cập chưa xác thực (401 Unauthorized).
    - Tài khoản nhân viên/khách không truy cập được màn Portal (403 Forbidden).
    - Truy cập chéo workspace bị từ chối (403 Forbidden).
    """
    if user.role != UserRole.OWNER:
        raise ForbiddenError(
            detail=(
                f"Quyền truy cập bị từ chối: Tài khoản có vai trò '{user.role.value}'. "
                "Chỉ tài khoản Chủ doanh nghiệp (owner) mới có quyền truy cập Portal Khối Tri thức."
            )
        )

    if not auth_service.check_workspace_access(user, tenant.workspace_id):
        raise ForbiddenError(
            detail=(
                f"Truy cập chéo workspace bị từ chối: Tài khoản '{user.username}' "
                f"không có quyền truy cập trên workspace '{tenant.workspace_id}'."
            )
        )

    return user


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
