"""UC-06 Long-term Customer Memory: Returning Customer Profile Storage, Retention, and Multi-tenant Partitioning.

Fulfills:
- BizCare §3.7.a:
  * Customer profile stores ONLY non-sensitive personal information from an explicit allowlist
    (full_name, preferred salutation, frequently used services, ticket history...).
  * Multi-tenant isolation: profiles partitioned strictly by workspace_id; same phone across
    two workspaces = two separate profiles.
  * Retention: profiles automatically expire and are deleted after a configurable period of
    inactivity (default 30 days).
  * Purging: sensitive data (CCCD, cards, passwords, secrets, unauthorized health data) is
    filtered out prior to storage via PII-Tracer.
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
import sqlite3
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from core.config import load_agent_config
from memory.config import get_checkpoint_base_dir
from observability.storage_telemetry import is_sqlite_lock_error, sqlite_operation_span
from schemas.customer_profile import (
    DEFAULT_PROFILE_RETENTION_DAYS,
    FORBIDDEN_SENSITIVE_KEYS,
    PROFILE_ALLOWLIST_KEYS,
    CustomerProfile,
    sanitize_profile_value,
)
from schemas.db_schema import (
    CUSTOMER_PROFILES_SCHEMA,
    CUSTOMER_PROFILES_TABLE,
)
from security.consent import get_audit_dir
from security.hook import mask_for_audit, mask_for_profile

logger = logging.getLogger(__name__)

# SQLite transport policy of this store; not a product knob.
DEFAULT_DB_TIMEOUT = 5.0
DEFAULT_MAX_RETRIES = 2

_audit_lock = threading.Lock()


# -----------------------------------------------------------------------------
# 1. Audit Trail Logging (BizCare §3.7.a, §3.7.b gạch 5)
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

    raw_record = {
        "timestamp": datetime.datetime.now(datetime.UTC).isoformat(),
        "workspace_id": clean_ws,
        "customer_id": customer_id,
        "event_type": event_type,
        "reason": reason,
        "operator": operator,
        "details": details or {},
    }
    record: dict[str, Any] = mask_for_audit(raw_record, workspace_id=clean_ws)

    line = json.dumps(record, ensure_ascii=False)
    with _audit_lock, open(audit_file, "a", encoding="utf-8") as f:
        f.write(line + "\n")

    return record


# -----------------------------------------------------------------------------
# 2. SQLite Customer Profile Store
# -----------------------------------------------------------------------------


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
    """Retention period of a workspace: `profile_retention_days` in its agent.yaml, else
    CUSTOMER_PROFILE_RETENTION_DAYS, else 30 days (BizCare §3.7.a). At most 90 days (de_tai_03 §UC-06),
    checked by core/config.py.
    """
    return load_agent_config(workspace_id).profile_retention_days


class CustomerProfileStore:
    """SQLite-backed multi-tenant store for customer profiles with automated retention enforcement."""

    def __init__(
        self,
        db_path: str | Path | None = None,
        *,
        timeout: float | None = None,
        max_retries: int | None = None,
        backoff_seconds: float = 0.2,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self.db_path = str(db_path or get_default_profile_db_path())
        cfg = load_agent_config()  # BizCare §4.3: same timeout / retry limits as every other tool
        self.timeout = cfg.tool_timeout_seconds if timeout is None else timeout
        self.max_retries = cfg.tool_max_retries if max_retries is None else max_retries
        self.backoff_seconds = backoff_seconds
        self._sleep = sleep_fn
        self._lock = threading.Lock()
        self._in_memory = self.db_path == ":memory:"
        self._shared_mem_conn: sqlite3.Connection | None = None
        self._local = threading.local()
        self._connections: set[sqlite3.Connection] = set()
        self._ensure_schema()

    def _busy_timeout_ms(self) -> int:
        return max(0, int(self.timeout * 1000))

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

        local = self._local
        conn: sqlite3.Connection | None = getattr(local, "conn", None)
        if conn is not None:
            return conn

        conn = sqlite3.connect(
            self.db_path,
            timeout=self.timeout,
            check_same_thread=False,
        )
        conn.row_factory = sqlite3.Row
        conn.execute(f"PRAGMA busy_timeout = {self._busy_timeout_ms()};")
        conn.execute("PRAGMA synchronous=NORMAL;")
        with self._lock:
            self._connections.add(conn)
        local.conn = conn
        return conn

    def _ensure_schema(self) -> None:
        def _init(conn: sqlite3.Connection) -> None:
            if not self._in_memory:
                conn.execute("PRAGMA journal_mode=WAL;")
                conn.execute(f"PRAGMA busy_timeout = {self._busy_timeout_ms()};")
                conn.execute("PRAGMA synchronous=NORMAL;")
            conn.executescript(CUSTOMER_PROFILES_SCHEMA)

        self._execute_with_retry(_init, op_name="ensure_schema", emit_span=False)

    def _execute_with_retry(
        self,
        operation: Callable[[sqlite3.Connection], Any],
        *,
        op_name: str | None = None,
        workspace_id: str | None = None,
        emit_span: bool = True,
    ) -> Any:
        resolved_op = op_name or getattr(operation, "__name__", "execute")
        attempts = 0
        last_error: Exception | None = None

        with sqlite_operation_span(
            "customer_profile",
            resolved_op,
            workspace_id=workspace_id,
            metadata={"max_retries": self.max_retries},
            op_logger=logger,
            emit_span=emit_span,
        ) as telemetry:
            while attempts <= self.max_retries:
                telemetry.attempts = attempts + 1
                try:
                    if self._in_memory:
                        with self._lock:
                            conn = self._get_connection()
                            with conn:
                                return operation(conn)
                    else:
                        conn = self._get_connection()
                        with conn:
                            return operation(conn)
                except sqlite3.OperationalError as exc:
                    last_error = exc
                    if is_sqlite_lock_error(exc):
                        attempts += 1
                        if attempts <= self.max_retries:
                            backoff = self.backoff_seconds * (2 ** (attempts - 1))
                            telemetry.record_retry(
                                attempt=attempts,
                                max_retries=self.max_retries,
                                backoff_seconds=backoff,
                                exc=exc,
                                op_logger=logger,
                            )
                            self._sleep(backoff)
                            continue
                        break
                    raise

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
                f"SELECT data_json, last_interaction_at, expires_at FROM {CUSTOMER_PROFILES_TABLE} "
                "WHERE workspace_id = ? AND customer_id = ?",
                (clean_ws, clean_cust),
            )
            return cursor.fetchone()

        row = self._execute_with_retry(_fetch, op_name="get_profile", workspace_id=clean_ws)
        if not row:
            return None

        data_json = row["data_json"]
        expires_at_str = row["expires_at"]

        try:
            profile_data = json.loads(data_json)
            profile = CustomerProfile(**profile_data)
        except (json.JSONDecodeError, TypeError, ValueError) as err:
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
        now_dt = datetime.datetime.now(datetime.UTC)
        sanitized_data["updated_at"] = now_dt.isoformat()

        # Resolve retention days: explicit override > workspace config > default 30 days
        retention_days = (
            profile.retention_days
            if profile.retention_days is not None
            else (get_workspace_profile_retention_days(workspace_id) or DEFAULT_PROFILE_RETENTION_DAYS)
        )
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
                f"""
                INSERT INTO {CUSTOMER_PROFILES_TABLE}
                    (workspace_id, customer_id, data_json, last_interaction_at, expires_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(workspace_id, customer_id) DO UPDATE SET
                    data_json = excluded.data_json,
                    last_interaction_at = excluded.last_interaction_at,
                    expires_at = excluded.expires_at
                """,
                (
                    workspace_id,
                    customer_id,
                    data_json,
                    last_interaction_str,
                    expires_at_str,
                ),
            )

        self._execute_with_retry(_upsert, op_name="save_profile", workspace_id=workspace_id)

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

        current_dt = now or datetime.datetime.now(datetime.UTC)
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
                f"DELETE FROM {CUSTOMER_PROFILES_TABLE} WHERE workspace_id = ? AND customer_id = ?",
                (clean_ws, clean_cust),
            )
            return cursor.rowcount

        rowcount = self._execute_with_retry(_delete, op_name="delete_profile", workspace_id=clean_ws)
        deleted = rowcount > 0

        # Always log audit event for requested or automated deletions (BizCare §3.7.a, §3.7.b gạch 5)
        event_type = "PROFILE_EXPIRED" if reason.startswith("retention") else "PROFILE_DELETED_BY_REQUEST"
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
        current_time = now or datetime.datetime.now(datetime.UTC)
        current_iso = current_time.isoformat()

        def _find_expired(conn: sqlite3.Connection):
            cursor = conn.cursor()
            if workspace_id:
                cursor.execute(
                    f"SELECT workspace_id, customer_id FROM {CUSTOMER_PROFILES_TABLE} "
                    "WHERE workspace_id = ? AND expires_at <= ?",
                    (workspace_id.strip(), current_iso),
                )
            else:
                cursor.execute(
                    f"SELECT workspace_id, customer_id FROM {CUSTOMER_PROFILES_TABLE} WHERE expires_at <= ?",
                    (current_iso,),
                )
            return cursor.fetchall()

        expired_rows = self._execute_with_retry(
            _find_expired,
            op_name="cleanup_expired_profiles",
            workspace_id=workspace_id.strip() if workspace_id else None,
        )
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
        """Close all database connections tracked by this store."""
        with self._lock:
            if self._shared_mem_conn is not None:
                self._shared_mem_conn.close()
                self._shared_mem_conn = None
            conns = list(self._connections)
            self._connections.clear()
            self._local = threading.local()
        for conn in conns:
            try:
                conn.close()
            except sqlite3.Error:
                logger.debug("Ignoring sqlite3 error while closing pooled profile connection", exc_info=True)


_global_profile_store: CustomerProfileStore | None = None
_store_lock = threading.Lock()


def default_profile_store(db_path: str | Path | None = None) -> CustomerProfileStore:
    """Singleton getter for default CustomerProfileStore."""
    global _global_profile_store
    with _store_lock:
        if _global_profile_store is None or db_path is not None:
            _global_profile_store = CustomerProfileStore(db_path=db_path)
        return _global_profile_store


def close_default_profile_store() -> None:
    """Close and clear the singleton default CustomerProfileStore if initialized."""
    global _global_profile_store
    with _store_lock:
        store = _global_profile_store
        _global_profile_store = None
    if store is not None:
        store.close()


# Re-exports for backward compatibility
__all__ = [
    "CUSTOMER_PROFILES_SCHEMA",
    "CUSTOMER_PROFILES_TABLE",
    "DEFAULT_DB_TIMEOUT",
    "DEFAULT_MAX_RETRIES",
    "DEFAULT_PROFILE_RETENTION_DAYS",
    "FORBIDDEN_SENSITIVE_KEYS",
    "PROFILE_ALLOWLIST_KEYS",
    "CustomerProfile",
    "CustomerProfileStore",
    "CustomerProfileStoreUnavailable",
    "default_profile_store",
    "get_default_profile_db_path",
    "get_workspace_profile_retention_days",
    "log_profile_audit_event",
    "sanitize_profile_value",
]
