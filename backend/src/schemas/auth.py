"""Authentication and workspace schemas for multi-tenant portal management."""

from __future__ import annotations

import string
from enum import StrEnum

from pydantic import Field, field_validator

from core.base_schema import BaseSchema
from core.config import WORKSPACE_ID_RE


class UserRole(StrEnum):
    """User roles determining access boundaries in BizCare."""

    OWNER = "owner"
    STAFF = "staff"
    CUSTOMER = "customer"


_VALID_USERNAME_CHARS = string.ascii_letters + string.digits + "-_"


def validate_identifier_string(value: str, field_name: str, min_len: int = 1, max_len: int = 64) -> str:
    """Validate that a string contains only alphanumeric characters, dashes, or underscores."""
    cleaned = value.strip()
    if len(cleaned) < min_len or len(cleaned) > max_len:
        raise ValueError(f"{field_name} must be between {min_len} and {max_len} characters.")

    for char in cleaned:
        if char not in _VALID_USERNAME_CHARS:
            raise ValueError(
                f"{field_name} contains invalid character '{char}'. "
                "Only alphanumeric, dash, and underscore are permitted."
            )
    return cleaned


def validate_workspace_slug(value: str, field_name: str = "Workspace ID") -> str:
    """Validate workspace ID against S3 bucket and config rules (3-60 lowercase alphanumeric/hyphen)."""
    cleaned = value.strip().lower()
    if not WORKSPACE_ID_RE.match(cleaned):
        raise ValueError(
            f"{field_name} '{value}' must be 3-60 characters, lowercase alphanumeric and hyphens only, "
            "starting and ending with a lowercase letter or digit."
        )
    return cleaned


class User(BaseSchema):
    """Authenticated user profile representation."""

    user_id: str = Field(..., description="Unique user identifier")
    username: str = Field(..., description="Unique username")
    email: str = Field(..., description="User email address")
    role: UserRole = Field(..., description="Access control role")
    full_name: str = Field(default="", description="Display full name")
    created_at: str = Field(..., description="UTC ISO timestamp of registration")


class RegisterRequest(BaseSchema):
    """Request payload for user registration."""

    username: str = Field(..., min_length=3, max_length=32, description="Desired username")
    email: str = Field(..., description="Valid email address")
    password: str = Field(..., min_length=6, description="Account password (min 6 chars)")
    role: UserRole = Field(default=UserRole.OWNER, description="Account role (default: owner)")
    full_name: str = Field(default="", description="Display name")
    initial_workspace_id: str | None = Field(
        default=None,
        description="Optional initial workspace slug to provision on owner registration",
    )
    initial_workspace_name: str | None = Field(
        default=None,
        max_length=100,
        description="Optional initial business display name to provision on owner registration",
    )

    @field_validator("username")
    @classmethod
    def validate_username(cls, v: str) -> str:
        return validate_identifier_string(v, "Username", min_len=3, max_len=32)

    @field_validator("email")
    @classmethod
    def validate_email(cls, v: str) -> str:
        cleaned = v.strip().lower()
        if "@" not in cleaned or "." not in cleaned.split("@")[-1] or len(cleaned) < 5:
            raise ValueError("Email format is invalid.")
        return cleaned

    @field_validator("initial_workspace_id")
    @classmethod
    def validate_initial_ws_id(cls, v: str | None) -> str | None:
        if v is None or not v.strip():
            return None
        return validate_workspace_slug(v, "Initial workspace ID")


class LoginRequest(BaseSchema):
    """Request payload for user authentication."""

    username_or_email: str = Field(..., min_length=1, description="Username or email")
    password: str = Field(..., min_length=1, description="Account password")


class WorkspaceInfo(BaseSchema):
    """Workspace metadata and owner binding."""

    workspace_id: str = Field(..., description="Unique workspace identifier")
    name: str = Field(..., description="Business display name")
    owner_id: str = Field(..., description="User ID of the workspace owner")
    greeting: str | None = Field(default=None, description="Custom greeting message")
    hotline: str | None = Field(default=None, description="Customer support hotline")
    created_at: str = Field(..., description="UTC ISO timestamp of creation")


class WorkspaceCreateRequest(BaseSchema):
    """Request payload to create a new workspace."""

    workspace_id: str = Field(
        ...,
        min_length=3,
        max_length=60,
        description="Unique lowercase slug for workspace (3-60 chars)",
    )
    name: str = Field(..., min_length=1, max_length=100, description="Business display name")
    greeting: str | None = Field(default=None, description="AI greeting message")
    hotline: str | None = Field(default=None, description="Support hotline number")

    @field_validator("workspace_id")
    @classmethod
    def validate_workspace_id(cls, v: str) -> str:
        return validate_workspace_slug(v, "Workspace ID")


class AuthResponse(BaseSchema):
    """Response payload upon successful authentication."""

    token: str = Field(..., description="Bearer session access token")
    user: User = Field(..., description="User details")
    workspaces: list[WorkspaceInfo] = Field(default_factory=list, description="Workspaces user has access to")


class LogoutResponse(BaseSchema):
    """Response payload confirming the calling session was logged out."""

    status: str = Field(default="logged_out", description="Logout outcome status")


class RevokeSessionsRequest(BaseSchema):
    """Request payload for revoking the caller's sessions."""

    keep_current: bool = Field(default=True, description="Keep the calling session active")


class RevokeSessionsResponse(BaseSchema):
    """Response payload reporting how many sessions were revoked."""

    revoked_count: int = Field(ge=0, description="Number of revoked sessions")


class SessionInfo(BaseSchema):
    """Session summary that never exposes the raw bearer token."""

    session_id: str = Field(..., description="Short non-reversible hash of the session token")
    created_at: str = Field(..., description="UTC ISO timestamp of session creation")
    expires_at: str = Field(..., description="UTC ISO timestamp of session expiry")
    is_current: bool = Field(..., description="Whether this is the calling session")
