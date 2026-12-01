"""UC-04 ticket storage: SQLite owned by BizCare (tickets belong to the staff inbox, not to a business API).

Every row carries workspace_id and every query filters on it, so one business never reads another
business's tickets (BizCare §6). The blocked_transitions table keeps every invalid status change.
The notifications table is the outbox of ticket updates for customers, and last_inbound keeps when each
conversation's customer last wrote (Messenger may only reply within 24 hours of that, de_tai_03 §1.5).

Timeout + retry like every other tool (BizCare §4.3): wait at most TOOL_TIMEOUT_SECONDS for a DB lock and
retry at most TOOL_MAX_RETRIES times on DB errors (core/config.py: 5 seconds, 2 retries by default). Each operation runs in one transaction, so a failure is rolled back and
a retry never writes twice. Still failing -> TicketStoreUnavailable, which the tool reports as
api_unavailable.

Default file: data/tickets.db at the repo root (override with TICKETS_DB_PATH; ":memory:" in tests).
The file is only opened on first use.
"""

from __future__ import annotations

import os
import secrets
import sqlite3
import threading
import time
from collections.abc import Callable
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
SCHEMA = """
CREATE TABLE IF NOT EXISTS tickets (
    ticket_id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, customer_ref TEXT NOT NULL,
    status TEXT NOT NULL, created_at TEXT NOT NULL, body TEXT NOT NULL);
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
        cfg = (
            load_agent_config()
        )  # BizCare §4.3: the same timeout / retry limits as every other tool
        self.timeout = cfg.tool_timeout_seconds if timeout is None else timeout
        self.max_retries = cfg.tool_max_retries if max_retries is None else max_retries
        self.backoff_seconds = backoff_seconds
        self._sleep = sleep
        self._lock = threading.Lock()
        self._db: sqlite3.Connection | None = None

    def _conn(self) -> sqlite3.Connection:
        if self._db is None:
            if self.path != ":memory:":
                Path(self.path).parent.mkdir(parents=True, exist_ok=True)
            db = sqlite3.connect(
                self.path, timeout=self.timeout, check_same_thread=False
            )
            db.executescript(SCHEMA)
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
            except (
                sqlite3.OperationalError
            ) as err:  # lock held past the timeout, disk error...
                error = err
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
                if not db.execute(
                    "SELECT 1 FROM tickets WHERE ticket_id = ?", (ticket_id,)
                ).fetchone():
                    return ticket_id

        return self._run(pick)

    def save(self, ticket: Ticket) -> None:
        row = (
            ticket.ticket_id,
            ticket.workspace_id,
            ticket.customer_ref,
            ticket.status,
            ticket.created_at.isoformat(),
            ticket.model_dump_json(),
        )
        self._run(
            lambda db: db.execute(
                "INSERT OR REPLACE INTO tickets VALUES (?, ?, ?, ?, ?, ?)", row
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
        query = "SELECT body FROM tickets WHERE workspace_id = ?"
        params: list[Any] = [workspace_id]
        if status:
            st = status.value if isinstance(status, TicketStatus) else str(status)
            query += " AND status = ?"
            params.append(st)
        query += " ORDER BY created_at DESC LIMIT ? OFFSET ?"
        params.extend([limit, offset])

        rows = self._run(lambda db: db.execute(query, tuple(params)).fetchall())
        tickets = [Ticket.model_validate_json(body) for (body,) in rows]

        if priority:
            pr = priority.value if isinstance(priority, Priority) else str(priority)
            tickets = [t for t in tickets if t.priority == pr]
        if search and search.strip():
            s = search.strip().lower()
            tickets = [
                t
                for t in tickets
                if s in t.ticket_id.lower()
                or s in t.summary.lower()
                or s in (t.related_order_or_booking or "").lower()
                or s in t.customer_ref.lower()
            ]
        return tickets

    # ------------------------------------------------------------------ blocked status changes
    def log_blocked(self, record: BlockedTransition) -> None:
        row = (
            record.at.isoformat(),
            record.workspace_id,
            record.ticket_id,
            record.model_dump_json(),
        )
        self._run(
            lambda db: db.execute(
                "INSERT INTO blocked_transitions VALUES (?, ?, ?, ?)", row
            )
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
        self._run(
            lambda db: db.execute(
                "INSERT OR REPLACE INTO notifications VALUES (?, ?, ?, ?, ?, ?, ?)", row
            )
        )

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
        rows = self._run(
            lambda db: db.execute(
                query + " ORDER BY created_at, rowid", params
            ).fetchall()
        )
        return [Notification.model_validate_json(body) for (body,) in rows]

    # ------------------------------------------------------------------ last customer message
    def record_inbound(
        self, workspace_id: str, conversation_id: str, channel: Channel, at: datetime
    ) -> None:
        row = (workspace_id, conversation_id, str(channel), at.isoformat())
        self._run(
            lambda db: db.execute(
                "INSERT OR REPLACE INTO last_inbound VALUES (?, ?, ?, ?)", row
            )
        )

    def last_inbound(self, workspace_id: str, conversation_id: str) -> datetime | None:
        row = self._run(
            lambda db: db.execute(
                "SELECT at FROM last_inbound WHERE workspace_id = ? AND conversation_id = ?",
                (workspace_id, conversation_id),
            ).fetchone()
        )
        return datetime.fromisoformat(row[0]) if row else None
