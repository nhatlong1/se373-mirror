"""Confirmation Gate: chốt chặn bắt buộc trước khi một tool ghi (đặt / đổi / huỷ lịch) chạy thật.

Nguyên tắc: LLM chỉ được ĐỀ XUẤT. Việc khách đã đồng ý hay chưa do CODE quyết định, dựa trên
nguyên văn tin nhắn của khách ở lượt hiện tại (TurnContext.customer_message, do hệ thống lấy từ
kênh chat), không bao giờ dựa trên tham số do LLM sinh ra. Vì vậy LLM không thể tự "xác nhận hộ".

Cơ chế là `interrupt` của LangGraph, lưu bằng checkpointer nên sống qua restart server:

    Lượt N    LLM gọi tool ghi -> service xem trước bằng dry_run -> propose(): graph chạy tới node
              await_confirmation rồi DỪNG. Tool không bao giờ tự ghi, nó chỉ tạo đề xuất.
    Lượt N+1  answer() phân loại tin nhắn của khách, trước khi LLM chạy:
              - đồng ý rõ ràng -> resume -> node execute_write gọi API thật đúng một lần
              - từ chối        -> resume -> kết thúc, không ghi
              - mơ hồ          -> KHÔNG resume, graph vẫn dừng đúng chỗ, hỏi lại khách

Chống ghi hai lần gồm hai chốt: executed_action_ids trong state, và store.transition() giành quyền
chạy trước khi gọi API. Chốt thứ hai cần vì crash giữa node thì LangGraph chạy lại cả node, lúc đó
state chưa kịp ghi gì; thà báo "không rõ kết quả" còn hơn gọi API lần nữa.
Mọi đề xuất và quyết định (kèm tin nhắn xác nhận của khách) được lưu lại để tra cứu trong trace.
"""

from __future__ import annotations

import base64
import json
import operator
import sqlite3
import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated, Any, Literal, TypedDict

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from pydantic import BaseModel

from memory.sanitizer import sanitize_text
from memory.thread import build_write_gate_thread_id
from security.sealed import SealBroken, seal, unseal
from tools.result import ToolResult, tool_result
from utils.pii_mask import mask_args, mask_text
from utils.text import fold, words

Verdict = Literal["confirm", "reject", "unclear"]
ActionStatus = Literal[
    "pending",
    "confirmed",
    "executing",  # đã giành quyền gọi API, chưa biết kết quả
    "executed",
    "failed",
    "rejected",
    "superseded",
    "expired",
]

# Tham số mô tả tự do: khác chữ giữa hai lượt vẫn coi là cùng một đề xuất.
NON_MATERIAL_FIELDS = frozenset({"reason", "note"})
DEFAULT_TTL = timedelta(minutes=30)
MAX_CONFIRM_WORDS = 15
OUTCOME_UNKNOWN = (
    "Hệ thống bị gián đoạn đúng lúc thực hiện nên chưa rõ thao tác đã chạy xong hay chưa. "
    "Không tự chạy lại để tránh ghi trùng."
)
PROPOSAL_EXPIRED = "Đề xuất chờ xác nhận đã quá hạn nên CHƯA thực hiện gì."
PROPOSAL_DECLINED = "Khách đã không đồng ý nên không thực hiện."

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
    """Bản ghi tra cứu của một đề xuất. Mọi trường đã che PII; tham số thô nằm trong graph state."""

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
        None  # tin nhắn xác nhận / từ chối của khách (đã che PII)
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
    """Sổ tra cứu đề xuất bằng SQLite, đồng thời là chốt chống ghi hai lần (transition).

    Chỉ chứa bản ĐÃ CHE: SĐT, CCCD, mật khẩu... không nằm trên đĩa. Việc "đang chờ" do graph trong
    checkpointer giữ; store trả lời "đã quyết định gì, đã chạy chưa" và vẫn còn sau restart khi
    mở bằng file thật.
    """

    def __init__(self, path: str | Path = ":memory:") -> None:
        self._lock = threading.Lock()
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

    def save(self, action: PendingAction) -> None:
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

    def transition(self, action: PendingAction, expected: ActionStatus) -> bool:
        """Chỉ lưu nếu trạng thái hiện tại là `expected`. Trả True cho đúng MỘT bên gọi.

        Đây là thao tác nguyên tử của SQLite nên đúng cả khi hai tiến trình tranh nhau.
        """
        with self._lock, self._db:
            changed = self._db.execute(
                "UPDATE pending_actions SET status = ?, body = ?"
                " WHERE action_id = ? AND status = ?",
                (
                    action.status,
                    action.model_dump_json(),
                    action.action_id,
                    expected,
                ),
            ).rowcount
        return changed == 1

    def get(self, action_id: str) -> PendingAction | None:
        with self._lock:
            row = self._db.execute(
                "SELECT body FROM pending_actions WHERE action_id = ?", (action_id,)
            ).fetchone()
        return PendingAction.model_validate_json(row[0]) if row else None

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


def new_action_id() -> str:
    """Mã đề xuất dạng base32: mã hex có khoảng 3% tình cờ chứa dãy số giống số thẻ / CCCD."""
    return base64.b32encode(uuid.uuid4().bytes).decode().rstrip("=").lower()


def _material(args: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in args.items() if k not in NON_MATERIAL_FIELDS}


def _mask_message(text: str) -> str:
    # sanitize_text che CCCD/thẻ/OTP/mật khẩu bằng regex nên vẫn chạy khi PII-Tracer không tới được;
    # mask_text che thêm tên, địa chỉ khi có model.
    return mask_text(sanitize_text(text))


def confirmation_question(summary: str) -> str:
    """Câu hỏi khách: code soạn từ tóm tắt của tiệm, LLM không thể quên hỏi hay nói "đã xong"."""
    return (
        f"Dạ, em xin xác nhận lại với anh/chị: {summary}\n"
        'Anh/chị đồng ý để em thực hiện không ạ? (trả lời "đồng ý" hoặc "không")'
    )


@dataclass
class PendingWrite:
    """Thao tác ghi đang dừng chờ khách. `args`, `summary` là bản thô, chỉ giữ trong bộ nhớ."""

    action: PendingAction
    args: dict[str, Any]
    summary: str

    def matches(self, tool_name: str, args: dict[str, Any]) -> bool:
        return self.action.tool_name == tool_name and _material(self.args) == _material(
            args
        )


@dataclass
class ReplyOutcome:
    """Kết quả xử lý tin nhắn của khách khi đang có thao tác ghi chờ xác nhận.

    `result` là None khi verdict="unclear": chưa có gì xảy ra, graph vẫn dừng đúng chỗ.
    `args` (bản thô) chỉ có khi tool ghi đã thật sự được gọi.
    """

    verdict: Literal["confirm", "reject", "unclear", "expired", "recovered"]
    action: PendingAction
    result: ToolResult | None = None
    args: dict[str, Any] | None = None
    summary: str | None = None


class WriteGateState(TypedDict, total=False):
    """State của graph, lưu trong checkpointer. Không có PII trần: phần thô đều đã niêm phong."""

    action_id: str
    tool_name: str
    sealed_request: str  # {"args": tham số thô, "summary": tóm tắt thô} đã mã hoá
    decision: dict[str, Any] | None  # verdict + lượt + tin nhắn khách đã che
    sealed_result: str | None
    executed_action_ids: Annotated[list[str], operator.add]


# Executor do ToolService cung cấp: gọi API ghi THẬT, không còn hỏi gì nữa.
WriteExecutor = Callable[[TurnContext, str, dict[str, Any]], ToolResult]
# Các status nghĩa là tiệm đã ghi nhận lời ghi.
WROTE = ("done", "pending_approval")
DECIDED_STATUS: dict[str, ActionStatus] = {
    "confirm": "confirmed",
    "reject": "rejected",
    "expired": "expired",
}


class ConfirmationGate:
    def __init__(
        self,
        store: PendingActionStore,
        *,
        checkpointer: BaseCheckpointSaver | None = None,
        ttl: timedelta = DEFAULT_TTL,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.store = store
        self.ttl = ttl
        self._clock = clock
        self._executor: WriteExecutor | None = None
        # Không truyền checkpointer thì chỉ dừng được trong tiến trình này (test, eval một lượt).
        self._graph = self._build_graph(checkpointer or InMemorySaver())

    def bind_executor(self, executor: WriteExecutor) -> None:
        self._executor = executor

    # ------------------------------------------------------------------ graph
    def _build_graph(self, checkpointer: BaseCheckpointSaver):
        graph = StateGraph(WriteGateState)
        graph.add_node("await_confirmation", self._await_confirmation)
        graph.add_node("execute_write", self._execute_write)
        graph.add_edge(START, "await_confirmation")
        graph.add_conditional_edges(
            "await_confirmation",
            lambda state: (
                "execute_write" if state["decision"]["verdict"] == "confirm" else END
            ),
            ["execute_write", END],
        )
        graph.add_edge("execute_write", END)
        return graph.compile(checkpointer=checkpointer)

    def _await_confirmation(self, state: WriteGateState) -> dict[str, Any]:
        # Điểm dừng. LangGraph chạy lại node từ đầu khi resume nên trước interrupt không có gì khác.
        decision = interrupt(
            {"action_id": state["action_id"], "tool_name": state["tool_name"]}
        )
        action = self.store.get(state["action_id"])
        # Ghi nhận quyết định TRƯỚC khi chạy, để trace còn sự kiện kể cả khi API lỗi.
        self.store.transition(
            action.model_copy(
                update={
                    "status": DECIDED_STATUS[decision["verdict"]],
                    "decided_turn": decision["turn"],
                    "decided_run_id": decision["run_id"],
                    "decided_at": self._clock(),
                    "customer_message": decision["customer_message"],
                }
            ),
            expected="pending",
        )
        return {"decision": decision}

    def _execute_write(self, state: WriteGateState) -> dict[str, Any]:
        action_id = state["action_id"]
        # Chốt 1: state đã ghi nhận action này chạy rồi thì không làm gì nữa.
        if action_id in state.get("executed_action_ids", []):
            return {}
        action = self.store.get(action_id)
        # Chốt 2: giành quyền chạy TRƯỚC khi gọi API. Crash sau khi API ghi xong nhưng trước khi
        # checkpoint lưu thì LangGraph chạy lại node này; state chưa kịp có action_id nên chốt 1
        # không bắt được, còn chốt này thì có.
        claimed = action.model_copy(update={"status": "executing"})
        if self.store.transition(claimed, expected="confirmed"):
            decision = state["decision"]
            ctx = TurnContext(
                action.workspace_id,
                action.conversation_id,
                decision["turn"],
                decision["customer_message"],
                decision["run_id"],
            )
            args = unseal(state["sealed_request"])["args"]
            result = self._executor(ctx, action.tool_name, args)
            self._record_result(claimed, result)
        elif action.result is not None:  # bên khác đã chạy xong: dùng lại kết quả đó
            result = ToolResult.model_validate(action.result)
        else:  # lần chạy trước chết giữa chừng: không biết đã ghi chưa nên KHÔNG gọi lại
            result = tool_result(
                "api_unavailable", OUTCOME_UNKNOWN, error_code="WRITE_OUTCOME_UNKNOWN"
            )
            self._record_result(claimed, result)
        return {
            "sealed_result": seal(result.dump()),
            "executed_action_ids": [action_id],
        }

    def _record_result(self, action: PendingAction, result: ToolResult) -> None:
        action.status = "executed" if result.status in WROTE else "failed"
        # Sổ tra cứu chỉ giữ phần tóm gọn đã che; kết quả đầy đủ nằm trong state đã niêm phong.
        action.result = {
            "status": result.status,
            "message": mask_text(result.message),
            "error_code": result.error_code,
        }
        self.store.save(action)

    def _config(self, ctx: TurnContext) -> dict[str, Any]:
        thread_id = build_write_gate_thread_id(ctx.workspace_id, ctx.conversation_id)
        return {"configurable": {"thread_id": thread_id}}

    def _resume(self, ctx: TurnContext, verdict: str) -> dict[str, Any]:
        # Giá trị resume được LangGraph lưu vào checkpoint nên tin nhắn phải che trước.
        decision = {
            "verdict": verdict,
            "turn": ctx.turn_id,
            "run_id": ctx.run_id,
            "customer_message": _mask_message(ctx.customer_message),
        }
        return self._graph.invoke(
            Command(resume=decision), self._config(ctx), durability="sync"
        )

    def _paused(self, ctx: TurnContext) -> tuple[PendingAction, dict | None] | None:
        """Đề xuất đang dừng chờ khách + phần thô (None nếu không mở được bản niêm phong)."""
        snapshot = self._graph.get_state(self._config(ctx))
        if not any(task.interrupts for task in snapshot.tasks):
            return None
        action = self.store.get(snapshot.values["action_id"])
        if action is None or action.status != "pending":
            return None
        try:
            return action, unseal(snapshot.values["sealed_request"])
        except SealBroken:
            return action, None

    def _is_stale(self, action: PendingAction, request: dict | None) -> bool:
        return request is None or self._clock() - action.proposed_at > self.ttl

    # ------------------------------------------------------------------ dùng từ ToolService
    def pending(self, ctx: TurnContext) -> PendingWrite | None:
        """Thao tác ghi đang chờ của hội thoại. Quá hạn thì đóng lại và coi như không có."""
        paused = self._paused(ctx)
        if paused is None:
            return None
        action, request = paused
        if self._is_stale(action, request):
            self._resume(ctx, "expired")
            return None
        return PendingWrite(action, request["args"], request["summary"])

    def propose(
        self,
        ctx: TurnContext,
        tool_name: str,
        args: dict[str, Any],
        summary: str,
        preview: Any,
    ) -> PendingWrite:
        """Lưu đề xuất rồi cho graph chạy tới điểm dừng. Đề xuất mới thay thế đề xuất đang chờ."""
        paused = self._paused(ctx)
        if paused is not None:
            self.store.save(paused[0].model_copy(update={"status": "superseded"}))
        action = PendingAction(
            action_id=new_action_id(),
            workspace_id=ctx.workspace_id,
            conversation_id=ctx.conversation_id,
            tool_name=tool_name,
            args=mask_args(args),
            summary=mask_text(summary),
            preview=preview,
            proposed_turn=ctx.turn_id,
            proposed_run_id=ctx.run_id,
            proposed_at=self._clock(),
        )
        self.store.save(action)
        self._graph.invoke(
            {
                "action_id": action.action_id,
                "tool_name": tool_name,
                "sealed_request": seal({"args": args, "summary": summary}),
                "decision": None,
                "sealed_result": None,
            },
            self._config(ctx),
            durability="sync",
        )
        return PendingWrite(action, args, summary)

    def answer(self, ctx: TurnContext) -> ReplyOutcome | None:
        """Xử lý tin nhắn của khách trước khi LLM chạy. None: không có thao tác ghi nào đang chờ."""
        recovered = self._recover(ctx)
        if recovered is not None:
            return recovered
        paused = self._paused(ctx)
        if paused is None:
            return None
        action, request = paused
        if self._is_stale(action, request):
            self._resume(ctx, "expired")
            return self._closed("expired", action, "expired", PROPOSAL_EXPIRED)
        verdict = classify_confirmation(ctx.customer_message, action.tool_name)
        if (
            verdict == "unclear"
        ):  # không resume: graph vẫn dừng đúng chỗ, sẽ hỏi lại khách
            return ReplyOutcome("unclear", action, summary=request["summary"])
        values = self._resume(ctx, verdict)
        if verdict == "reject":
            return self._closed("reject", action, "declined", PROPOSAL_DECLINED)
        return self._finished("confirm", action.action_id, values, request["args"])

    def _closed(
        self, verdict: str, action: PendingAction, status: str, message: str
    ) -> ReplyOutcome:
        """Đề xuất đóng lại mà không gọi API."""
        closed = self.store.get(action.action_id)
        result = tool_result(status, message, confirmation=closed.trace_info())
        return ReplyOutcome(verdict, closed, result=result)

    def _recover(self, ctx: TurnContext) -> ReplyOutcome | None:
        """Lượt trước chết giữa execute_write: cho graph chạy nốt, chốt 2 không để ghi lần nữa."""
        config = self._config(ctx)
        if "execute_write" not in self._graph.get_state(config).next:
            return None
        values = self._graph.invoke(None, config, durability="sync")
        args = unseal(values["sealed_request"])["args"]
        return self._finished("recovered", values["action_id"], values, args)

    def _finished(
        self, verdict: str, action_id: str, values: dict[str, Any], args: dict[str, Any]
    ) -> ReplyOutcome:
        action = self.store.get(action_id)
        result = ToolResult.model_validate(unseal(values["sealed_result"]))
        result.confirmation = action.trace_info()
        return ReplyOutcome(verdict, action, result=result, args=args)

    def finished_this_turn(
        self, ctx: TurnContext, tool_name: str, args: dict[str, Any]
    ) -> ToolResult | None:
        """LLM gọi lại đúng lời ghi vừa chạy trong lượt này: trả kết quả cũ thay vì đề xuất mới."""
        values = self._graph.get_state(self._config(ctx)).values
        if not values.get("sealed_result"):
            return None
        action = self.store.get(values["action_id"])
        if (
            action is None
            or action.status != "executed"
            or action.decided_turn != ctx.turn_id
            or action.tool_name != tool_name
            or _material(unseal(values["sealed_request"])["args"]) != _material(args)
        ):
            return None
        result = ToolResult.model_validate(unseal(values["sealed_result"]))
        result.confirmation = action.trace_info()
        return result

    def history(self, workspace_id: str, conversation_id: str) -> list[PendingAction]:
        return self.store.history(workspace_id, conversation_id)


def canonical_args(model: BaseModel) -> dict[str, Any]:
    """Tham số đã chuẩn hoá (bỏ None, ngày giờ thành chuỗi) để so sánh giữa hai lượt."""
    return json.loads(model.model_dump_json(exclude_none=True))
