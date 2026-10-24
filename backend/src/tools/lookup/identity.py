"""Xác minh danh tính trước khi trả dữ liệu đơn / lịch (UC-03, policy IDV-01 của cả hai tiệm).

Hai lớp:
    Lớp 1, trước khi gọi API (adapters.py): schema Pydantic bắt buộc có CẢ mã tra cứu VÀ số điện
           thoại, chuẩn hoá SĐT, kiểm tra định dạng mã. Thiếu hoặc sai định dạng thì không gọi API.
    Lớp 2, sau khi gọi API (service.py + file này): API so mã + SĐT với dữ liệu và trả cùng một lỗi
           404 cho "không có mã" lẫn "sai SĐT". Tool đổi mọi trường hợp không khớp thành một kết
           quả not_found cố định, không kèm dữ liệu, và đếm số lần sai trong hội thoại: sai đủ
           MAX_FAILED_ATTEMPTS lần thì khoá tra cứu, đề nghị chuyển nhân viên (chống dò mã).
Mọi lần xác minh (đúng lẫn sai) được lưu lại để trace / bộ nhớ hội thoại tra cứu được.
"""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path

from pydantic import BaseModel

from tools.booking.confirmation import TurnContext

# policy.yaml: identity_verification.max_failed_attempts (Mộc Miên) /
# max_verification_attempts_per_conversation (Iron Việt): cả hai đều là 3.
MAX_FAILED_ATTEMPTS = 3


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
    """Đếm số lần xác minh sai theo hội thoại; lưu SQLite để còn nguyên sau khi restart server."""

    def __init__(
        self,
        path: str | Path = ":memory:",
        *,
        max_failed: int = MAX_FAILED_ATTEMPTS,
        clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    ) -> None:
        self.max_failed = max_failed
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

    def attempts_left(self, ctx: TurnContext) -> int:
        with self._lock:
            (failed,) = self._db.execute(
                "SELECT COUNT(*) FROM identity_attempts"
                " WHERE workspace_id = ? AND conversation_id = ? AND verified = 0",
                (ctx.workspace_id, ctx.conversation_id),
            ).fetchone()
        return max(self.max_failed - failed, 0)

    def record(self, ctx: TurnContext, tool_name: str, code: str, *, verified: bool) -> int:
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
                (ctx.workspace_id, ctx.conversation_id, int(verified), attempt.model_dump_json()),
            )
        return self.attempts_left(ctx)

    def history(self, workspace_id: str, conversation_id: str) -> list[VerificationAttempt]:
        with self._lock:
            rows = self._db.execute(
                "SELECT body FROM identity_attempts WHERE workspace_id = ? AND conversation_id = ?"
                " ORDER BY rowid",
                (workspace_id, conversation_id),
            ).fetchall()
        return [VerificationAttempt.model_validate_json(body) for (body,) in rows]
