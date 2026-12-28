"""Customer Profile Pydantic schemas, allowlists, and retention configuration (BizCare §3.7.a, de_tai_03 §UC-06).

Centralizes:
- Explicit allowlist of allowed customer profile attributes
- Forbidden sensitive keys that must never reach disk
- Pydantic schema model with expiration & allowlist validation methods
- SQL table schemas imported from schemas.db_schema
"""

from __future__ import annotations

import datetime
from typing import Any

from pydantic import BaseModel, Field

from security.hook import mask_for_profile

# -----------------------------------------------------------------------------
# Allowlist & Retention Constants (BizCare §3.7.a, de_tai_03 §UC-06)
# -----------------------------------------------------------------------------

DEFAULT_PROFILE_RETENTION_DAYS = 30  # Default 30 days of inactivity (BizCare §3.7.a)

# Explicit allowlist of allowed profile attributes (BizCare §3.7.a, de_tai_03 §UC-06)
PROFILE_ALLOWLIST_KEYS = frozenset(
    {
        "full_name",
        "salutation",
        "preferred_services",
        "ticket_history",
        "shoe_size",
        "treatment_plan",
        "preferred_branch",
        "preferred_florist",
        "delivery_notes",
        "dietary_preferences",
        "notes",
    }
)

# Forbidden sensitive keys that must NEVER be persisted in customer profiles
FORBIDDEN_SENSITIVE_KEYS = frozenset(
    {
        "cccd",
        "cmnd",
        "card",
        "card_number",
        "bank_account",
        "password",
        "secret",
        "token",
        "otp",
        "cvv",
        "pin",
        "medical_history",
    }
)


def sanitize_profile_value(value: Any) -> Any:
    """Recursively mask sensitive credentials and drop forbidden keys across nested profile containers (P2-T2)."""
    if isinstance(value, dict):
        cleaned: dict[Any, Any] = {}
        for k, v in value.items():
            if isinstance(k, str) and k.lower().strip() in FORBIDDEN_SENSITIVE_KEYS:
                continue
            cleaned[k] = sanitize_profile_value(v)
        return cleaned
    if isinstance(value, list):
        return [sanitize_profile_value(item) for item in value]
    if isinstance(value, tuple):
        return tuple(sanitize_profile_value(item) for item in value)
    if isinstance(value, set):
        return {sanitize_profile_value(item) for item in value}
    if not isinstance(value, str):
        return value
    return mask_for_profile(value)


# -----------------------------------------------------------------------------
# Customer Profile Schema Model (BizCare §3.7.a, de_tai_03 §UC-06)
# -----------------------------------------------------------------------------


class CustomerProfile(BaseModel):
    """Structured representation of a long-term returning customer profile (UC-06)."""

    workspace_id: str = Field(..., description="Tenant workspace identifier")
    customer_id: str = Field(..., description="Customer identifier (phone number or verified visitor ID)")
    full_name: str | None = Field(default=None, description="Customer full name")
    salutation: str | None = Field(default=None, description="Preferred salutation (anh, chị, em, cô, chú...)")
    preferred_services: list[str] = Field(
        default_factory=list,
        description="List of frequently used services / favorite items",
    )
    ticket_history: list[str] = Field(
        default_factory=list,
        description="List of historical support ticket IDs (e.g. TCK-MM-10131)",
    )
    attributes: dict[str, Any] = Field(
        default_factory=dict,
        description="Additional allowlisted attributes (e.g., shoe_size, treatment_plan, preferred_branch)",
    )
    created_at: str = Field(
        default_factory=lambda: datetime.datetime.now(datetime.UTC).isoformat(),
        description="ISO 8601 UTC creation timestamp",
    )
    updated_at: str = Field(
        default_factory=lambda: datetime.datetime.now(datetime.UTC).isoformat(),
        description="ISO 8601 UTC last update timestamp",
    )
    last_interaction_at: str = Field(
        default_factory=lambda: datetime.datetime.now(datetime.UTC).isoformat(),
        description="ISO 8601 UTC timestamp of most recent interaction",
    )
    retention_days: int | None = Field(
        default=None,
        description="Configured retention period in days (None resolves to workspace config or default 30 days)",
    )

    def calculate_expires_at(self) -> datetime.datetime:
        """Compute expiration datetime based on last interaction + retention days."""
        try:
            last_dt = datetime.datetime.fromisoformat(self.last_interaction_at)
        except (ValueError, TypeError):
            last_dt = datetime.datetime.now(datetime.UTC)
        if last_dt.tzinfo is None:
            last_dt = last_dt.replace(tzinfo=datetime.UTC)
        days = self.retention_days if self.retention_days is not None else DEFAULT_PROFILE_RETENTION_DAYS
        return last_dt + datetime.timedelta(days=days)

    def is_expired(self, now: datetime.datetime | None = None) -> bool:
        """Check whether the profile has exceeded the retention threshold."""
        current_time = now or datetime.datetime.now(datetime.UTC)
        if current_time.tzinfo is None:
            current_time = current_time.replace(tzinfo=datetime.UTC)
        return current_time >= self.calculate_expires_at()

    def filter_to_allowlist(self) -> dict[str, Any]:
        """Return a sanitized dictionary containing only allowed, non-sensitive keys."""
        cleaned_attributes: dict[str, Any] = {}
        for k, v in self.attributes.items():
            k_lower = k.lower().strip()
            if k_lower in FORBIDDEN_SENSITIVE_KEYS:
                continue
            if k_lower in PROFILE_ALLOWLIST_KEYS or k in PROFILE_ALLOWLIST_KEYS:
                cleaned_attributes[k] = sanitize_profile_value(v)

        cleaned_preferred = [sanitize_profile_value(s) for s in self.preferred_services if isinstance(s, str)]
        cleaned_tickets = [sanitize_profile_value(t.strip()).upper() for t in self.ticket_history if isinstance(t, str)]

        return {
            "workspace_id": self.workspace_id,
            "customer_id": self.customer_id,
            "full_name": sanitize_profile_value(self.full_name) if self.full_name else None,
            "salutation": sanitize_profile_value(self.salutation) if self.salutation else None,
            "preferred_services": cleaned_preferred,
            "ticket_history": cleaned_tickets,
            "attributes": cleaned_attributes,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "last_interaction_at": self.last_interaction_at,
            "retention_days": self.retention_days,
        }
