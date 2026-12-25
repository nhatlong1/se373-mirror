"""UC-04 ticket storage: SQLite owned by BizCare (tickets belong to the staff inbox, not to a business API).

Every row carries workspace_id and every query filters on it, so one business never reads another
business's tickets (BizCare §6). The blocked_transitions table keeps every invalid status change.
The notifications table is the outbox of ticket updates for customers, and last_inbound keeps when each
conversation's customer last wrote (Messenger may only reply within 24 hours of that, de_tai_03 §1.5).

Timeout + retry like every other tool (BizCare §4.3): wait at most TOOL_TIMEOUT_SECONDS for a DB lock and
retry at most TOOL_MAX_RETRIES times on DB errors (core/config.py: 5 seconds, 2 retries by default). Each operation
runs in one transaction, so a failure is rolled back and a retry never writes twice. Still failing ->
TicketStoreUnavailable, which the tool reports as
api_unavailable.

Default file: data/tickets.db at the repo root (override with TICKETS_DB_PATH; ":memory:" in tests).
The file is only opened on first use.
"""

from __future__ import annotations

import json
import logging
import os
import secrets
import sqlite3
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from core.config import load_agent_config
from schemas.ticket import (
    BlockedTransition,
    Channel,
    Notification,
    NotificationStatus,
    Priority,
    Ticket,
    TicketStatus,
)

DEFAULT_DB = Path(__file__).resolve().parents[3] / "data" / "tickets.db"

logger = logging.getLogger(__name__)

PROMOTED_TICKET_COLUMNS: tuple[tuple[str, str], ...] = (
    ("priority", "TEXT NOT NULL DEFAULT 'normal'"),
    ("priority_reason", "TEXT NOT NULL DEFAULT ''"),
    ("category", "TEXT NOT NULL DEFAULT 'other'"),
    ("channel", "TEXT NOT NULL DEFAULT 'widget'"),
    ("summary", "TEXT NOT NULL DEFAULT ''"),
    ("related_order_or_booking", "TEXT"),
    ("updated_at", "TEXT NOT NULL DEFAULT ''"),
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS tickets (
    ticket_id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    customer_ref TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL,
    body TEXT NOT NULL,
    priority TEXT NOT NULL DEFAULT 'normal',
    priority_reason TEXT NOT NULL DEFAULT '',
    category TEXT NOT NULL DEFAULT 'other',
    channel TEXT NOT NULL DEFAULT 'widget',
    summary TEXT NOT NULL DEFAULT '',
    related_order_or_booking TEXT,
    updated_at TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_tickets_customer ON tickets (workspace_id, customer_ref, created_at);
CREATE TABLE IF NOT EXISTS blocked_transitions (
    at TEXT NOT NULL, workspace_id TEXT NOT NULL, ticket_id TEXT NOT NULL, body TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS notifications (
    notification_id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, conversation_id TEXT,
    ticket_id TEXT NOT NULL, status TEXT NOT NULL, created_at TEXT NOT NULL, body TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS idx_notifications_conv ON notifications (workspace_id, conversation_id, status);
CREATE TABLE IF NOT EXISTS last_inbound (
    workspace_id TEXT NOT NULL, conversation_id TEXT NOT NULL, channel TEXT NOT NULL, at TEXT NOT NULL,
    PRIMARY KEY (workspace_id, conversation_id));
"""

INDEX_AND_FTS_SCHEMA = """
CREATE INDEX IF NOT EXISTS idx_tickets_workspace_created
    ON tickets (workspace_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_tickets_workspace_status_priority_created
    ON tickets (workspace_id, status, priority, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_tickets_workspace_status_created
    ON tickets (workspace_id, status, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_tickets_workspace_priority_created
    ON tickets (workspace_id, priority, created_at DESC);
CREATE VIRTUAL TABLE IF NOT EXISTS tickets_fts USING fts5(
    ticket_id,
    summary,
    related_order_or_booking,
    customer_ref,
    content='tickets',
    content_rowid='rowid'
);
CREATE TRIGGER IF NOT EXISTS tickets_ai AFTER INSERT ON tickets BEGIN
    INSERT INTO tickets_fts(rowid, ticket_id, summary, related_order_or_booking, customer_ref)
    VALUES (new.rowid, new.ticket_id, new.summary, new.related_order_or_booking, new.customer_ref);
END;
CREATE TRIGGER IF NOT EXISTS tickets_ad AFTER DELETE ON tickets BEGIN
    INSERT INTO tickets_fts(tickets_fts, rowid, ticket_id, summary, related_order_or_booking, customer_ref)
    VALUES ('delete', old.rowid, old.ticket_id, old.summary, old.related_order_or_booking, old.customer_ref);
END;
CREATE TRIGGER IF NOT EXISTS tickets_au AFTER UPDATE ON tickets BEGIN
    INSERT INTO tickets_fts(tickets_fts, rowid, ticket_id, summary, related_order_or_booking, customer_ref)
    VALUES ('delete', old.rowid, old.ticket_id, old.summary, old.related_order_or_booking, old.customer_ref);
    INSERT INTO tickets_fts(rowid, ticket_id, summary, related_order_or_booking, customer_ref)
    VALUES (new.rowid, new.ticket_id, new.summary, new.related_order_or_booking, new.customer_ref);
END;
"""


@dataclass(frozen=True, slots=True)
class TicketSummaryRow:
    """Projected ticket summary fields read directly from typed SQLite columns."""

    ticket_id: str
    workspace_id: str
    category: str
    priority: str
    priority_reason: str
    summary: str
    status: str
    channel: str
    customer_ref: str
    related_order_or_booking: str | None
    created_at: str
    updated_at: str


def _build_fts_query(search: str | None) -> str | None:
    """Convert arbitrary user search text into a safe FTS5 prefix-phrase query."""
    if not search:
        return None
    cleaned = search.replace("\x00", "").strip()
    if not cleaned:
        return None
    tokens = cleaned.split()
    if not tokens:
        return None
    parts: list[str] = []
    for token in tokens:
        escaped = token.replace('"', '""')
        parts.append(f'"{escaped}"*')
    return " ".join(parts)


class TicketStoreUnavailable(Exception):
    """The ticket DB still fails after the retries."""


class TicketStore:
    def __init__(
        self,
        path: str | Path | None = None,
        *,
        timeout: float | None = None,
        max_retries: int | None = None,
        backoff_seconds: float = 0.2,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.path = str(path or os.getenv("TICKETS_DB_PATH") or DEFAULT_DB)
        cfg = load_agent_config()  # BizCare §4.3: the same timeout / retry limits as every other tool
        self.timeout = cfg.tool_timeout_seconds if timeout is None else timeout
        self.max_retries = cfg.tool_max_retries if max_retries is None else max_retries
        self.backoff_seconds = backoff_seconds
        self._sleep = sleep
        self._lock = threading.Lock()
        self._db: sqlite3.Connection | None = None

    @staticmethod
    def _migrate_schema(db: sqlite3.Connection) -> None:
        """Idempotently add promoted columns, backfill legacy rows, create indexes and FTS5."""
        existing_cols = {row[1] for row in db.execute("PRAGMA table_info(tickets)").fetchall()}
        added_columns = False
        for col_name, col_def in PROMOTED_TICKET_COLUMNS:
            if col_name not in existing_cols:
                db.execute(f"ALTER TABLE tickets ADD COLUMN {col_name} {col_def}")
                added_columns = True

        fts_existed = (
            db.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'tickets_fts'",
            ).fetchone()
            is not None
        )

        needs_backfill = added_columns or (
            db.execute("SELECT 1 FROM tickets WHERE updated_at = '' LIMIT 1").fetchone() is not None
        )
        if needs_backfill:
            rows = db.execute("SELECT ticket_id, created_at, body FROM tickets").fetchall()
            updates: list[tuple[Any, ...]] = []
            for ticket_id, created_at, body in rows:
                try:
                    data = json.loads(body)
                except (TypeError, json.JSONDecodeError):
                    data = {}
                if not isinstance(data, dict):
                    data = {}
                raw_updated_at = str(data.get("updated_at") or created_at or "")
                try:
                    updated_at = datetime.fromisoformat(raw_updated_at).isoformat() if raw_updated_at else ""
                except ValueError:
                    updated_at = raw_updated_at
                updates.append(
                    (
                        str(data.get("priority") or Priority.NORMAL.value),
                        str(data.get("priority_reason") or ""),
                        str(data.get("category") or "other"),
                        str(data.get("channel") or Channel.WIDGET.value),
                        str(data.get("summary") or ""),
                        data.get("related_order_or_booking"),
                        updated_at,
                        ticket_id,
                    )
                )
            if updates:
                with db:
                    db.executemany(
                        """
                        UPDATE tickets
                        SET priority = ?,
                            priority_reason = ?,
                            category = ?,
                            channel = ?,
                            summary = ?,
                            related_order_or_booking = ?,
                            updated_at = ?
                        WHERE ticket_id = ?
                        """,
                        updates,
                    )

        db.executescript(INDEX_AND_FTS_SCHEMA)

        if not fts_existed or needs_backfill:
            with db:
                db.execute("INSERT INTO tickets_fts(tickets_fts) VALUES ('rebuild')")

    def _conn(self) -> sqlite3.Connection:
        if self._db is None:
            if self.path != ":memory:":
                Path(self.path).parent.mkdir(parents=True, exist_ok=True)
            db = sqlite3.connect(self.path, timeout=self.timeout, check_same_thread=False)
            try:
                if self.path != ":memory:":
                    db.execute("PRAGMA journal_mode=WAL")
                    db.execute("PRAGMA synchronous=NORMAL")
                db.executescript(SCHEMA)
                self._migrate_schema(db)
            except Exception:
                db.close()
                raise
            self._db = db
        return self._db

    def _run(self, work: Callable[[sqlite3.Connection], Any]) -> Any:
        error: sqlite3.OperationalError | None = None
        for attempt in range(self.max_retries + 1):
            if attempt:
                self._sleep(self.backoff_seconds)
            try:
                with self._lock:
                    db = self._conn()
                    with db:  # one transaction: rolled back on error
                        return work(db)
            except sqlite3.OperationalError as err:  # lock held past the timeout, disk error...
                error = err
                if attempt < self.max_retries:
                    logger.warning(
                        "TicketStore SQLite operational error; retrying (attempt=%d/%d, path=%s)",
                        attempt + 1,
                        self.max_retries,
                        self.path,
                        exc_info=True,
                    )
        logger.error(
            "TicketStore unavailable after %d attempt(s) (path=%s)",
            self.max_retries + 1,
            self.path,
            exc_info=error,
        )
        raise TicketStoreUnavailable(str(error)) from error

    def close(self) -> None:
        """Release the SQLite handle so an eval world's temp folder can be deleted (Windows locks files)."""
        with self._lock:
            if self._db is not None:
                self._db.close()
                self._db = None

    # ------------------------------------------------------------------ tickets
    def new_ticket_id(self) -> str:
        """TK + 6 random digits: unique, and not guessable from another customer's ticket id."""

        def pick(db: sqlite3.Connection) -> str:
            while True:
                ticket_id = f"TK{secrets.randbelow(900000) + 100000}"
                if not db.execute("SELECT 1 FROM tickets WHERE ticket_id = ?", (ticket_id,)).fetchone():
                    return ticket_id

        return self._run(pick)

    def save(self, ticket: Ticket) -> None:
        row = (
            ticket.ticket_id,
            ticket.workspace_id,
            ticket.customer_ref,
            str(ticket.status),
            ticket.created_at.isoformat(),
            ticket.model_dump_json(),
            str(ticket.priority),
            ticket.priority_reason,
            str(ticket.category),
            str(ticket.channel),
            ticket.summary,
            ticket.related_order_or_booking,
            ticket.updated_at.isoformat(),
        )
        self._run(
            lambda db: db.execute(
                """
                INSERT INTO tickets (
                    ticket_id,
                    workspace_id,
                    customer_ref,
                    status,
                    created_at,
                    body,
                    priority,
                    priority_reason,
                    category,
                    channel,
                    summary,
                    related_order_or_booking,
                    updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(ticket_id) DO UPDATE SET
                    workspace_id = excluded.workspace_id,
                    customer_ref = excluded.customer_ref,
                    status = excluded.status,
                    created_at = excluded.created_at,
                    body = excluded.body,
                    priority = excluded.priority,
                    priority_reason = excluded.priority_reason,
                    category = excluded.category,
                    channel = excluded.channel,
                    summary = excluded.summary,
                    related_order_or_booking = excluded.related_order_or_booking,
                    updated_at = excluded.updated_at
                """,
                row,
            )
        )

    def get(self, workspace_id: str, ticket_id: str) -> Ticket | None:
        row = self._run(
            lambda db: db.execute(
                "SELECT body FROM tickets WHERE workspace_id = ? AND ticket_id = ?",
                (workspace_id, ticket_id),
            ).fetchone()
        )
        return Ticket.model_validate_json(row[0]) if row else None

    def list_for_customer(self, workspace_id: str, customer_ref: str) -> list[Ticket]:
        """All tickets of one customer in one workspace, newest first."""
        rows = self._run(
            lambda db: db.execute(
                "SELECT body FROM tickets WHERE workspace_id = ? AND customer_ref = ? ORDER BY created_at DESC",
                (workspace_id, customer_ref),
            ).fetchall()
        )
        return [Ticket.model_validate_json(body) for (body,) in rows]

    @staticmethod
    def _build_filter_sql(
        workspace_id: str,
        *,
        status: TicketStatus | str | None = None,
        priority: Priority | str | None = None,
        search: str | None = None,
        use_like_fallback: bool = False,
    ) -> tuple[str, list[Any]]:
        """Build FROM/JOIN/WHERE SQL fragment with strict workspace_id isolation."""
        fts_query = _build_fts_query(search)
        if fts_query and not use_like_fallback:
            from_clause = "FROM tickets t JOIN tickets_fts ON tickets_fts.rowid = t.rowid"
        else:
            from_clause = "FROM tickets t"

        conditions = ["t.workspace_id = ?"]
        params: list[Any] = [workspace_id]
        if status:
            st = status.value if isinstance(status, TicketStatus) else str(status)
            conditions.append("t.status = ?")
            params.append(st)
        if priority:
            pr = priority.value if isinstance(priority, Priority) else str(priority)
            conditions.append("t.priority = ?")
            params.append(pr)
        if fts_query:
            if use_like_fallback:
                like_term = f"%{(search or '').strip().lower()}%"
                conditions.append(
                    "(LOWER(t.ticket_id) LIKE ? OR LOWER(t.summary) LIKE ? "
                    "OR LOWER(COALESCE(t.related_order_or_booking, '')) LIKE ? OR LOWER(t.customer_ref) LIKE ?)"
                )
                params.extend([like_term, like_term, like_term, like_term])
            else:
                conditions.append("tickets_fts MATCH ?")
                params.append(fts_query)

        return f"{from_clause} WHERE {' AND '.join(conditions)}", params

    def _query_with_fts_fallback(
        self,
        select_prefix: str,
        suffix: str,
        workspace_id: str,
        *,
        status: TicketStatus | str | None = None,
        priority: Priority | str | None = None,
        search: str | None = None,
        extra_params: tuple[Any, ...] = (),
    ) -> list[tuple[Any, ...]]:
        """Execute a filtered query using FTS5, falling back to LIKE on any FTS5 syntax error."""

        def run_query(db: sqlite3.Connection) -> list[tuple[Any, ...]]:
            clause, params = self._build_filter_sql(
                workspace_id,
                status=status,
                priority=priority,
                search=search,
                use_like_fallback=False,
            )
            sql = f"{select_prefix} {clause} {suffix}"
            try:
                return db.execute(sql, (*params, *extra_params)).fetchall()
            except sqlite3.OperationalError as exc:
                if search and "fts5" in str(exc).lower():
                    logger.debug(
                        "TicketStore FTS5 search failed; falling back to LIKE (workspace_id=%s)",
                        workspace_id,
                    )
                    fb_clause, fb_params = self._build_filter_sql(
                        workspace_id,
                        status=status,
                        priority=priority,
                        search=search,
                        use_like_fallback=True,
                    )
                    fb_sql = f"{select_prefix} {fb_clause} {suffix}"
                    return db.execute(fb_sql, (*fb_params, *extra_params)).fetchall()
                raise

        return self._run(run_query)

    def list_summaries(
        self,
        workspace_id: str,
        *,
        status: TicketStatus | str | None = None,
        priority: Priority | str | None = None,
        search: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[TicketSummaryRow]:
        """Project summary columns directly from SQLite without JSON deserialization."""
        rows = self._query_with_fts_fallback(
            (
                "SELECT t.ticket_id, t.workspace_id, t.category, t.priority, t.priority_reason, "
                "t.summary, t.status, t.channel, t.customer_ref, t.related_order_or_booking, "
                "t.created_at, t.updated_at"
            ),
            "ORDER BY t.created_at DESC LIMIT ? OFFSET ?",
            workspace_id,
            status=status,
            priority=priority,
            search=search,
            extra_params=(limit, offset),
        )
        return [TicketSummaryRow(*row) for row in rows]

    def count_by_status(
        self,
        workspace_id: str,
        *,
        priority: Priority | str | None = None,
        search: str | None = None,
    ) -> dict[str, int]:
        """Count workspace tickets grouped by status via SQL GROUP BY."""
        rows = self._query_with_fts_fallback(
            "SELECT t.status, COUNT(*)",
            "GROUP BY t.status",
            workspace_id,
            priority=priority,
            search=search,
        )
        return {str(st): int(cnt) for st, cnt in rows}

    def count_by_status_and_priority(self, workspace_id: str) -> dict[str, Any]:
        """Aggregate workspace ticket totals by status and priority from indexed columns."""
        rows = self._run(
            lambda db: db.execute(
                """
                SELECT status, priority, COUNT(*)
                FROM tickets
                WHERE workspace_id = ?
                GROUP BY status, priority
                """,
                (workspace_id,),
            ).fetchall()
        )
        total = 0
        by_status: dict[str, int] = {}
        by_priority: dict[str, int] = {}
        for st, pr, cnt in rows:
            count = int(cnt)
            total += count
            st_key = str(st)
            pr_key = str(pr)
            by_status[st_key] = by_status.get(st_key, 0) + count
            by_priority[pr_key] = by_priority.get(pr_key, 0) + count
        return {
            "total": total,
            "by_status": by_status,
            "by_priority": by_priority,
        }

    def list_for_workspace(
        self,
        workspace_id: str,
        *,
        status: TicketStatus | str | None = None,
        priority: Priority | str | None = None,
        search: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[Ticket]:
        """All tickets of one workspace for staff inbox with filtering and pagination."""
        rows = self._query_with_fts_fallback(
            "SELECT t.body",
            "ORDER BY t.created_at DESC LIMIT ? OFFSET ?",
            workspace_id,
            status=status,
            priority=priority,
            search=search,
            extra_params=(limit, offset),
        )
        return [Ticket.model_validate_json(body) for (body,) in rows]

    # ------------------------------------------------------------------ blocked status changes
    def log_blocked(self, record: BlockedTransition) -> None:
        row = (
            record.at.isoformat(),
            record.workspace_id,
            record.ticket_id,
            record.model_dump_json(),
        )
        self._run(lambda db: db.execute("INSERT INTO blocked_transitions VALUES (?, ?, ?, ?)", row))
        logger.warning(
            "Blocked invalid ticket status transition "
            "(workspace_id=%s, ticket_id=%s, actor=%s, from=%s, to=%s, reason=%s)",
            record.workspace_id,
            record.ticket_id,
            record.actor.value,
            record.from_status.value,
            record.to_status.value,
            record.reason,
        )

    def blocked(self, workspace_id: str) -> list[BlockedTransition]:
        rows = self._run(
            lambda db: db.execute(
                "SELECT body FROM blocked_transitions WHERE workspace_id = ? ORDER BY at, rowid",
                (workspace_id,),
            ).fetchall()
        )
        return [BlockedTransition.model_validate_json(body) for (body,) in rows]

    # ------------------------------------------------------------------ customer notifications
    def save_notification(self, note: Notification) -> None:
        row = (
            note.notification_id,
            note.workspace_id,
            note.conversation_id,
            note.ticket_id,
            note.status,
            note.created_at.isoformat(),
            note.model_dump_json(),
        )
        self._run(lambda db: db.execute("INSERT OR REPLACE INTO notifications VALUES (?, ?, ?, ?, ?, ?, ?)", row))

    def mark_notifications_delivered(
        self,
        workspace_id: str,
        items: list[tuple[str, str]],
        delivered_at: datetime,
    ) -> int:
        """Mark a batch of pending widget (conversation_id, notification_id) items delivered in one transaction."""
        if not items:
            return 0
        unique_items = list(dict.fromkeys(items))
        note_ids = [note_id for _, note_id in unique_items]
        allowed_pairs = set(unique_items)
        chunk_size = 500

        def _update(db: sqlite3.Connection) -> int:
            updated_rows: list[tuple[str, str, str | None, str, str, str, str]] = []
            for start in range(0, len(note_ids), chunk_size):
                chunk = note_ids[start : start + chunk_size]
                placeholders = ", ".join("?" for _ in chunk)
                rows = db.execute(
                    f"SELECT body FROM notifications "
                    f"WHERE workspace_id = ? AND status = ? AND notification_id IN ({placeholders})",
                    [workspace_id, str(NotificationStatus.PENDING), *chunk],
                ).fetchall()
                for (body,) in rows:
                    note = Notification.model_validate_json(body)
                    if (
                        note.channel == Channel.WIDGET
                        and note.conversation_id is not None
                        and (note.conversation_id, note.notification_id) in allowed_pairs
                    ):
                        updated = note.model_copy(
                            update={"status": NotificationStatus.DELIVERED, "delivered_at": delivered_at}
                        )
                        updated_rows.append(
                            (
                                updated.notification_id,
                                updated.workspace_id,
                                updated.conversation_id,
                                updated.ticket_id,
                                updated.status,
                                updated.created_at.isoformat(),
                                updated.model_dump_json(),
                            )
                        )
            if updated_rows:
                db.executemany(
                    "INSERT OR REPLACE INTO notifications VALUES (?, ?, ?, ?, ?, ?, ?)",
                    updated_rows,
                )
            return len(updated_rows)

        return int(self._run(_update))

    def notifications(
        self,
        workspace_id: str,
        *,
        conversation_id: str | None = None,
        ticket_id: str | None = None,
        status: NotificationStatus | None = None,
    ) -> list[Notification]:
        """Oldest first, always inside one workspace."""
        query = "SELECT body FROM notifications WHERE workspace_id = ?"
        params: list[str] = [workspace_id]
        for column, value in (
            ("conversation_id", conversation_id),
            ("ticket_id", ticket_id),
            ("status", status),
        ):
            if value is not None:
                query += f" AND {column} = ?"
                params.append(str(value))
        rows = self._run(lambda db: db.execute(query + " ORDER BY created_at, rowid", params).fetchall())
        return [Notification.model_validate_json(body) for (body,) in rows]

    # ------------------------------------------------------------------ last customer message
    def record_inbound(self, workspace_id: str, conversation_id: str, channel: Channel, at: datetime) -> None:
        row = (workspace_id, conversation_id, str(channel), at.isoformat())
        self._run(lambda db: db.execute("INSERT OR REPLACE INTO last_inbound VALUES (?, ?, ?, ?)", row))

    def last_inbound(self, workspace_id: str, conversation_id: str) -> datetime | None:
        row = self._run(
            lambda db: db.execute(
                "SELECT at FROM last_inbound WHERE workspace_id = ? AND conversation_id = ?",
                (workspace_id, conversation_id),
            ).fetchone()
        )
        return datetime.fromisoformat(row[0]) if row else None
