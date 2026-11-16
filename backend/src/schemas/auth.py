"""Authentication and workspace schemas for multi-tenant portal management.

STRICT CONSTRAINT: No regular expressions are used in this module.
All validations rely on standard string and character operations.
"""

from __future__ import annotations

from enum import Enum
from pydantic import Field, field_validator

from schemas.base import BaseSchema


class UserRole(str, Enum):
    """User roles determining access boundaries in BizCare."""

    OWNER = "owner"
    STAFF = "staff"
    CUSTOMER = "customer"


def validate_identifier_string(
    value: str, field_name: str, min_len: int = 1, max_len: int = 64
) -> str:
    """Validate that a string contains only alphanumeric characters, dashes, or underscores.

    Implemented without regular expressions.
    """
    cleaned = value.strip()
    if len(cleaned) < min_len or len(cleaned) > max_len:
        raise ValueError(
            f"{field_name} must be between {min_len} and {max_len} characters."
        )

    valid_allowed = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_"
    for char in cleaned:
        if char not in valid_allowed:
            raise ValueError(
                f"{field_name} contains invalid character '{char}'. "
                "Only alphanumeric, dash, and underscore are permitted."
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

    username: str = Field(
        ..., min_length=3, max_length=32, description="Desired username"
    )
    email: str = Field(..., description="Valid email address")
    password: str = Field(
        ..., min_length=6, description="Account password (min 6 chars)"
    )
    role: UserRole = Field(
        default=UserRole.OWNER, description="Account role (default: owner)"
    )
    full_name: str = Field(default="", description="Display name")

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
        ..., min_length=2, max_length=64, description="Unique slug for workspace"
    )
    name: str = Field(
        ..., min_length=1, max_length=100, description="Business display name"
    )
    greeting: str | None = Field(default=None, description="AI greeting message")
    hotline: str | None = Field(default=None, description="Support hotline number")

    @field_validator("workspace_id")
    @classmethod
    def validate_workspace_id(cls, v: str) -> str:
        return validate_identifier_string(
            v.lower(), "Workspace ID", min_len=2, max_len=64
        )


class AuthResponse(BaseSchema):
    """Response payload upon successful authentication."""

    token: str = Field(..., description="Bearer session access token")
    user: User = Field(..., description="User details")
    workspaces: list[WorkspaceInfo] = Field(
        default_factory=list, description="Workspaces user has access to"
    )
