"""Confirmation Gate: chốt chặn bắt buộc trước khi một tool ghi (đặt / đổi / huỷ lịch) chạy thật.

Nguyên tắc: LLM chỉ được ĐỀ XUẤT. Việc khách đã đồng ý hay chưa do CODE quyết định, dựa trên
nguyên văn tin nhắn của khách ở lượt hiện tại (TurnContext.customer_message, do hệ thống lấy từ
kênh chat), không bao giờ dựa trên tham số do LLM sinh ra. Vì vậy LLM không thể tự "xác nhận hộ".

Luồng hai lượt:
    Lượt N   LLM gọi tool ghi  -> chưa có đề xuất khớp -> lưu PendingAction, hỏi khách xác nhận.
    Lượt N+1 LLM gọi lại đúng tool với đúng tham số -> gate kiểm tra:
             (1) có đề xuất khớp tool + tham số, đang chờ, chưa hết hạn;
             (2) đề xuất được đưa ra ở ĐÚNG lượt ngay trước (N+1 = N + 1);
             (3) tin nhắn của khách ở lượt này là lời đồng ý rõ ràng.
             Đủ cả ba thì mới cho chạy thật; thiếu một điều thì hỏi lại.
Mọi đề xuất và quyết định (kèm tin nhắn xác nhận của khách) được lưu lại để tra cứu trong trace.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel

from utils.pii_mask import mask_args, mask_text
from utils.text import fold, words

Verdict = Literal["confirm", "reject", "unclear"]
ActionStatus = Literal[
    "pending", "confirmed", "executed", "failed", "rejected", "superseded", "expired"
]

# Tham số mô tả tự do: khác chữ giữa hai lượt vẫn coi là cùng một đề xuất.
NON_MATERIAL_FIELDS = frozenset({"reason", "note"})
DEFAULT_TTL = timedelta(minutes=30)
MAX_CONFIRM_WORDS = 15

# ----------------------------------------------------------------------------------------------
# Nhận diện lời xác nhận (luật cố định, không dùng LLM để kết quả luôn giống nhau và kiểm thử được)
# ----------------------------------------------------------------------------------------------
# Từ/cụm từ đồng ý. Danh sách có dấu dùng cho tin nhắn có dấu; danh sách không dấu chỉ dùng khi
# khách gõ không dấu và đã bỏ các từ dễ nhầm ("dung" = đúng/đừng, "co" = có/cô, "da" = dạ/đã).
# fmt: off
CONFIRM_VI = (
    "đồng ý", "xác nhận", "ok", "oke", "okay", "okie", "ừ", "ừm", "ừa", "uh", "uhm", "um",
    "vâng", "dạ", "được", "đúng", "chốt", "chắc chắn", "có", "yes", "yep", "confirm",
    "tiến hành",
)
CONFIRM_ASCII = (
    "dong y", "xac nhan", "ok", "oke", "okay", "okie", "u", "um", "ua", "uh", "uhm", "vang",
    "duoc", "chot", "chac chan", "yes", "yep", "confirm", "tien hanh",
)
REJECT_VI = (
    "không", "ko", "k", "hông", "hổng", "khỏi", "thôi", "khoan", "đừng", "chưa", "đổi ý",
    "suy nghĩ", "nghĩ thêm", "nghĩ lại", "xem lại", "để sau", "no", "nope",
)
REJECT_ASCII = (
    "khong", "ko", "k", "hong", "khoi", "thoi", "khoan", "chua", "doi y", "suy nghi",
    "nghi them", "nghi lai", "xem lai", "de sau", "no", "nope",
)
# fmt: on
# Động từ của chính hành động đang chờ xác nhận cũng tính là đồng ý ("ừ huỷ đi", "đặt luôn").
ACTION_VERBS = {
    "create_booking": ("đặt", "dat", "book", "đăng ký", "dang ky"),
    "reschedule_booking": ("đổi", "doi", "dời", "chuyển", "chuyen"),
    "cancel_booking": ("huỷ", "hủy", "huy", "cancel"),
}
# Từ đệm được phép xuất hiện trong một câu xác nhận. Câu có từ nằm ngoài các danh sách này
# ("ok nhưng đổi sang 10h", "có thể đặt thêm...") bị coi là chưa rõ để hỏi lại cho chắc.
FILLER = frozenset(
    [
        "em",
        "anh",
        "chị",
        "chi",
        "mình",
        "minh",
        "tôi",
        "toi",
        "tui",
        "t",
        "e",
        "a",
        "c",
        "bạn",
        "ban",
        "nha",
        "nhé",
        "nhe",
        "nhen",
        "nghen",
        "nhá",
        "ạ",
        "à",
        "ha",
        "đi",
        "di",
        "luôn",
        "luon",
        "giúp",
        "giup",
        "giùm",
        "gium",
        "hộ",
        "ho",
        "cho",
        "với",
        "voi",
        "lịch",
        "lich",
        "đó",
        "do",
        "này",
        "nay",
        "vậy",
        "vay",
        "rồi",
        "roi",
        "shop",
        "tiệm",
        "tiem",
        "ad",
        "admin",
        "cảm",
        "cam",
        "ơn",
        "on",
        "thanks",
        "thank",
        "you",
        "nhiều",
        "nhieu",
    ]
)


def _hits(text: str, phrases: tuple[str, ...]) -> list[str]:
    padded = f" {text} "
    return [p for p in phrases if f" {p} " in padded]


def classify_confirmation(message: str, action: str) -> Verdict:
    """Phân loại tin nhắn của khách khi đang có một đề xuất `action` chờ xác nhận.

    - "confirm": đồng ý rõ ràng, không kèm câu hỏi, không kèm yêu cầu khác.
    - "reject": có ý từ chối / trì hoãn và không có ý đồng ý.
    - "unclear": mọi trường hợp còn lại (lẫn lộn, có câu hỏi, có thêm ý khác) -> phải hỏi lại.
    Thà hỏi lại một lần còn hơn chạy nhầm một thao tác ghi.
    """
    text = " ".join(words((message or "").replace("👍", " ok ")))
    if not text:
        return "unclear"
    typed_without_accents = fold(text) == text
    confirm_phrases = CONFIRM_VI + (CONFIRM_ASCII if typed_without_accents else ())
    reject_phrases = REJECT_VI + (REJECT_ASCII if typed_without_accents else ())
    verbs = ACTION_VERBS.get(action, ())

    confirm_words = _hits(text, confirm_phrases)
    if _hits(text, reject_phrases):
        # "thôi không huỷ nữa": động từ nằm trong câu phủ định nên không tính là đồng ý.
        return "unclear" if confirm_words else "reject"
    if not (confirm_words or _hits(text, verbs)) or "?" in message:
        return "unclear"
    tokens = text.split()
    allowed = FILLER | {
        word for phrase in confirm_phrases + verbs for word in phrase.split()
    }
    if len(tokens) > MAX_CONFIRM_WORDS or any(t not in allowed for t in tokens):
        return "unclear"
    return "confirm"


# ----------------------------------------------------------------------------------------------
# Trạng thái hội thoại và đề xuất đang chờ
# ----------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class TurnContext:
    """Thông tin của lượt hiện tại. Do hệ thống (graph) điền, KHÔNG lấy từ tham số của LLM."""

    workspace_id: str
    conversation_id: str
    turn_id: (
        int  # số thứ tự tin nhắn của khách trong hội thoại, tăng 1 mỗi lần khách nhắn
    )
    customer_message: str  # nguyên văn tin nhắn khách vừa gửi ở lượt này
    run_id: str | None = None  # run ID của lượt (trùng với trace)


class PendingAction(BaseModel):
    action_id: str
    workspace_id: str
    conversation_id: str
    tool_name: str
    args: dict[str, Any]
    summary: str
    preview: Any = None
    status: ActionStatus = "pending"
    proposed_turn: int
    proposed_run_id: str | None = None
    proposed_at: datetime
    decided_turn: int | None = None
    decided_run_id: str | None = None
    decided_at: datetime | None = None
    customer_message: str | None = (
        None  # tin nhắn xác nhận / từ chối của khách (đã che SĐT)
    )
    result: dict[str, Any] | None = None

    def trace_info(self) -> dict[str, Any]:
        """Phần đưa vào kết quả tool để trace ghi lại sự kiện xác nhận."""
        return self.model_dump(
            mode="json",
            include={
                "action_id",
                "tool_name",
                "status",
                "proposed_turn",
                "proposed_run_id",
                "proposed_at",
                "decided_turn",
                "decided_run_id",
                "decided_at",
                "customer_message",
            },
        )


class PendingActionStore:
    """Lưu đề xuất bằng SQLite: còn nguyên sau khi restart server (UC-06) và tra cứu được.

    SQLite chỉ chứa bản ĐÃ CHE (mask_args): SĐT, CCCD, mật khẩu... không nằm trên đĩa. Bản
    THÔ của đề xuất giữ trong bộ nhớ đệm `_raw` (chỉ đủ tới khi server tắt; lời ghi thật chạy
    trong cùng phiên, và sau restart thì đề xuất quá TTL/đã hết hạn nên không chạy lại được —
    an toàn đúng thiết kế hai lượt của gate).
    """

    def __init__(self, path: str | Path = ":memory:") -> None:
        self._lock = threading.Lock()
        self._raw: dict[
            str, dict[str, Any]
        ] = {}  # action_id -> tham số NGUYÊN của đề xuất
        self._db = sqlite3.connect(str(path), check_same_thread=False)
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS pending_actions ("
            " action_id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL,"
            " conversation_id TEXT NOT NULL, proposed_at TEXT NOT NULL,"
            " status TEXT NOT NULL, body TEXT NOT NULL)"
        )
        self._db.execute(
            "CREATE INDEX IF NOT EXISTS idx_pending_conv"
            " ON pending_actions (workspace_id, conversation_id, proposed_at)"
        )

    def save(
        self, action: PendingAction, *, raw_args: dict[str, Any] | None = None
    ) -> None:
        if raw_args is not None:
            self._raw[action.action_id] = raw_args
        with self._lock, self._db:
            self._db.execute(
                "INSERT OR REPLACE INTO pending_actions VALUES (?, ?, ?, ?, ?, ?)",
                (
                    action.action_id,
                    action.workspace_id,
                    action.conversation_id,
                    action.proposed_at.isoformat(),
                    action.status,
                    action.model_dump_json(),
                ),
            )

    def raw_args(self, action: PendingAction) -> dict[str, Any]:
        """Tham số NGUYÊN của đề xuất (lời ghi thật chạy với đúng thứ khách đã đồng ý)."""
        return self._raw.get(action.action_id, action.args)

    def history(self, workspace_id: str, conversation_id: str) -> list[PendingAction]:
        with self._lock:
            rows = self._db.execute(
                "SELECT body FROM pending_actions WHERE workspace_id = ? AND conversation_id = ?"
                " ORDER BY proposed_at, rowid",
                (workspace_id, conversation_id),
            ).fetchall()
        return [PendingAction.model_validate_json(body) for (body,) in rows]

    def latest(self, workspace_id: str, conversation_id: str) -> PendingAction | None:
        actions = self.history(workspace_id, conversation_id)
        return actions[-1] if actions else None


@dataclass
class GateDecision:
    kind: Literal["execute", "ask_again", "declined", "already_done"]
    action: PendingAction


def _material(args: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in args.items() if k not in NON_MATERIAL_FIELDS}


class ConfirmationGate:
    def __init__(
        self,
        store: PendingActionStore,
        *,
        ttl: timedelta = DEFAULT_TTL,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.store = store
        self.ttl = ttl
        self._clock = clock

    def check(
        self, ctx: TurnContext, tool_name: str, args: dict[str, Any]
    ) -> GateDecision | None:
        """Gọi mỗi khi LLM gọi một tool ghi.

        Trả về None khi cần một đề xuất mới (service sẽ xem trước bằng dry_run=true rồi gọi
        propose; lời ghi thật không bao giờ có dry_run).
        Đề xuất lưu trong store là bản ĐÃ CHE (mask_args), nên so khớp tham số cũng ở bản đã che:
        hai lời gọi cùng một hành động thì SĐT/Mã che ra giống hệt nhau, so khớp vẫn chính xác.
        """
        last = self.store.latest(ctx.workspace_id, ctx.conversation_id)
        if (
            last is None
            or last.tool_name != tool_name
            or _material(last.args) != _material(mask_args(args))
        ):
            return None
        if last.status == "executed" and last.decided_turn == ctx.turn_id:
            return GateDecision(
                "already_done", last
            )  # LLM gọi lặp trong cùng lượt: không chạy lại
        if last.status != "pending":
            return None
        if last.proposed_turn == ctx.turn_id:
            return GateDecision(
                "ask_again", last
            )  # vẫn đang ở lượt đề xuất: khách chưa trả lời
        if (
            ctx.turn_id != last.proposed_turn + 1
            or self._clock() - last.proposed_at > self.ttl
        ):
            self._close(last, "expired", ctx)
            return None

        verdict = classify_confirmation(ctx.customer_message, tool_name)
        if verdict == "confirm":
            # Ghi nhận xác nhận TRƯỚC khi chạy, để trace còn sự kiện kể cả khi API lỗi.
            self._close(last, "confirmed", ctx)
            return GateDecision("execute", last)
        if verdict == "reject":
            self._close(last, "rejected", ctx)
            return GateDecision("declined", last)
        return None

    def propose(
        self,
        ctx: TurnContext,
        tool_name: str,
        args: dict[str, Any],
        summary: str,
        preview: Any,
    ) -> PendingAction:
        last = self.store.latest(ctx.workspace_id, ctx.conversation_id)
        if last is not None and last.status in ("pending", "confirmed"):
            last.status = "superseded"
            self.store.save(last)
        action = PendingAction(
            action_id=uuid.uuid4().hex,
            workspace_id=ctx.workspace_id,
            conversation_id=ctx.conversation_id,
            tool_name=tool_name,
            # Store chỉ giữ bản ĐÃ CHE (trace / audit). Bản THÔ nằm trong bộ nhớ đệm của store
            # để lời ghi thật chạy với ĐÚNG tham số khách đã đồng ý ở lượt đề xuất.
            args=mask_args(args),
            summary=summary,
            preview=preview,
            proposed_turn=ctx.turn_id,
            proposed_run_id=ctx.run_id,
            proposed_at=self._clock(),
        )
        self.store.save(action, raw_args=args)
        return action

    def record_result(
        self, action: PendingAction, *, executed: bool, result: dict
    ) -> None:
        action.status = "executed" if executed else "failed"
        action.result = result
        self.store.save(action)

    def expire(self, action: PendingAction, ctx: TurnContext) -> None:
        """Đóng đề xuất không chạy được nữa (vd mất bản tham số thô sau restart server)."""
        self._close(action, "expired", ctx)

    def history(self, workspace_id: str, conversation_id: str) -> list[PendingAction]:
        return self.store.history(workspace_id, conversation_id)

    def _close(
        self, action: PendingAction, status: ActionStatus, ctx: TurnContext
    ) -> None:
        action.status = status
        action.decided_turn = ctx.turn_id
        action.decided_run_id = ctx.run_id
        action.decided_at = self._clock()
        # pii_mask TRƯỚC khi lưu (đề tài mục 4.4): che CCCD/thẻ/OTP/mật khẩu + tên + SĐT.
        # Server PII-Tracer không tới được thì pii_mask tự hạ cấp về che SĐT bằng regex.
        action.customer_message = mask_text(ctx.customer_message)
        self.store.save(action)


def canonical_args(model: BaseModel) -> dict[str, Any]:
    """Tham số đã chuẩn hoá (bỏ None, ngày giờ thành chuỗi) để so sánh giữa hai lượt."""
    return json.loads(model.model_dump_json(exclude_none=True))
