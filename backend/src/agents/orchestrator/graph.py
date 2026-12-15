"""BizCare main workflow (Phase 2): one LangGraph that chains the use cases into a single chat flow.

    START -> load_context -> classify (UC-01) ─┬─> uc01_reply  (blocked message / classification failed)
                                               ├─> uc02        (FAQ, pricing: knowledge base with citations)
                                               └─> uc03        (lookups, bookings via tools + UC-04 tickets)
          (customer is answering a confirmation question -> skip classify, go straight to uc03)
    -> check_review ─┬─> deliver -> END
                     └─> open_review -> await_review (interrupt: wait for staff) -> deliver -> END

- UC-06: conversation history, verified details and context compaction live in ConversationMemoryManager;
  UC-03 reads/writes it itself, the other branches write through `_remember_turn`.
- Human review step: `await_review` calls `interrupt()`. The graph stops and its state is stored in the SQLite
  checkpointer (survives server restarts). Staff review via the /api/staff/reviews API -> `decide()` sends
  `Command(resume=...)` -> the graph resumes exactly where it stopped.
- Each chat turn is its own checkpointer thread (`orchestrator/<ws>:<session>/<run_id>`), so a turn
  waiting for review does not block the customer's next messages.
"""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, TypedDict

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.errors import GraphBubbleUp
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from agents.uc01_intent_extraction.schemas import Intent
from agents.uc01_intent_extraction.workflow import UC01Workflow
from agents.uc03_agent.agent import UC03Agent
from agents.uc08_reviewer import ReviewContext, ReviewerAgent, run_review_loop
from agents.uc08_reviewer.prompt import SAFE_FALLBACK_REPLY
from memory.checkpoint import get_checkpointer
from memory.manager import ConversationMemoryManager
from memory.sanitizer import sanitize_message, sanitize_text
from memory.thread import build_thread_id
from observability.token_counter import TokenUsageCounter
from services.knowledge.citation import display_section
from services.portal_settings import public_profile
from tools.grounding import find_ungrounded_facts, grounding_evidence
from tools.workspace import WorkspaceUnavailable
from utils.text import mask_phones

from .policy import review_reason
from .review_store import (
    Review,
    ReviewStatus,
    ReviewStore,
    new_review_id,
    review_store_for,
)
from .uc02 import FaqAnswerer

logger = logging.getLogger("bizcare.orchestrator")

FAQ_INTENTS = {Intent.FAQ.value, Intent.PRICING.value}
FAST_PATH_INTENTS = frozenset(
    {
        Intent.OUT_OF_SCOPE.value,
        Intent.CHITCHAT.value,
        Intent.HUMAN_REQUEST.value,
    }
)
HISTORY_TURNS = 6

HOLDING_REPLY = (
    "Dạ em đã ghi nhận ạ. Yêu cầu này cần nhân viên của tiệm xem lại trước khi trả lời, "
    "anh/chị vui lòng chờ trong giây lát, em sẽ phản hồi ngay khi có kết quả ạ."
)
REJECTED_REPLY = (
    "Dạ nhân viên của tiệm sẽ liên hệ trực tiếp với anh/chị để hỗ trợ yêu cầu này ạ. "
    "Em cảm ơn anh/chị đã kiên nhẫn chờ."
)
# UC-03 hạ cấp khi không đọc được /meta của doanh nghiệp: khách vẫn được trả lời và để lại SĐT cho nhân viên.
WORKSPACE_UNAVAILABLE_REPLY = (
    "Dạ hiện hệ thống tra cứu thông tin của doanh nghiệp đang tạm bảo trì nên em chưa tra cứu được ngay ạ. "
    "Anh/chị vui lòng để lại số điện thoại (kèm mã đơn hoặc mã lịch hẹn nếu có) để nhân viên liên hệ hỗ trợ "
    "trực tiếp cho mình nhé ạ."
)


class TurnState(TypedDict, total=False):
    workspace_id: str
    session_id: str
    run_id: str
    message_masked: str  # chỉ bản đã che PII được lưu vào checkpoint; bản gốc nằm trong _inputs
    awaiting_confirmation: bool
    intent: dict[str, Any] | None
    uc01_reply: str | None
    handler: str  # uc01 | uc02 | uc03
    draft: str
    details: dict[str, Any]
    review_reason: str | None
    review_id: str | None
    decision: dict[str, Any] | None
    reply: str
    review_verdict: str | None
    agent_halted: bool
    send_permitted: bool


@dataclass
class TurnResult:
    reply: str
    run_id: str
    handler: str
    intent: dict[str, Any] | None
    review_status: str | None = None  # None | pending | approved | edited | rejected
    review_id: str | None = None
    tool_calls_count: int = 0
    is_resumed: bool = False


Uc03Factory = Callable[[str], UC03Agent]
TraceWriter = Callable[[str, dict[str, Any]], Any]


def default_trace_writer(workspace_id: str, record: dict[str, Any]) -> None:
    # save_run_trace che PII trước khi ghi (security.hook)
    from observability.storage import save_run_trace

    save_run_trace(workspace_id, record)


# Trace mặc định ghi ra file + che PII bằng PII-Tracer (có thể mất ~15s/lượt). Chạy trên pool
# daemon để KHÔNG nằm trên đường phản hồi của khách. Worker gọi thẳng default_trace_writer theo
# tên tại thời điểm chạy (không đóng băng tham chiếu) để monkeypatch/test vẫn thấy đúng hàm.
_trace_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="bizcare-trace")


def _default_trace_writer_name(workspace_id: str, record: dict[str, Any]) -> None:
    try:
        default_trace_writer(workspace_id, record)
    except Exception as exc:  # noqa: BLE001 - ghi trace lỗi không được làm hỏng/làm sập lượt chat
        logger.warning("Cannot write workflow trace %s: %s", record.get("run_id"), exc)


def submit_trace_write(workspace_id: str, record: dict[str, Any]) -> bool:
    """Queue the default trace write on a daemon pool; False if the pool is gone (call inline)."""
    try:
        _trace_executor.submit(_default_trace_writer_name, workspace_id, record)
        return True
    except RuntimeError:  # pool đã shutdown (interpreter đang thoát)
        return False


INTENT_TRACE_KEYS = (
    "primary_intent",
    "intents",
    "sentiment",
    "confidence",
    "route",
    "missing_fields",
    "entities",
)

# Which skill contract (skills/<name>/SKILL.md) each workflow node follows (de_tai_03 §4.4: "từng lần gọi skill").
NODE_SKILLS = {
    "classify": "intent-extraction",
    "uc02": "policy-answer",
    "uc03": "order-lookup",
    "uc08_review": "reply-review",
}
TICKET_SKILL = "ticket-triage"

# Customer-facing Vietnamese progress labels emitted over SSE as each node starts.
NODE_STATUS_LABELS: dict[str, str] = {
    "load_context": "Đang đọc ngữ cảnh hội thoại",
    "classify": "Đang phân tích yêu cầu của bạn",
    "uc01_reply": "Đang chuẩn bị phản hồi",
    "fast_reply": "Đang chuẩn bị phản hồi",
    "uc02": "Đang tra cứu tài liệu và chính sách",
    "uc03": "Đang kiểm tra thông tin trên hệ thống",
    "uc08_review": "Đang kiểm tra lại câu trả lời",
    "check_review": "Đang hoàn tất kiểm tra",
    "open_review": "Đang chuyển yêu cầu tới nhân viên duyệt",
    "deliver": "Đang gửi phản hồi",
}


def skills_used(nodes: list[dict[str, Any]], details: dict[str, Any]) -> list[dict[str, str]]:
    out = [{"skill": NODE_SKILLS[n["node"]], "node": n["node"]} for n in nodes if n.get("node") in NODE_SKILLS]
    touched_ticket = any(
        isinstance(o, dict) and isinstance(o.get("data"), dict) and "ticket" in o["data"]
        for o in details.get("tool_outputs") or []
    )
    if touched_ticket:
        out.append({"skill": TICKET_SKILL, "node": "uc03"})
    return out


def workflow_trace(
    workspace_id: str,
    session_id: str,
    run_id: str,
    message: str,
    state: dict[str, Any],
    *,
    paused: bool,
    reply: str,
    latency_ms: int,
    nodes: list[dict[str, Any]] | None = None,
    token_usage: dict[str, Any] | None = None,
    history_turns: int | None = None,
) -> dict[str, Any]:
    """One trace line for the chat turn, same format as the UC-03 trace (readable by tools/view_trace.py)."""
    details = state.get("details") or {}
    intent = dict(state.get("intent") or {})
    intent["entities"] = {k: v for k, v in (intent.get("entities") or {}).items() if v}  # bỏ trường rỗng
    record: dict[str, Any] = {
        "run_id": run_id,
        "node": "workflow",
        "workspace_id": workspace_id,
        "conversation_id": session_id,
        "timestamp": datetime.now(UTC).isoformat(),
        "total_latency_ms": latency_ms,
        "input_message": message,
        "handler": state.get("handler", ""),
        "intent": {k: intent.get(k) for k in INTENT_TRACE_KEYS if intent.get(k) not in (None, [], {})},
        "tool_calls": [],
        "tool_calls_count": int(details.get("tool_calls_count", 0)),
        "review": {
            "status": ReviewStatus.PENDING.value if paused else None,
            "review_id": state.get("review_id"),
            "reason": state.get("review_reason"),
        },
        "final_response": reply,
    }
    if nodes is not None:
        record["nodes"] = nodes
        record["skills"] = skills_used(nodes, details)
    if token_usage is not None:
        record["token_usage"] = token_usage
    if history_turns is not None:
        # UC-06: how many earlier customer messages of this conversation were loaded as context
        record["memory"] = {"history_turns": history_turns}
    if details.get("fast_path"):
        record["fast_path"] = details["fast_path"]
    if details.get("uc08_review"):
        record["uc08_review"] = details["uc08_review"]
        record["review_verdict"] = details["uc08_review"].get("final_verdict")
        record["send_permitted"] = bool(
            details["uc08_review"].get("final_verdict") == "approve" or state.get("agent_halted")
        )
    elif state.get("send_permitted") is not None:
        record["send_permitted"] = bool(state["send_permitted"])
    compaction = details.get("compaction") or {}
    if compaction.get("compacted") or compaction.get("rejected"):
        record["compaction"] = compaction  # UC-06: context compaction happened (or was rejected) this turn
    rag = details.get("rag")
    if rag:
        titles = {c.get("doc_id"): c.get("title") for c in details.get("citations") or []}
        record["retrieval"] = {
            "no_info": rag.get("no_info"),
            "reason": rag.get("reason"),
            "attempts": rag.get("attempts"),
            "flagged_injection": rag.get("flagged_injection"),
            "documents": [
                {
                    "doc_id": d.get("doc_id"),
                    "version": d.get("version"),
                    "title": titles.get(d.get("doc_id")) or d.get("section"),
                    "section": d.get("section"),
                    "score": round(float(d["dense_score"]), 3) if d.get("dense_score") is not None else d.get("score"),
                }
                for d in rag.get("retrieved") or []
            ],
            "citations": [
                {
                    "doc_id": c.get("doc_id"),
                    "title": c.get("title"),
                    "section": display_section(c.get("title") or "", c.get("section") or ""),
                    "quote": c.get("quote"),
                }
                for c in details.get("citations") or []
            ],
        }
    return record


def intent_hint(intent: dict[str, Any] | None) -> str | None:
    """Summarise the UC-01 result for the UC-03 prompt."""
    if not intent:
        return None
    entities = {k: v for k, v in (intent.get("entities") or {}).items() if v}
    parts = [
        f"primary_intent={intent.get('primary_intent')}",
        f"intents={intent.get('intents')}",
        f"sentiment={intent.get('sentiment')}",
        f"route={intent.get('route')}",
    ]
    if intent.get("missing_fields"):
        parts.append(f"missing_fields={intent['missing_fields']} (hỏi khách đúng các trường này)")
    if entities:
        parts.append(f"entities={entities}")
    return "; ".join(parts)


class BizCareOrchestrator:
    """Single entry point for every customer message (used by the chat API)."""

    def __init__(
        self,
        workspace_id: str,
        *,
        enable_reviewer: bool = True,
        reviewer: ReviewerAgent | None = None,
        uc01: UC01Workflow | None = None,
        uc03_factory: Uc03Factory | None = None,
        faq: FaqAnswerer | None = None,
        memory: ConversationMemoryManager | None = None,
        reviews: ReviewStore | None = None,
        checkpointer: BaseCheckpointSaver | None = None,
        trace_writer: TraceWriter | None = None,
    ) -> None:
        self.workspace_id = workspace_id
        self.enable_reviewer = enable_reviewer
        self.reviewer = reviewer or ReviewerAgent(workspace_id=workspace_id)
        # Mỗi lượt chat ghi một dòng trace của workflow tổng (đề §4.4): nhánh nào trả lời, kết quả UC-01,
        # nguồn RAG của UC-02, trạng thái duyệt. Lượt UC-03 còn có trace chi tiết tool của chính UC-03.
        self._trace_writer = trace_writer or default_trace_writer
        # Trace mặc định (ghi file + che PII qua PII-Tracer) chạy nền để không làm chậm phản hồi.
        # Khi test inject trace_writer thì vẫn ghi đồng bộ -> đọc traces[-1] ngay sau handle() luôn ổn định.
        self._async_trace = trace_writer is None
        self._uc01 = uc01
        self._uc03_factory = uc03_factory or (lambda ws: UC03Agent(workspace_id=ws))
        self._faq = faq
        self.memory = memory or ConversationMemoryManager(workspace_id)
        self.reviews = reviews or review_store_for(workspace_id)
        self._checkpointer = checkpointer or get_checkpointer(workspace_id)
        # Tin nhắn gốc + lịch sử của lượt đang chạy, theo run_id. Không đưa vào state của graph để
        # checkpoint không chứa PII thô (cùng nguyên tắc với memory/sanitizer).
        self._inputs: dict[str, dict[str, Any]] = {}
        # Nodes that ran in each turn (name, latency, status), written into the workflow trace (đề §4.4).
        self._node_log: dict[str, list[dict[str, Any]]] = {}
        # Optional per-run status callback (stage, label) used by SSE streaming.
        self._progress_callbacks: dict[str, Callable[[str, str], None]] = {}
        self.graph = self._build()

    # ------------------------------------------------------------------ lazy parts (cần LLM)
    @property
    def uc01(self) -> UC01Workflow:
        if self._uc01 is None:
            self._uc01 = UC01Workflow()
        return self._uc01

    @property
    def faq(self) -> FaqAnswerer:
        if self._faq is None:
            self._faq = FaqAnswerer()
        return self._faq

    # ------------------------------------------------------------------ graph
    def _timed(self, name: str, fn: Callable[[TurnState], dict[str, Any]]):
        """Wrap a node so its name, latency and outcome go into the turn's node log."""

        def run(state: TurnState) -> dict[str, Any]:
            started = time.perf_counter()
            status = "success"
            cb = self._progress_callbacks.get(state["run_id"])
            label = NODE_STATUS_LABELS.get(name)
            if cb is not None and label is not None:
                try:
                    cb(name, label)
                except Exception:  # noqa: BLE001 - progress emission must never fail a turn
                    logger.debug("Progress callback failed on node %s", name, exc_info=True)
            try:
                return fn(state)
            except GraphBubbleUp:  # interrupt(): the turn waits for staff review
                status = "paused"
                raise
            except Exception:
                status = "error"
                raise
            finally:
                self._node_log.setdefault(state["run_id"], []).append(
                    {
                        "node": name,
                        "latency_ms": round((time.perf_counter() - started) * 1000, 1),
                        "status": status,
                    }
                )

        return run

    def _build(self):
        g = StateGraph(TurnState)
        nodes: dict[str, Callable[[TurnState], dict[str, Any]]] = {
            "load_context": self._load_context,
            "classify": self._classify,
            "uc01_reply": self._uc01_reply,
            "fast_reply": self._fast_reply,
            "uc02": self._uc02,
            "uc03": self._uc03,
        }
        if self.enable_reviewer:
            nodes["uc08_review"] = self._uc08_review
        nodes.update(
            {
                "check_review": self._check_review,
                "open_review": self._open_review,
                "await_review": self._await_review,
                "deliver": self._deliver,
            }
        )
        for name, fn in nodes.items():
            g.add_node(name, self._timed(name, fn))

        g.add_edge(START, "load_context")
        g.add_conditional_edges(
            "load_context",
            lambda s: "uc03" if s.get("awaiting_confirmation") else "classify",
            {"uc03": "uc03", "classify": "classify"},
        )
        g.add_conditional_edges(
            "classify",
            self._route,
            {
                "uc01_reply": "uc01_reply",
                "fast_reply": "fast_reply",
                "uc02": "uc02",
                "uc03": "uc03",
            },
        )
        # Deterministic template replies skip both uc03 and uc08_review (already workspace-grounded).
        g.add_edge("fast_reply", "check_review")
        if self.enable_reviewer:
            for node in ("uc01_reply", "uc02", "uc03"):
                g.add_edge(node, "uc08_review")
            g.add_edge("uc08_review", "check_review")
        else:
            for node in ("uc01_reply", "uc02", "uc03"):
                g.add_edge(node, "check_review")

        g.add_conditional_edges(
            "check_review",
            lambda s: "open_review" if s.get("review_reason") else "deliver",
            {"open_review": "open_review", "deliver": "deliver"},
        )
        g.add_edge("open_review", "await_review")
        g.add_edge("await_review", "deliver")
        g.add_edge("deliver", END)
        return g.compile(checkpointer=self._checkpointer)

    def _config(self, session_id: str, run_id: str) -> dict[str, Any]:
        thread = f"orchestrator/{build_thread_id(self.workspace_id, session_id)}/{run_id}"
        return {"configurable": {"thread_id": thread}}

    # ------------------------------------------------------------------ public API
    def handle(
        self,
        message: str,
        session_id: str,
        run_id: str | None = None,
        on_status: Callable[[str, str], None] | None = None,
    ) -> TurnResult:
        run_id = run_id or f"run-{uuid.uuid4().hex[:12]}"
        started = time.perf_counter()
        config = self._config(session_id, run_id)
        is_resumed = self.memory.has_state(session_id)
        self._inputs[run_id] = {"message": message, "history": []}
        if on_status is not None:
            self._progress_callbacks[run_id] = on_status
        tokens = TokenUsageCounter()
        try:
            state: TurnState = self.graph.invoke(
                {
                    "workspace_id": self.workspace_id,
                    "session_id": session_id,
                    "run_id": run_id,
                    "message_masked": sanitize_text(message),
                },
                {**config, "callbacks": [tokens]},
                durability="sync",
            )
        finally:
            self._progress_callbacks.pop(run_id, None)
            history_turns = len(self._inputs.pop(run_id, {}).get("history") or [])
            nodes = self._node_log.pop(run_id, [])
        paused = self._is_paused(config)
        details = state.get("details") or {}
        reply = HOLDING_REPLY if paused else state.get("reply", "")
        self._write_trace(
            workflow_trace(
                self.workspace_id,
                session_id,
                run_id,
                message,
                state,
                paused=paused,
                reply=reply,
                latency_ms=round((time.perf_counter() - started) * 1000),
                nodes=nodes,
                token_usage=tokens.as_dict(),
                history_turns=history_turns,
            )
        )
        return TurnResult(
            reply=reply,
            run_id=run_id,
            handler=state.get("handler", ""),
            intent=state.get("intent"),
            review_status=ReviewStatus.PENDING.value if paused else None,
            review_id=state.get("review_id"),
            tool_calls_count=int(details.get("tool_calls_count", 0)),
            is_resumed=is_resumed,
        )

    def decide(self, review_id: str, decision: str, reply: str | None = None, note: str = "") -> Review:
        """Staff settle a pending turn: approve | edit | reject. The graph resumes from the await_review node."""
        review = self.reviews.get(review_id)
        if review is None or review.workspace_id != self.workspace_id:
            raise LookupError(f"Không có yêu cầu duyệt {review_id} trong workspace này")
        if review.status != ReviewStatus.PENDING.value:
            raise ValueError(f"Yêu cầu {review_id} đã được xử lý ({review.status})")
        if decision not in ("approve", "edit", "reject"):
            raise ValueError("decision phải là approve, edit hoặc reject")
        if decision == "edit" and not (reply or "").strip():
            raise ValueError("Sửa câu trả lời thì phải gửi kèm nội dung mới (reply)")
        config = self._config(review.session_id, review.run_id)
        if not self._is_paused(config):
            raise ValueError(f"Lượt chat của {review_id} không còn ở trạng thái chờ duyệt")
        try:
            self.graph.invoke(
                Command(
                    resume={
                        "decision": decision,
                        "reply": (reply or "").strip(),
                        "note": note,
                    }
                ),
                config,
                durability="sync",
            )
        finally:
            nodes = self._node_log.pop(review.run_id, [])
            self._inputs.pop(review.run_id, None)
        self._write_trace(
            {
                "run_id": review.run_id,
                "node": "review_decision",
                "workspace_id": self.workspace_id,
                "conversation_id": review.session_id,
                "timestamp": datetime.now(UTC).isoformat(),
                "handler": "staff_review",
                "review": {
                    "review_id": review_id,
                    "status": decision,
                    "reason": review.reason,
                },
                "nodes": nodes,
                "tool_calls": [],
                "final_response": (reply or "").strip() if decision == "edit" else None,
            }
        )
        return self.reviews.get(review_id) or review

    def _write_trace(self, record: dict[str, Any]) -> None:
        if self._async_trace:
            # Bản ghi trace bất biến sau khi dựng xong: đẩy sang pool daemon, không chặn handle().
            if submit_trace_write(self.workspace_id, record):
                return
        try:
            self._trace_writer(self.workspace_id, record)
        except Exception as exc:  # noqa: BLE001 - ghi trace lỗi không được làm hỏng lượt chat
            logger.warning("Cannot write workflow trace %s: %s", record.get("run_id"), exc)

    def take_updates(self, session_id: str) -> list[Review]:
        """Staff-approved replies that the customer's widget has not received yet."""
        return self.reviews.take_undelivered(self.workspace_id, session_id)

    def _is_paused(self, config: dict[str, Any]) -> bool:
        snapshot = self.graph.get_state(config)
        return any(task.interrupts for task in snapshot.tasks)

    # ------------------------------------------------------------------ nodes
    def _load_context(self, state: TurnState) -> dict[str, Any]:
        session = state["session_id"]
        conv = self.memory.load_state(session)
        humans = [str(m.content) for m in self.memory.load_messages(session) if isinstance(m, HumanMessage)]
        self._input(state)["history"] = humans[-HISTORY_TURNS:]
        return {
            "awaiting_confirmation": bool(conv.next_step and conv.next_step.startswith("awaiting_confirmation")),
            "intent": None,
            "uc01_reply": None,
            "decision": None,
            "review_id": None,
            "review_reason": None,
        }

    def _classify(self, state: TurnState) -> dict[str, Any]:
        inp = self._input(state)
        out = self.uc01.classify(
            inp["message"],
            self.workspace_id,
            history=inp["history"],
            conversation_id=state["session_id"],
        )
        result = out.get("result")
        if result is not None:
            result = {**result, "route": out.get("route", result.get("route"))}
        return {"intent": result, "uc01_reply": out.get("response")}

    def _can_fast_path(self, state: TurnState) -> bool:
        intent = state.get("intent") or {}
        primary = str(intent.get("primary_intent") or "")
        if primary not in FAST_PATH_INTENTS:
            return False
        intents = intent.get("intents") or []
        if len(intents) > 1:
            return False
        if str(intent.get("sentiment") or "").lower() == "angry":
            return False
        route = str(intent.get("route") or "")
        if primary == Intent.CHITCHAT.value:
            return route in ("", "answer")
        missing = intent.get("missing_fields") or []
        if route != "clarify" or "phone" not in missing:
            return False
        conv = self.memory.load_state(state["session_id"])
        if (conv.verified_info or {}).get("phone"):
            return False
        return True

    def _build_fast_reply(self, primary_intent: str) -> str:
        try:
            profile = public_profile(self.workspace_id)
        except Exception:  # noqa: BLE001 - fallback cleanly in isolated unit tests
            profile = {}
        brand = profile.get("brand_name") or self.workspace_id
        assistant = profile.get("assistant_name") or f"trợ lý AI của {brand}"
        hotline = profile.get("hotline") or ""

        if primary_intent == Intent.CHITCHAT.value:
            return (
                f"Dạ em chào anh/chị ạ! Em là {assistant}. "
                f"Anh/chị cần em hỗ trợ tra cứu thông tin, chính sách hay đặt lịch của {brand} cứ nhắn em nhé ạ."
            )
        if primary_intent == Intent.HUMAN_REQUEST.value:
            hotline_note = f" hoặc gọi hotline {hotline}" if hotline else ""
            return (
                f"Dạ vâng ạ, để nhân viên của {brand} liên hệ hỗ trợ trực tiếp, "
                f"anh/chị có thể để lại số điện thoại ngay tại đây để em tạo phiếu hỗ trợ, "
                f'hoặc bấm nút "Gặp nhân viên" ở đầu khung chat{hotline_note} ạ.'
            )
        return (
            f"Dạ em là {assistant} ạ. Yêu cầu này nằm ngoài phạm vi thông tin và dịch vụ của {brand} "
            f"nên em chưa thể hỗ trợ trực tiếp được ạ. Nếu anh/chị muốn nhân viên liên hệ trao đổi thêm, "
            f"anh/chị cho em xin số điện thoại để em tạo phiếu hỗ trợ nhé ạ."
        )

    def _route(self, state: TurnState) -> str:
        if state.get("uc01_reply"):
            return "uc01_reply"
        if self._can_fast_path(state):
            return "fast_reply"
        intent = state.get("intent") or {}
        if intent.get("primary_intent") in FAQ_INTENTS:
            return "uc02"
        return "uc03"

    def _uc01_reply(self, state: TurnState) -> dict[str, Any]:
        reply = state["uc01_reply"] or ""
        self._remember_turn(state, reply)
        return {"handler": "uc01", "draft": reply, "details": {}}

    def _fast_reply(self, state: TurnState) -> dict[str, Any]:
        primary = str((state.get("intent") or {}).get("primary_intent") or "")
        reply = self._build_fast_reply(primary)
        self._remember_turn(state, reply)
        return {
            "handler": "uc01",
            "draft": reply,
            "details": {"fast_path": {"kind": primary, "skipped": ["uc03", "uc08_review"]}},
            "send_permitted": True,
        }

    def _uc02(self, state: TurnState) -> dict[str, Any]:
        inp = self._input(state)
        ans = self.faq.answer(inp["message"], self.workspace_id, inp["history"])
        self._remember_turn(state, ans.reply)
        return {
            "handler": "uc02",
            "draft": ans.reply,
            "details": {
                "citations": ans.citations,
                "uc02_available": ans.available,
                "rag": ans.meta,
            },
        }

    def _uc03(self, state: TurnState) -> dict[str, Any]:
        try:
            agent = self._uc03_factory(self.workspace_id)
            out = agent.run(
                message=self._input(state)["message"],
                session_id=state["session_id"],
                run_id=state["run_id"],
                intent_hint=intent_hint(state.get("intent")),
                intent_result=state.get("intent"),
            )
        except WorkspaceUnavailable as exc:
            # The business's /meta is temporarily unreadable (system down, still connecting): answer politely
            # and keep the turn in memory instead of failing the request with a 500.
            logger.warning("UC-03 degraded for %s: %s", self.workspace_id, exc)
            reply = WORKSPACE_UNAVAILABLE_REPLY
            self._remember_turn(state, reply)
            return {
                "handler": "uc03",
                "draft": reply,
                "details": {
                    "tool_calls_count": 0,
                    "tool_outputs": [],
                    "workspace_unavailable": True,
                },
            }
        awaiting = bool(
            (self.memory.load_state(state["session_id"]).next_step or "").startswith("awaiting_confirmation")
        )
        return {
            "handler": "uc03",
            "draft": str(out.get("reply") or ""),
            "details": {
                "tool_calls_count": out.get("tool_calls_count", 0),
                "tool_outputs": out.get("tool_outputs") or [],
                "verified_info": out.get("verified_info") or {},
                "ungrounded_facts": out.get("ungrounded_facts") or [],
                "awaiting_confirmation": awaiting,
                "fast_path": out.get("fast_path") or {},
                "compaction": out.get("compaction") or {},
            },
        }

    def _uc08_review(self, state: TurnState) -> dict[str, Any]:
        """UC-08 Multi-Agent Reviewer node: inspects draft in read-only mode (up to 2 revision rounds)."""
        details = dict(state.get("details") or {})
        draft = state.get("draft") or ""
        if not draft:
            return {"draft": draft, "details": details}

        rag_meta = details.get("rag") or {}
        # `rag.retrieved` is deliberately text-free for the trace, so the reviewer would have no
        # evidence to ground figures in. `evidence` carries the full chunks, and the verified
        # citation quotes are source passages too, so both are safe grounding evidence.
        rag_chunks = (
            list(rag_meta.get("retrieved") or [])
            + list(rag_meta.get("evidence") or [])
            + list(details.get("citations") or [])
        )
        ctx = ReviewContext(
            workspace_id=self.workspace_id,
            session_id=state["session_id"],
            customer_message=self._input(state)["message"],
            draft=draft,
            rag_chunks=list(rag_chunks),
            tool_outputs=list(details.get("tool_outputs") or []),
            verified_info=dict(details.get("verified_info") or {}),
            no_info=bool(rag_meta.get("no_info", False)),
        )
        trace = run_review_loop(self.reviewer, ctx, max_rounds=2)
        details["uc08_review"] = trace.model_dump()

        if trace.final_verdict == "approve":
            if trace.final_reply != draft:
                self._replace_reply(state, draft, trace.final_reply)
            return {
                "draft": trace.final_reply,
                "details": details,
                "review_verdict": "approve",
                "send_permitted": True,
            }

        # EV-REVIEW-07 / Block: ngắt agent + câu an toàn mặc định đề nghị tạo ticket (BizCare §3.8.a, §3.8.c)
        halted_reply = SAFE_FALLBACK_REPLY
        self._replace_reply(state, draft, halted_reply)
        return {
            "draft": halted_reply,
            "details": details,
            "review_verdict": trace.final_verdict,
            "agent_halted": True,
            "send_permitted": True,
        }

    def _check_review(self, state: TurnState) -> dict[str, Any]:
        if state.get("agent_halted"):
            return {"review_reason": None}
        details = state.get("details") or {}
        ungrounded = details.get("ungrounded_facts") or []
        if ungrounded:
            # Re-ground the FINAL draft (after any UC-08 revision), not UC-03's pre-review facts.
            # A stale list otherwise forces a needless human review whose reason no longer matches
            # the reply the customer receives (BizCare §3.6/§3.8). Same evidence seam as the reviewer.
            rag = (details.get("rag") or {}).get("retrieved") or details.get("citations") or []
            ungrounded = find_ungrounded_facts(
                state.get("draft") or "",
                grounding_evidence(
                    self.workspace_id,
                    details.get("tool_outputs") or [],
                    rag_chunks=rag,
                    verified_info=details.get("verified_info"),
                ),
            )
        reason = review_reason(
            state.get("intent"),
            ungrounded_facts=ungrounded,
            awaiting_confirmation=bool(details.get("awaiting_confirmation")),
        )
        return {"review_reason": reason}

    def _open_review(self, state: TurnState) -> dict[str, Any]:
        intent = state.get("intent") or {}
        review = self.reviews.create(
            Review(
                review_id=new_review_id(),
                workspace_id=self.workspace_id,
                session_id=state["session_id"],
                run_id=state["run_id"],
                customer_message=mask_phones(state["message_masked"]),
                draft_reply=state["draft"],
                reason=state["review_reason"] or "",
                intent=str(intent.get("primary_intent") or ""),
            )
        )
        # Khách chưa thấy bản nháp: trong bộ nhớ hội thoại thay nó bằng câu "đang chờ nhân viên".
        self._replace_reply(state, state["draft"], HOLDING_REPLY)
        logger.info(
            "Turn %s paused for staff review %s (%s)",
            state["run_id"],
            review.review_id,
            review.reason,
        )
        return {"review_id": review.review_id}

    def _await_review(self, state: TurnState) -> dict[str, Any]:
        # Điểm dừng. Khi resume LangGraph chạy lại node từ đầu, nên trước interrupt không làm gì khác.
        decision = interrupt(
            {
                "review_id": state["review_id"],
                "reason": state["review_reason"],
                "draft": state["draft"],
            }
        )
        return {"decision": decision}

    def _deliver(self, state: TurnState) -> dict[str, Any]:
        details = state.get("details") or {}
        # BizCare §4.3: send_message chỉ thực thi khi reviewer cho phép (verdict == approve hoặc halted fallback)
        if self.enable_reviewer and details.get("uc08_review"):
            rev = details["uc08_review"]
            final_verdict = rev.get("final_verdict")
            if final_verdict != "approve" and not state.get("agent_halted"):
                safe_reply = SAFE_FALLBACK_REPLY
                self._replace_reply(state, state.get("draft", ""), safe_reply)
                return {"reply": safe_reply}

        decision = state.get("decision")
        if not decision:
            return {"reply": state.get("draft", "")}
        choice = decision.get("decision")
        staff_text = decision.get("reply") or ""
        if choice == "approve":
            status, final = ReviewStatus.APPROVED, state["draft"]
        elif choice == "edit":
            status, final = ReviewStatus.EDITED, staff_text
        else:
            status, final = ReviewStatus.REJECTED, staff_text or REJECTED_REPLY
        self.reviews.decide(state["review_id"], status, final, decision.get("note", ""))
        self._replace_reply(state, HOLDING_REPLY, final)
        return {"reply": final}

    def _input(self, state: TurnState) -> dict[str, Any]:
        return self._inputs.setdefault(state["run_id"], {"message": state.get("message_masked", ""), "history": []})

    # ------------------------------------------------------------------ memory helpers (UC-06)
    def _remember_turn(self, state: TurnState, reply: str) -> None:
        """Branches that skip UC-03 must still go into conversation memory so the next turn has context."""
        session = state["session_id"]
        conv = self.memory.load_state(session)
        messages = self.memory.load_messages(session)
        intent = state.get("intent") or {}
        if intent.get("primary_intent"):
            conv.primary_intent = str(intent["primary_intent"])
        conv.turn_count += 1
        self.memory.save_state(
            conversation_id=session,
            state=conv,
            messages=[
                *messages,
                # Raw message: ConversationMemoryManager sanitizes (phone/CCCD/card/OTP) before the
                # checkpoint is written, exactly as before — masking happens once, at persist time.
                HumanMessage(content=self._input(state)["message"]),
                AIMessage(content=reply),
            ],
            run_id=state["run_id"],
        )

    def _replace_reply(self, state: TurnState, old: str, new: str) -> None:
        session = state["session_id"]
        messages: list[BaseMessage] = self.memory.load_messages(session)
        candidates = {old, str(sanitize_message(AIMessage(content=old)).content)}
        for i in range(len(messages) - 1, -1, -1):
            m = messages[i]
            if isinstance(m, AIMessage) and not m.tool_calls and str(m.content) in candidates:
                messages[i] = AIMessage(content=new)
                break
        else:
            messages.append(AIMessage(content=new))
        self.memory.save_state(
            conversation_id=session,
            state=self.memory.load_state(session),
            messages=messages,
            run_id=state["run_id"],
        )
