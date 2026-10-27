"""Bộ đếm xác minh danh tính: sai mã / SĐT quá số lần cho phép trong một hội thoại thì khoá.

Xác minh có 2 lớp:
    Lớp 1, trước khi gọi API (schemas.py): tool bắt buộc có CẢ mã tra cứu VÀ SĐT, SĐT được chuẩn
           hoá; thiếu hoặc sai định dạng thì LLM nhận invalid_args, chưa gọi API.
    Lớp 2, sau khi gọi API (service.py + file này): API doanh nghiệp so mã + SĐT và trả cùng một lỗi
           404 NOT_FOUND_OR_MISMATCH cho "không có mã" lẫn "sai SĐT"; platform đối chiếu thêm SĐT
           đã che trong dữ liệu trả về, đổi mọi trường hợp không khớp thành not_found KHÔNG kèm dữ
           liệu, và đếm số lần sai ở đây. Giới hạn lấy từ /meta (max_failed_verifications).
Mọi lần xác minh (đúng lẫn sai) được lưu SQLite để trace / bộ nhớ hội thoại tra cứu được.
"""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel

from tools.confirmation import TurnContext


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
            "CREATE INDEX IF NOT EXISTS idx_identity_conv"
            " ON identity_attempts (workspace_id, conversation_id)"
        )

    def attempts_left(self, ctx: TurnContext, limit: int) -> int:
        with self._lock:
            (failed,) = self._db.execute(
                "SELECT COUNT(*) FROM identity_attempts"
                " WHERE workspace_id = ? AND conversation_id = ? AND verified = 0",
                (ctx.workspace_id, ctx.conversation_id),
            ).fetchone()
        return max(limit - failed, 0)

    def record(
        self, ctx: TurnContext, tool_name: str, code: str, *, verified: bool, limit: int
    ) -> int:
        """Lưu một lần xác minh; trả về số lần còn được thử sai."""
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
        return self.attempts_left(ctx, limit)

    def history(
        self, workspace_id: str, conversation_id: str
    ) -> list[VerificationAttempt]:
        with self._lock:
            rows = self._db.execute(
                "SELECT body FROM identity_attempts WHERE workspace_id = ? AND conversation_id = ?"
                " ORDER BY rowid",
                (workspace_id, conversation_id),
            ).fetchall()
        return [VerificationAttempt.model_validate_json(body) for (body,) in rows]
