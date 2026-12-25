"""Centralized FastAPI dependency injection providers."""

from __future__ import annotations

import logging
from typing import Annotated

from fastapi import Depends, Header, Request

from api.v1.ports import KnowledgeServiceProtocol
from core.config import WORKSPACE_ID_RE, platform_admin_usernames
from core.exceptions import BadRequestError, ForbiddenError, UnauthorizedError
from core.logging import workspace_id_var
from schemas.auth import User, UserRole
from schemas.common import TenantContext
from schemas.ticket import Channel, conversation_channel
from services.auth import AuthService, get_auth_service
from services.widget_security import WidgetSessionClaims, verify_widget_session_token

logger = logging.getLogger(__name__)

HEADER_WORKSPACE_ID = "X-Workspace-ID"
HEADER_WIDGET_SESSION_TOKEN = "X-Widget-Session-Token"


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


def validate_widget_session_id(session_id: str) -> str:
    """Widget endpoints take the session id from the browser. A Messenger conversation id
    ("messenger-<PSID>", created only by the verified webhook) is refused, so a browser can never read or
    take over a Messenger customer's conversation, replies or tickets (P3-T12)."""
    if conversation_channel(session_id.strip()) != Channel.WIDGET:
        raise BadRequestError(
            detail="session_id này thuộc kênh Messenger, widget không được dùng.",
            invalid_params=[{"name": "session_id", "reason": "Reserved for the Messenger channel"}],
        )
    return session_id


def get_widget_session_token(
    x_widget_session_token: Annotated[
        str | None,
        Header(
            alias=HEADER_WIDGET_SESSION_TOKEN,
            description="Signed widget session token issued by /chat/widget-config.",
        ),
    ] = None,
    authorization: Annotated[str | None, Header(description="Optional Bearer widget session token")] = None,
) -> str | None:
    """Extract widget session token from X-Widget-Session-Token or Authorization Bearer header."""
    if x_widget_session_token and x_widget_session_token.strip():
        return x_widget_session_token.strip()
    if authorization and authorization.lower().startswith("bearer "):
        return authorization[7:].strip() or None
    return None


def require_widget_session(
    request: Request,
    token: Annotated[str | None, Depends(get_widget_session_token)],
) -> WidgetSessionClaims:
    """Verify signed widget session token, workspace active key state, expiration, and channel scope."""
    if not token:
        raise UnauthorizedError(
            detail=(f"Yêu cầu xác thực phiên widget. Vui lòng cung cấp header '{HEADER_WIDGET_SESSION_TOKEN}' hợp lệ.")
        )
    claims = verify_widget_session_token(token)
    validate_widget_session_id(claims.session_id)
    request.state.workspace_id = claims.workspace_id
    return claims


def resolve_widget_session_scope(
    widget_session: WidgetSessionClaims,
    workspace_id: str | None = None,
    session_id: str | None = None,
) -> tuple[str, str]:
    """Enforce that request workspace_id/session_id match verified token claims and return authoritative values."""
    if workspace_id is not None:
        clean_ws = workspace_id.strip()
        if not clean_ws:
            raise BadRequestError(detail="workspace_id không được để trống")
        if clean_ws != widget_session.workspace_id:
            raise ForbiddenError(detail="Widget session token không thuộc workspace được yêu cầu.")

    if session_id is not None:
        clean_sid = session_id.strip()
        validate_widget_session_id(clean_sid)
        if clean_sid != widget_session.session_id:
            raise ForbiddenError(detail="Widget session token không khớp với session_id được yêu cầu.")

    if not workspace_id_var.get():
        workspace_id_var.set(widget_session.workspace_id)

    return widget_session.workspace_id, widget_session.session_id


def get_tenant_context(
    x_workspace_id: Annotated[
        str | None,
        Header(
            alias=HEADER_WORKSPACE_ID,
            description="Tenant workspace identifier header.",
        ),
    ] = None,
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
            detail=(f"Missing required '{HEADER_WORKSPACE_ID}' header for multi-tenant workspace isolation."),
            invalid_params=[
                {
                    "name": f"header.{HEADER_WORKSPACE_ID}",
                    "reason": "Header is required and cannot be empty",
                }
            ],
        )

    return TenantContext(workspace_id=_validate_workspace_id(x_workspace_id))


def get_optional_tenant_context(
    x_workspace_id: Annotated[
        str | None,
        Header(
            alias=HEADER_WORKSPACE_ID,
            description="Optional tenant workspace identifier header.",
        ),
    ] = None,
) -> TenantContext | None:
    """Extract optional tenant workspace context when not strictly required."""
    if not x_workspace_id or not x_workspace_id.strip():
        return None
    return TenantContext(workspace_id=_validate_workspace_id(x_workspace_id))


def get_auth_service_dep() -> AuthService:
    """Provide AuthService instance for route dependencies."""
    return get_auth_service()


def get_bearer_token(
    authorization: Annotated[str | None, Header(description="Bearer token")] = None,
) -> str | None:
    """Extract the raw token from an Authorization Bearer header."""
    if not authorization or not authorization.lower().startswith("bearer "):
        return None
    return authorization[7:].strip() or None


def get_current_user_optional(
    auth_service: Annotated[AuthService, Depends(get_auth_service_dep)],
    token: Annotated[str | None, Depends(get_bearer_token)],
) -> User | None:
    """Extract authenticated user strictly from Authorization Bearer token."""
    if not token:
        return None

    return auth_service.get_user_by_token(token)


def require_bearer_token(
    token: Annotated[str | None, Depends(get_bearer_token)],
) -> str:
    """Require a non-empty bearer token for the current request."""
    if not token:
        raise UnauthorizedError(detail="Yêu cầu đăng nhập. Vui lòng cung cấp Authorization Bearer token.")
    return token


def get_current_user(
    user: Annotated[User | None, Depends(get_current_user_optional)],
) -> User:
    """Require an authenticated user context."""
    if user is None:
        raise UnauthorizedError(detail="Yêu cầu đăng nhập. Vui lòng cung cấp Authorization Bearer token.")
    return user


def require_staff(
    tenant: Annotated[TenantContext, Depends(get_tenant_context)],
    user: Annotated[User, Depends(get_current_user)],
    auth_service: Annotated[AuthService, Depends(get_auth_service_dep)],
) -> User:
    """Ensure the caller is staff (or the workspace owner) with access to this workspace.

    Staff Inbox rules (BizCare §5.3, §6):
    - 401 when no valid Bearer token is supplied.
    - 403 for customer accounts.
    - 403 for a staff/owner account that is not bound to the requested workspace.
    """
    if user.role not in (UserRole.STAFF, UserRole.OWNER):
        logger.warning(
            "RBAC denied for staff inbox: user_id=%s role=%s workspace_id=%s",
            user.user_id,
            user.role.value,
            tenant.workspace_id,
        )
        raise ForbiddenError(
            detail=(
                f"Quyền truy cập bị từ chối: Tài khoản có vai trò '{user.role.value}'. "
                "Chỉ nhân viên CSKH (staff) hoặc chủ doanh nghiệp (owner) mới được dùng Staff Inbox."
            )
        )

    if not auth_service.check_workspace_access(user, tenant.workspace_id):
        logger.warning(
            "RBAC cross-workspace denied for staff inbox: user_id=%s role=%s workspace_id=%s",
            user.user_id,
            user.role.value,
            tenant.workspace_id,
        )
        raise ForbiddenError(
            detail=(
                f"Truy cập chéo workspace bị từ chối: Tài khoản '{user.username}' "
                f"không có quyền truy cập trên workspace '{tenant.workspace_id}'."
            )
        )

    return user


def require_portal_owner(
    tenant: Annotated[TenantContext, Depends(get_tenant_context)],
    user: Annotated[User, Depends(get_current_user)],
    auth_service: Annotated[AuthService, Depends(get_auth_service_dep)],
) -> User:
    """Ensure caller is an authenticated business owner OF THIS workspace.

    Enforces portal access rules (the portal holds config, knowledge base and traces):
    - Blocks unauthenticated access (401 Unauthorized).
    - Blocks staff and customer accounts from accessing the portal (403 Forbidden).
    - Rejects cross-workspace access (403 Forbidden).
    - Rejects an owner account that is bound to this workspace only as staff (403 Forbidden): the role
      is checked per workspace (user_workspaces.role), not only the account's global role.
    """
    if user.role != UserRole.OWNER:
        logger.warning(
            "RBAC denied for portal: user_id=%s role=%s workspace_id=%s",
            user.user_id,
            user.role.value,
            tenant.workspace_id,
        )
        raise ForbiddenError(
            detail=(
                f"Quyền truy cập bị từ chối: Tài khoản có vai trò '{user.role.value}'. "
                "Chỉ tài khoản Chủ doanh nghiệp (owner) mới có quyền truy cập Portal Khối Tri thức."
            )
        )

    workspace_role = auth_service.workspace_role(user, tenant.workspace_id)
    if workspace_role is None:
        logger.warning(
            "RBAC cross-workspace denied for portal: user_id=%s workspace_id=%s",
            user.user_id,
            tenant.workspace_id,
        )
        raise ForbiddenError(
            detail=(
                f"Truy cập chéo workspace bị từ chối: Tài khoản '{user.username}' "
                f"không có quyền truy cập trên workspace '{tenant.workspace_id}'."
            )
        )
    if workspace_role != UserRole.OWNER.value:
        logger.warning(
            "RBAC insufficient workspace role for portal: user_id=%s workspace_role=%s workspace_id=%s",
            user.user_id,
            workspace_role,
            tenant.workspace_id,
        )
        raise ForbiddenError(
            detail=(
                f"Quyền truy cập bị từ chối: Tài khoản '{user.username}' chỉ là '{workspace_role}' "
                f"của workspace '{tenant.workspace_id}'. Portal chỉ dành cho chủ doanh nghiệp."
            )
        )

    return user


def require_platform_admin(
    user: Annotated[User, Depends(require_portal_owner)],
) -> User:
    """Ensure caller is an authenticated portal owner explicitly allowlisted as a platform admin.

    Used to protect platform-wide operational data (such as global eval runner results) that must not
    be readable by arbitrary self-registered workspace owners. Fails closed when PLATFORM_ADMIN_USERNAMES
    is unset or empty.
    """
    admins = platform_admin_usernames()
    if user.username.strip().lower() not in admins:
        logger.warning(
            "RBAC denied for platform admin: user_id=%s role=%s",
            user.user_id,
            user.role.value,
        )
        raise ForbiddenError(
            detail=(
                "Quyền truy cập bị từ chối: Chỉ quản trị viên nền tảng (platform admin) "
                "mới có quyền xem kết quả đánh giá toàn hệ thống."
            )
        )
    return user


_knowledge_service_instance: KnowledgeServiceProtocol | None = None


def get_knowledge_service(request: Request) -> KnowledgeServiceProtocol:
    """Dependency provider returning singleton or app-state KnowledgeServiceProtocol instance."""
    global _knowledge_service_instance
    if hasattr(request.app.state, "knowledge_service"):
        svc = request.app.state.knowledge_service
        if svc is not None:
            return svc
    if _knowledge_service_instance is None:
        from services.knowledge.service import KnowledgeService

        _knowledge_service_instance = KnowledgeService()
    return _knowledge_service_instance
