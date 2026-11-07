"""UC-06 Long-term Customer Memory: Returning Customer Profiles, Allowlist Policy, Retention, and Storage.

Fulfills:
- BizCare §3.7.a:
  * Customer profile stores ONLY non-sensitive personal information from an explicit allowlist
    (full_name, preferred salutation, frequently used services, ticket history...).
  * Multi-tenant isolation: profiles partitioned strictly by workspace_id; same phone across two workspaces = two separate profiles.
  * Retention: profiles automatically expire and are deleted after a configurable period of inactivity (default 30 days).
  * Purging: sensitive data (CCCD, cards, passwords, secrets, unauthorized health data) is filtered out prior to storage.
  * Audit Trail: customer request for profile inspection or deletion is executed and logged to an append-only audit log.
  * Authorization: workspace owner can only access traces and profiles belonging to their own workspace.
- de_tai_03 §UC-06:
  * Long-term memory profile: full_name, salutation, preferred_services, shoe_size, treatment_plan, ticket history.
  * Profile API for view and delete upon customer request; agent forgets old info after deletion; audit log recorded.
"""

from __future__ import annotations

import datetime
import json
import logging
import os
import re
import sqlite3
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from memory.config import get_checkpoint_base_dir
from security.consent import get_audit_dir
from security.hook import mask_for_profile

logger = logging.getLogger("bizcare.memory.customer_profile")

# -----------------------------------------------------------------------------
# 1. Allowlist & Retention Constants (BizCare §3.7.a, de_tai_03 §UC-06)
# -----------------------------------------------------------------------------

DEFAULT_PROFILE_RETENTION_DAYS = 30  # Default 30 days of inactivity (BizCare §3.7.a)
DEFAULT_DB_TIMEOUT = 5.0
DEFAULT_MAX_RETRIES = 2

# Explicit allowlist of allowed profile attributes (BizCare §3.7.a, de_tai_03 §UC-06)
PROFILE_ALLOWLIST_KEYS = frozenset({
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
})

# Forbidden sensitive keys that must NEVER be persisted in customer profiles
FORBIDDEN_SENSITIVE_KEYS = frozenset({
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
})

# Regexes to purge sensitive credentials (CCCD, Card, Password, OTP, Secret tokens) from profile values
_SENSITIVE_DATA_PATTERNS = [
    # 1. Bearer / Secret Keys
    (re.compile(r"Bearer\s+[a-zA-Z0-9_\-\.]{10,}", re.IGNORECASE), "[REDACTED_SECRET]"),
    (re.compile(r"\b(?:sk-[a-zA-Z0-9_\-]{15,}|ghp_[a-zA-Z0-9]{15,}|EAAG[a-zA-Z0-9]{10,})\b"), "[REDACTED_SECRET]"),
    # 2. OTP Codes
    (
        re.compile(r'(?i)(["\']?\b(?:otp|mã xác thực|ma xac thuc|mã otp)\b["\']?)[:\s="]*(?:của tôi là|là)?[:\s="]*([0-9]{4,6})\b'),
        r"\1: [REDACTED_OTP]",
    ),
    # 3. Passwords
    (
        re.compile(r'(?i)(?:(["\']?\b(?:password|mật khẩu|mat khau)\b["\']?)[:\s="]*(?:của tôi là|là)?|\bpass[:=])[:\s="]*([^\s,;"\']+)'),
        r"\1: [REDACTED_PASSWORD]",
    ),
    # 4. Citizen ID (CCCD - 12 digits)
    (re.compile(r"(?<!\d)(?:0\d{2}[ . \-]?\d{3}[ . \-]?\d{3}[ . \-]?\d{3}|\d{12})(?!\d)"), "[REDACTED_CCCD]"),
    # 5. Bank Account / Credit Cards (13 to 19 digits)
    (re.compile(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)"), "[REDACTED_CARD]"),
]


def sanitize_profile_value(value: Any) -> Any:
    """Mask sensitive credentials (CCCD, cards, passwords, secrets) through pii_mask (P2-T2) while keeping names/services intact."""
    if not isinstance(value, str):
        return value
    sanitized = value
    for pattern, replacement in _SENSITIVE_DATA_PATTERNS:
        sanitized = pattern.sub(replacement, sanitized)
    sanitized = mask_for_profile(sanitized)
    return sanitized


_audit_lock = threading.Lock()


# -----------------------------------------------------------------------------
# 2. Customer Profile Model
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
        default_factory=lambda: datetime.datetime.now(datetime.timezone.utc).isoformat(),
        description="ISO 8601 UTC creation timestamp",
    )
    updated_at: str = Field(
        default_factory=lambda: datetime.datetime.now(datetime.timezone.utc).isoformat(),
        description="ISO 8601 UTC last update timestamp",
    )
    last_interaction_at: str = Field(
        default_factory=lambda: datetime.datetime.now(datetime.timezone.utc).isoformat(),
        description="ISO 8601 UTC timestamp of most recent interaction",
    )
    retention_days: int = Field(
        default=DEFAULT_PROFILE_RETENTION_DAYS,
        description="Configured retention period in days (default 30 days)",
    )

    def calculate_expires_at(self) -> datetime.datetime:
        """Compute expiration datetime based on last interaction + retention days."""
        try:
            last_dt = datetime.datetime.fromisoformat(self.last_interaction_at)
        except Exception:
            last_dt = datetime.datetime.now(datetime.timezone.utc)
        if last_dt.tzinfo is None:
            last_dt = last_dt.replace(tzinfo=datetime.timezone.utc)
        return last_dt + datetime.timedelta(days=self.retention_days)

    def is_expired(self, now: datetime.datetime | None = None) -> bool:
        """Check whether the profile has exceeded the retention threshold."""
        current_time = now or datetime.datetime.now(datetime.timezone.utc)
        if current_time.tzinfo is None:
            current_time = current_time.replace(tzinfo=datetime.timezone.utc)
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
        cleaned_tickets = [t.strip().upper() for t in self.ticket_history if isinstance(t, str)]

        return {
            "workspace_id": self.workspace_id,
            "customer_id": self.customer_id,
            "full_name": sanitize_profile_value(self.full_name) if self.full_name else None,
            "salutation": self.salutation,
            "preferred_services": cleaned_preferred,
            "ticket_history": cleaned_tickets,
            "attributes": cleaned_attributes,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "last_interaction_at": self.last_interaction_at,
            "retention_days": self.retention_days,
        }


# -----------------------------------------------------------------------------
# 3. Audit Trail Logging (BizCare §3.7.a, §3.7.b gạch 5)
# -----------------------------------------------------------------------------

def log_profile_audit_event(
    workspace_id: str,
    customer_id: str,
    event_type: str,
    reason: str = "customer_request",
    operator: str = "customer",
    details: dict[str, Any] | None = None,
    base_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Record an immutable audit log entry for profile views, updates, deletions, and expiration."""
    clean_ws = (workspace_id or "default").strip()
    audit_directory = get_audit_dir(str(base_dir) if base_dir else None)
    audit_file = audit_directory / f"{clean_ws}_profile_audit.jsonl"

    record = {
        "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "workspace_id": clean_ws,
        "customer_id": customer_id,
        "event_type": event_type,
        "reason": reason,
        "operator": operator,
        "details": details or {},
    }

    line = json.dumps(record, ensure_ascii=False)
    with _audit_lock, open(audit_file, "a", encoding="utf-8") as f:
        f.write(line + "\n")

    return record


# -----------------------------------------------------------------------------
# 4. SQLite Customer Profile Store
# -----------------------------------------------------------------------------

SCHEMA = """
CREATE TABLE IF NOT EXISTS customer_profiles (
    workspace_id TEXT NOT NULL,
    customer_id TEXT NOT NULL,
    data_json TEXT NOT NULL,
    last_interaction_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    PRIMARY KEY (workspace_id, customer_id)
);
CREATE INDEX IF NOT EXISTS idx_customer_profiles_expires ON customer_profiles(expires_at);
CREATE INDEX IF NOT EXISTS idx_customer_profiles_lookup ON customer_profiles(workspace_id, customer_id);
"""


class CustomerProfileStoreUnavailable(Exception):
    """Database still unavailable after retries."""


def get_default_profile_db_path() -> Path:
    """Resolve standard database path for customer profiles."""
    env_path = os.getenv("CUSTOMER_PROFILES_DB_PATH")
    if env_path:
        return Path(env_path).resolve()
    base_dir = get_checkpoint_base_dir()
    base_dir.mkdir(parents=True, exist_ok=True)
    return base_dir / "customer_profiles.db"


def get_workspace_profile_retention_days(workspace_id: str) -> int:
    """Resolve retention period for a given workspace (resolves Contradiction D).

    Default: 30 days (BizCare §3.7.a).
    Supports custom configuration up to 90 days (de_tai_03 §UC-06).
    """
    ws_config_raw = os.getenv("WORKSPACE_RETENTION_CONFIG")
    if ws_config_raw:
        try:
            ws_cfg = json.loads(ws_config_raw)
            if workspace_id in ws_cfg:
                val = ws_cfg[workspace_id]
                if isinstance(val, int) and val > 0:
                    return val
        except Exception:
            pass

    env_days = os.getenv("CUSTOMER_PROFILE_RETENTION_DAYS")
    if env_days and env_days.isdigit():
        return int(env_days)

    return DEFAULT_PROFILE_RETENTION_DAYS


class CustomerProfileStore:
    """SQLite-backed multi-tenant store for customer profiles with automated retention enforcement."""

    def __init__(
        self,
        db_path: str | Path | None = None,
        *,
        timeout: float = DEFAULT_DB_TIMEOUT,
        max_retries: int = DEFAULT_MAX_RETRIES,
        backoff_seconds: float = 0.2,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self.db_path = str(db_path or get_default_profile_db_path())
        self.timeout = timeout
        self.max_retries = max_retries
        self.backoff_seconds = backoff_seconds
        self._sleep = sleep_fn
        self._lock = threading.Lock()
        self._in_memory = self.db_path == ":memory:"
        self._shared_mem_conn: sqlite3.Connection | None = None
        self._ensure_schema()

    def _get_connection(self) -> sqlite3.Connection:
        if self._in_memory:
            if self._shared_mem_conn is None:
                self._shared_mem_conn = sqlite3.connect(
                    ":memory:",
                    check_same_thread=False,
                    timeout=self.timeout,
                )
                self._shared_mem_conn.row_factory = sqlite3.Row
            return self._shared_mem_conn

        conn = sqlite3.connect(self.db_path, timeout=self.timeout)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        return conn

    def _ensure_schema(self) -> None:
        def _init(conn: sqlite3.Connection):
            conn.executescript(SCHEMA)

        self._execute_with_retry(_init)

    def _execute_with_retry(self, operation: Callable[[sqlite3.Connection], Any]) -> Any:
        attempts = 0
        last_error: Exception | None = None

        with self._lock:
            conn = self._get_connection()
            while attempts <= self.max_retries:
                try:
                    with conn:
                        res = operation(conn)
                    if not self._in_memory:
                        conn.close()
                    return res
                except sqlite3.OperationalError as exc:
                    last_error = exc
                    msg = str(exc).lower()
                    if "locked" in msg or "busy" in msg:
                        attempts += 1
                        if attempts <= self.max_retries:
                            self._sleep(self.backoff_seconds * (2 ** (attempts - 1)))
                            continue
                    if not self._in_memory:
                        conn.close()
                    raise
                except Exception as exc:
                    if not self._in_memory:
                        conn.close()
                    raise exc

            if not self._in_memory:
                conn.close()
            raise CustomerProfileStoreUnavailable(
                f"Customer profiles database unavailable after {self.max_retries} retries"
            ) from last_error

    def get_profile(
        self,
        workspace_id: str,
        customer_id: str,
        *,
        check_retention: bool = True,
        now: datetime.datetime | None = None,
    ) -> CustomerProfile | None:
        """Fetch customer profile.

        If retention expired and check_retention=True, automatically deletes profile and records audit log.
        """
        if not workspace_id or not customer_id:
            return None

        clean_ws = workspace_id.strip()
        clean_cust = customer_id.strip()

        def _fetch(conn: sqlite3.Connection):
            cursor = conn.cursor()
            cursor.execute(
                "SELECT data_json, last_interaction_at, expires_at FROM customer_profiles WHERE workspace_id = ? AND customer_id = ?",
                (clean_ws, clean_cust),
            )
            return cursor.fetchone()

        row = self._execute_with_retry(_fetch)
        if not row:
            return None

        data_json = row["data_json"]
        expires_at_str = row["expires_at"]

        try:
            profile_data = json.loads(data_json)
            profile = CustomerProfile(**profile_data)
        except Exception as err:
            logger.warning("Failed to deserialize customer profile for %s: %s", clean_cust, err)
            return None

        # Enforce automated 30-day retention expiration (BizCare §3.7.a, EV-MEMORY-08)
        if check_retention and profile.is_expired(now):
            logger.info(
                "Profile for customer %s in workspace %s has expired (expires_at=%s). Purging.",
                clean_cust,
                clean_ws,
                expires_at_str,
            )
            self.delete_profile(
                workspace_id=clean_ws,
                customer_id=clean_cust,
                reason="retention_policy_30_days",
                operator="system_retention_worker",
            )
            return None

        return profile

    def save_profile(
        self,
        profile: CustomerProfile,
        base_dir: str | Path | None = None,
    ) -> CustomerProfile:
        """Save or update customer profile, enforcing allowlist and PII filtering via centralized hook."""
        workspace_id = profile.workspace_id.strip()
        customer_id = profile.customer_id.strip()

        # Enforce allowlist filtering and sanitize data through pii_mask (P2-T2, BizCare §3.7.a, §4.2)
        sanitized_data = profile.filter_to_allowlist()
        sanitized_data = mask_for_profile(sanitized_data)
        now_dt = datetime.datetime.now(datetime.timezone.utc)
        sanitized_data["updated_at"] = now_dt.isoformat()

        # Resolve retention days
        retention_days = profile.retention_days or get_workspace_profile_retention_days(workspace_id)
        sanitized_data["retention_days"] = retention_days

        # Expiration is strictly calculated from last interaction + retention
        clean_profile = CustomerProfile(**sanitized_data)
        expires_at_dt = clean_profile.calculate_expires_at()
        expires_at_str = expires_at_dt.isoformat()
        last_interaction_str = clean_profile.last_interaction_at
        data_json = json.dumps(clean_profile.model_dump(), ensure_ascii=False)

        def _upsert(conn: sqlite3.Connection):
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO customer_profiles (workspace_id, customer_id, data_json, last_interaction_at, expires_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(workspace_id, customer_id) DO UPDATE SET
                    data_json = excluded.data_json,
                    last_interaction_at = excluded.last_interaction_at,
                    expires_at = excluded.expires_at
                """,
                (workspace_id, customer_id, data_json, last_interaction_str, expires_at_str),
            )

        self._execute_with_retry(_upsert)

        log_profile_audit_event(
            workspace_id=workspace_id,
            customer_id=customer_id,
            event_type="PROFILE_SAVED",
            reason="interaction_or_update",
            operator="system",
            details={"retention_days": retention_days, "expires_at": expires_at_str},
            base_dir=base_dir,
        )

        return clean_profile

    def update_interaction(
        self,
        workspace_id: str,
        customer_id: str,
        now: datetime.datetime | None = None,
    ) -> CustomerProfile | None:
        """Update last_interaction_at for a returning customer, refreshing the 30-day retention window."""
        profile = self.get_profile(workspace_id, customer_id, check_retention=True, now=now)
        if not profile:
            return None

        current_dt = now or datetime.datetime.now(datetime.timezone.utc)
        profile.last_interaction_at = current_dt.isoformat()
        return self.save_profile(profile)

    def delete_profile(
        self,
        workspace_id: str,
        customer_id: str,
        reason: str = "customer_request",
        operator: str = "customer",
        base_dir: str | Path | None = None,
    ) -> bool:
        """Delete customer profile upon customer request (EV-MEMORY-06) or expiration (EV-MEMORY-08)."""
        if not workspace_id or not customer_id:
            return False

        clean_ws = workspace_id.strip()
        clean_cust = customer_id.strip()

        def _delete(conn: sqlite3.Connection) -> int:
            cursor = conn.cursor()
            cursor.execute(
                "DELETE FROM customer_profiles WHERE workspace_id = ? AND customer_id = ?",
                (clean_ws, clean_cust),
            )
            return cursor.rowcount

        rowcount = self._execute_with_retry(_delete)
        deleted = rowcount > 0

        # Always log audit event for requested or automated deletions (BizCare §3.7.a, §3.7.b gạch 5)
        event_type = (
            "PROFILE_EXPIRED"
            if reason.startswith("retention")
            else "PROFILE_DELETED_BY_REQUEST"
        )
        log_profile_audit_event(
            workspace_id=clean_ws,
            customer_id=clean_cust,
            event_type=event_type,
            reason=reason,
            operator=operator,
            details={"rows_deleted": rowcount},
            base_dir=base_dir,
        )

        return deleted

    def cleanup_expired_profiles(
        self,
        workspace_id: str | None = None,
        now: datetime.datetime | None = None,
        base_dir: str | Path | None = None,
    ) -> list[str]:
        """Scan and permanently remove all expired profiles across workspaces or for a specific workspace."""
        current_time = now or datetime.datetime.now(datetime.timezone.utc)
        current_iso = current_time.isoformat()

        def _find_expired(conn: sqlite3.Connection):
            cursor = conn.cursor()
            if workspace_id:
                cursor.execute(
                    "SELECT workspace_id, customer_id FROM customer_profiles WHERE workspace_id = ? AND expires_at <= ?",
                    (workspace_id.strip(), current_iso),
                )
            else:
                cursor.execute(
                    "SELECT workspace_id, customer_id FROM customer_profiles WHERE expires_at <= ?",
                    (current_iso,),
                )
            return cursor.fetchall()

        expired_rows = self._execute_with_retry(_find_expired)
        purged: list[str] = []

        for row in expired_rows:
            ws, cust = row["workspace_id"], row["customer_id"]
            self.delete_profile(
                workspace_id=ws,
                customer_id=cust,
                reason="retention_policy_30_days",
                operator="system_retention_worker",
                base_dir=base_dir,
            )
            purged.append(f"{ws}:{cust}")

        return purged

    def close(self) -> None:
        """Close database connection."""
        if self._in_memory and self._shared_mem_conn is not None:
            self._shared_mem_conn.close()
            self._shared_mem_conn = None


_global_profile_store: CustomerProfileStore | None = None
_store_lock = threading.Lock()


def default_profile_store(db_path: str | Path | None = None) -> CustomerProfileStore:
    """Singleton getter for default CustomerProfileStore."""
    global _global_profile_store
    with _store_lock:
        if _global_profile_store is None or db_path is not None:
            _global_profile_store = CustomerProfileStore(db_path=db_path)
        return _global_profile_store
