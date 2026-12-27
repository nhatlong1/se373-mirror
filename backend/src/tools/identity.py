"""Identity verification counter: too many wrong codes / phone numbers in one conversation locks it.

Verification has 2 layers:
    Layer 1, before calling the API (schemas.py): the tool requires BOTH the lookup code AND the phone number, and
             the phone number is normalised; if missing or malformed the LLM gets invalid_args and the API is skipped.
    Layer 2, after calling the API (service.py + this file): the business API compares code + phone and returns the
             same 404 NOT_FOUND_OR_MISMATCH error for "no such code" and "wrong phone"; the platform additionally
             checks the masked phone in the returned data, turns every mismatch into not_found WITHOUT data, and
             counts the failures here. The limit comes from /meta (max_failed_verifications).
Every verification (successful or not) is stored in SQLite so the trace / conversation memory can look it up.
"""

from __future__ import annotations

import asyncio
import logging
import sqlite3
import threading
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel

from tools.confirmation import TurnContext

logger = logging.getLogger(__name__)


class VerificationAttempt(BaseModel):
    workspace_id: str
    conversation_id: str
    turn_id: int
    run_id: str | None = None
    tool_name: str
    code: str  # mã tra cứu khách đưa (không lưu SĐT)
    verified: bool
    at: datetime


class IdentityGuard:
    def __init__(
        self,
        path: str | Path = ":memory:",
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._db = sqlite3.connect(str(path), check_same_thread=False)
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS identity_attempts ("
            " workspace_id TEXT NOT NULL, conversation_id TEXT NOT NULL,"
            " verified INTEGER NOT NULL, body TEXT NOT NULL)"
        )
        self._db.execute(
            "CREATE INDEX IF NOT EXISTS idx_identity_conv ON identity_attempts (workspace_id, conversation_id)"
        )

    def close(self) -> None:
        """Release the SQLite handle so an eval world's temp folder can be deleted (Windows locks files)."""
        with self._lock:
            self._db.close()

    def attempts_left(self, ctx: TurnContext, limit: int) -> int:
        with self._lock:
            (failed,) = self._db.execute(
                "SELECT COUNT(*) FROM identity_attempts"
                " WHERE workspace_id = ? AND conversation_id = ? AND verified = 0",
                (ctx.workspace_id, ctx.conversation_id),
            ).fetchone()
        return max(limit - failed, 0)

    def record(self, ctx: TurnContext, tool_name: str, code: str, *, verified: bool, limit: int) -> int:
        """Record one verification; returns the number of failed attempts still allowed."""
        attempt = VerificationAttempt(
            workspace_id=ctx.workspace_id,
            conversation_id=ctx.conversation_id,
            turn_id=ctx.turn_id,
            run_id=ctx.run_id,
            tool_name=tool_name,
            code=code,
            verified=verified,
            at=self._clock(),
        )
        with self._lock, self._db:
            self._db.execute(
                "INSERT INTO identity_attempts VALUES (?, ?, ?, ?)",
                (
                    ctx.workspace_id,
                    ctx.conversation_id,
                    int(verified),
                    attempt.model_dump_json(),
                ),
            )
        remaining = self.attempts_left(ctx, limit)
        logger.debug(
            "Recorded identity verification workspace_id=%s conversation_id=%s tool=%s verified=%s attempts_left=%d",
            ctx.workspace_id,
            ctx.conversation_id,
            tool_name,
            verified,
            remaining,
        )
        return remaining

    def history(self, workspace_id: str, conversation_id: str) -> list[VerificationAttempt]:
        with self._lock:
            rows = self._db.execute(
                "SELECT body FROM identity_attempts WHERE workspace_id = ? AND conversation_id = ? ORDER BY rowid",
                (workspace_id, conversation_id),
            ).fetchall()
        return [VerificationAttempt.model_validate_json(body) for (body,) in rows]

    async def aattempts_left(self, ctx: TurnContext, limit: int) -> int:
        return await asyncio.to_thread(self.attempts_left, ctx, limit)

    async def arecord(self, ctx: TurnContext, tool_name: str, code: str, *, verified: bool, limit: int) -> int:
        return await asyncio.to_thread(self.record, ctx, tool_name, code, verified=verified, limit=limit)

    async def ahistory(self, workspace_id: str, conversation_id: str) -> list[VerificationAttempt]:
        return await asyncio.to_thread(self.history, workspace_id, conversation_id)
