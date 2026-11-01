"""Lưu ticket bằng SQLite phía BizCare (ticket thuộc Inbox nhân viên, không thuộc API của tiệm).

Mỗi dòng có workspace_id, mọi truy vấn đều lọc theo workspace: tiệm này không đọc được ticket của
tiệm kia (BizCare mục 6). Bảng blocked_transitions lưu mọi lần cố chuyển trạng thái không hợp lệ.

Timeout + retry như mọi tool khác (BizCare mục 4.3): chờ khoá DB tối đa 5 giây, lỗi DB thì thử lại
tối đa 2 lần. Mỗi thao tác chạy trong một transaction nên lỗi giữa chừng được rollback, thử lại
không bị ghi hai lần. Vẫn lỗi thì báo TicketStoreUnavailable để tool trả api_unavailable.

File mặc định: data/tickets.db ở gốc repo (đổi bằng biến môi trường TICKETS_DB_PATH; ":memory:"
cho test). Chỉ mở file ở lần dùng đầu tiên.
"""

from __future__ import annotations

import os
import secrets
import sqlite3
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from tickets.schema import BlockedTransition, Ticket

DEFAULT_DB = Path(__file__).resolve().parents[3] / "data" / "tickets.db"
DEFAULT_TIMEOUT_SECONDS = 5.0
DEFAULT_MAX_RETRIES = 2
SCHEMA = """
CREATE TABLE IF NOT EXISTS tickets (
    ticket_id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, customer_ref TEXT NOT NULL,
    status TEXT NOT NULL, created_at TEXT NOT NULL, body TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS idx_tickets_customer ON tickets (workspace_id, customer_ref, created_at);
CREATE TABLE IF NOT EXISTS blocked_transitions (
    at TEXT NOT NULL, workspace_id TEXT NOT NULL, ticket_id TEXT NOT NULL, body TEXT NOT NULL);
"""


class TicketStoreUnavailable(Exception):
    """DB ticket vẫn lỗi sau khi đã thử lại."""


class TicketStore:
    def __init__(
        self,
        path: str | Path | None = None,
        *,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
        max_retries: int = DEFAULT_MAX_RETRIES,
        backoff_seconds: float = 0.2,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.path = str(path or os.getenv("TICKETS_DB_PATH") or DEFAULT_DB)
        self.timeout = timeout
        self.max_retries = max_retries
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
                    with db:  # một transaction: lỗi thì rollback
                        return work(db)
            except (
                sqlite3.OperationalError
            ) as err:  # DB bị khoá quá timeout, đĩa lỗi...
                error = err
        raise TicketStoreUnavailable(str(error)) from error

    # ------------------------------------------------------------------ ticket
    def new_ticket_id(self) -> str:
        """Mã dạng TK123456, ngẫu nhiên (không đoán được mã của khách khác), không trùng."""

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
        """Mọi ticket của một khách trong một workspace, mới nhất trước."""
        rows = self._run(
            lambda db: db.execute(
                "SELECT body FROM tickets WHERE workspace_id = ? AND customer_ref = ? ORDER BY created_at DESC",
                (workspace_id, customer_ref),
            ).fetchall()
        )
        return [Ticket.model_validate_json(body) for (body,) in rows]

    # ------------------------------------------------------------------ chuyển trạng thái bị chặn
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
