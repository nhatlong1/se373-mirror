"""Queue of replies awaiting staff review (SQLite, one file per workspace, survives restarts).

One record = one chat turn the main workflow stopped at the `await_review` node. Status only moves one way:
pending -> approved | edited | rejected; `delivered` marks that the customer has received the final reply.
"""

from __future__ import annotations

import builtins
import json
import logging
import sqlite3
import threading
import uuid
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any

from memory.config import get_checkpoint_dir
from schemas.ticket import Channel, conversation_channel
from services.sse_events import get_sse_event_hub

logger = logging.getLogger(__name__)


class ReviewStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    EDITED = "edited"
    REJECTED = "rejected"


@dataclass
class Review:
    review_id: str
    workspace_id: str
    session_id: str
    run_id: str
    customer_message: str
    draft_reply: str
    reason: str
    intent: str = ""
    status: str = ReviewStatus.PENDING.value
    final_reply: str = ""
    staff_note: str = ""
    created_at: str = ""
    decided_at: str = ""
    delivered: bool = False
    citations: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


_COLUMNS = [f for f in Review.__dataclass_fields__ if f != "citations"] + ["citations_json"]

_SCHEMA = """
CREATE TABLE IF NOT EXISTS reviews (
    review_id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    session_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    customer_message TEXT NOT NULL,
    draft_reply TEXT NOT NULL,
    reason TEXT NOT NULL,
    intent TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL,
    final_reply TEXT NOT NULL DEFAULT '',
    staff_note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    decided_at TEXT NOT NULL DEFAULT '',
    delivered INTEGER NOT NULL DEFAULT 0,
    citations_json TEXT NOT NULL DEFAULT '[]'
);
CREATE INDEX IF NOT EXISTS idx_reviews_ws_status ON reviews (workspace_id, status);
CREATE INDEX IF NOT EXISTS idx_reviews_session ON reviews (workspace_id, session_id);
"""


def _now() -> str:
    return datetime.now(UTC).isoformat()


def new_review_id() -> str:
    return f"rv-{uuid.uuid4().hex[:12]}"


class ReviewStore:
    def __init__(self, path: str | Path = ":memory:") -> None:
        path_str = str(path)
        if path_str != ":memory:":
            Path(path_str).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(path_str, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock:
            if path_str != ":memory:":
                self._conn.execute("PRAGMA journal_mode=WAL")
                self._conn.execute("PRAGMA synchronous=NORMAL")
            self._conn.executescript(_SCHEMA)
            cols = {row["name"] for row in self._conn.execute("PRAGMA table_info(reviews)").fetchall()}
            if "citations_json" not in cols:
                self._conn.execute("ALTER TABLE reviews ADD COLUMN citations_json TEXT NOT NULL DEFAULT '[]'")

    def _row(self, row: sqlite3.Row | None) -> Review | None:
        if row is None:
            return None
        data = dict(row)
        data["delivered"] = bool(data["delivered"])
        raw_cites = data.pop("citations_json", "[]")
        try:
            parsed_cites = json.loads(raw_cites) if raw_cites else []
            data["citations"] = parsed_cites if isinstance(parsed_cites, list) else []
        except (TypeError, ValueError):
            logger.warning(
                "Malformed citations_json in review record (review_id=%s, workspace_id=%s)",
                data.get("review_id"),
                data.get("workspace_id"),
                exc_info=True,
            )
            data["citations"] = []
        return Review(**data)

    def create(self, review: Review) -> Review:
        review.created_at = review.created_at or _now()
        values = review.to_dict()
        values["delivered"] = int(review.delivered)
        cites = values.pop("citations", [])
        values["citations_json"] = json.dumps(cites or [], ensure_ascii=False)
        with self._lock, self._conn:
            cur = self._conn.execute(
                f"INSERT OR IGNORE INTO reviews ({', '.join(_COLUMNS)}) VALUES ({', '.join('?' for _ in _COLUMNS)})",
                [values[c] for c in _COLUMNS],
            )
            inserted = cur.rowcount == 1
        saved = self.get(review.review_id) or review
        if inserted:
            pending = self.count(saved.workspace_id, ReviewStatus.PENDING.value)
            total = self.count(saved.workspace_id, None)
            logger.info(
                "Review queued for staff approval (workspace_id=%s, review_id=%s, intent=%s, pending=%d, total=%d)",
                saved.workspace_id,
                saved.review_id,
                saved.intent,
                pending,
                total,
            )
            get_sse_event_hub().publish_staff_review(
                saved.workspace_id,
                "review_created",
                {
                    "type": "review_created",
                    "workspace_id": saved.workspace_id,
                    "review_id": saved.review_id,
                    "status": saved.status,
                    "pending": pending,
                    "total": total,
                    "at": saved.created_at,
                },
            )
        return saved

    def get(self, review_id: str) -> Review | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM reviews WHERE review_id = ?", (review_id,)).fetchone()
        return self._row(row)

    def count(self, workspace_id: str, status: str | None = None) -> int:
        sql, args = "SELECT COUNT(*) FROM reviews WHERE workspace_id = ?", [workspace_id]
        if status:
            sql += " AND status = ?"
            args.append(status)
        with self._lock:
            row = self._conn.execute(sql, args).fetchone()
        return int(row[0]) if row is not None else 0

    def latest_timestamps(self, workspace_id: str) -> tuple[str, str]:
        with self._lock:
            row = self._conn.execute(
                "SELECT COALESCE(MAX(created_at), ''), COALESCE(MAX(decided_at), '') "
                "FROM reviews WHERE workspace_id = ?",
                (workspace_id,),
            ).fetchone()
        if row is None:
            return ("", "")
        return (str(row[0]), str(row[1]))

    def list(
        self,
        workspace_id: str,
        status: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> builtins.list[Review]:
        sql: str = "SELECT * FROM reviews WHERE workspace_id = ?"
        args: list[Any] = [workspace_id]
        if status:
            sql += " AND status = ?"
            args.append(status)
        sql += " ORDER BY created_at DESC, rowid DESC LIMIT ? OFFSET ?"
        args.extend([limit, offset])
        with self._lock:
            rows = self._conn.execute(sql, args).fetchall()
        return [r for r in (self._row(x) for x in rows) if r]

    def decide(
        self,
        review_id: str,
        status: ReviewStatus,
        final_reply: str,
        staff_note: str = "",
    ) -> bool:
        """Record the decision. Succeeds only while the record is still `pending` (prevents double review)."""
        decided_at = _now()
        with self._lock, self._conn:
            cur = self._conn.execute(
                "UPDATE reviews SET status = ?, final_reply = ?, staff_note = ?, decided_at = ? "
                "WHERE review_id = ? AND status = ?",
                (
                    status.value,
                    final_reply,
                    staff_note,
                    decided_at,
                    review_id,
                    ReviewStatus.PENDING.value,
                ),
            )
            updated = cur.rowcount == 1
        if updated:
            review = self.get(review_id)
            if review is not None:
                logger.info(
                    "Review decision persisted (workspace_id=%s, review_id=%s, status=%s)",
                    review.workspace_id,
                    review.review_id,
                    review.status,
                )
                hub = get_sse_event_hub()
                pending = self.count(review.workspace_id, ReviewStatus.PENDING.value)
                total = self.count(review.workspace_id, None)
                hub.publish_staff_review(
                    review.workspace_id,
                    "review_decided",
                    {
                        "type": "review_decided",
                        "workspace_id": review.workspace_id,
                        "review_id": review.review_id,
                        "status": review.status,
                        "pending": pending,
                        "total": total,
                        "at": review.decided_at or decided_at,
                    },
                )
                if conversation_channel(review.session_id) == Channel.WIDGET:
                    hub.publish_chat_event(
                        review.workspace_id,
                        review.session_id,
                        "review_update",
                        {
                            "type": "review_update",
                            "review_id": review.review_id,
                            "reply": review.final_reply,
                            "status": review.status,
                            "timestamp": review.decided_at or decided_at,
                            "citations": review.citations if review.status != ReviewStatus.REJECTED.value else [],
                        },
                    )
        else:
            logger.warning(
                "Review decision skipped: review not pending or not found (review_id=%s, target_status=%s)",
                review_id,
                status.value,
            )
        return updated

    def mark_delivered(self, review_ids: builtins.list[str]) -> None:
        """Mark decided reviews as delivered to the customer."""
        if not review_ids:
            return
        with self._lock, self._conn:
            self._conn.execute(
                f"UPDATE reviews SET delivered = 1 WHERE review_id IN ({', '.join('?' for _ in review_ids)})",
                review_ids,
            )
        logger.debug("Marked %d review(s) as delivered (review_ids=%s)", len(review_ids), review_ids)

    def list_undelivered(self, workspace_id: str, session_id: str) -> builtins.list[Review]:
        """Decided replies for a session that have not been delivered yet (read-only)."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM reviews WHERE workspace_id = ? AND session_id = ? "
                "AND status != ? AND delivered = 0 ORDER BY decided_at",
                (workspace_id, session_id, ReviewStatus.PENDING.value),
            ).fetchall()
        return [r for r in (self._row(x) for x in rows) if r]

    def take_undelivered(self, workspace_id: str, session_id: str) -> builtins.list[Review]:
        """Approved replies the customer has not received yet; marked as delivered once fetched."""
        with self._lock, self._conn:
            rows = self._conn.execute(
                "SELECT * FROM reviews WHERE workspace_id = ? AND session_id = ? "
                "AND status != ? AND delivered = 0 ORDER BY decided_at",
                (workspace_id, session_id, ReviewStatus.PENDING.value),
            ).fetchall()
            ids = [r["review_id"] for r in rows]
            if ids:
                self._conn.execute(
                    f"UPDATE reviews SET delivered = 1 WHERE review_id IN ({', '.join('?' for _ in ids)})",
                    ids,
                )
        if ids:
            logger.debug(
                "Delivered %d pending review update(s) (workspace_id=%s, session_id=%s)",
                len(ids),
                workspace_id,
                session_id,
            )
        return [r for r in (self._row(x) for x in rows) if r]


_stores: dict[str, ReviewStore] = {}
_stores_lock = threading.Lock()


def review_store_for(workspace_id: str) -> ReviewStore:
    """One shared ReviewStore per workspace: data/checkpoints/<workspace>/reviews.db."""
    path = get_checkpoint_dir(workspace_id) / "reviews.db"
    key = str(path)
    with _stores_lock:
        if key not in _stores:
            _stores[key] = ReviewStore(path)
        return _stores[key]
