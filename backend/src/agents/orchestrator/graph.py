"""BizCare main workflow (Phase 2): one LangGraph that chains the use cases into a single chat flow.

    START -> load_context -> classify (UC-01) ─┬─> uc01_reply   (blocked message / classification failed)
                                               ├─> fast_reply   (single-intent chitchat / clarify-phone handoff /
                                               │                 requests the business does not offer + ticket offer)
                                               ├─> uc02         (FAQ, pricing: knowledge base with citations)
                                               ├─> uc03         (lookups, bookings, product catalog via tools
                                               │                 + UC-04 tickets)
                                               └─> multi_intent (2+ intent groups, processed sequentially)
          (customer is answering a confirmation question -> skip classify, go straight to uc03;
           a phone number right after a ticket offer -> classify, then uc03 opens the ticket)
    -> uc08_review -> check_review ─┬─> deliver -> END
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

import asyncio
import logging
import os
import threading
import time
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal, Optional, TypedDict

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.errors import GraphBubbleUp
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from langgraph.utils.runnable import RunnableCallable

from agents.uc01_intent_extraction.classifier import IntentClassifier
from agents.uc01_intent_extraction.schemas import Intent
from agents.uc01_intent_extraction.tenant import ProfileLoader, load_profile
from agents.uc01_intent_extraction.tools import BusinessLookup
from agents.uc01_intent_extraction.workflow import TicketCreator, UC01Workflow, default_ticket_creator
from agents.uc03_agent.agent import UC03Agent
from agents.uc08_reviewer import (
    CoordinationTrace,
    ReviewContext,
    ReviewerAgent,
    extract_brand_voice_rules,
    make_reviewer_llm,
    run_review_loop,
    validate_revision_integrity,
)
from agents.uc08_reviewer.prompt import SAFE_FALLBACK_REPLY
from core.async_utils import acall_maybe_async
from core.config import ConfigError, contact_phrase, load_agent_config
from core.logging import langfuse_trace_id_var, trace_id_var, workspace_id_var
from memory.checkpoint import get_checkpointer
from memory.manager import ConversationMemoryManager
from memory.sanitizer import sanitize_message, sanitize_text
from memory.thread import build_thread_id
from observability.langfuse_client import (
    langfuse_observation,
    update_langfuse_observation,
    update_langfuse_trace,
)
from observability.middleware import create_traced_config, propagate_config, supports_kwarg
from observability.status import TraceStatus
from observability.token_counter import TokenUsageCounter
from observability.trace_writer import submit_trace_task
from observability.tracer import sanitize_trace_payload
from security.constants import REDACTED_PHONE
from security.pii_mask import mask_payload_local
from services.knowledge.citation import display_section
from services.portal_settings import public_profile
from tools.confirmation import (
    CONFIRMATION_ACTION_LABELS,
    PendingWrite,
    TurnContext,
    classify_confirmation,
    confirmation_question,
)
from tools.grounding import find_ungrounded_facts, grounding_evidence
from tools.workspace import WorkspaceUnavailable
from utils.text import fold, mask_phones

from .policy import review_reason
from .review_store import (
    Review,
    ReviewStatus,
    ReviewStore,
    new_review_id,
    review_store_for,
)
from .trace_steps import route_reason, step_summary
from .uc02 import FaqAnswer, FaqAnswerer

logger = logging.getLogger(__name__)

_TRUE_ENV_VALUES = frozenset({"1", "true", "yes", "on"})


def _llm_reviewer_enabled() -> bool:
    """Whether UC-08 adds an LLM pass; deterministic checks always run either way."""
    return os.getenv("UC08_LLM_REVIEW", "").strip().lower() in _TRUE_ENV_VALUES


def build_reviewer(
    workspace_id: str,
    *,
    llm: Any = None,
    enable_llm_review: bool | None = None,
) -> ReviewerAgent:
    """Build a ReviewerAgent using the production default (deterministic unless UC08_LLM_REVIEW=true).

    Callers (such as eval suites) may pass a pre-built ``llm`` (e.g. a metered eval model) which is
    attached only when LLM review is enabled, or override the env flag via ``enable_llm_review``.
    """
    use_llm = _llm_reviewer_enabled() if enable_llm_review is None else enable_llm_review
    resolved_llm = (llm if llm is not None else make_reviewer_llm()) if use_llm else None
    return ReviewerAgent(workspace_id=workspace_id, llm=resolved_llm)


def build_uc01_workflow(
    *,
    classifier: IntentClassifier | None = None,
    lookup: BusinessLookup | None = None,
    profile_loader: ProfileLoader | None = None,
    ticket_creator: TicketCreator | None = None,
    max_repairs: int | None = None,
) -> UC01Workflow:
    """Build UC01Workflow with production defaults (including tenant profile_loader)."""
    return UC01Workflow(
        classifier=classifier,
        lookup=lookup,
        profile_loader=load_profile if profile_loader is None else profile_loader,
        ticket_creator=default_ticket_creator if ticket_creator is None else ticket_creator,
        max_repairs=max_repairs,
    )


FAQ_INTENTS = {Intent.FAQ.value, Intent.PRICING.value, Intent.PRODUCT_CATALOG.value}
FAST_PATH_INTENTS = frozenset(
    {
        Intent.OUT_OF_SCOPE.value,
        Intent.CHITCHAT.value,
        Intent.HUMAN_REQUEST.value,
    }
)
GROUP_UC02 = "uc02"
GROUP_UC03 = "uc03"
GROUP_CHITCHAT = "chitchat"
# A price question next to another request: when the catalog tools find nothing, the knowledge base answers that part.
CATALOG_HINT = (
    "phần hỏi giá / sản phẩm chỉ trả lời theo kết quả tool danh mục hoặc tồn kho; "
    "tool không có kết quả thì bỏ qua phần đó (nhánh kho tri thức sẽ trả lời)"
)
_VERIFIED_TO_ENTITY = {
    "phone": "phone",
    "order_code": "order_id",
    "booking_code": "booking_id",
}
_INTENT_VI: dict[str, str] = {
    Intent.ORDER_STATUS.value: "tra cứu đơn",
    Intent.ORDER_CREATE.value: "đặt đơn hàng",
    Intent.BOOKING.value: "đặt lịch",
    Intent.RESCHEDULE_CANCEL.value: "đổi/hủy lịch",
    Intent.REFUND_RETURN.value: "hoàn tiền/đổi trả",
    Intent.COMPLAINT.value: "ghi nhận phản ánh",
    Intent.OUT_OF_SCOPE.value: "ghi nhận yêu cầu",
    Intent.DISCOUNT_REQUEST.value: "ưu đãi",
    Intent.HUMAN_REQUEST.value: "chuyển nhân viên hỗ trợ",
}
_FALLBACK_FIELD_LABELS: dict[str, str] = {
    "order_id": "mã đơn",
    "booking_id": "mã lịch hẹn",
    "phone": "số điện thoại đã dùng khi đặt (10 số)",
    "date_time": "ngày giờ bạn muốn",
    "branch": "chi nhánh",
    "email": "địa chỉ email",
    "product": "sản phẩm/dịch vụ",
    "size": "kích cỡ",
}
# #90: requests this chat cannot run, as marked by the UC-01 router. The business does not offer it (absent from
# /meta) -> say so and offer a ticket; /meta unreadable this turn -> "system under maintenance".
UNSUPPORTED = "unsupported_by_tenant"
META_DOWN = "workspace_unavailable"
SKIPPED_REASONS = frozenset({UNSUPPORTED, META_DOWN})
# Customer-facing names of the generic tool groups a business may leave out of /meta.
_UNSUPPORTED_VI: dict[str, str] = {
    Intent.ORDER_STATUS.value: "tra cứu đơn hàng",
    Intent.ORDER_CREATE.value: "đặt đơn hàng",
    Intent.BOOKING.value: "đặt lịch hẹn",
    Intent.RESCHEDULE_CANCEL.value: "đổi / huỷ lịch hẹn",
}
# conv.next_step after such a reply asked for a phone number. It lasts one turn: the customer's next message with a
# phone goes to UC-03, which opens a ticket (UC-04) instead of refusing again.
TICKET_OFFER = "awaiting_ticket_phone:"
TICKET_OFFER_HINT = (
    "lượt trước em đã báo khách yêu cầu {what} chưa xử lý tự động được qua chat và xin SĐT để tạo phiếu hỗ trợ. "
    "Khách vừa gửi SĐT: gọi create_ticket (tóm tắt khách cần gì) rồi báo mã ticket; không từ chối lại"
)
# When UC-03 runs anyway for the message's other requests, the fixed reply for these goes right after its answer.
SKIPPED_HINT = (
    "yêu cầu {what}: chat chưa xử lý được, hệ thống tự trả lời phần này ngay sau câu của em; em KHÔNG nhắc tới và "
    "không hứa xử lý phần này"
)
# Words of the fixed replies (folded): when UC-03 said it anyway, the fixed paragraph is not repeated.
_SKIPPED_MARKERS = {UNSUPPORTED: "chua ho tro", META_DOWN: "bao tri"}
HISTORY_TURNS = 6

HOLDING_REPLY = (
    "Dạ em đã ghi nhận ạ. Yêu cầu này cần nhân viên của tiệm xem lại trước khi trả lời, "
    "anh/chị vui lòng chờ trong giây lát, em sẽ phản hồi ngay khi có kết quả ạ."
)
PENDING_CONFIRMATION_DISARMED_NOTICE = (
    "Lưu ý: yêu cầu đặt đơn/đặt lịch đang chờ xác nhận trước đó đã được tạm dừng và CHƯA được gửi đi. "
    "Sau khi thắc mắc này được giải đáp, anh/chị có thể yêu cầu và xác nhận lại giúp em ạ."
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
    plan: list[dict[str, Any]]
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
    ticket_offer: str | None  # intents of last turn's ticket offer (TICKET_OFFER), e.g. "order_status"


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
    citations: list[dict[str, Any]] = field(default_factory=list)
    awaiting_confirmation: bool = False
    confirmation_actions: list[str] = field(default_factory=list)


Uc03Factory = Callable[[str], UC03Agent]
TraceWriter = Callable[[str, dict[str, Any]], Any]


def default_trace_writer(workspace_id: str, record: dict[str, Any]) -> None:
    # save_run_trace che PII trước khi ghi (security.hook)
    from observability.storage import save_run_trace

    save_run_trace(workspace_id, record)


def _default_trace_writer_name(workspace_id: str, record: dict[str, Any]) -> None:
    try:
        default_trace_writer(workspace_id, record)
    except Exception as exc:  # ghi trace lỗi không được làm hỏng/làm sập lượt chat
        logger.warning("Cannot write workflow trace %s: %s", record.get("run_id"), exc, exc_info=True)


def submit_trace_write(workspace_id: str, record: dict[str, Any]) -> bool:
    """Queue the default trace write on the managed trace writer; False if unavailable (call inline)."""
    return submit_trace_task(_default_trace_writer_name, workspace_id, record)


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
    "multi_intent": "Đang xử lý lần lượt các yêu cầu của bạn",
    "uc08_review": "Đang kiểm tra lại câu trả lời",
    "check_review": "Đang hoàn tất kiểm tra",
    "open_review": "Đang chuyển yêu cầu tới nhân viên duyệt",
    "deliver": "Đang gửi phản hồi",
}


def skills_used(nodes: list[dict[str, Any]], details: dict[str, Any]) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    for n in nodes:
        node_name = n.get("node")
        if node_name in NODE_SKILLS:
            out.append({"skill": NODE_SKILLS[node_name], "node": node_name})
        elif node_name == "multi_intent":
            for group in details.get("groups_executed") or []:
                if group in NODE_SKILLS:
                    out.append({"skill": NODE_SKILLS[group], "node": group})
    if details.get("catalog_fallback") and not any(s["node"] == "uc02" for s in out):
        out.append({"skill": NODE_SKILLS["uc02"], "node": "uc02"})  # the knowledge base answered inside the uc03 node
    touched_ticket = any(
        isinstance(o, dict) and isinstance(o.get("data"), dict) and "ticket" in o["data"]
        for o in details.get("tool_outputs") or []
    )
    if touched_ticket:
        out.append({"skill": TICKET_SKILL, "node": "uc03"})
    return out


def _summarize_uc01_output(out: Mapping[str, Any]) -> dict[str, Any]:
    """Extract compact, JSON-serializable guardrail and fallback summary fields from UC-01 output."""
    trace = [e for e in (out.get("trace") or []) if isinstance(e, Mapping)]
    profile = out.get("profile")
    meta_fallback = bool(getattr(profile, "meta_unavailable", False)) or any(
        e.get("node") == "prepare_fallback" for e in trace
    )
    prepare_error = any(e.get("node") == "prepare_error" for e in trace)
    guard_flagged = bool(out.get("guard_flagged")) or any(
        e.get("node") == "guard" and bool(e.get("injection")) for e in trace
    )
    cross_workspace_name = out.get("cross_workspace_name")
    if not cross_workspace_name:
        for e in trace:
            if e.get("node") == "guard" and e.get("cross_workspace"):
                cross_workspace_name = e.get("cross_workspace")
                break

    last_error = str(out.get("last_error") or "")
    decline_reason: str | None = None
    if (
        cross_workspace_name
        or last_error == "__cross_workspace__"
        or any(e.get("node") == "route" and e.get("next") == "cross_workspace_no_info" for e in trace)
    ):
        decline_reason = "cross_workspace_no_info"
    elif last_error == "__empty__" or any(e.get("node") == "route" and e.get("next") == "decline" for e in trace):
        decline_reason = "decline"
    blocked = decline_reason is not None

    classification_failed = any(e.get("node") == "classification_failed" for e in trace)
    invalid_fields = [str(f) for f in (out.get("invalid_fields") or [])]
    dropped_fields = [str(f) for f in (out.get("dropped_fields") or [])]
    attempts = out.get("attempts")
    if isinstance(attempts, int) and attempts > 0:
        repair_rounds = max(attempts - 1, 0)
    else:
        repair_rounds = sum(1 for e in trace if e.get("node") == "classify_error")

    summary: dict[str, Any] = {
        "blocked": blocked,
        "guard_flagged": guard_flagged,
        "meta_fallback": meta_fallback,
        "repair_rounds": repair_rounds,
    }
    if decline_reason is not None:
        summary["decline_reason"] = decline_reason
    if cross_workspace_name:
        summary["cross_workspace_name"] = str(cross_workspace_name)
    if prepare_error:
        summary["prepare_error"] = True
    if classification_failed:
        summary["classification_failed"] = True
    if invalid_fields:
        summary["invalid_fields"] = invalid_fields
    if dropped_fields:
        summary["dropped_fields"] = dropped_fields
    return summary


def _workflow_status_and_error(
    state: Mapping[str, Any],
    details: dict[str, Any],
    intent: dict[str, Any],
    nodes: list[dict[str, Any]] | None,
    *,
    paused: bool,
    error: str | None = None,
) -> tuple[TraceStatus, str | None]:
    """Derive explicit workflow trace status and error message using the shared TraceStatus enum."""
    error_msg: str | None = error or state.get("error") or details.get("error")
    node_errors = [
        str(n.get("error") or f"node_error:{n.get('node')}")
        for n in (nodes or [])
        if isinstance(n, dict) and (n.get("status") == TraceStatus.ERROR.value or n.get("error"))
    ]
    if not error_msg and node_errors:
        error_msg = node_errors[0]

    rag = details.get("rag") or {}
    rag_reason = rag.get("reason")
    if not error_msg and rag_reason == "llm_error":
        error_msg = "retrieval:llm_error"
    elif not error_msg and rag_reason == "agent_error":
        rag_err = rag.get("error")
        error_msg = f"retrieval:agent_error:{rag_err}" if rag_err else "retrieval:agent_error"

    tool_outputs = details.get("tool_outputs") or []
    has_api_unavailable = any(isinstance(o, dict) and o.get("status") == "api_unavailable" for o in tool_outputs)
    if not error_msg and has_api_unavailable:
        error_msg = "tool:api_unavailable"

    if error_msg:
        return TraceStatus.ERROR, str(error_msg)

    raw_uc01 = details.get("uc01")
    uc01: Mapping[str, Any] = raw_uc01 if isinstance(raw_uc01, Mapping) else {}
    uc08 = details.get("uc08_review") or {}
    if (
        details.get("ungrounded_facts")
        or state.get("agent_halted")
        or uc08.get("final_verdict") not in (None, "approve")
        or bool(uc01.get("blocked"))
    ):
        return TraceStatus.FLAGGED, None

    money_guard = details.get("money_guard")
    has_money_guard = isinstance(money_guard, dict) and bool(money_guard.get("reply_replaced"))
    compaction = details.get("compaction")
    has_compaction_rejected = isinstance(compaction, dict) and bool(compaction.get("rejected"))
    classify_ran = any(isinstance(n, dict) and n.get("node") == "classify" for n in (nodes or []))
    missing_intent = (classify_ran or bool(state.get("handler"))) and not intent.get("primary_intent")
    if (
        details.get("workspace_unavailable")
        or bool(uc01.get("meta_fallback"))
        or has_money_guard
        or missing_intent
        or has_compaction_rejected
    ):
        return TraceStatus.DEGRADED, None

    if paused:
        return TraceStatus.PENDING_REVIEW, None

    return TraceStatus.SUCCESS, None


def _trace_status_to_langfuse_level(status: TraceStatus) -> Literal["ERROR", "WARNING"] | None:
    """Map canonical TraceStatus values to Langfuse observation severity levels."""
    if status == TraceStatus.ERROR:
        return "ERROR"
    if status in (TraceStatus.FLAGGED, TraceStatus.DEGRADED):
        return "WARNING"
    return None


def review_decision_trace(
    workspace_id: str,
    session_id: str,
    run_id: str,
    review_id: str,
    decision: str,
    review_reason: str | None,
    *,
    final_response: str,
    latency_ms: int,
    nodes: list[dict[str, Any]] | None = None,
    routing: list[dict[str, Any]] | None = None,
    token_usage: dict[str, Any] | None = None,
    error: str | None = None,
) -> dict[str, Any]:
    """One trace line for a staff review decision/resume with canonical status, error, and latency."""
    node_errors = [
        str(n.get("error") or f"node_error:{n.get('node')}")
        for n in (nodes or [])
        if isinstance(n, dict) and (n.get("status") == TraceStatus.ERROR.value or n.get("error"))
    ]
    trace_error: str | None = error or (node_errors[0] if node_errors else None)
    trace_status = TraceStatus.ERROR if trace_error else TraceStatus.SUCCESS
    record: dict[str, Any] = {
        "run_id": run_id,
        "node": "review_decision",
        "workspace_id": workspace_id,
        "conversation_id": session_id,
        "timestamp": datetime.now(UTC).isoformat(),
        "status": trace_status.value,
        "error": trace_error,
        "total_latency_ms": latency_ms,
        "handler": "staff_review",
        "review": {
            "review_id": review_id,
            "status": decision,
            "reason": review_reason,
        },
        "nodes": nodes if nodes is not None else [],
        "tool_calls": [],
        "final_response": final_response,
    }
    if routing:
        record["routing"] = routing
    if token_usage is not None:
        record["token_usage"] = token_usage
    return record


def workflow_trace(
    workspace_id: str,
    session_id: str,
    run_id: str,
    message: str,
    state: Mapping[str, Any],
    *,
    paused: bool,
    reply: str,
    latency_ms: int,
    nodes: list[dict[str, Any]] | None = None,
    token_usage: dict[str, Any] | None = None,
    history_turns: int | None = None,
    routing: list[dict[str, Any]] | None = None,
    uc01_trace: list[dict[str, Any]] | None = None,
    error: str | None = None,
) -> dict[str, Any]:
    """One trace line for the chat turn, same format as the UC-03 trace (readable by tools/view_trace.py)."""
    details = state.get("details") or {}
    intent = dict(state.get("intent") or {})
    intent["entities"] = {k: v for k, v in (intent.get("entities") or {}).items() if v}  # bỏ trường rỗng
    trace_status, trace_error = _workflow_status_and_error(
        state,
        details,
        intent,
        nodes,
        paused=paused,
        error=error,
    )
    record: dict[str, Any] = {
        "run_id": run_id,
        "node": "workflow",
        "workspace_id": workspace_id,
        "conversation_id": session_id,
        "timestamp": datetime.now(UTC).isoformat(),
        "status": trace_status.value,
        "error": trace_error,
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
    if routing:
        record["routing"] = routing  # which branch the graph took at each fork, and why
    if uc01_trace:
        record["uc01_trace"] = sanitize_trace_payload(uc01_trace, workspace_id=workspace_id)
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
    if details.get("unsupported"):
        record["unsupported"] = details["unsupported"]
    if details.get("uc08_review"):
        record["uc08_review"] = details["uc08_review"]
        record["review_verdict"] = details["uc08_review"].get("final_verdict")
        if state.get("send_permitted") is not None:
            record["send_permitted"] = bool(state["send_permitted"])
        else:
            record["send_permitted"] = bool(
                details["uc08_review"].get("final_verdict") == "approve" or state.get("agent_halted")
            )
        if details.get("human_review_escalation"):
            record["human_review_escalation"] = True
            if details.get("uc08_escalation_reason"):
                record["uc08_escalation_reason"] = details["uc08_escalation_reason"]
    elif state.get("send_permitted") is not None:
        record["send_permitted"] = bool(state["send_permitted"])
    compaction = details.get("compaction") or {}
    if compaction.get("compacted") or compaction.get("rejected"):
        record["compaction"] = compaction  # UC-06: context compaction happened (or was rejected) this turn
    rag = details.get("rag")
    if rag:
        titles = {c.get("doc_id"): c.get("title") for c in details.get("citations") or []}
        record["retrieval"] = {
            "query": rag.get("query"),
            "no_info": rag.get("no_info"),
            "reason": rag.get("reason"),
            "attempts": rag.get("attempts"),
            "flagged_injection": rag.get("flagged_injection"),
            **_present(
                error=rag.get("error"),
                queries=rag.get("queries"),
                retrieval_rounds=rag.get("retrieval_rounds"),
                reads=rag.get("reads"),
                read_chunks_used=rag.get("read_chunks_used"),
                list_documents_calls=rag.get("list_documents_calls"),
            ),
            "documents": [
                {
                    "doc_id": d.get("doc_id"),
                    "version": d.get("version"),
                    "title": titles.get(d.get("doc_id")) or d.get("title") or d.get("section"),
                    "section": d.get("section"),
                    "score": round(float(d["dense_score"]), 3) if d.get("dense_score") is not None else d.get("score"),
                    **_present(
                        dense_score=_round(d.get("dense_score")),
                        sparse_score=_round(d.get("sparse_score")),
                        fused_rank=d.get("fused_rank"),
                        chunk_index=d.get("chunk_index"),
                        source_url=d.get("source_url"),
                        show_quote=d.get("show_quote"),
                    ),
                }
                for d in rag.get("retrieved") or []
            ],
            "citations": [
                {
                    "doc_id": c.get("doc_id"),
                    "title": c.get("title"),
                    "section": display_section(c.get("title") or "", c.get("section") or ""),
                    "quote": c.get("quote"),
                    **_present(source_url=c.get("source_url"), show_quote=c.get("show_quote")),
                }
                for c in details.get("citations") or []
            ],
        }
    return record


def _present(**fields: Any) -> dict[str, Any]:
    """Optional trace fields: only those that have a value, so old-format readers see no new null keys."""
    return {k: v for k, v in fields.items() if v is not None}


def _round(value: Any) -> float | None:
    return round(float(value), 3) if isinstance(value, int | float) else None


def intent_hint(intent: dict[str, Any] | None, *, verified: set[str] | None = None) -> str | None:
    """Summarise the UC-01 result for the UC-03 prompt, dropping fields already verified in memory."""
    if not intent:
        return None
    entities = {k: v for k, v in (intent.get("entities") or {}).items() if v}
    raw_missing = list(intent.get("missing_fields") or [])
    missing = [f for f in raw_missing if f not in (verified or ())]
    route = intent.get("route")
    if route == "clarify" and raw_missing and not missing:
        route = "action"
    parts = [
        f"primary_intent={intent.get('primary_intent')}",
        f"intents={intent.get('intents')}",
        f"sentiment={intent.get('sentiment')}",
        f"route={route}",
    ]
    if missing:
        parts.append(f"missing_fields={missing} (hỏi khách đúng các trường này)")
    if entities:
        parts.append(f"entities={entities}")
    return "; ".join(parts)


def _intent_names(intent: dict[str, Any] | None) -> set[str]:
    if not intent:
        return set()
    return ({str(i) for i in intent.get("intents") or []} | {str(intent.get("primary_intent") or "")}) - {""}


def catalog_intents(intent: dict[str, Any] | None, profile: Any) -> frozenset[str]:
    """Intents that the business's own catalog API (`list_products` / `check_stock`) answers instead of RAG.

    - `product_catalog` ALWAYS routes to UC-03 when the business declares `product` or `stock` in /meta,
      even without a specific `entities.product` (e.g. "có mẫu hoa nào dưới 500k không?", "tiệm bán những gì?").
      When the business has neither `product` nor `stock`, `product_catalog` stays on UC-02 (KB).
    - Legacy fallback: a pure `pricing` or pure `faq` intent that names `entities.product` also routes to UC-03
      when the business declares `product` or `stock`.
    """
    if not intent:
        return frozenset()
    if not (getattr(profile, "has_product", False) or getattr(profile, "has_stock", False)):
        return frozenset()
    intents = _intent_names(intent)
    out: set[str] = set()
    if Intent.PRODUCT_CATALOG.value in intents:
        out.add(Intent.PRODUCT_CATALOG.value)
    if (intent.get("entities") or {}).get("product"):
        kb = intents & {Intent.FAQ.value, Intent.PRICING.value}
        if kb == {Intent.PRICING.value}:
            out.update(kb)
        elif kb == {Intent.FAQ.value} and intents <= {
            Intent.FAQ.value,
            Intent.CHITCHAT.value,
            Intent.PRODUCT_CATALOG.value,
        }:
            out.update(kb)
    return frozenset(out)


def _only_catalog(intent: dict[str, Any] | None, catalog: frozenset[str]) -> bool:
    """The catalog question is the whole message (greetings aside): a knowledge-base answer can replace UC-03's."""
    rest = _intent_names(intent) - {Intent.CHITCHAT.value}
    return bool(catalog) and rest <= catalog


def _found_items(outputs: list[Any] | None) -> bool:
    """Whether a catalog / stock tool of this turn returned at least one item."""
    return any(
        isinstance(o, dict) and isinstance(o.get("data"), dict) and o["data"].get("items") for o in outputs or []
    )


def _skipped_steps(plan: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """Plan steps this chat cannot run (UNSUPPORTED / META_DOWN)."""
    return [s for s in plan or [] if s.get("reason") in SKIPPED_REASONS]


def _only_skipped(plan: list[dict[str, Any]] | None) -> bool:
    """Every request of the message (greetings aside) is one this chat cannot run."""
    steps = [s for s in plan or [] if s.get("intent") != Intent.CHITCHAT.value]
    return bool(steps) and all(s.get("reason") in SKIPPED_REASONS for s in steps)


def _offer_value(steps: list[dict[str, Any]]) -> str:
    """The skipped intents, deduplicated, as stored after TICKET_OFFER."""
    return ",".join(dict.fromkeys(str(s.get("intent") or "") for s in steps))


def _request_names(intents: list[str]) -> str:
    """["order_status", "booking"] -> "tra cứu đơn hàng và đặt lịch hẹn"."""
    names = dict.fromkeys(_UNSUPPORTED_VI.get(i) or _INTENT_VI.get(i, i) for i in intents if i)
    return " và ".join(names)


def _step_group(step: dict[str, Any], catalog: frozenset[str] = frozenset()) -> str:
    """Map one UC-01 plan step into one of the three orchestrator execution groups."""
    intent_name = str(step.get("intent") or "")
    if intent_name in FAQ_INTENTS and intent_name not in catalog:
        return GROUP_UC02
    if intent_name == Intent.CHITCHAT.value:
        return GROUP_CHITCHAT
    return GROUP_UC03


def _group_plan(
    plan: list[dict[str, Any]], catalog: frozenset[str] = frozenset()
) -> list[tuple[str, list[dict[str, Any]]]]:
    """Group plan steps by branch while preserving first-appearance (primary-first) order."""
    grouped: dict[str, list[dict[str, Any]]] = {}
    for step in plan:
        grouped.setdefault(_step_group(step, catalog), []).append(step)
    return list(grouped.items())


def _verified_entities(verified_info: dict[str, Any] | None) -> set[str]:
    if not verified_info:
        return set()
    return {entity for key, entity in _VERIFIED_TO_ENTITY.items() if verified_info.get(key)}


def _sanitize_verified_info_for_details(verified_info: dict[str, Any] | None) -> dict[str, Any]:
    """Redact raw phone fields before storing verified_info in orchestrator node output details."""
    if not isinstance(verified_info, dict) or not verified_info:
        return {}
    sanitized: dict[str, Any] = {}
    for key, value in verified_info.items():
        key_lower = str(key).lower().strip()
        if "phone" in key_lower and key_lower != "phone_masked":
            sanitized[key] = REDACTED_PHONE
        else:
            sanitized[key] = value
    return sanitized


def _effective_missing(step: dict[str, Any], verified: set[str]) -> list[str]:
    return [f for f in (step.get("missing_fields") or []) if f not in verified]


def _clarify_question(
    step: dict[str, Any],
    missing: list[str],
    *,
    profile: Any = None,
    invalid_fields: list[str] | None = None,
) -> str:
    """Build exactly one clarification question for the first missing step."""
    intent_name = str(step.get("intent") or "")
    what = _INTENT_VI.get(intent_name, "yêu cầu của anh/chị")
    labels = [
        profile.field_label(f)
        if profile is not None and hasattr(profile, "field_label")
        else _FALLBACK_FIELD_LABELS.get(f, f)
        for f in missing
    ]
    fields_text = " và ".join(labels)
    bad = [f for f in missing if f in (invalid_fields or ())]
    note = " (thông tin trước đó chưa đúng định dạng)" if bad else ""
    return f"Để {what}, anh/chị vui lòng cho em {fields_text}{note} nhé?"


def _scoped_uc03_intent(
    base_intent: dict[str, Any],
    uc03_steps: list[dict[str, Any]],
    *,
    first_blocked: tuple[dict[str, Any], list[str]] | None,
) -> dict[str, Any]:
    """Scope the UC-01 intent ticket to only the UC-03 steps handled in this group call."""
    uc03_intents = [str(s.get("intent") or "") for s in uc03_steps if s.get("intent")]
    if not uc03_intents:
        return dict(base_intent)
    first_step = uc03_steps[0]
    first_missing = list(first_blocked[1]) if first_blocked is not None and first_blocked[0] is first_step else []
    route = "clarify" if first_missing else str(first_step.get("route") or base_intent.get("route") or "")
    return {
        **base_intent,
        "intents": uc03_intents,
        "primary_intent": uc03_intents[0],
        "missing_fields": first_missing,
        "route": route,
    }


def _multi_uc03_hint(
    scoped_intent: dict[str, Any],
    *,
    has_uc02: bool,
    has_ready: bool,
    blocked_step: tuple[dict[str, Any], list[str]] | None,
    catalog: bool = False,
) -> str | None:
    """Build a scoped UC-03 hint for multi-intent turns."""
    base = intent_hint(scoped_intent)
    extra: list[str] = []
    if has_uc02:
        extra.append(
            "chỉ xử lý các ý nghiệp vụ trên; KHÔNG trả lời phần hỏi FAQ/giá (nhánh kho tri thức sẽ trả lời riêng)"
        )
    if catalog:
        extra.append(CATALOG_HINT)
    if blocked_step is not None and has_ready:
        step, missing = blocked_step
        if not scoped_intent.get("missing_fields"):
            extra.append(f"bước '{step.get('intent')}' còn thiếu {missing} (chỉ hỏi đúng 1 câu xin các trường này)")
        else:
            extra.append("vẫn xử lý bước đủ thông tin và chỉ hỏi đúng 1 câu cho bước thiếu đầu tiên")
    if not extra:
        return base
    return "; ".join([p for p in (base, *extra) if p])


def _rag_evidence(details: dict[str, Any]) -> list[Any]:
    """Collect retrieved metadata, full chunk evidence, and verified citations for grounding/review."""
    rag_meta = details.get("rag") or {}
    return (
        list(rag_meta.get("retrieved") or [])
        + list(rag_meta.get("evidence") or [])
        + list(details.get("citations") or [])
    )


def _join_multi_parts(parts: list[str]) -> str:
    """Join multi-intent reply parts and hoist any trailing 'Nguồn:' citation block to the very end."""
    bodies: list[str] = []
    footers: list[str] = []
    for raw in parts:
        text = (raw or "").strip()
        if not text:
            continue
        marker = "\n\nNguồn:\n"
        idx = text.rfind(marker)
        if idx == -1:
            marker = "\nNguồn:\n"
            idx = text.rfind(marker)
        if idx != -1:
            body = text[:idx].strip()
            footer = text[idx + len(marker) - len("Nguồn:\n") :].strip()
            if body:
                bodies.append(body)
            if footer and footer not in footers:
                footers.append(footer)
        else:
            bodies.append(text)
    return "\n\n".join(bodies + footers)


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
        # Deterministic checks are the default (fast, reproducible). The LLM reviewer is opt-in:
        # set UC08_LLM_REVIEW=true to add semantic review + LLM revision on top of the same checks.
        self.reviewer = reviewer or build_reviewer(workspace_id)
        # Mỗi lượt chat ghi một dòng trace của workflow tổng (đề §4.4): nhánh nào trả lời, kết quả UC-01,
        # nguồn RAG của UC-02, trạng thái duyệt. Lượt UC-03 còn có trace chi tiết tool của chính UC-03.
        self._trace_writer = trace_writer or default_trace_writer
        # Trace mặc định (ghi file + che PII qua PII-Tracer) chạy nền để không làm chậm phản hồi.
        # Khi test inject trace_writer thì vẫn ghi đồng bộ -> đọc traces[-1] ngay sau handle() luôn ổn định.
        self._async_trace = trace_writer is None
        self._uc01 = uc01
        self._custom_uc03_factory = uc03_factory is not None
        self._uc03_factory = uc03_factory or self._build_default_uc03_agent
        self._uc03_agent: UC03Agent | None = None
        self._uc03_lock = threading.Lock()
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
        # Optional per-run partial-reply callback used by SSE streaming on sequential multi-intent turns.
        self._part_callbacks: dict[str, Callable[[dict[str, Any]], None]] = {}
        self.graph = self._build()

    # ------------------------------------------------------------------ lazy parts (cần LLM)
    @property
    def uc01(self) -> UC01Workflow:
        if self._uc01 is None:
            self._uc01 = build_uc01_workflow()
        return self._uc01

    @property
    def faq(self) -> FaqAnswerer:
        if self._faq is None:
            self._faq = FaqAnswerer()
        return self._faq

    def _build_default_uc03_agent(self, workspace_id: str) -> UC03Agent:
        return UC03Agent(
            workspace_id=workspace_id,
            memory_manager=self.memory,
            checkpointer=self._checkpointer,
        )

    def _get_uc03_agent(self) -> Any:
        if self._custom_uc03_factory or self._uc03_factory != self._build_default_uc03_agent:
            return self._uc03_factory(self.workspace_id)
        if self._uc03_agent is not None:
            return self._uc03_agent
        with self._uc03_lock:
            if self._uc03_agent is None:
                self._uc03_agent = self._uc03_factory(self.workspace_id)
            return self._uc03_agent

    def close(self) -> None:
        """Release cached workspace agent resources such as PendingActionStore SQLite handles."""
        with self._uc03_lock:
            agent = self._uc03_agent
            self._uc03_agent = None
        if agent is not None and hasattr(agent, "close"):
            agent.close()

    # ------------------------------------------------------------------ graph
    def _timed(
        self,
        name: str,
        fn: Callable[..., dict[str, Any]],
        afn: Callable[..., Any] | None = None,
    ):
        """Wrap a node so its name, latency and outcome go into the turn's node log."""
        accepts_config = supports_kwarg(fn, "config")

        def run(state: TurnState, config: RunnableConfig) -> dict[str, Any]:
            started = time.perf_counter()
            status = "success"
            cb = self._progress_callbacks.get(state["run_id"])
            label = NODE_STATUS_LABELS.get(name)
            if cb is not None and label is not None:
                try:
                    cb(name, label)
                except Exception:  # progress emission must never fail a turn
                    logger.debug("Progress callback failed on node %s", name, exc_info=True)
            update: dict[str, Any] | None = None
            error: str | None = None
            try:
                update = fn(state, config=config) if accepts_config else fn(state)
                return update
            except GraphBubbleUp:  # interrupt(): the turn waits for staff review
                status = "paused"
                raise
            except Exception as exc:
                status = "error"
                error = f"{type(exc).__name__}: {exc}"[:300]
                raise
            finally:
                entry: dict[str, Any] = {
                    "node": name,
                    "latency_ms": round((time.perf_counter() - started) * 1000, 1),
                    "status": status,
                }
                try:
                    summary = step_summary(name, dict(state), update)
                except Exception:  # a trace summary must never fail a turn
                    logger.debug("Step summary failed on node %s", name, exc_info=True)
                    summary = {}
                if summary:
                    entry["summary"] = summary
                if error:
                    entry["error"] = error
                self._node_log.setdefault(state["run_id"], []).append(entry)

        if afn is None:
            return run

        async_accepts_config = supports_kwarg(afn, "config")

        async def arun(state: TurnState, config: RunnableConfig) -> dict[str, Any]:
            started = time.perf_counter()
            status = "success"
            cb = self._progress_callbacks.get(state["run_id"])
            label = NODE_STATUS_LABELS.get(name)
            if cb is not None and label is not None:
                try:
                    cb(name, label)
                except Exception:  # progress emission must never fail a turn
                    logger.debug("Progress callback failed on node %s", name, exc_info=True)
            update: dict[str, Any] | None = None
            error: str | None = None
            try:
                update = await (afn(state, config=config) if async_accepts_config else afn(state))
                return update
            except GraphBubbleUp:  # interrupt(): the turn waits for staff review
                status = "paused"
                raise
            except Exception as exc:
                status = "error"
                error = f"{type(exc).__name__}: {exc}"[:300]
                raise
            finally:
                entry: dict[str, Any] = {
                    "node": name,
                    "latency_ms": round((time.perf_counter() - started) * 1000, 1),
                    "status": status,
                }
                try:
                    summary = step_summary(name, dict(state), update)
                except Exception:  # a trace summary must never fail a turn
                    logger.debug("Step summary failed on node %s", name, exc_info=True)
                    summary = {}
                if summary:
                    entry["summary"] = summary
                if error:
                    entry["error"] = error
                self._node_log.setdefault(state["run_id"], []).append(entry)

        return RunnableCallable(run, afunc=arun, name=name)

    def _build(self):
        g = StateGraph(TurnState)
        nodes: dict[str, Callable[[TurnState], dict[str, Any]]] = {
            "load_context": self._load_context,
            "classify": self._classify,
            "uc01_reply": self._uc01_reply,
            "fast_reply": self._fast_reply,
            "uc02": self._uc02,
            "uc03": self._uc03,
            "multi_intent": self._multi_intent,
        }
        async_nodes: dict[str, Callable[..., Any]] = {
            "uc02": self._auc02,
            "uc03": self._auc03,
            "multi_intent": self._amulti_intent,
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
            g.add_node(name, self._timed(name, fn, async_nodes.get(name)))

        g.add_edge(START, "load_context")
        g.add_conditional_edges(
            "load_context",
            self._after_context,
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
                "multi_intent": "multi_intent",
            },
        )
        # Deterministic template replies skip both uc03 and uc08_review (already workspace-grounded).
        g.add_edge("fast_reply", "check_review")
        if self.enable_reviewer:
            for node in ("uc01_reply", "uc02", "uc03", "multi_intent"):
                g.add_edge(node, "uc08_review")
            g.add_edge("uc08_review", "check_review")
        else:
            for node in ("uc01_reply", "uc02", "uc03", "multi_intent"):
                g.add_edge(node, "check_review")

        g.add_conditional_edges(
            "check_review",
            self._after_check_review,
            {"open_review": "open_review", "deliver": "deliver"},
        )
        g.add_edge("open_review", "await_review")
        g.add_edge("await_review", "deliver")
        g.add_edge("deliver", END)
        return g.compile(checkpointer=self._checkpointer)

    def _config(self, session_id: str, run_id: str) -> dict[str, Any]:
        thread = f"orchestrator/{build_thread_id(self.workspace_id, session_id)}/{run_id}"
        return {"configurable": {"thread_id": thread}}

    def _traced_config(
        self,
        session_id: str,
        run_id: str,
        *,
        extra_callbacks: list[Any] | None = None,
        extra_metadata: dict[str, Any] | None = None,
        phase: str = "turn",
    ) -> RunnableConfig:
        thread = f"orchestrator/{build_thread_id(self.workspace_id, session_id)}/{run_id}"
        return create_traced_config(
            workspace_id=self.workspace_id,
            conversation_id=session_id,
            run_id=run_id,
            thread_id=thread,
            extra_callbacks=extra_callbacks,
            extra_metadata=extra_metadata,
            phase=phase,
        )

    # ------------------------------------------------------------------ public API
    def handle(
        self,
        message: str,
        session_id: str,
        run_id: str | None = None,
        on_status: Callable[[str, str], None] | None = None,
        on_part: Callable[[dict[str, Any]], None] | None = None,
    ) -> TurnResult:
        run_id = run_id or f"run-{uuid.uuid4().hex[:12]}"
        trace_token = trace_id_var.set(run_id)
        ws_token = workspace_id_var.set(self.workspace_id)
        try:
            with self.memory.session_scope(session_id):
                return self._handle_in_scope(
                    message=message,
                    session_id=session_id,
                    run_id=run_id,
                    on_status=on_status,
                    on_part=on_part,
                )
        finally:
            workspace_id_var.reset(ws_token)
            trace_id_var.reset(trace_token)

    def _handle_in_scope(
        self,
        *,
        message: str,
        session_id: str,
        run_id: str,
        on_status: Callable[[str, str], None] | None,
        on_part: Callable[[dict[str, Any]], None] | None,
    ) -> TurnResult:
        lf_trace_token: Any | None = None
        try:
            started = time.perf_counter()
            tokens = TokenUsageCounter()
            config = self._traced_config(session_id, run_id, extra_callbacks=[tokens], phase="turn")
            config_meta = config.get("metadata") if isinstance(config, Mapping) else None
            lf_trace_id = config_meta.get("langfuse_trace_id") if isinstance(config_meta, Mapping) else None
            if isinstance(lf_trace_id, str) and lf_trace_id.strip():
                lf_trace_token = langfuse_trace_id_var.set(lf_trace_id.strip())
            is_resumed = self.memory.has_state(session_id)
            self._inputs[run_id] = {"message": message, "history": []}
            if on_status is not None:
                self._progress_callbacks[run_id] = on_status
            if on_part is not None:
                self._part_callbacks[run_id] = on_part
            obs_metadata = {
                "workspace_id": self.workspace_id,
                "conversation_id": session_id,
                "run_id": run_id,
                "phase": "turn",
            }
            trace_tags = list(config.get("tags") or []) if isinstance(config, Mapping) else []
            trace_metadata = dict(config_meta) if isinstance(config_meta, Mapping) else dict(obs_metadata)
            turn_input = {
                "workspace_id": self.workspace_id,
                "session_id": session_id,
                "run_id": run_id,
                "message": sanitize_text(message),
            }
            state: TurnState
            paused = False
            details: dict[str, Any] = {}
            reply = ""
            history_turns = 0
            routing: list[dict[str, Any]] = []
            uc01_trace: list[dict[str, Any]] = []
            nodes: list[dict[str, Any]] = []
            try:
                with langfuse_observation(
                    "bizcare.turn",
                    as_type="span",
                    input=turn_input,
                    metadata=obs_metadata,
                    trace_callback=config,
                    trace_name="bizcare.turn",
                    trace_session_id=session_id,
                    trace_tags=trace_tags,
                    trace_metadata=trace_metadata,
                    trace_input=turn_input,
                ) as root_obs:
                    try:
                        state = self.graph.invoke(
                            {
                                "workspace_id": self.workspace_id,
                                "session_id": session_id,
                                "run_id": run_id,
                                "message_masked": sanitize_text(message),
                            },
                            config,
                            durability="sync",
                        )
                    except Exception as exc:
                        self._progress_callbacks.pop(run_id, None)
                        self._part_callbacks.pop(run_id, None)
                        run_inputs = self._inputs.pop(run_id, {})
                        history_turns = len(run_inputs.get("history") or [])
                        routing = list(run_inputs.get("routing") or [])
                        uc01_trace = list(run_inputs.get("uc01_trace") or [])
                        nodes = self._node_log.pop(run_id, [])
                        raw_err = str(exc) or type(exc).__name__
                        masked_err_val = sanitize_trace_payload(raw_err, workspace_id=self.workspace_id)
                        masked_err = masked_err_val if isinstance(masked_err_val, str) else str(masked_err_val)
                        trace_status, trace_error = _workflow_status_and_error(
                            {},
                            {},
                            {},
                            nodes,
                            paused=False,
                            error=masked_err,
                        )
                        err_output: dict[str, Any] = {
                            "reply": "",
                            "handler": "",
                            "intent": None,
                            "status": trace_status.value,
                            "error": trace_error,
                            "review_status": None,
                        }
                        err_meta_extra: dict[str, Any] = {
                            "handler": "",
                            "status": trace_status.value,
                            "review_status": None,
                            "error": trace_error,
                        }
                        update_langfuse_observation(
                            root_obs,
                            output=err_output,
                            metadata={**obs_metadata, **err_meta_extra},
                            level="ERROR",
                            status_message=trace_error or type(exc).__name__,
                        )
                        update_langfuse_trace(
                            root_obs,
                            output=err_output,
                            metadata={**trace_metadata, **err_meta_extra},
                        )
                        self._write_trace(
                            workflow_trace(
                                self.workspace_id,
                                session_id,
                                run_id,
                                message,
                                {},
                                paused=False,
                                reply="",
                                latency_ms=round((time.perf_counter() - started) * 1000),
                                nodes=nodes,
                                token_usage=tokens.as_dict(),
                                history_turns=history_turns,
                                routing=routing,
                                uc01_trace=uc01_trace,
                                error=masked_err,
                            )
                        )
                        raise

                    self._progress_callbacks.pop(run_id, None)
                    self._part_callbacks.pop(run_id, None)
                    run_inputs = self._inputs.pop(run_id, {})
                    history_turns = len(run_inputs.get("history") or [])
                    routing = list(run_inputs.get("routing") or [])
                    uc01_trace = list(run_inputs.get("uc01_trace") or [])
                    nodes = self._node_log.pop(run_id, [])

                    paused = self._is_paused(config)
                    details = dict(state.get("details") or {})
                    uc01_summary = run_inputs.get("uc01_summary")
                    if isinstance(uc01_summary, dict) and "uc01" not in details:
                        details["uc01"] = uc01_summary
                    reply = (details.get("holding_reply") or HOLDING_REPLY) if paused else state.get("reply", "")
                    intent_dict = dict(state.get("intent") or {})
                    intent_dict["entities"] = {k: v for k, v in (intent_dict.get("entities") or {}).items() if v}
                    trace_status, trace_error = _workflow_status_and_error(
                        state,
                        details,
                        intent_dict,
                        nodes,
                        paused=paused,
                    )
                    review_status = ReviewStatus.PENDING.value if paused else None
                    masked_reply_val = sanitize_trace_payload(reply, workspace_id=self.workspace_id) if reply else ""
                    masked_reply = masked_reply_val if isinstance(masked_reply_val, str) else str(masked_reply_val)
                    masked_error: str | None = None
                    if trace_error is not None:
                        masked_error_val = sanitize_trace_payload(trace_error, workspace_id=self.workspace_id)
                        masked_error = masked_error_val if isinstance(masked_error_val, str) else str(masked_error_val)
                    obs_level = _trace_status_to_langfuse_level(trace_status)
                    status_message = masked_error or (trace_status.value if obs_level is not None else None)
                    turn_output: dict[str, Any] = {
                        "reply": masked_reply,
                        "handler": state.get("handler", ""),
                        "intent": state.get("intent"),
                        "status": trace_status.value,
                        "error": masked_error,
                        "review_status": review_status,
                    }
                    final_meta_extra: dict[str, Any] = {
                        "handler": state.get("handler", ""),
                        "status": trace_status.value,
                        "review_status": review_status,
                    }
                    if isinstance(details.get("uc01"), dict):
                        final_meta_extra["uc01"] = details["uc01"]
                    if masked_error is not None:
                        final_meta_extra["error"] = masked_error
                    update_langfuse_observation(
                        root_obs,
                        output=turn_output,
                        metadata={**obs_metadata, **final_meta_extra},
                        level=obs_level,
                        status_message=status_message,
                    )
                    update_langfuse_trace(
                        root_obs,
                        output=turn_output,
                        metadata={**trace_metadata, **final_meta_extra},
                    )
            finally:
                self._progress_callbacks.pop(run_id, None)
                self._part_callbacks.pop(run_id, None)
                self._inputs.pop(run_id, None)
                self._node_log.pop(run_id, None)
            state_for_trace = {**state, "details": details} if details is not state.get("details") else state
            self._write_trace(
                workflow_trace(
                    self.workspace_id,
                    session_id,
                    run_id,
                    message,
                    state_for_trace,
                    paused=paused,
                    reply=reply,
                    latency_ms=round((time.perf_counter() - started) * 1000),
                    nodes=nodes,
                    token_usage=tokens.as_dict(),
                    history_turns=history_turns,
                    routing=routing,
                    uc01_trace=uc01_trace,
                )
            )
            citations = [] if (paused or state.get("agent_halted")) else list(details.get("citations") or [])
            awaiting_confirmation = (
                False if (paused or state.get("agent_halted")) else bool(details.get("awaiting_confirmation"))
            )
            confirmation_actions = list(CONFIRMATION_ACTION_LABELS) if awaiting_confirmation else []
            return TurnResult(
                reply=reply,
                run_id=run_id,
                handler=state.get("handler", ""),
                intent=state.get("intent"),
                review_status=ReviewStatus.PENDING.value if paused else None,
                review_id=state.get("review_id"),
                tool_calls_count=int(details.get("tool_calls_count", 0)),
                is_resumed=is_resumed,
                citations=citations,
                awaiting_confirmation=awaiting_confirmation,
                confirmation_actions=confirmation_actions,
            )
        finally:
            if lf_trace_token is not None:
                langfuse_trace_id_var.reset(lf_trace_token)

    async def ahandle(
        self,
        message: str,
        session_id: str,
        run_id: str | None = None,
        on_status: Callable[[str, str], None] | None = None,
        on_part: Callable[[dict[str, Any]], None] | None = None,
    ) -> TurnResult:
        """Async entry point running the LangGraph workflow via ainvoke so uc02/uc03 execute async."""
        run_id = run_id or f"run-{uuid.uuid4().hex[:12]}"
        trace_token = trace_id_var.set(run_id)
        ws_token = workspace_id_var.set(self.workspace_id)
        try:
            with self.memory.session_scope(session_id):
                return await self._ahandle_in_scope(
                    message=message,
                    session_id=session_id,
                    run_id=run_id,
                    on_status=on_status,
                    on_part=on_part,
                )
        finally:
            workspace_id_var.reset(ws_token)
            trace_id_var.reset(trace_token)

    async def _ahandle_in_scope(
        self,
        *,
        message: str,
        session_id: str,
        run_id: str,
        on_status: Callable[[str, str], None] | None,
        on_part: Callable[[dict[str, Any]], None] | None,
    ) -> TurnResult:
        lf_trace_token: Any | None = None
        try:
            started = time.perf_counter()
            tokens = TokenUsageCounter()
            config = self._traced_config(session_id, run_id, extra_callbacks=[tokens], phase="turn")
            config_meta = config.get("metadata") if isinstance(config, Mapping) else None
            lf_trace_id = config_meta.get("langfuse_trace_id") if isinstance(config_meta, Mapping) else None
            if isinstance(lf_trace_id, str) and lf_trace_id.strip():
                lf_trace_token = langfuse_trace_id_var.set(lf_trace_id.strip())
            is_resumed = await asyncio.to_thread(self.memory.has_state, session_id)
            self._inputs[run_id] = {"message": message, "history": []}
            if on_status is not None:
                self._progress_callbacks[run_id] = on_status
            if on_part is not None:
                self._part_callbacks[run_id] = on_part
            obs_metadata = {
                "workspace_id": self.workspace_id,
                "conversation_id": session_id,
                "run_id": run_id,
                "phase": "turn",
            }
            trace_tags = list(config.get("tags") or []) if isinstance(config, Mapping) else []
            trace_metadata = dict(config_meta) if isinstance(config_meta, Mapping) else dict(obs_metadata)
            turn_input = {
                "workspace_id": self.workspace_id,
                "session_id": session_id,
                "run_id": run_id,
                "message": sanitize_text(message),
            }
            state: TurnState
            paused = False
            details: dict[str, Any] = {}
            reply = ""
            history_turns = 0
            routing: list[dict[str, Any]] = []
            uc01_trace: list[dict[str, Any]] = []
            nodes: list[dict[str, Any]] = []
            try:
                with langfuse_observation(
                    "bizcare.turn",
                    as_type="span",
                    input=turn_input,
                    metadata=obs_metadata,
                    trace_callback=config,
                    trace_name="bizcare.turn",
                    trace_session_id=session_id,
                    trace_tags=trace_tags,
                    trace_metadata=trace_metadata,
                    trace_input=turn_input,
                ) as root_obs:
                    try:
                        state = await self.graph.ainvoke(
                            {
                                "workspace_id": self.workspace_id,
                                "session_id": session_id,
                                "run_id": run_id,
                                "message_masked": sanitize_text(message),
                            },
                            config,
                            durability="sync",
                        )
                    except Exception as exc:
                        self._progress_callbacks.pop(run_id, None)
                        self._part_callbacks.pop(run_id, None)
                        run_inputs = self._inputs.pop(run_id, {})
                        history_turns = len(run_inputs.get("history") or [])
                        routing = list(run_inputs.get("routing") or [])
                        uc01_trace = list(run_inputs.get("uc01_trace") or [])
                        nodes = self._node_log.pop(run_id, [])
                        raw_err = str(exc) or type(exc).__name__
                        masked_err_val = sanitize_trace_payload(raw_err, workspace_id=self.workspace_id)
                        masked_err = masked_err_val if isinstance(masked_err_val, str) else str(masked_err_val)
                        trace_status, trace_error = _workflow_status_and_error(
                            {},
                            {},
                            {},
                            nodes,
                            paused=False,
                            error=masked_err,
                        )
                        err_output: dict[str, Any] = {
                            "reply": "",
                            "handler": "",
                            "intent": None,
                            "status": trace_status.value,
                            "error": trace_error,
                            "review_status": None,
                        }
                        err_meta_extra: dict[str, Any] = {
                            "handler": "",
                            "status": trace_status.value,
                            "review_status": None,
                            "error": trace_error,
                        }
                        update_langfuse_observation(
                            root_obs,
                            output=err_output,
                            metadata={**obs_metadata, **err_meta_extra},
                            level="ERROR",
                            status_message=trace_error or type(exc).__name__,
                        )
                        update_langfuse_trace(
                            root_obs,
                            output=err_output,
                            metadata={**trace_metadata, **err_meta_extra},
                        )
                        self._write_trace(
                            workflow_trace(
                                self.workspace_id,
                                session_id,
                                run_id,
                                message,
                                {},
                                paused=False,
                                reply="",
                                latency_ms=round((time.perf_counter() - started) * 1000),
                                nodes=nodes,
                                token_usage=tokens.as_dict(),
                                history_turns=history_turns,
                                routing=routing,
                                uc01_trace=uc01_trace,
                                error=masked_err,
                            )
                        )
                        raise

                    self._progress_callbacks.pop(run_id, None)
                    self._part_callbacks.pop(run_id, None)
                    run_inputs = self._inputs.pop(run_id, {})
                    history_turns = len(run_inputs.get("history") or [])
                    routing = list(run_inputs.get("routing") or [])
                    uc01_trace = list(run_inputs.get("uc01_trace") or [])
                    nodes = self._node_log.pop(run_id, [])

                    paused = await self._ais_paused(config)
                    details = dict(state.get("details") or {})
                    uc01_summary = run_inputs.get("uc01_summary")
                    if isinstance(uc01_summary, dict) and "uc01" not in details:
                        details["uc01"] = uc01_summary
                    reply = (details.get("holding_reply") or HOLDING_REPLY) if paused else state.get("reply", "")
                    intent_dict = dict(state.get("intent") or {})
                    intent_dict["entities"] = {k: v for k, v in (intent_dict.get("entities") or {}).items() if v}
                    trace_status, trace_error = _workflow_status_and_error(
                        state,
                        details,
                        intent_dict,
                        nodes,
                        paused=paused,
                    )
                    review_status = ReviewStatus.PENDING.value if paused else None
                    masked_reply_val = sanitize_trace_payload(reply, workspace_id=self.workspace_id) if reply else ""
                    masked_reply = masked_reply_val if isinstance(masked_reply_val, str) else str(masked_reply_val)
                    masked_error: str | None = None
                    if trace_error is not None:
                        masked_error_val = sanitize_trace_payload(trace_error, workspace_id=self.workspace_id)
                        masked_error = masked_error_val if isinstance(masked_error_val, str) else str(masked_error_val)
                    obs_level = _trace_status_to_langfuse_level(trace_status)
                    status_message = masked_error or (trace_status.value if obs_level is not None else None)
                    turn_output: dict[str, Any] = {
                        "reply": masked_reply,
                        "handler": state.get("handler", ""),
                        "intent": state.get("intent"),
                        "status": trace_status.value,
                        "error": masked_error,
                        "review_status": review_status,
                    }
                    final_meta_extra: dict[str, Any] = {
                        "handler": state.get("handler", ""),
                        "status": trace_status.value,
                        "review_status": review_status,
                    }
                    if isinstance(details.get("uc01"), dict):
                        final_meta_extra["uc01"] = details["uc01"]
                    if masked_error is not None:
                        final_meta_extra["error"] = masked_error
                    update_langfuse_observation(
                        root_obs,
                        output=turn_output,
                        metadata={**obs_metadata, **final_meta_extra},
                        level=obs_level,
                        status_message=status_message,
                    )
                    update_langfuse_trace(
                        root_obs,
                        output=turn_output,
                        metadata={**trace_metadata, **final_meta_extra},
                    )
            finally:
                self._progress_callbacks.pop(run_id, None)
                self._part_callbacks.pop(run_id, None)
                self._inputs.pop(run_id, None)
                self._node_log.pop(run_id, None)
            state_for_trace = {**state, "details": details} if details is not state.get("details") else state
            self._write_trace(
                workflow_trace(
                    self.workspace_id,
                    session_id,
                    run_id,
                    message,
                    state_for_trace,
                    paused=paused,
                    reply=reply,
                    latency_ms=round((time.perf_counter() - started) * 1000),
                    nodes=nodes,
                    token_usage=tokens.as_dict(),
                    history_turns=history_turns,
                    routing=routing,
                    uc01_trace=uc01_trace,
                )
            )
            citations = [] if (paused or state.get("agent_halted")) else list(details.get("citations") or [])
            awaiting_confirmation = (
                False if (paused or state.get("agent_halted")) else bool(details.get("awaiting_confirmation"))
            )
            confirmation_actions = list(CONFIRMATION_ACTION_LABELS) if awaiting_confirmation else []
            return TurnResult(
                reply=reply,
                run_id=run_id,
                handler=state.get("handler", ""),
                intent=state.get("intent"),
                review_status=ReviewStatus.PENDING.value if paused else None,
                review_id=state.get("review_id"),
                tool_calls_count=int(details.get("tool_calls_count", 0)),
                is_resumed=is_resumed,
                citations=citations,
                awaiting_confirmation=awaiting_confirmation,
                confirmation_actions=confirmation_actions,
            )
        finally:
            if lf_trace_token is not None:
                langfuse_trace_id_var.reset(lf_trace_token)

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
        trace_token = trace_id_var.set(review.run_id)
        ws_token = workspace_id_var.set(self.workspace_id)
        try:
            with self.memory.session_scope(review.session_id):
                return self._decide_in_scope(
                    review=review,
                    review_id=review_id,
                    decision=decision,
                    reply=reply,
                    note=note,
                )
        finally:
            workspace_id_var.reset(ws_token)
            trace_id_var.reset(trace_token)

    def _decide_in_scope(
        self,
        *,
        review: Review,
        review_id: str,
        decision: str,
        reply: str | None,
        note: str,
    ) -> Review:
        lf_trace_token: Any | None = None
        try:
            started = time.perf_counter()
            tokens = TokenUsageCounter()
            config = self._traced_config(
                review.session_id,
                review.run_id,
                extra_callbacks=[tokens],
                extra_metadata={"review_id": review_id, "decision": decision},
                phase="review_resume",
            )
            config_meta = config.get("metadata") if isinstance(config, Mapping) else None
            lf_trace_id = config_meta.get("langfuse_trace_id") if isinstance(config_meta, Mapping) else None
            if isinstance(lf_trace_id, str) and lf_trace_id.strip():
                lf_trace_token = langfuse_trace_id_var.set(lf_trace_id.strip())
            if not self._is_paused(config):
                raise ValueError(f"Lượt chat của {review_id} không còn ở trạng thái chờ duyệt")
            resumed_state: dict[str, Any] = {}
            obs_metadata = {
                "workspace_id": self.workspace_id,
                "conversation_id": review.session_id,
                "run_id": review.run_id,
                "review_id": review_id,
                "decision": decision,
                "phase": "review_resume",
            }
            settled: Review = review
            decision_record: dict[str, Any] | None = None
            try:
                with langfuse_observation(
                    "bizcare.review_resume",
                    as_type="span",
                    input={
                        "workspace_id": self.workspace_id,
                        "session_id": review.session_id,
                        "run_id": review.run_id,
                        "review_id": review_id,
                        "decision": decision,
                    },
                    metadata=obs_metadata,
                    trace_callback=config,
                ) as resume_obs:
                    try:
                        resumed_state = (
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
                            or {}
                        )
                    except Exception as exc:
                        nodes = self._node_log.pop(review.run_id, [])
                        routing = list(self._inputs.pop(review.run_id, {}).get("routing") or [])
                        latency_ms = round((time.perf_counter() - started) * 1000)
                        raw_err = str(exc) or type(exc).__name__
                        masked_err_val = sanitize_trace_payload(raw_err, workspace_id=self.workspace_id)
                        masked_err = masked_err_val if isinstance(masked_err_val, str) else str(masked_err_val)
                        update_langfuse_observation(
                            resume_obs,
                            output={
                                "decision": decision,
                                "review_id": review_id,
                                "status": TraceStatus.ERROR.value,
                                "error": masked_err,
                                "latency_ms": latency_ms,
                            },
                            metadata={
                                **obs_metadata,
                                "status": TraceStatus.ERROR.value,
                                "error": masked_err,
                            },
                            level="ERROR",
                            status_message=masked_err,
                        )
                        self._write_trace(
                            review_decision_trace(
                                self.workspace_id,
                                review.session_id,
                                review.run_id,
                                review_id,
                                decision,
                                review.reason,
                                final_response="",
                                latency_ms=latency_ms,
                                nodes=nodes,
                                routing=routing,
                                token_usage=tokens.as_dict(),
                                error=masked_err,
                            )
                        )
                        raise

                    nodes = self._node_log.pop(review.run_id, [])
                    routing = list(self._inputs.pop(review.run_id, {}).get("routing") or [])
                    settled = self.reviews.get(review_id) or review
                    trimmed_reply = (reply or "").strip()
                    fallback_reply = (
                        review.draft_reply
                        if decision == "approve"
                        else trimmed_reply
                        if decision == "edit"
                        else trimmed_reply or REJECTED_REPLY
                    )
                    final_response = (
                        (settled.final_reply or "").strip()
                        or str(resumed_state.get("reply") or "").strip()
                        or fallback_reply
                    )
                    latency_ms = round((time.perf_counter() - started) * 1000)
                    decision_record = review_decision_trace(
                        self.workspace_id,
                        review.session_id,
                        review.run_id,
                        review_id,
                        decision,
                        review.reason,
                        final_response=final_response,
                        latency_ms=latency_ms,
                        nodes=nodes,
                        routing=routing,
                        token_usage=tokens.as_dict(),
                    )
                    masked_final_val = (
                        sanitize_trace_payload(final_response, workspace_id=self.workspace_id) if final_response else ""
                    )
                    masked_final = masked_final_val if isinstance(masked_final_val, str) else str(masked_final_val)
                    decision_status = decision_record["status"]
                    decision_error = decision_record["error"]
                    update_langfuse_observation(
                        resume_obs,
                        output={
                            "decision": decision,
                            "review_id": review_id,
                            "status": decision_status,
                            "error": decision_error,
                            "reply": masked_final,
                            "latency_ms": latency_ms,
                        },
                        metadata={
                            **obs_metadata,
                            "status": decision_status,
                            **({"error": decision_error} if decision_error else {}),
                        },
                        level="ERROR" if decision_status == TraceStatus.ERROR.value else None,
                        status_message=decision_error if decision_status == TraceStatus.ERROR.value else None,
                    )
            finally:
                self._node_log.pop(review.run_id, None)
                self._inputs.pop(review.run_id, None)
            if decision_record is not None:
                self._write_trace(decision_record)
            return settled
        finally:
            if lf_trace_token is not None:
                langfuse_trace_id_var.reset(lf_trace_token)

    def _write_trace(self, record: dict[str, Any]) -> None:
        # Offload immutable trace writes to the daemon pool when async tracing is enabled;
        # fall back to synchronous writing if the pool is unavailable.
        if self._async_trace and submit_trace_write(self.workspace_id, record):
            return
        try:
            self._trace_writer(self.workspace_id, record)
        except Exception as exc:  # ghi trace lỗi không được làm hỏng lượt chat
            logger.warning("Cannot write workflow trace %s: %s", record.get("run_id"), exc, exc_info=True)

    def take_updates(self, session_id: str) -> list[Review]:
        """Staff-approved replies that the customer's widget has not received yet."""
        return self.reviews.take_undelivered(self.workspace_id, session_id)

    def _is_paused(self, config: RunnableConfig) -> bool:
        snapshot = self.graph.get_state(config)
        return any(task.interrupts for task in snapshot.tasks)

    async def _ais_paused(self, config: RunnableConfig) -> bool:
        snapshot = await self.graph.aget_state(config)
        return any(task.interrupts for task in snapshot.tasks)

    # ------------------------------------------------------------------ nodes
    def _load_context(self, state: TurnState) -> dict[str, Any]:
        session = state["session_id"]
        conv = self.memory.load_state(session)
        humans = [str(m.content) for m in self.memory.load_messages(session) if isinstance(m, HumanMessage)]
        self._input(state)["history"] = humans[-HISTORY_TURNS:]
        next_step = conv.next_step or ""
        return {
            "awaiting_confirmation": next_step.startswith("awaiting_confirmation"),
            "ticket_offer": next_step.removeprefix(TICKET_OFFER) if next_step.startswith(TICKET_OFFER) else None,
            "intent": None,
            "plan": [],
            "uc01_reply": None,
            "decision": None,
            "review_id": None,
            "review_reason": None,
        }

    def _classify(self, state: TurnState, *, config: RunnableConfig | None = None) -> dict[str, Any]:
        inp = self._input(state)
        child_config = propagate_config(config)
        uc01_kwargs: dict[str, Any] = {}
        if child_config is not None and supports_kwarg(self.uc01.classify, "config"):
            uc01_kwargs["config"] = child_config
        out = self.uc01.classify(
            inp["message"],
            self.workspace_id,
            history=inp["history"],
            conversation_id=state["session_id"],
            **uc01_kwargs,
        )
        result = out.get("result")
        if result is not None:
            result = {**result, "route": out.get("route", result.get("route"))}
        # Keep non-serializable TenantProfile + invalid_fields + UC-01 trace out of checkpoint TurnState.
        uc01_summary = _summarize_uc01_output(out)
        inp["profile"] = out.get("profile")
        inp["invalid_fields"] = list(out.get("invalid_fields") or [])
        inp["uc01_trace"] = list(out.get("trace") or [])
        inp["uc01_summary"] = uc01_summary
        details = dict(state.get("details") or {})
        details["uc01"] = uc01_summary
        return {
            "intent": result,
            "plan": list(out.get("plan") or []),
            "uc01_reply": out.get("response"),
            "details": details,
        }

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

    def _public_profile(self) -> dict[str, Any]:
        try:
            return public_profile(self.workspace_id)
        except Exception:  # fallback cleanly in isolated unit tests
            logger.debug(
                "Failed to load public profile for workspace_id=%s; using empty fallback",
                self.workspace_id,
                exc_info=True,
            )
            return {}

    def _build_fast_reply(self, primary_intent: str) -> str:
        profile = self._public_profile()
        brand = profile.get("brand_name") or self.workspace_id
        assistant = profile.get("assistant_name") or f"trợ lý AI của {brand}"

        if primary_intent == Intent.CHITCHAT.value:
            return (
                f"Dạ em chào anh/chị ạ! Em là {assistant}. "
                f"Anh/chị cần em hỗ trợ tra cứu thông tin, chính sách hay đặt lịch của {brand} cứ nhắn em nhé ạ."
            )
        if primary_intent == Intent.HUMAN_REQUEST.value:
            return (
                f"Dạ vâng ạ, để nhân viên của {brand} liên hệ hỗ trợ trực tiếp, anh/chị có thể "
                f"{self._reach_staff('để lại số điện thoại ngay tại đây để em tạo phiếu hỗ trợ')} ạ."
            )
        return (
            f"Dạ em là {assistant} ạ. Yêu cầu này nằm ngoài phạm vi thông tin và dịch vụ của {brand} "
            f"nên em chưa thể hỗ trợ trực tiếp được ạ. Nếu anh/chị muốn nhân viên liên hệ trao đổi thêm, anh/chị có "
            f"thể {self._reach_staff('để lại số điện thoại để em tạo phiếu hỗ trợ')} ạ."
        )

    def _reach_staff(self, first: str) -> str:
        """`first`, the "Gặp nhân viên" button "hoặc" the hotline / Zalo the owner published (portal, widget.json)."""
        options = [first, 'bấm nút "Gặp nhân viên" ở đầu khung chat']
        contacts = contact_phrase(self.workspace_id)
        if contacts:
            options.append(f"liên hệ {contacts}")
        return f"{', '.join(options[:-1])} hoặc {options[-1]}"

    def _maintenance_reply(self) -> str:
        """WORKSPACE_UNAVAILABLE_REPLY, plus the published hotline / Zalo: the way to reach staff while it is down."""
        contacts = contact_phrase(self.workspace_id)
        if not contacts:
            return WORKSPACE_UNAVAILABLE_REPLY
        return f"{WORKSPACE_UNAVAILABLE_REPLY} Anh/chị cũng có thể liên hệ {contacts} ạ."

    def _unsupported_reply(self, intents: list[str]) -> str:
        """The business does not offer these requests: say so by name and give the ways to reach staff (#90)."""
        brand = self._public_profile().get("brand_name") or self.workspace_id
        ways = self._reach_staff("để lại số điện thoại để em tạo phiếu hỗ trợ cho nhân viên liên hệ")
        return (
            f"Dạ hiện tại {brand} chưa hỗ trợ {_request_names(intents)} tự động qua kênh chat này ạ. "
            f"Nếu anh/chị cần, anh/chị có thể {ways} ạ."
        )

    def _skipped_reply(self, steps: list[dict[str, Any]]) -> str:
        """One reply for the requests this chat cannot run (both kinds never occur in the same turn)."""
        unsupported = [str(s.get("intent") or "") for s in steps if s.get("reason") == UNSUPPORTED]
        parts = [self._unsupported_reply(unsupported)] if unsupported else []
        if any(s.get("reason") == META_DOWN for s in steps):
            parts.append(self._maintenance_reply())
        return "\n\n".join(parts)

    def _after_uc03(self, uc03_reply: str, steps: list[dict[str, Any]]) -> str:
        """Fixed reply for the skipped requests that UC-03's own answer did not already cover."""
        folded = fold(uc03_reply)
        rest = [s for s in steps if _SKIPPED_MARKERS.get(str(s.get("reason"))) not in folded]
        return self._skipped_reply(rest) if rest else ""

    def _ticket_follow_up(self, state: TurnState) -> bool:
        """The customer answers last turn's ticket offer with a phone number (and asks no knowledge question)."""
        if not state.get("ticket_offer"):
            return False
        intent = state.get("intent") or {}
        if _intent_names(intent) & FAQ_INTENTS:
            return False
        message = self._input(state)["message"]
        return bool((intent.get("entities") or {}).get("phone")) or mask_phones(message) != message

    def _catalog(self, state: TurnState) -> frozenset[str]:
        return catalog_intents(state.get("intent"), self._input(state).get("profile"))

    def _route(self, state: TurnState) -> str:
        fast_path = False
        if state.get("uc01_reply"):
            route = "uc01_reply"
        elif self._ticket_follow_up(state):
            route = "uc03"
        elif self._can_fast_path(state):
            route, fast_path = "fast_reply", True
        elif _only_skipped(state.get("plan")):
            route = "fast_reply"
        else:
            catalog = self._catalog(state)
            groups = _group_plan(state.get("plan") or [], catalog)
            if len(groups) >= 2:
                route = "multi_intent"
            else:
                primary = (state.get("intent") or {}).get("primary_intent")
                if primary in FAQ_INTENTS and primary not in catalog:
                    route = "uc02"
                else:
                    route = "uc03"
        self._note_route(state, "classify", route, route_reason(dict(state), route, fast_path=fast_path))
        return route

    def _pending_write(self, state: TurnState, *, config: RunnableConfig | None = None) -> PendingWrite | None:
        """Inspect the active pending write (if any) without mutating gate state."""
        try:
            agent = self._get_uc03_agent()
            service = getattr(agent, "service", None)
            gate = getattr(service, "gate", None)
            if gate is None:
                return None
            ctx = TurnContext(
                workspace_id=self.workspace_id,
                conversation_id=state["session_id"],
                turn_id=0,
                customer_message=self._input(state)["message"],
                run_id=state["run_id"],
            )
            callbacks = config.get("callbacks") if isinstance(config, Mapping) else None
            if config is not None and supports_kwarg(gate.pending, "config"):
                return gate.pending(ctx, callbacks=callbacks, config=config)
            if callbacks is not None and supports_kwarg(gate.pending, "callbacks"):
                return gate.pending(ctx, callbacks=callbacks)
            return gate.pending(ctx)
        except Exception:  # test fakes or unavailable workspace have no real gate
            logger.debug(
                "Failed to inspect pending write gate for workspace_id=%s",
                self.workspace_id,
                exc_info=True,
            )
            return None

    def _disarm_pending_confirmation(
        self,
        state: TurnState,
        *,
        reason: str,
        config: RunnableConfig | None = None,
    ) -> bool:
        """Disarm any active pending write gate and clear awaiting_confirmation from conversation memory."""
        session = state["session_id"]
        conv = self.memory.load_state(session)
        had_memory_pending = (conv.next_step or "").startswith("awaiting_confirmation")
        disarmed_gate = False
        try:
            agent = self._get_uc03_agent()
            service = getattr(agent, "service", None)
            gate = getattr(service, "gate", None)
            if gate is not None and hasattr(gate, "disarm"):
                ctx = TurnContext(
                    workspace_id=self.workspace_id,
                    conversation_id=session,
                    turn_id=conv.turn_count,
                    customer_message=self._input(state)["message"],
                    run_id=state["run_id"],
                )
                callbacks = config.get("callbacks") if isinstance(config, Mapping) else None
                if config is not None and supports_kwarg(gate.disarm, "config"):
                    disarmed = gate.disarm(ctx, reason=reason, callbacks=callbacks, config=config)
                elif callbacks is not None and supports_kwarg(gate.disarm, "callbacks"):
                    disarmed = gate.disarm(ctx, reason=reason, callbacks=callbacks)
                else:
                    disarmed = gate.disarm(ctx, reason=reason)
                disarmed_gate = disarmed is not None
        except Exception:  # test fakes or unavailable workspace have no real gate
            logger.debug("ConfirmationGate disarm skipped for session %s", session, exc_info=True)

        if had_memory_pending:
            conv.next_step = None
            self.memory.save_state(
                conversation_id=session,
                state=conv,
                messages=self.memory.load_messages(session),
                run_id=state["run_id"],
            )

        details = state.get("details") or {}
        return bool(
            disarmed_gate
            or had_memory_pending
            or state.get("awaiting_confirmation")
            or details.get("awaiting_confirmation")
        )

    def _mark_pending_confirmation(self, state: TurnState, details: dict[str, Any]) -> None:
        """Defer appending the pending-write confirmation reminder until after UC-08 review.

        Appending the reminder before UC-08 causes the reviewer to flag dates/amounts from the
        earlier pending write as ungrounded against the current turn's RAG/tool outputs (and
        counts the reminder against the brand-voice length budget).
        """
        if not state.get("awaiting_confirmation"):
            return
        details["awaiting_confirmation"] = True
        details["append_confirmation_reminder"] = True

    def _with_pending_confirmation(
        self,
        state: TurnState,
        reply: str,
        details: dict[str, Any],
        *,
        config: RunnableConfig | None = None,
    ) -> str:
        """When a side question is answered outside UC-03 while a write is pending, keep the confirmation alive."""
        if not state.get("awaiting_confirmation"):
            return reply
        details["awaiting_confirmation"] = True
        pending = (
            self._pending_write(state, config=config)
            if config is not None and supports_kwarg(self._pending_write, "config")
            else self._pending_write(state)
        )
        reminder = (
            confirmation_question(pending.summary)
            if pending is not None and pending.summary
            else "Anh/chị vẫn muốn em thực hiện yêu cầu đang chờ xác nhận ở trên không ạ?"
        )
        return f"{reply.rstrip()}\n\n{reminder}" if reply.strip() else reminder

    def _after_context(
        self,
        state: TurnState,
        config: Optional[RunnableConfig] = None,  # noqa: UP045 - LangGraph inspects stringified annotations
    ) -> str:
        if state.get("awaiting_confirmation"):
            pending = (
                self._pending_write(state, config=config)
                if config is not None and supports_kwarg(self._pending_write, "config", allow_var_keyword=True)
                else self._pending_write(state)
            )
            action = pending.action.tool_name if pending is not None else ""
            verdict = classify_confirmation(self._input(state)["message"], action)
            if verdict in ("confirm", "reject"):
                self._note_route(
                    state,
                    "load_context",
                    "uc03",
                    "Khách đang trả lời câu hỏi xác nhận: bỏ qua phân loại, xử lý tiếp thao tác đang chờ",
                )
                return "uc03"
            self._note_route(
                state,
                "load_context",
                "classify",
                "Khách chưa xác nhận rõ (có thể hỏi thêm thông tin): chuyển qua phân loại ý định",
            )
            return "classify"
        return "classify"

    def _after_check_review(self, state: TurnState) -> str:
        reason = state.get("review_reason")
        if reason:
            self._note_route(state, "check_review", "open_review", f"Cần nhân viên duyệt: {reason}")
            return "open_review"
        self._note_route(state, "check_review", "deliver", "Không cần nhân viên duyệt: gửi thẳng cho khách")
        return "deliver"

    def _note_route(self, state: TurnState, after: str, route: str, reason: str) -> None:
        """Keep the branch decision for the trace (Portal > Tiến trình)."""
        self._input(state).setdefault("routing", []).append({"after": after, "route": route, "reason": reason})

    def _uc01_reply(self, state: TurnState) -> dict[str, Any]:
        details = dict(state.get("details") or {})
        reply = state["uc01_reply"] or ""
        self._mark_pending_confirmation(state, details)
        self._remember_turn(state, reply)
        return {"handler": "uc01", "draft": reply, "details": details}

    def _fast_reply(self, state: TurnState) -> dict[str, Any]:
        plan = state.get("plan") or []
        details: dict[str, Any] = {}
        offer: str | None = None
        if _only_skipped(plan):
            # Nothing UC-03 could run: a fixed reply, and the customer's next message with a phone opens a ticket.
            steps = _skipped_steps(plan)
            reply = self._skipped_reply(steps)
            kind = UNSUPPORTED if any(s.get("reason") == UNSUPPORTED for s in steps) else META_DOWN
            offer = _offer_value(steps)
            details["unsupported"] = {"reason": kind, "requests": offer.split(","), "ticket_offer": True}
            if kind == META_DOWN:
                details["workspace_unavailable"] = True
        else:
            kind = str((state.get("intent") or {}).get("primary_intent") or "")
            reply = self._build_fast_reply(kind)
        self._mark_pending_confirmation(state, details)
        self._remember_turn(state, reply, ticket_offer=offer)
        details["fast_path"] = {"kind": kind, "skipped": ["uc03", "uc08_review"]}
        return {"handler": "uc01", "draft": reply, "details": details, "send_permitted": True}

    def _uc02(self, state: TurnState, *, config: RunnableConfig | None = None) -> dict[str, Any]:
        inp = self._input(state)
        child_config = propagate_config(config)
        faq_kwargs: dict[str, Any] = {}
        if child_config is not None and supports_kwarg(self.faq.answer, "config"):
            faq_kwargs["config"] = child_config
        ans = self.faq.answer(inp["message"], self.workspace_id, inp["history"], **faq_kwargs)
        details: dict[str, Any] = {
            "citations": ans.citations,
            "uc02_available": ans.available,
            "rag": ans.meta,
        }
        reply = ans.reply
        self._mark_pending_confirmation(state, details)
        self._remember_turn(state, reply)
        return {
            "handler": "uc02",
            "draft": reply,
            "details": details,
        }

    async def _auc02(self, state: TurnState, *, config: RunnableConfig | None = None) -> dict[str, Any]:
        inp = self._input(state)
        child_config = propagate_config(config)
        aanswer_fn = getattr(self.faq, "aanswer", None)
        target_fn = aanswer_fn if aanswer_fn is not None else self.faq.answer
        faq_kwargs: dict[str, Any] = {}
        if child_config is not None and supports_kwarg(target_fn, "config"):
            faq_kwargs["config"] = child_config
        ans = await acall_maybe_async(
            aanswer_fn,
            self.faq.answer,
            inp["message"],
            self.workspace_id,
            inp["history"],
            **faq_kwargs,
        )
        details: dict[str, Any] = {
            "citations": ans.citations,
            "uc02_available": ans.available,
            "rag": ans.meta,
        }
        reply = ans.reply
        self._mark_pending_confirmation(state, details)
        await asyncio.to_thread(self._remember_turn, state, reply)
        return {
            "handler": "uc02",
            "draft": reply,
            "details": details,
        }

    def _uc03(self, state: TurnState, *, config: RunnableConfig | None = None) -> dict[str, Any]:
        intent = state.get("intent")
        follow_up = self._ticket_follow_up(state)
        catalog = frozenset() if follow_up else self._catalog(state)
        only_catalog = _only_catalog(intent, catalog)
        skipped = [] if follow_up else _skipped_steps(state.get("plan"))
        verified = _verified_entities(self.memory.load_state(state["session_id"]).verified_info)
        hint = intent_hint(intent, verified=verified)
        intent_result = intent
        if follow_up:
            # Last turn offered a ticket for an unsupported request and the customer sent a phone: UC-03's LLM
            # opens it with create_ticket (the classification of a bare phone number would only mislead it).
            what = _request_names((state.get("ticket_offer") or "").split(","))
            hint, intent_result = TICKET_OFFER_HINT.format(what=what), None
        elif skipped:
            what = _request_names([str(s.get("intent") or "") for s in skipped])
            hint = "; ".join(p for p in (hint, SKIPPED_HINT.format(what=what)) if p)
        if catalog and not only_catalog:
            hint = "; ".join(p for p in (hint, CATALOG_HINT) if p)
        child_config = propagate_config(config)
        try:
            agent = self._get_uc03_agent()
            run_kwargs: dict[str, Any] = {}
            if child_config is not None and supports_kwarg(agent.run, "config"):
                run_kwargs["config"] = child_config
            out = agent.run(
                message=self._input(state)["message"],
                session_id=state["session_id"],
                run_id=state["run_id"],
                intent_hint=hint,
                intent_result=intent_result,
                defer_confirmation_reminder=True,
                **run_kwargs,
            )
            if getattr(agent, "_memory", None) is not self.memory:
                self.memory.invalidate_scope(state["session_id"])
        except WorkspaceUnavailable as exc:
            # The business's /meta is temporarily unreadable (system down, still connecting): answer politely
            # and keep the turn in memory instead of failing the request with a 500.
            logger.warning("UC-03 degraded for %s: %s", self.workspace_id, exc)
            reply = self._maintenance_reply()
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
        reply = str(out.get("reply") or "")
        details: dict[str, Any] = {
            "tool_calls_count": out.get("tool_calls_count", 0),
            "tool_outputs": out.get("tool_outputs") or [],
            "verified_info": _sanitize_verified_info_for_details(out.get("verified_info")),
            "ungrounded_facts": out.get("ungrounded_facts") or [],
            "awaiting_confirmation": awaiting,
            "fast_path": out.get("fast_path") or {},
            "compaction": mask_payload_local(out.get("compaction") or {}, workspace_id=self.workspace_id),
        }
        if out.get("pending_confirmation_reminder"):
            details["append_confirmation_reminder"] = True
        if follow_up:
            offered = (state.get("ticket_offer") or "").split(",")
            details["unsupported"] = {"ticket_follow_up": True, "requests": offered}
        elif skipped:
            # UC-03 answered the other requests; the fixed reply for the skipped ones goes after it.
            draft = "\n\n".join(p.strip() for p in (reply, self._after_uc03(reply, skipped)) if p and p.strip())
            if draft != reply:
                self._replace_reply(state, reply, draft)
                reply = draft
            offer = _offer_value(skipped)
            if not awaiting:
                self._offer_ticket(state, offer)
            details["unsupported"] = {"requests": offer.split(","), "ticket_offer": not awaiting}
        answered_from_memory = (
            not out.get("tool_outputs")
            and bool(self._input(state).get("history"))
            and bool(reply.strip())
            and not any(
                phrase in reply.lower() for phrase in ("chưa có thông tin", "không có thông tin", "không tìm thấy")
            )
        )
        if not catalog or awaiting or _found_items(out.get("tool_outputs")) or answered_from_memory:
            return {"handler": "uc03", "draft": reply, "details": details}

        # The catalog tools found nothing for this price / product question (no tool fit, no match, API error):
        # the knowledge base answers it, replacing UC-03's reply, or after it when other requests were answered too.
        ans = self._catalog_answer(state, config=child_config)
        if only_catalog:
            self._replace_reply(state, reply, ans.reply)
            return {"handler": "uc02", "draft": ans.reply, "details": self._kb_details(ans)}
        draft = "\n\n".join(p.strip() for p in (reply, ans.reply) if p and p.strip())
        if draft != reply:
            self._replace_reply(state, reply, draft)
        return {"handler": "uc03", "draft": draft, "details": {**details, **self._kb_details(ans)}}

    def _catalog_answer(self, state: TurnState, *, config: RunnableConfig | None = None) -> FaqAnswer:
        inp = self._input(state)
        faq_kwargs: dict[str, Any] = {}
        if config is not None and supports_kwarg(self.faq.answer, "config"):
            faq_kwargs["config"] = config
        return self.faq.answer(inp["message"], self.workspace_id, inp["history"], **faq_kwargs)

    async def _acatalog_answer(self, state: TurnState, *, config: RunnableConfig | None = None) -> FaqAnswer:
        inp = self._input(state)
        aanswer_fn = getattr(self.faq, "aanswer", None)
        target_fn = aanswer_fn if aanswer_fn is not None else self.faq.answer
        faq_kwargs: dict[str, Any] = {}
        if config is not None and supports_kwarg(target_fn, "config"):
            faq_kwargs["config"] = config
        return await acall_maybe_async(
            aanswer_fn,
            self.faq.answer,
            inp["message"],
            self.workspace_id,
            inp["history"],
            **faq_kwargs,
        )

    async def _auc03(self, state: TurnState, *, config: RunnableConfig | None = None) -> dict[str, Any]:
        intent = state.get("intent")
        follow_up = self._ticket_follow_up(state)
        catalog = frozenset() if follow_up else self._catalog(state)
        only_catalog = _only_catalog(intent, catalog)
        skipped = [] if follow_up else _skipped_steps(state.get("plan"))
        loaded_state = await asyncio.to_thread(self.memory.load_state, state["session_id"])
        verified = _verified_entities(loaded_state.verified_info)
        hint = intent_hint(intent, verified=verified)
        intent_result = intent
        if follow_up:
            offer_parts: list[str] = [p for p in str(state.get("ticket_offer") or "").split(",")]
            what = _request_names(offer_parts)
            hint, intent_result = TICKET_OFFER_HINT.format(what=what), None
        elif skipped:
            what = _request_names([str(s.get("intent") or "") for s in skipped])
            hint = "; ".join(p for p in (hint, SKIPPED_HINT.format(what=what)) if p)
        if catalog and not only_catalog:
            hint = "; ".join(p for p in (hint, CATALOG_HINT) if p)
        child_config = propagate_config(config)
        try:
            agent = await asyncio.to_thread(self._get_uc03_agent)
            arun_fn = getattr(agent, "arun", None)
            target_fn = arun_fn if arun_fn is not None else agent.run
            run_kwargs: dict[str, Any] = {}
            if child_config is not None and supports_kwarg(target_fn, "config"):
                run_kwargs["config"] = child_config
            out = await acall_maybe_async(
                arun_fn,
                agent.run,
                message=self._input(state)["message"],
                session_id=state["session_id"],
                run_id=state["run_id"],
                intent_hint=hint,
                intent_result=intent_result,
                defer_confirmation_reminder=True,
                **run_kwargs,
            )
        except WorkspaceUnavailable as exc:
            logger.warning("UC-03 degraded for %s: %s", self.workspace_id, exc)
            reply = self._maintenance_reply()
            await asyncio.to_thread(self._remember_turn, state, reply)
            return {
                "handler": "uc03",
                "draft": reply,
                "details": {
                    "tool_calls_count": 0,
                    "tool_outputs": [],
                    "workspace_unavailable": True,
                },
            }
        if getattr(agent, "_memory", None) is not self.memory:
            self.memory.invalidate_scope(state["session_id"])
        after_state = await asyncio.to_thread(self.memory.load_state, state["session_id"])
        awaiting = bool((after_state.next_step or "").startswith("awaiting_confirmation"))
        reply = str(out.get("reply") or "")
        details: dict[str, Any] = {
            "tool_calls_count": out.get("tool_calls_count", 0),
            "tool_outputs": out.get("tool_outputs") or [],
            "verified_info": _sanitize_verified_info_for_details(out.get("verified_info")),
            "ungrounded_facts": out.get("ungrounded_facts") or [],
            "awaiting_confirmation": awaiting,
            "fast_path": out.get("fast_path") or {},
            "compaction": mask_payload_local(out.get("compaction") or {}, workspace_id=self.workspace_id),
        }
        if out.get("pending_confirmation_reminder"):
            details["append_confirmation_reminder"] = True
        if follow_up:
            offered = (state.get("ticket_offer") or "").split(",")
            details["unsupported"] = {"ticket_follow_up": True, "requests": offered}
        elif skipped:
            draft = "\n\n".join(p.strip() for p in (reply, self._after_uc03(reply, skipped)) if p and p.strip())
            if draft != reply:
                await asyncio.to_thread(self._replace_reply, state, reply, draft)
                reply = draft
            offer = _offer_value(skipped)
            if not awaiting:
                await asyncio.to_thread(self._offer_ticket, state, offer)
            details["unsupported"] = {"requests": offer.split(","), "ticket_offer": not awaiting}
        answered_from_memory = (
            not out.get("tool_outputs")
            and bool(self._input(state).get("history"))
            and bool(reply.strip())
            and not any(
                phrase in reply.lower() for phrase in ("chưa có thông tin", "không có thông tin", "không tìm thấy")
            )
        )
        if not catalog or awaiting or _found_items(out.get("tool_outputs")) or answered_from_memory:
            return {"handler": "uc03", "draft": reply, "details": details}

        ans = await self._acatalog_answer(state, config=child_config)
        if only_catalog:
            await asyncio.to_thread(self._replace_reply, state, reply, ans.reply)
            return {"handler": "uc02", "draft": ans.reply, "details": self._kb_details(ans)}
        draft = "\n\n".join(p.strip() for p in (reply, ans.reply) if p and p.strip())
        if draft != reply:
            await asyncio.to_thread(self._replace_reply, state, reply, draft)
        return {"handler": "uc03", "draft": draft, "details": {**details, **self._kb_details(ans)}}

    @staticmethod
    def _kb_details(ans: FaqAnswer) -> dict[str, Any]:
        return {
            "citations": ans.citations,
            "uc02_available": ans.available,
            "rag": ans.meta,
            "catalog_fallback": True,
        }

    @staticmethod
    def _short_chitchat(is_first: bool) -> str:
        return "Dạ em chào anh/chị ạ!" if is_first else "Dạ rất vui được hỗ trợ anh/chị ạ!"

    def _emit_progress(self, run_id: str, stage: str, label: str | None = None) -> None:
        cb = self._progress_callbacks.get(run_id)
        resolved = label if label is not None else NODE_STATUS_LABELS.get(stage)
        if cb is None or resolved is None:
            return
        try:
            cb(stage, resolved)
        except Exception:  # progress emission must never fail a turn
            logger.debug("Progress callback failed on stage %s", stage, exc_info=True)

    def _evaluate_branch_partial_gate(
        self,
        state: TurnState,
        text: str,
        *,
        intent: dict[str, Any],
        review_triggers: frozenset[str] | None,
        rag_chunks: list[Any] | None = None,
        tool_outputs: list[Any] | None = None,
        verified_info: dict[str, Any] | None = None,
        ungrounded_facts: list[str] | None = None,
        awaiting_confirmation: bool = False,
        no_info: bool = False,
        config: RunnableConfig | None = None,
    ) -> tuple[bool, float]:
        """Verify a multi-intent branch passes staff-review and UC-08 gates, returning (passed, latency_ms)."""
        branch_ungrounded = list(ungrounded_facts or [])
        if branch_ungrounded and not awaiting_confirmation:
            inp = self._input(state)
            customer_texts = [inp["message"]] + [
                (
                    str(m.get("content") or "")
                    if isinstance(m, dict) and str(m.get("role") or "").lower() in ("user", "customer", "human")
                    else (m if isinstance(m, str) else "")
                )
                for m in (inp.get("history") or [])
            ]
            branch_ungrounded = find_ungrounded_facts(
                text,
                grounding_evidence(
                    self.workspace_id,
                    tool_outputs or [],
                    rag_chunks=rag_chunks or [],
                    verified_info=verified_info,
                ),
                customer_text="\n".join(t for t in customer_texts if t),
            )
        if review_reason(
            intent,
            ungrounded_facts=branch_ungrounded,
            awaiting_confirmation=awaiting_confirmation,
            triggers=review_triggers,
        ):
            return False, 0.0

        if not self.enable_reviewer:
            return True, 0.0

        inp = self._input(state)
        ctx = ReviewContext(
            workspace_id=self.workspace_id,
            session_id=state["session_id"],
            customer_message=inp["message"],
            draft=text,
            rag_chunks=list(rag_chunks or []),
            tool_outputs=list(tool_outputs or []),
            verified_info=dict(verified_info or {}),
            conversation_history=list(inp.get("history") or []),
            no_info=no_info,
        )
        started = time.perf_counter()
        try:
            if config is not None and supports_kwarg(self.reviewer.review_context, "config"):
                review = self.reviewer.review_context(ctx, config=config)
            else:
                review = self.reviewer.review_context(ctx)
        except Exception:  # fail closed so unreviewed text is never streamed
            logger.debug("Branch-scoped UC-08 partial check failed", exc_info=True)
            return False, 0.0
        latency_ms = round((time.perf_counter() - started) * 1000.0, 3)
        return review.verdict == "approve", latency_ms

    def _branch_passes_partial_gate(
        self,
        state: TurnState,
        text: str,
        *,
        intent: dict[str, Any],
        review_triggers: frozenset[str] | None,
        rag_chunks: list[Any] | None = None,
        tool_outputs: list[Any] | None = None,
        verified_info: dict[str, Any] | None = None,
        ungrounded_facts: list[str] | None = None,
        awaiting_confirmation: bool = False,
        no_info: bool = False,
        config: RunnableConfig | None = None,
    ) -> bool:
        """Verify a completed multi-intent branch passes staff-review and UC-08 gates before eager streaming."""
        passed, _ = self._evaluate_branch_partial_gate(
            state,
            text,
            intent=intent,
            review_triggers=review_triggers,
            rag_chunks=rag_chunks,
            tool_outputs=tool_outputs,
            verified_info=verified_info,
            ungrounded_facts=ungrounded_facts,
            awaiting_confirmation=awaiting_confirmation,
            no_info=no_info,
            config=config,
        )
        return passed

    def _multi_intent(self, state: TurnState, *, config: RunnableConfig | None = None) -> dict[str, Any]:
        """Run multi-group plans sequentially in plan order, calling each group at most once."""
        inp = self._input(state)
        child_config = propagate_config(config)
        intent = state.get("intent") or {}
        plan = state.get("plan") or []
        catalog = self._catalog(state)
        groups = _group_plan(plan, catalog)
        has_uc02 = any(g == GROUP_UC02 for g, _ in groups)
        verified = _verified_entities(self.memory.load_state(state["session_id"]).verified_info)

        part_cb = self._part_callbacks.get(state["run_id"])
        review_triggers = self._review_triggers() if part_cb is not None else None
        partial_suppressed = bool(review_reason(intent, triggers=review_triggers)) if part_cb is not None else True
        emitted_part_index = 0
        approved_texts: list[str] = []
        approved_latencies_ms: list[float] = []

        def emit_part(
            text: str,
            *,
            handler_label: str,
            citations: list[dict[str, Any]] | None = None,
            rag_chunks: list[Any] | None = None,
            tool_outputs: list[Any] | None = None,
            verified_info: dict[str, Any] | None = None,
            ungrounded_facts: list[str] | None = None,
            awaiting_confirmation: bool = False,
            no_info: bool = False,
        ) -> None:
            nonlocal emitted_part_index
            cleaned = (text or "").strip()
            if part_cb is None or partial_suppressed or not cleaned:
                return
            passed, reviewer_latency_ms = self._evaluate_branch_partial_gate(
                state,
                cleaned,
                intent=intent,
                review_triggers=review_triggers,
                rag_chunks=rag_chunks,
                tool_outputs=tool_outputs,
                verified_info=verified_info,
                ungrounded_facts=ungrounded_facts,
                awaiting_confirmation=awaiting_confirmation,
                no_info=no_info,
                config=child_config,
            )
            if not passed:
                return
            if self.enable_reviewer:
                approved_texts.append(cleaned)
                approved_latencies_ms.append(reviewer_latency_ms)
            payload: dict[str, Any] = {
                "index": emitted_part_index,
                "handler": handler_label,
                "text": cleaned,
                "citations": list(citations or []),
            }
            emitted_part_index += 1
            try:
                part_cb(payload)
            except Exception:  # partial emission must never fail a turn
                logger.debug("Partial callback failed for handler %s", handler_label, exc_info=True)

        parts: list[str] = []
        details: dict[str, Any] = {}
        groups_executed: list[str] = []
        uc02_ran = False
        uc03_ran = False
        uc03_degraded = False
        uc03_raw_reply = ""
        deferred_clarify: tuple[dict[str, Any], list[str]] | None = None
        skipped_all: list[dict[str, Any]] = []

        for idx, (group, steps) in enumerate(groups):
            if group == GROUP_CHITCHAT:
                chitchat_reply = self._short_chitchat(is_first=(idx == 0))
                parts.append(chitchat_reply)
                groups_executed.append(GROUP_CHITCHAT)
                emit_part(chitchat_reply, handler_label="uc01")
                continue

            if group == GROUP_UC02:
                self._emit_progress(state["run_id"], "uc02")
                faq_kwargs: dict[str, Any] = {}
                if child_config is not None and supports_kwarg(self.faq.answer, "config"):
                    faq_kwargs["config"] = child_config
                ans = self.faq.answer(inp["message"], self.workspace_id, inp["history"], **faq_kwargs)
                if ans.reply:
                    parts.append(ans.reply)
                details["citations"] = ans.citations
                details["uc02_available"] = ans.available
                details["rag"] = ans.meta
                uc02_ran = True
                groups_executed.append(GROUP_UC02)
                if ans.reply:
                    emit_part(
                        ans.reply,
                        handler_label="uc02",
                        citations=ans.citations,
                        rag_chunks=_rag_evidence({"rag": ans.meta, "citations": ans.citations}),
                        no_info=bool((ans.meta or {}).get("no_info", False)),
                    )
                continue

            skipped_steps = _skipped_steps(steps)
            supported_steps = [s for s in steps if s.get("reason") not in SKIPPED_REASONS]
            skipped_all.extend(skipped_steps)

            ready_steps: list[dict[str, Any]] = []
            blocked_steps: list[tuple[dict[str, Any], list[str]]] = []
            for s in supported_steps:
                missing = _effective_missing(s, verified)
                if missing:
                    blocked_steps.append((s, missing))
                else:
                    ready_steps.append(s)
            moved = [s for s in supported_steps if str(s.get("intent") or "") in catalog]
            only_moved = bool(moved) and len(moved) == len(supported_steps)

            if ready_steps:
                self._emit_progress(state["run_id"], "uc03")
                first_blocked = blocked_steps[0] if blocked_steps else None
                blocked_obj = first_blocked[0] if first_blocked is not None else None
                active_steps = [s for s in supported_steps if any(s is r for r in ready_steps) or s is blocked_obj]
                scoped = _scoped_uc03_intent(intent, active_steps, first_blocked=first_blocked)
                hint = _multi_uc03_hint(
                    scoped,
                    has_uc02=has_uc02,
                    has_ready=True,
                    blocked_step=first_blocked,
                    catalog=bool(moved) and not only_moved,
                )
                if skipped_steps:
                    what = _request_names([str(s.get("intent") or "") for s in skipped_steps])
                    hint = "; ".join(p for p in (hint, SKIPPED_HINT.format(what=what)) if p)
                try:
                    agent = self._get_uc03_agent()
                    run_kwargs: dict[str, Any] = {}
                    if child_config is not None and supports_kwarg(agent.run, "config"):
                        run_kwargs["config"] = child_config
                    out = agent.run(
                        message=inp["message"],
                        session_id=state["session_id"],
                        run_id=state["run_id"],
                        intent_hint=hint,
                        intent_result=scoped,
                        defer_confirmation_reminder=True,
                        **run_kwargs,
                    )
                    if getattr(agent, "_memory", None) is not self.memory:
                        self.memory.invalidate_scope(state["session_id"])
                except WorkspaceUnavailable as exc:
                    logger.warning("UC-03 degraded for %s: %s", self.workspace_id, exc)
                    degraded_parts: list[str] = []
                    unsupported = [s for s in skipped_steps if s.get("reason") == UNSUPPORTED]
                    if unsupported:
                        skipped_text = self._skipped_reply(unsupported)
                        parts.append(skipped_text)
                        degraded_parts.append(skipped_text)
                    maintenance_text = self._maintenance_reply()
                    parts.append(maintenance_text)
                    degraded_parts.append(maintenance_text)
                    details.update(
                        {
                            "tool_calls_count": 0,
                            "tool_outputs": [],
                            "workspace_unavailable": True,
                        }
                    )
                    uc03_degraded = True
                    emit_part(_join_multi_parts(degraded_parts), handler_label="uc03")
                else:
                    uc03_raw_reply = str(out.get("reply") or "")
                    kept_uc03_reply = bool(uc03_raw_reply)
                    if uc03_raw_reply:
                        parts.append(uc03_raw_reply)
                    awaiting = bool(
                        (self.memory.load_state(state["session_id"]).next_step or "").startswith(
                            "awaiting_confirmation"
                        )
                    )
                    details.update(
                        {
                            "tool_calls_count": out.get("tool_calls_count", 0),
                            "tool_outputs": out.get("tool_outputs") or [],
                            "verified_info": _sanitize_verified_info_for_details(out.get("verified_info")),
                            "ungrounded_facts": out.get("ungrounded_facts") or [],
                            "awaiting_confirmation": awaiting,
                            "fast_path": out.get("fast_path") or {},
                            "compaction": mask_payload_local(
                                out.get("compaction") or {}, workspace_id=self.workspace_id
                            ),
                        }
                    )
                    if out.get("pending_confirmation_reminder"):
                        details["append_confirmation_reminder"] = True
                    uc03_ran = True
                    groups_executed.append(GROUP_UC03)
                    fallback_ans: FaqAnswer | None = None
                    if moved and not awaiting and not _found_items(out.get("tool_outputs")):
                        if only_moved and uc03_raw_reply and parts and parts[-1] == uc03_raw_reply:
                            parts.pop()
                            kept_uc03_reply = False
                        if not has_uc02:
                            # Same rule as _uc03: the catalog found nothing, the knowledge base answers the price part.
                            self._emit_progress(state["run_id"], "uc02")
                            fallback_ans = self._catalog_answer(state, config=child_config)
                            if fallback_ans.reply:
                                parts.append(fallback_ans.reply)
                            details.update(self._kb_details(fallback_ans))
                            uc02_ran = True
                            groups_executed.append(GROUP_UC02)
                    after_uc03_text = ""
                    if skipped_steps:  # after UC-03's answer, unless it already said so
                        after_uc03_text = self._after_uc03(uc03_raw_reply, skipped_steps)
                        parts.append(after_uc03_text)

                    # Emit completed branch part(s) only after catalog fallback has resolved.
                    if kept_uc03_reply:
                        uc03_part_text = _join_multi_parts(
                            [p for p in (uc03_raw_reply, after_uc03_text if fallback_ans is None else "") if p]
                        )
                        emit_part(
                            uc03_part_text,
                            handler_label="uc03",
                            tool_outputs=details.get("tool_outputs") or [],
                            verified_info=details.get("verified_info") or {},
                            ungrounded_facts=details.get("ungrounded_facts") or [],
                            awaiting_confirmation=awaiting,
                        )
                    if fallback_ans is not None and fallback_ans.reply:
                        fallback_part_text = _join_multi_parts([p for p in (fallback_ans.reply, after_uc03_text) if p])
                        emit_part(
                            fallback_part_text,
                            handler_label="uc02",
                            citations=fallback_ans.citations,
                            rag_chunks=_rag_evidence({"rag": fallback_ans.meta, "citations": fallback_ans.citations}),
                            no_info=bool((fallback_ans.meta or {}).get("no_info", False)),
                        )
                    elif not kept_uc03_reply and after_uc03_text:
                        emit_part(after_uc03_text, handler_label="uc01")
            else:
                if skipped_steps:  # UC-03 does not run for this group: the fixed reply covers them
                    skipped_text = self._skipped_reply(skipped_steps)
                    parts.append(skipped_text)
                    emit_part(skipped_text, handler_label="uc01")
                if blocked_steps and deferred_clarify is None:
                    deferred_clarify = blocked_steps[0]

        if deferred_clarify is not None:
            step, missing = deferred_clarify
            parts.append(
                _clarify_question(
                    step,
                    missing,
                    profile=inp.get("profile"),
                    invalid_fields=inp.get("invalid_fields"),
                )
            )

        draft = _join_multi_parts(parts)
        details["groups_executed"] = groups_executed
        if self.enable_reviewer and draft and approved_texts and _join_multi_parts(approved_texts) == draft:
            details["uc08_pre_approved"] = {
                "approved": True,
                "branch_count": len(approved_texts),
                "total_reviewer_latency_ms": round(sum(approved_latencies_ms), 3),
            }
        offer = _offer_value(skipped_all) if skipped_all else None
        awaiting = bool(details.get("awaiting_confirmation"))
        if offer:
            details["unsupported"] = {"requests": offer.split(","), "ticket_offer": not awaiting}
            if any(s.get("reason") == META_DOWN for s in skipped_all):
                details["workspace_unavailable"] = True

        if uc03_ran:
            if draft != uc03_raw_reply:
                self._replace_reply(state, uc03_raw_reply, draft)
            if offer and not awaiting:
                self._offer_ticket(state, offer)
        else:
            self._mark_pending_confirmation(state, details)
            self._remember_turn(state, draft, ticket_offer=offer)

        handler = "uc03" if (uc03_ran or uc03_degraded) else ("uc02" if uc02_ran else "uc01")
        return {"handler": handler, "draft": draft, "details": details}

    async def _amulti_intent(self, state: TurnState, *, config: RunnableConfig | None = None) -> dict[str, Any]:
        """Async version of _multi_intent calling uc02/uc03 async entry points sequentially in plan order."""
        inp = self._input(state)
        child_config = propagate_config(config)
        intent = state.get("intent") or {}
        plan = state.get("plan") or []
        catalog = self._catalog(state)
        groups = _group_plan(plan, catalog)
        has_uc02 = any(g == GROUP_UC02 for g, _ in groups)
        loaded_state = await asyncio.to_thread(self.memory.load_state, state["session_id"])
        verified = _verified_entities(loaded_state.verified_info)

        part_cb = self._part_callbacks.get(state["run_id"])
        review_triggers = self._review_triggers() if part_cb is not None else None
        partial_suppressed = bool(review_reason(intent, triggers=review_triggers)) if part_cb is not None else True
        emitted_part_index = 0
        approved_texts: list[str] = []
        approved_latencies_ms: list[float] = []

        async def emit_part(
            text: str,
            *,
            handler_label: str,
            citations: list[dict[str, Any]] | None = None,
            rag_chunks: list[Any] | None = None,
            tool_outputs: list[Any] | None = None,
            verified_info: dict[str, Any] | None = None,
            ungrounded_facts: list[str] | None = None,
            awaiting_confirmation: bool = False,
            no_info: bool = False,
        ) -> None:
            nonlocal emitted_part_index
            cleaned = (text or "").strip()
            if part_cb is None or partial_suppressed or not cleaned:
                return
            passed, reviewer_latency_ms = await asyncio.to_thread(
                self._evaluate_branch_partial_gate,
                state,
                cleaned,
                intent=intent,
                review_triggers=review_triggers,
                rag_chunks=rag_chunks,
                tool_outputs=tool_outputs,
                verified_info=verified_info,
                ungrounded_facts=ungrounded_facts,
                awaiting_confirmation=awaiting_confirmation,
                no_info=no_info,
                config=child_config,
            )
            if not passed:
                return
            if self.enable_reviewer:
                approved_texts.append(cleaned)
                approved_latencies_ms.append(reviewer_latency_ms)
            payload: dict[str, Any] = {
                "index": emitted_part_index,
                "handler": handler_label,
                "text": cleaned,
                "citations": list(citations or []),
            }
            emitted_part_index += 1
            try:
                part_cb(payload)
            except Exception:  # partial emission must never fail a turn
                logger.debug("Partial callback failed for handler %s", handler_label, exc_info=True)

        parts: list[str] = []
        details: dict[str, Any] = {}
        groups_executed: list[str] = []
        uc02_ran = False
        uc03_ran = False
        uc03_degraded = False
        uc03_raw_reply = ""
        deferred_clarify: tuple[dict[str, Any], list[str]] | None = None
        skipped_all: list[dict[str, Any]] = []

        for idx, (group, steps) in enumerate(groups):
            if group == GROUP_CHITCHAT:
                chitchat_reply = self._short_chitchat(is_first=(idx == 0))
                parts.append(chitchat_reply)
                groups_executed.append(GROUP_CHITCHAT)
                await emit_part(chitchat_reply, handler_label="uc01")
                continue

            if group == GROUP_UC02:
                self._emit_progress(state["run_id"], "uc02")
                aanswer_fn = getattr(self.faq, "aanswer", None)
                target_fn = aanswer_fn if aanswer_fn is not None else self.faq.answer
                faq_kwargs: dict[str, Any] = {}
                if child_config is not None and supports_kwarg(target_fn, "config"):
                    faq_kwargs["config"] = child_config
                ans = await acall_maybe_async(
                    aanswer_fn,
                    self.faq.answer,
                    inp["message"],
                    self.workspace_id,
                    inp["history"],
                    **faq_kwargs,
                )
                if ans.reply:
                    parts.append(ans.reply)
                details["citations"] = ans.citations
                details["uc02_available"] = ans.available
                details["rag"] = ans.meta
                uc02_ran = True
                groups_executed.append(GROUP_UC02)
                if ans.reply:
                    await emit_part(
                        ans.reply,
                        handler_label="uc02",
                        citations=ans.citations,
                        rag_chunks=_rag_evidence({"rag": ans.meta, "citations": ans.citations}),
                        no_info=bool((ans.meta or {}).get("no_info", False)),
                    )
                continue

            skipped_steps = _skipped_steps(steps)
            supported_steps = [s for s in steps if s.get("reason") not in SKIPPED_REASONS]
            skipped_all.extend(skipped_steps)

            ready_steps: list[dict[str, Any]] = []
            blocked_steps: list[tuple[dict[str, Any], list[str]]] = []
            for s in supported_steps:
                missing = _effective_missing(s, verified)
                if missing:
                    blocked_steps.append((s, missing))
                else:
                    ready_steps.append(s)
            moved = [s for s in supported_steps if str(s.get("intent") or "") in catalog]
            only_moved = bool(moved) and len(moved) == len(supported_steps)

            if ready_steps:
                self._emit_progress(state["run_id"], "uc03")
                first_blocked = blocked_steps[0] if blocked_steps else None
                blocked_obj = first_blocked[0] if first_blocked is not None else None
                active_steps = [s for s in supported_steps if any(s is r for r in ready_steps) or s is blocked_obj]
                scoped = _scoped_uc03_intent(intent, active_steps, first_blocked=first_blocked)
                hint = _multi_uc03_hint(
                    scoped,
                    has_uc02=has_uc02,
                    has_ready=True,
                    blocked_step=first_blocked,
                    catalog=bool(moved) and not only_moved,
                )
                if skipped_steps:
                    what = _request_names([str(s.get("intent") or "") for s in skipped_steps])
                    hint = "; ".join(p for p in (hint, SKIPPED_HINT.format(what=what)) if p)
                try:
                    agent = await asyncio.to_thread(self._get_uc03_agent)
                    arun_fn = getattr(agent, "arun", None)
                    target_fn = arun_fn if arun_fn is not None else agent.run
                    run_kwargs: dict[str, Any] = {}
                    if child_config is not None and supports_kwarg(target_fn, "config"):
                        run_kwargs["config"] = child_config
                    out = await acall_maybe_async(
                        arun_fn,
                        agent.run,
                        message=inp["message"],
                        session_id=state["session_id"],
                        run_id=state["run_id"],
                        intent_hint=hint,
                        intent_result=scoped,
                        defer_confirmation_reminder=True,
                        **run_kwargs,
                    )
                except WorkspaceUnavailable as exc:
                    logger.warning("UC-03 degraded for %s: %s", self.workspace_id, exc)
                    degraded_parts: list[str] = []
                    unsupported = [s for s in skipped_steps if s.get("reason") == UNSUPPORTED]
                    if unsupported:
                        skipped_text = self._skipped_reply(unsupported)
                        parts.append(skipped_text)
                        degraded_parts.append(skipped_text)
                    maintenance_text = self._maintenance_reply()
                    parts.append(maintenance_text)
                    degraded_parts.append(maintenance_text)
                    details.update(
                        {
                            "tool_calls_count": 0,
                            "tool_outputs": [],
                            "workspace_unavailable": True,
                        }
                    )
                    uc03_degraded = True
                    await emit_part(_join_multi_parts(degraded_parts), handler_label="uc03")
                else:
                    uc03_raw_reply = str(out.get("reply") or "")
                    kept_uc03_reply = bool(uc03_raw_reply)
                    if uc03_raw_reply:
                        parts.append(uc03_raw_reply)
                    if getattr(agent, "_memory", None) is not self.memory:
                        self.memory.invalidate_scope(state["session_id"])
                    after_state = await asyncio.to_thread(self.memory.load_state, state["session_id"])
                    awaiting = bool((after_state.next_step or "").startswith("awaiting_confirmation"))
                    details.update(
                        {
                            "tool_calls_count": out.get("tool_calls_count", 0),
                            "tool_outputs": out.get("tool_outputs") or [],
                            "verified_info": _sanitize_verified_info_for_details(out.get("verified_info")),
                            "ungrounded_facts": out.get("ungrounded_facts") or [],
                            "awaiting_confirmation": awaiting,
                            "fast_path": out.get("fast_path") or {},
                            "compaction": mask_payload_local(
                                out.get("compaction") or {}, workspace_id=self.workspace_id
                            ),
                        }
                    )
                    if out.get("pending_confirmation_reminder"):
                        details["append_confirmation_reminder"] = True
                    uc03_ran = True
                    groups_executed.append(GROUP_UC03)
                    fallback_ans: FaqAnswer | None = None
                    if moved and not awaiting and not _found_items(out.get("tool_outputs")):
                        if only_moved and uc03_raw_reply and parts and parts[-1] == uc03_raw_reply:
                            parts.pop()
                            kept_uc03_reply = False
                        if not has_uc02:
                            self._emit_progress(state["run_id"], "uc02")
                            fallback_ans = await self._acatalog_answer(state, config=child_config)
                            if fallback_ans.reply:
                                parts.append(fallback_ans.reply)
                            details.update(self._kb_details(fallback_ans))
                            uc02_ran = True
                            groups_executed.append(GROUP_UC02)
                    after_uc03_text = ""
                    if skipped_steps:
                        after_uc03_text = self._after_uc03(uc03_raw_reply, skipped_steps)
                        parts.append(after_uc03_text)

                    if kept_uc03_reply:
                        uc03_part_text = _join_multi_parts(
                            [p for p in (uc03_raw_reply, after_uc03_text if fallback_ans is None else "") if p]
                        )
                        await emit_part(
                            uc03_part_text,
                            handler_label="uc03",
                            tool_outputs=details.get("tool_outputs") or [],
                            verified_info=details.get("verified_info") or {},
                            ungrounded_facts=details.get("ungrounded_facts") or [],
                            awaiting_confirmation=awaiting,
                        )
                    if fallback_ans is not None and fallback_ans.reply:
                        fallback_part_text = _join_multi_parts([p for p in (fallback_ans.reply, after_uc03_text) if p])
                        await emit_part(
                            fallback_part_text,
                            handler_label="uc02",
                            citations=fallback_ans.citations,
                            rag_chunks=_rag_evidence({"rag": fallback_ans.meta, "citations": fallback_ans.citations}),
                            no_info=bool((fallback_ans.meta or {}).get("no_info", False)),
                        )
                    elif not kept_uc03_reply and after_uc03_text:
                        await emit_part(after_uc03_text, handler_label="uc01")
            else:
                if skipped_steps:
                    skipped_text = self._skipped_reply(skipped_steps)
                    parts.append(skipped_text)
                    await emit_part(skipped_text, handler_label="uc01")
                if blocked_steps and deferred_clarify is None:
                    deferred_clarify = blocked_steps[0]

        if deferred_clarify is not None:
            step, missing = deferred_clarify
            parts.append(
                _clarify_question(
                    step,
                    missing,
                    profile=inp.get("profile"),
                    invalid_fields=inp.get("invalid_fields"),
                )
            )

        draft = _join_multi_parts(parts)
        details["groups_executed"] = groups_executed
        if self.enable_reviewer and draft and approved_texts and _join_multi_parts(approved_texts) == draft:
            details["uc08_pre_approved"] = {
                "approved": True,
                "branch_count": len(approved_texts),
                "total_reviewer_latency_ms": round(sum(approved_latencies_ms), 3),
            }
        offer = _offer_value(skipped_all) if skipped_all else None
        awaiting = bool(details.get("awaiting_confirmation"))
        if offer:
            details["unsupported"] = {"requests": offer.split(","), "ticket_offer": not awaiting}
            if any(s.get("reason") == META_DOWN for s in skipped_all):
                details["workspace_unavailable"] = True

        if uc03_ran:
            if draft != uc03_raw_reply:
                await asyncio.to_thread(self._replace_reply, state, uc03_raw_reply, draft)
            if offer and not awaiting:
                await asyncio.to_thread(self._offer_ticket, state, offer)
        else:
            self._mark_pending_confirmation(state, details)
            await asyncio.to_thread(self._remember_turn, state, draft, ticket_offer=offer)

        handler = "uc03" if (uc03_ran or uc03_degraded) else ("uc02" if uc02_ran else "uc01")
        return {"handler": handler, "draft": draft, "details": details}

    def _uc08_review(self, state: TurnState, *, config: RunnableConfig | None = None) -> dict[str, Any]:
        """UC-08 Multi-Agent Reviewer node: inspects draft in read-only mode (up to 2 revision rounds)."""
        details = dict(state.get("details") or {})
        pre_approved = details.pop("uc08_pre_approved", None)
        draft = state.get("draft") or ""
        if not draft:
            return {"draft": draft, "details": details}

        rag_meta = details.get("rag") or {}
        child_config = propagate_config(config)
        review_mode = "llm" if self.reviewer.llm is not None else "deterministic"
        with langfuse_observation(
            "bizcare.uc08.review",
            as_type="guardrail",
            input={
                "workspace_id": self.workspace_id,
                "session_id": state["session_id"],
                "draft": draft,
                "no_info": bool(rag_meta.get("no_info", False)),
            },
            metadata={
                "workspace_id": self.workspace_id,
                "session_id": state["session_id"],
                "run_id": state.get("run_id"),
                "review_mode": review_mode,
                "max_rounds": 2,
            },
            trace_callback=child_config,
        ) as review_obs:
            if isinstance(pre_approved, Mapping) and pre_approved.get("approved") is True:
                exceeds_max_chars = False
                try:
                    voice_rules = extract_brand_voice_rules(
                        self.workspace_id,
                        session_id=state["session_id"],
                        llm=self.reviewer.llm,
                        config=child_config,
                    )
                    exceeds_max_chars = voice_rules.max_chars is not None and len(draft.strip()) > voice_rules.max_chars
                except Exception:  # fail closed to full review if brand-voice rule lookup fails
                    logger.debug("Brand-voice max_chars check failed during UC-08 short-circuit", exc_info=True)
                    exceeds_max_chars = True

                if not exceeds_max_chars:
                    reviewer_role = getattr(getattr(self.reviewer, "permissions", None), "role", "uc08_reply_reviewer")
                    total_latency_ms = max(0.0, round(float(pre_approved.get("total_reviewer_latency_ms") or 0.0), 3))
                    trace = CoordinationTrace(
                        reviewer_role=str(reviewer_role),
                        read_only_enforced=True,
                        max_rounds=2,
                        rounds_used=0,
                        rounds=[],
                        final_verdict="approve",
                        final_reply=draft,
                        used_fallback=False,
                        total_reviewer_latency_ms=total_latency_ms,
                    )
                    details["uc08_review"] = mask_payload_local(trace.model_dump(), workspace_id=self.workspace_id)
                    update_langfuse_observation(
                        review_obs,
                        output={
                            "final_verdict": "approve",
                            "agent_halted": False,
                            "send_permitted": True,
                            "revised": False,
                        },
                        metadata={
                            "review_mode": review_mode,
                            "final_verdict": "approve",
                            "rounds_used": 0,
                            "total_reviewer_latency_ms": trace.total_reviewer_latency_ms,
                            "integrity_failed": False,
                            "confirmation_disarmed": False,
                            "escalation_reason": None,
                            "agent_halted": False,
                            "send_permitted": True,
                            "reused_branch_reviews": True,
                            "branch_count": int(pre_approved.get("branch_count") or 0),
                        },
                    )
                    return {
                        "draft": draft,
                        "details": details,
                        "review_verdict": "approve",
                        "send_permitted": True,
                    }

            # `rag.retrieved` is deliberately text-free for the trace, so the reviewer would have no
            # evidence to ground figures in. `evidence` carries the full chunks, and the verified
            # citation quotes are source passages too, so both are safe grounding evidence.
            rag_chunks = _rag_evidence(details)
            ctx = ReviewContext(
                workspace_id=self.workspace_id,
                session_id=state["session_id"],
                customer_message=self._input(state)["message"],
                draft=draft,
                rag_chunks=list(rag_chunks),
                tool_outputs=list(details.get("tool_outputs") or []),
                verified_info=dict(details.get("verified_info") or {}),
                conversation_history=list(self._input(state).get("history") or []),
                no_info=bool(rag_meta.get("no_info", False)),
            )
            try:
                trace = run_review_loop(self.reviewer, ctx, max_rounds=2, llm=self.reviewer.llm, config=child_config)
            except Exception as exc:
                update_langfuse_observation(
                    review_obs,
                    level="ERROR",
                    status_message=type(exc).__name__,
                )
                raise
            details["uc08_review"] = mask_payload_local(trace.model_dump(), workspace_id=self.workspace_id)

            if trace.final_verdict == "approve":
                integrity_errors = (
                    validate_revision_integrity(draft, trace.final_reply, ctx) if trace.final_reply != draft else []
                )
                if not integrity_errors:
                    if trace.final_reply != draft:
                        self._replace_reply(state, draft, trace.final_reply)
                    update_langfuse_observation(
                        review_obs,
                        output={
                            "final_verdict": "approve",
                            "agent_halted": False,
                            "send_permitted": True,
                            "revised": trace.final_reply != draft,
                        },
                        metadata={
                            "review_mode": review_mode,
                            "final_verdict": "approve",
                            "rounds_used": trace.rounds_used,
                            "total_reviewer_latency_ms": trace.total_reviewer_latency_ms,
                            "integrity_failed": False,
                            "confirmation_disarmed": False,
                            "escalation_reason": None,
                            "agent_halted": False,
                            "send_permitted": True,
                        },
                    )
                    return {
                        "draft": trace.final_reply,
                        "details": details,
                        "review_verdict": "approve",
                        "send_permitted": True,
                    }

                reason = "post-edit integrity failed: " + "; ".join(integrity_errors)
                logger.warning("UC-08 orchestrator post-edit integrity gate rejected revised draft: %s", reason)
                disarmed = self._disarm_pending_confirmation(
                    state,
                    reason="[system_disarmed:uc08_halt]",
                    config=child_config,
                )
                if disarmed:
                    details["awaiting_confirmation"] = False
                    details.pop("append_confirmation_reminder", None)
                    halted_reply = f"{SAFE_FALLBACK_REPLY}\n\n{PENDING_CONFIRMATION_DISARMED_NOTICE}"
                else:
                    halted_reply = SAFE_FALLBACK_REPLY
                trace = trace.model_copy(
                    update={
                        "final_verdict": "block",
                        "final_reply": halted_reply,
                        "used_fallback": True,
                        "integrity_failed": True,
                        "fallback_reason": reason,
                    }
                )
                details["uc08_review"] = mask_payload_local(trace.model_dump(), workspace_id=self.workspace_id)
                details["human_review_escalation"] = True
                details["uc08_escalation_reason"] = reason
                self._replace_reply(state, draft, halted_reply)
                update_langfuse_observation(
                    review_obs,
                    output={
                        "final_verdict": "block",
                        "agent_halted": True,
                        "send_permitted": False,
                        "used_fallback": True,
                    },
                    metadata={
                        "review_mode": review_mode,
                        "final_verdict": "block",
                        "rounds_used": trace.rounds_used,
                        "total_reviewer_latency_ms": trace.total_reviewer_latency_ms,
                        "integrity_failed": True,
                        "confirmation_disarmed": bool(disarmed),
                        "escalation_reason": reason,
                        "agent_halted": True,
                        "send_permitted": False,
                    },
                    level="WARNING",
                    status_message=reason,
                )
                return {
                    "draft": halted_reply,
                    "details": details,
                    "review_verdict": "block",
                    "agent_halted": True,
                    "send_permitted": False,
                }

            # EV-REVIEW-07 / Block / Revision failure: ngắt agent + câu an toàn mặc định đề nghị tạo ticket
            # (BizCare §3.8.a, §3.8.c)
            disarmed = self._disarm_pending_confirmation(
                state,
                reason="[system_disarmed:uc08_halt]",
                config=child_config,
            )
            if disarmed:
                details["awaiting_confirmation"] = False
                details.pop("append_confirmation_reminder", None)
                halted_reply = f"{SAFE_FALLBACK_REPLY}\n\n{PENDING_CONFIRMATION_DISARMED_NOTICE}"
            else:
                halted_reply = SAFE_FALLBACK_REPLY
            self._replace_reply(state, draft, halted_reply)
            escalated = bool(trace.integrity_failed or trace.fallback_reason)
            escalation_reason: str | None = None
            if escalated:
                escalation_reason = trace.fallback_reason or "uc08_revision_failed"
                details["human_review_escalation"] = True
                details["uc08_escalation_reason"] = escalation_reason
            send_permitted = not trace.integrity_failed
            update_langfuse_observation(
                review_obs,
                output={
                    "final_verdict": trace.final_verdict,
                    "agent_halted": True,
                    "send_permitted": send_permitted,
                    "used_fallback": trace.used_fallback,
                },
                metadata={
                    "review_mode": review_mode,
                    "final_verdict": trace.final_verdict,
                    "rounds_used": trace.rounds_used,
                    "total_reviewer_latency_ms": trace.total_reviewer_latency_ms,
                    "integrity_failed": bool(trace.integrity_failed),
                    "confirmation_disarmed": bool(disarmed),
                    "escalation_reason": escalation_reason,
                    "agent_halted": True,
                    "send_permitted": send_permitted,
                },
                level="WARNING",
                status_message=escalation_reason or trace.final_verdict,
            )
            return {
                "draft": halted_reply,
                "details": details,
                "review_verdict": trace.final_verdict,
                "agent_halted": True,
                # Never set send_permitted=True when a revised draft failed post-edit integrity validation.
                "send_permitted": send_permitted,
            }

    def _check_review(self, state: TurnState, *, config: RunnableConfig | None = None) -> dict[str, Any]:
        if state.get("agent_halted"):
            return {"review_reason": None}
        details = state.get("details") or {}
        ungrounded = details.get("ungrounded_facts") or []
        if ungrounded:
            # Re-ground the FINAL draft (after any UC-08 revision), not UC-03's pre-review facts.
            # A stale list otherwise forces a needless human review whose reason no longer matches
            # the reply the customer receives (BizCare §3.6/§3.8). Same evidence seam as the reviewer.
            rag = _rag_evidence(details)
            customer_texts = [self._input(state)["message"]] + [
                (
                    str(m.get("content") or "")
                    if isinstance(m, dict) and str(m.get("role") or "").lower() in ("user", "customer", "human")
                    else (m if isinstance(m, str) else "")
                )
                for m in (self._input(state).get("history") or [])
            ]
            ungrounded = find_ungrounded_facts(
                state.get("draft") or "",
                grounding_evidence(
                    self.workspace_id,
                    details.get("tool_outputs") or [],
                    rag_chunks=rag,
                    verified_info=details.get("verified_info"),
                ),
                customer_text="\n".join(t for t in customer_texts if t),
            )
        reason = review_reason(
            state.get("intent"),
            ungrounded_facts=ungrounded,
            awaiting_confirmation=bool(details.get("awaiting_confirmation")),
            triggers=self._review_triggers(),
        )
        result: dict[str, Any] = {"review_reason": reason}
        if not reason and details.get("append_confirmation_reminder"):
            clean_draft = state.get("draft") or ""
            updated_details = dict(details)
            updated_details.pop("append_confirmation_reminder", None)
            final_draft = self._with_pending_confirmation(state, clean_draft, updated_details, config=config)
            if final_draft != clean_draft:
                self._replace_reply(state, clean_draft, final_draft)
            result["draft"] = final_draft
            result["details"] = updated_details
        return result

    def _review_triggers(self) -> frozenset[str] | None:
        """The owner's review triggers (agent.yaml, portal), read every turn so a change applies to the next reply."""
        try:
            return frozenset(str(t) for t in load_agent_config(self.workspace_id).review_triggers)
        except ConfigError as exc:
            logger.warning("Review triggers of %s unreadable, using all of them: %s", self.workspace_id, exc)
            return None

    def _open_review(self, state: TurnState, *, config: RunnableConfig | None = None) -> dict[str, Any]:
        intent = state.get("intent") or {}
        details = dict(state.get("details") or {})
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
                citations=list(details.get("citations") or []),
            )
        )
        child_config = propagate_config(config)
        disarmed = self._disarm_pending_confirmation(
            state,
            reason="[system_disarmed:human_review_pause]",
            config=child_config,
        )
        if disarmed:
            details["awaiting_confirmation"] = False
            details.pop("append_confirmation_reminder", None)
            holding_reply = f"{HOLDING_REPLY}\n\n{PENDING_CONFIRMATION_DISARMED_NOTICE}"
            details["holding_reply"] = holding_reply
        else:
            holding_reply = HOLDING_REPLY
        # Khách chưa thấy bản nháp: trong bộ nhớ hội thoại thay nó bằng câu "đang chờ nhân viên".
        self._replace_reply(state, state["draft"], holding_reply)
        logger.info(
            "Turn %s paused for staff review %s (%s)",
            state["run_id"],
            review.review_id,
            review.reason,
        )
        out: dict[str, Any] = {"review_id": review.review_id}
        if disarmed:
            out["details"] = details
        return out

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
        holding_reply = details.get("holding_reply") or HOLDING_REPLY
        self._replace_reply(state, holding_reply, final)
        return {"reply": final}

    def _input(self, state: TurnState) -> dict[str, Any]:
        return self._inputs.setdefault(state["run_id"], {"message": state.get("message_masked", ""), "history": []})

    # ------------------------------------------------------------------ memory helpers (UC-06)
    def _remember_turn(self, state: TurnState, reply: str, *, ticket_offer: str | None = None) -> None:
        """Branches that skip UC-03 must still go into conversation memory so the next turn has context.

        `ticket_offer` (skipped intents) is kept as next_step for one turn; any other reply drops an older offer.
        """
        session = state["session_id"]
        conv = self.memory.load_state(session)
        messages = self.memory.load_messages(session)
        intent = state.get("intent") or {}
        if intent.get("primary_intent"):
            conv.primary_intent = str(intent["primary_intent"])
        conv.turn_count += 1
        if ticket_offer and not (conv.next_step or "").startswith("awaiting_confirmation"):
            conv.next_step = TICKET_OFFER + ticket_offer
        elif (conv.next_step or "").startswith(TICKET_OFFER):
            conv.next_step = None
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

    def _offer_ticket(self, state: TurnState, offer: str) -> None:
        """Keep a ticket offer after UC-03 ran this turn (UC-03 rewrites next_step at the end of every run)."""
        session = state["session_id"]
        conv = self.memory.load_state(session)
        if (conv.next_step or "").startswith("awaiting_confirmation"):
            return
        conv.next_step = TICKET_OFFER + offer
        self.memory.save_state(
            conversation_id=session,
            state=conv,
            messages=self.memory.load_messages(session),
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
