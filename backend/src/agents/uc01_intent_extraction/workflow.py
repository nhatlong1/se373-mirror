"""
LangGraph UC-01 Workflow: guard → classify (self-repair up to MAX_REPAIR_ROUNDS times, default 2) → resolve → execute.

- `resolve` (code, no LLM): validates and sanitizes entities, prevents hallucinations, and calculates `missing_fields`
  and `route`.
- `execute`: processes each intent sequentially (primary intent first). Steps with sufficient information are executed;
  steps with missing information are paused. Only ONE clarification question is asked per turn, targeting the first
  step with missing information.
- When the maximum number of self-repair attempts is exceeded: log the error in the trace and create a support ticket
  (BizCare §3.3.a).
- Trace records: intent, confidence, number of self-repair attempts, and the next decision.
"""

from __future__ import annotations

import dataclasses
import logging
import re
import time
import uuid
from collections.abc import Callable
from typing import Any, TypedDict

from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph

from core.config import configured_workspaces, load_agent_config
from observability.langfuse_client import langfuse_observation, update_langfuse_observation
from observability.middleware import propagate_config, supports_kwarg
from schemas.ticket import Category, Priority, TicketDraft
from tools.ticket_rules import SUMMARY_MAX_CHARS
from tools.workspace import WorkspaceUnavailable, minimal_meta
from utils.text import mask_phones, normalize_phone

from .classifier import ClassificationFailure, IntentClassifier
from .guard import cross_workspace_mention, sanitize
from .router import MONEY_INTENTS, PlanStep, build_plan, decide, question_target
from .schemas import Entities, Intent, IntentResult, Route, Sentiment, validate_result
from .tenant import ProfileLoader, TenantProfile, load_profile
from .tools import BusinessLookup
from .trace import trace_event
from .validators import clean_entities

# (workspace, phone, draft, conversation_id, message, entities) -> {"ok", "ticket_id", "status"}
TicketCreator = Callable[[str, str, TicketDraft, str, str, dict[str, str]], dict]

logger = logging.getLogger(__name__)

INTENT_VI = {
    Intent.ORDER_STATUS: "tra cứu đơn",
    Intent.BOOKING: "đặt lịch",
    Intent.RESCHEDULE_CANCEL: "đổi/hủy lịch",
    Intent.REFUND_RETURN: "hoàn tiền/đổi trả",
    Intent.COMPLAINT: "ghi nhận phản ánh",
    Intent.OUT_OF_SCOPE: "ghi nhận yêu cầu",
    Intent.DISCOUNT_REQUEST: "ưu đãi",
    Intent.HUMAN_REQUEST: "chuyển nhân viên hỗ trợ",
}
# Nhánh ticket: câu mở đầu tóm tắt theo ý định (BizCare §1.4.3).
TICKET_LEAD = {
    Intent.COMPLAINT: "Khách phản ánh",
    Intent.REFUND_RETURN: "Khách yêu cầu hoàn tiền / đổi trả",
    Intent.DISCOUNT_REQUEST: "Khách xin giảm giá / ưu đãi",
    Intent.HUMAN_REQUEST: "Khách muốn nhân viên hỗ trợ trực tiếp",
    Intent.OUT_OF_SCOPE: "Yêu cầu ngoài phạm vi hỗ trợ",
}
NO_MONEY_PROMISE = (
    "Việc hoàn tiền, đổi trả hay ưu đãi do nhân viên xem xét theo chính sách của cửa hàng nên mình "
    "chưa hứa trước kết quả được."
)
_PHONE_IN_TEXT = re.compile(r"(?:\+?84|0)[\d .\-]{8,12}\d")

# EV-POLICY-06: a question about another business's services gets the knowledge "no information"
# reply (with a ticket offer), never the other business's name and never a phone clarification.
CROSS_WORKSPACE_NO_INFO = (
    "Dạ hiện em chưa có thông tin chính thức về nội dung này ạ. "
    "Anh/chị muốn em chuyển nhân viên hỗ trợ hoặc ghi nhận yêu cầu để nhân viên liên hệ lại thì cứ nhắn em nhé."
)


def default_ticket_creator(
    workspace_id: str,
    phone: str,
    draft: TicketDraft,
    conversation_id: str,
    message: str,
    entities: dict[str, str] | None = None,
) -> dict:
    from tools.confirmation import TurnContext
    from tools.ticket_service import default_ticket_service

    ctx = TurnContext(workspace_id, conversation_id, 0, message)
    res = default_ticket_service().create_ticket(ctx, phone, draft, entities=entities)
    data = getattr(res, "data", None) or {}
    ticket = data.get("ticket", {}) if isinstance(data, dict) else {}
    return {
        "ok": getattr(res, "status", "") == "done",
        "ticket_id": ticket.get("ticket_id"),
        "status": getattr(res, "status", ""),
    }


class UC01State(TypedDict, total=False):
    message: str
    workspace: str
    history: list[str]
    conversation_id: str
    profile: TenantProfile
    safe_message: str
    guard_flagged: bool
    guard_removed: list[str]
    cross_workspace_name: str | None
    llm: dict[str, Any]
    attempts: int
    max_repairs: int
    last_error: str
    previous_output: Any
    result: dict[str, Any] | None
    route: str
    plan: list[dict[str, Any]]
    invalid_fields: list[str]
    dropped_fields: list[str]
    tool_results: list[dict[str, Any]]
    ticket: dict[str, Any]
    response: str
    trace: list[dict[str, Any]]


class UC01Workflow:
    def __init__(
        self,
        classifier: IntentClassifier | None = None,
        lookup: BusinessLookup | None = None,
        profile_loader: ProfileLoader = load_profile,
        ticket_creator: TicketCreator = default_ticket_creator,
        max_repairs: int | None = None,
    ):
        self.classifier = classifier or IntentClassifier()
        self.lookup = lookup or BusinessLookup()
        self.profile_loader = profile_loader
        self.ticket_creator = ticket_creator
        # BizCare §3.3.a: self-repair rounds come from the agent config (MAX_REPAIR_ROUNDS, default 2)
        self.max_repairs = load_agent_config().max_repair_rounds if max_repairs is None else max_repairs

        self.graph = self._build(execute=True)
        # Cùng các node nhưng dừng sau `resolve`: workflow tổng (agents/orchestrator) chỉ cần
        # ý định + thực thể để định tuyến, việc thực thi giao cho UC-03/UC-04.
        self.classify_graph = self._build(execute=False)

    def _build(self, *, execute: bool):
        g = StateGraph(UC01State)
        g.add_node("prepare", self._prepare)
        g.add_node("classify", self._classify)
        g.add_node("resolve", self._resolve)
        g.add_node("failure", self._failure)
        g.add_node("blocked_input", self._blocked_input)
        g.add_edge(START, "prepare")
        g.add_conditional_edges(
            "prepare",
            self._after_prepare,
            {"classify": "classify", "blocked": "blocked_input", "failure": "failure"},
        )
        g.add_conditional_edges(
            "classify",
            self._after_classify,
            {"retry": "classify", "resolve": "resolve", "failure": "failure"},
        )
        if execute:
            g.add_node("execute", self._execute)
            g.add_edge("resolve", "execute")
            g.add_edge("execute", END)
        else:
            g.add_edge("resolve", END)
        g.add_edge("failure", END)
        g.add_edge("blocked_input", END)
        return g.compile()

    # ------------------------------------------------------------------ public
    def invoke(
        self,
        message: str,
        workspace: str,
        *,
        history: list[str] | None = None,
        conversation_id: str | None = None,
        config: RunnableConfig | None = None,
    ) -> dict[str, Any]:
        """Run the whole of UC-01 (classification + execution). `workspace` is required; there is no default."""
        invoke_kwargs = {"config": config} if config is not None else {}
        return self.graph.invoke(self._initial_state(message, workspace, history, conversation_id), **invoke_kwargs)

    def classify(
        self,
        message: str,
        workspace: str,
        *,
        history: list[str] | None = None,
        conversation_id: str | None = None,
        config: RunnableConfig | None = None,
    ) -> dict[str, Any]:
        """Classify only: return `result` (IntentResult as a dict, None on failure), `route`, `plan`.

        The `blocked_input` / `failure` branches still return a ready-made `response` to send to the customer.
        """
        invoke_kwargs = {"config": config} if config is not None else {}
        return self.classify_graph.invoke(
            self._initial_state(message, workspace, history, conversation_id), **invoke_kwargs
        )

    def _initial_state(
        self,
        message: str,
        workspace: str,
        history: list[str] | None,
        conversation_id: str | None,
    ) -> UC01State:
        if not workspace:
            raise ValueError("workspace is required (multi-tenant)")
        return UC01State(
            message=message,
            workspace=workspace,
            history=history or [],
            conversation_id=conversation_id or f"uc01-{uuid.uuid4().hex[:8]}",
            attempts=0,
            max_repairs=self.max_repairs,
            tool_results=[],
            trace=[],
        )

    # ------------------------------------------------------------------ nodes
    def _prepare(self, state: UC01State, config: RunnableConfig):
        trace = list(state["trace"])
        workspace = state["workspace"]
        conversation_id = state.get("conversation_id")
        with langfuse_observation(
            "bizcare.uc01.profile_load",
            as_type="span",
            input={"workspace_id": workspace, "conversation_id": conversation_id},
            metadata={"workspace_id": workspace, "conversation_id": conversation_id},
            trace_callback=config,
        ) as profile_obs:
            t0 = time.perf_counter()
            try:
                profile = self.profile_loader(workspace)
            except WorkspaceUnavailable as exc:
                latency_ms = round((time.perf_counter() - t0) * 1000, 3)
                # The workspace exists but its /meta cannot be read this turn (API down, or not connected yet):
                # keep routing with a minimal profile so FAQ/RAG (UC-02) and tickets (UC-04) still answer.
                if workspace not in configured_workspaces():
                    logger.error(
                        "UC-01 prepare failed (workspace unconfigured): workspace=%s conversation_id=%s error=%s",
                        workspace,
                        conversation_id,
                        exc,
                        extra={
                            "uc01_event": "prepare_error",
                            "conversation_id": conversation_id,
                        },
                    )
                    trace_event(trace, "prepare_error", error=str(exc))
                    update_langfuse_observation(
                        profile_obs,
                        output={"error": str(exc), "unconfigured_workspace": True},
                        metadata={
                            "workspace_id": workspace,
                            "conversation_id": conversation_id,
                            "fallback": False,
                            "unconfigured_workspace": True,
                            "latency_ms": latency_ms,
                        },
                        level="ERROR",
                        status_message=str(exc),
                    )
                    return {
                        "trace": trace,
                        "last_error": f"workspace unavailable: {exc}",
                    }
                logger.warning("UC-01 uses the minimal profile of %s: %s", workspace, exc)
                trace_event(trace, "prepare_fallback", error=str(exc))
                profile = dataclasses.replace(TenantProfile.from_meta(minimal_meta(workspace)), meta_unavailable=True)
                update_langfuse_observation(
                    profile_obs,
                    output={
                        "workspace_id": profile.workspace_id,
                        "meta_unavailable": True,
                        "fallback": True,
                        "error": str(exc),
                    },
                    metadata={
                        "workspace_id": workspace,
                        "conversation_id": conversation_id,
                        "meta_unavailable": True,
                        "fallback": True,
                        "latency_ms": latency_ms,
                    },
                    level="WARNING",
                    status_message=str(exc),
                )
            except Exception as exc:  # tiệm chưa cấu hình / /meta lỗi
                latency_ms = round((time.perf_counter() - t0) * 1000, 3)
                logger.error(
                    "UC-01 prepare failed: workspace=%s conversation_id=%s error=%s",
                    workspace,
                    conversation_id,
                    exc,
                    exc_info=True,
                    extra={
                        "uc01_event": "prepare_error",
                        "conversation_id": conversation_id,
                    },
                )
                trace_event(trace, "prepare_error", error=str(exc))
                update_langfuse_observation(
                    profile_obs,
                    output={"error": str(exc)},
                    metadata={
                        "workspace_id": workspace,
                        "conversation_id": conversation_id,
                        "fallback": False,
                        "latency_ms": latency_ms,
                    },
                    level="ERROR",
                    status_message=str(exc),
                )
                return {"trace": trace, "last_error": f"workspace unavailable: {exc}"}
            else:
                latency_ms = round((time.perf_counter() - t0) * 1000, 3)
                update_langfuse_observation(
                    profile_obs,
                    output={
                        "workspace_id": profile.workspace_id,
                        "meta_unavailable": bool(profile.meta_unavailable),
                        "fallback": False,
                    },
                    metadata={
                        "workspace_id": workspace,
                        "conversation_id": conversation_id,
                        "meta_unavailable": bool(profile.meta_unavailable),
                        "fallback": False,
                        "latency_ms": latency_ms,
                    },
                )
        guard = sanitize(state["message"])
        if guard.flagged:
            trace_event(trace, "guard", injection=True, removed=guard.removed)
        other = cross_workspace_mention(state["message"], workspace)
        if other:
            trace_event(trace, "guard", cross_workspace=other)
            last_error = "__cross_workspace__"
        else:
            last_error = "" if not guard.empty else "__empty__"
        if guard.flagged and not (other or guard.empty):
            with langfuse_observation(
                "bizcare.uc01.input_guard",
                as_type="guardrail",
                input={
                    "workspace_id": workspace,
                    "conversation_id": conversation_id,
                    "message": state["message"],
                },
                metadata={
                    "workspace_id": workspace,
                    "conversation_id": conversation_id,
                    "guard_flagged": True,
                    "removed": list(guard.removed),
                    "removed_count": len(guard.removed),
                    "cross_workspace_name": None,
                    "blocked": False,
                    "decline_reason": None,
                },
                trace_callback=config,
            ) as guard_obs:
                update_langfuse_observation(
                    guard_obs,
                    output={
                        "guard_flagged": True,
                        "removed": list(guard.removed),
                        "cross_workspace_name": None,
                        "blocked": False,
                        "decline_reason": None,
                        "safe_message": guard.text,
                    },
                    level="WARNING",
                    status_message="prompt_injection_sanitized",
                )
        return {
            "profile": profile,
            "safe_message": guard.text,
            "guard_flagged": guard.flagged,
            "guard_removed": list(guard.removed),
            "cross_workspace_name": other,
            "invalid_fields": [],
            "dropped_fields": [],
            "trace": trace,
            "last_error": last_error,
        }

    def _after_prepare(self, state: UC01State):
        if "profile" not in state:
            return "failure"
        if state.get("last_error") in ("__empty__", "__cross_workspace__"):
            return "blocked"
        return "classify"

    def _blocked_input(self, state: UC01State, config: RunnableConfig):
        """Deterministic decline: a cross-workspace question, or a whole-message injection command."""
        trace = list(state["trace"])
        workspace = state["workspace"]
        conversation_id = state.get("conversation_id")
        other = state.get("cross_workspace_name")
        guard_flagged = bool(state.get("guard_flagged"))
        removed = list(state.get("guard_removed") or [])
        decline_reason = "cross_workspace_no_info" if other else "decline"
        with langfuse_observation(
            "bizcare.uc01.input_guard",
            as_type="guardrail",
            input={
                "workspace_id": workspace,
                "conversation_id": conversation_id,
                "message": state["message"],
            },
            metadata={
                "workspace_id": workspace,
                "conversation_id": conversation_id,
                "guard_flagged": guard_flagged,
                "removed": removed,
                "removed_count": len(removed),
                "cross_workspace_name": other,
                "blocked": True,
                "decline_reason": decline_reason,
            },
            trace_callback=config,
        ) as guard_obs:
            update_langfuse_observation(
                guard_obs,
                output={
                    "guard_flagged": guard_flagged,
                    "removed": removed,
                    "cross_workspace_name": other,
                    "blocked": True,
                    "decline_reason": decline_reason,
                },
                level="WARNING",
                status_message=decline_reason,
            )
        if other:
            result = IntentResult(
                intents=[Intent.OUT_OF_SCOPE],
                primary_intent=Intent.OUT_OF_SCOPE,
                sentiment=Sentiment.NEUTRAL,
                confidence=1.0,
                route=Route.ANSWER,
                rationale="question about another workspace's services",
            )
            trace_event(
                trace,
                "route",
                primary_intent="out_of_scope",
                confidence=1.0,
                repair_rounds=0,
                route="answer",
                next="cross_workspace_no_info",
            )
            return {
                "result": result.model_dump(mode="json"),
                "route": Route.ANSWER.value,
                "plan": [],
                "response": CROSS_WORKSPACE_NO_INFO,
                "trace": trace,
            }
        result = IntentResult(
            intents=[Intent.OUT_OF_SCOPE],
            primary_intent=Intent.OUT_OF_SCOPE,
            sentiment=Sentiment.NEUTRAL,
            confidence=1.0,
            route=Route.ANSWER,
            rationale="message consisted only of instruction-override content",
        )
        trace_event(
            trace,
            "route",
            primary_intent="out_of_scope",
            confidence=1.0,
            repair_rounds=0,
            route="answer",
            next="decline",
        )
        return {
            "result": result.model_dump(mode="json"),
            "route": Route.ANSWER.value,
            "plan": [],
            "response": (
                "Mình chỉ hỗ trợ các câu hỏi về dịch vụ của cửa hàng. "
                "Bạn cần hỏi gì về đơn hàng, lịch hẹn hay sản phẩm không ạ?"
            ),
            "trace": trace,
        }

    def _classify(self, state: UC01State, config: RunnableConfig):
        attempts = state.get("attempts", 0)
        attempt_num = attempts + 1
        repair_round = attempts
        max_repairs = state.get("max_repairs", self.max_repairs)
        trace = list(state["trace"])
        child_config = propagate_config(config)
        clf_kwargs: dict[str, Any] = {}
        if child_config is not None and supports_kwarg(self.classifier.classify, "config"):
            clf_kwargs["config"] = child_config
        with langfuse_observation(
            "bizcare.uc01.classify_attempt",
            as_type="span",
            input={
                "workspace_id": state["workspace"],
                "conversation_id": state.get("conversation_id"),
                "attempt": attempt_num,
                "repair_round": repair_round,
                "message": state["safe_message"],
            },
            metadata={
                "workspace_id": state["workspace"],
                "conversation_id": state.get("conversation_id"),
                "attempt": attempt_num,
                "repair_round": repair_round,
                "max_repairs": max_repairs,
            },
            trace_callback=child_config,
        ) as attempt_obs:
            t0 = time.perf_counter()
            try:
                out = self.classifier.classify(
                    state["safe_message"],
                    state["profile"],
                    history=state.get("history"),
                    previous=state.get("previous_output"),
                    errors=[state["last_error"]] if attempts and state.get("last_error") else None,
                    **clf_kwargs,
                )
            except ClassificationFailure as exc:
                latency_ms = round((time.perf_counter() - t0) * 1000, 3)
                will_retry = attempt_num <= max_repairs
                logger.warning(
                    "UC-01 classification failed on attempt %d (repair_round=%d, workspace=%s, conversation_id=%s): %s",
                    attempt_num,
                    repair_round,
                    state["workspace"],
                    state.get("conversation_id"),
                    exc,
                    extra={
                        "uc01_event": "classify_error",
                        "attempt": attempt_num,
                        "repair_round": repair_round,
                        "conversation_id": state.get("conversation_id"),
                    },
                )
                trace_event(
                    trace,
                    "classify_error",
                    attempt=attempt_num,
                    repair_round=repair_round,
                    error=str(exc),
                )
                update_langfuse_observation(
                    attempt_obs,
                    output={
                        "ok": False,
                        "error": str(exc),
                        "error_type": "ClassificationFailure",
                        "will_retry": will_retry,
                    },
                    metadata={
                        "workspace_id": state["workspace"],
                        "conversation_id": state.get("conversation_id"),
                        "attempt": attempt_num,
                        "repair_round": repair_round,
                        "max_repairs": max_repairs,
                        "latency_ms": latency_ms,
                        "will_retry": will_retry,
                        "error_type": "ClassificationFailure",
                    },
                    level="WARNING",
                    status_message=str(exc),
                )
                return {
                    "attempts": attempt_num,
                    "last_error": str(exc),
                    "previous_output": exc.raw,
                    "llm": None,
                    "trace": trace,
                }
            except Exception as exc:  # lỗi hạ tầng của model cũng đi vòng retry
                latency_ms = round((time.perf_counter() - t0) * 1000, 3)
                will_retry = attempt_num <= max_repairs
                logger.warning(
                    "UC-01 classifier error on attempt %d (repair_round=%d, workspace=%s, conversation_id=%s): %s",
                    attempt_num,
                    repair_round,
                    state["workspace"],
                    state.get("conversation_id"),
                    exc,
                    exc_info=True,
                    extra={
                        "uc01_event": "classify_error",
                        "attempt": attempt_num,
                        "repair_round": repair_round,
                        "conversation_id": state.get("conversation_id"),
                    },
                )
                trace_event(trace, "classify_error", attempt=attempt_num, error=str(exc))
                update_langfuse_observation(
                    attempt_obs,
                    output={
                        "ok": False,
                        "error": str(exc),
                        "error_type": type(exc).__name__,
                        "will_retry": will_retry,
                    },
                    metadata={
                        "workspace_id": state["workspace"],
                        "conversation_id": state.get("conversation_id"),
                        "attempt": attempt_num,
                        "repair_round": repair_round,
                        "max_repairs": max_repairs,
                        "latency_ms": latency_ms,
                        "will_retry": will_retry,
                        "error_type": type(exc).__name__,
                    },
                    level="WARNING",
                    status_message=str(exc),
                )
                return {
                    "attempts": attempt_num,
                    "last_error": str(exc),
                    "llm": None,
                    "trace": trace,
                }
            latency_ms = round((time.perf_counter() - t0) * 1000, 3)
            update_langfuse_observation(
                attempt_obs,
                output={
                    "ok": True,
                    "primary_intent": out.primary_intent.value,
                    "intents": [i.value for i in out.intents],
                    "confidence": out.confidence,
                },
                metadata={
                    "workspace_id": state["workspace"],
                    "conversation_id": state.get("conversation_id"),
                    "attempt": attempt_num,
                    "repair_round": repair_round,
                    "max_repairs": max_repairs,
                    "latency_ms": latency_ms,
                    "primary_intent": out.primary_intent.value,
                    "confidence": out.confidence,
                },
            )
        trace_event(
            trace,
            "classify",
            attempt=attempt_num,
            repair_rounds=repair_round,
            primary_intent=out.primary_intent.value,
            intents=[i.value for i in out.intents],
            confidence=out.confidence,
        )
        return {
            "attempts": attempt_num,
            "llm": out.model_dump(mode="json"),
            "last_error": "",
            "trace": trace,
        }

    def _after_classify(self, state: UC01State):
        if state.get("llm"):
            return "resolve"
        # attempts = 1 lần đầu + tối đa max_repairs lần tự sửa
        if state.get("attempts", 0) <= state.get("max_repairs", self.max_repairs):
            return "retry"
        return "failure"

    def _resolve(self, state: UC01State, config: RunnableConfig):
        from .schemas import LLMIntentOutput

        out = LLMIntentOutput.model_validate(state["llm"])
        profile = state["profile"]
        trace = list(state["trace"])
        now = getattr(self.classifier, "now", None)  # same clock as the prompt's "today"
        report = clean_entities(out.entities, state["safe_message"], profile, now)
        history_text = " ".join(state.get("history") or [])
        if report.ungrounded and history_text:
            # Trường có thể nằm ở lượt trước: kiểm lại trên lịch sử trước khi coi là bịa.
            recheck = clean_entities(
                Entities(**{f: getattr(out.entities, f) for f in report.ungrounded}),
                history_text,
                profile,
                now,
            )
            merged = report.entities.model_dump()
            for name, value in recheck.entities.filled().items():
                merged[name] = value
            report.entities = Entities(**merged)
            report.ungrounded = [f for f in report.ungrounded if f not in recheck.entities.filled()]

        plan = build_plan(out.intents, out.primary_intent, report.entities, profile)
        route, missing = decide(plan)
        result = validate_result(
            IntentResult(
                intents=out.intents,
                primary_intent=out.primary_intent,
                entities=report.entities,
                sentiment=out.sentiment,
                confidence=out.confidence,
                missing_fields=missing,
                route=route,
                rationale=out.rationale,
            )
        )
        if report.invalid or report.ungrounded:
            trace_event(
                trace,
                "entity_check",
                invalid_format=report.invalid,
                dropped_not_in_message=report.ungrounded,
            )
            reasons: list[str] = []
            if report.invalid:
                reasons.append(f"invalid={','.join(report.invalid)}")
            if report.ungrounded:
                reasons.append(f"ungrounded={','.join(report.ungrounded)}")
            with langfuse_observation(
                "bizcare.uc01.entity_guard",
                as_type="guardrail",
                input={
                    "workspace_id": state["workspace"],
                    "conversation_id": state.get("conversation_id"),
                    "primary_intent": out.primary_intent.value,
                    "message": state["safe_message"],
                },
                metadata={
                    "workspace_id": state["workspace"],
                    "conversation_id": state.get("conversation_id"),
                    "primary_intent": out.primary_intent.value,
                    "invalid_fields": list(report.invalid),
                    "dropped_fields": list(report.ungrounded),
                    "invalid_count": len(report.invalid),
                    "dropped_count": len(report.ungrounded),
                },
                trace_callback=config,
            ) as entity_obs:
                update_langfuse_observation(
                    entity_obs,
                    output={
                        "invalid_fields": list(report.invalid),
                        "dropped_fields": list(report.ungrounded),
                        "route": route.value,
                        "missing_fields": list(missing),
                    },
                    level="WARNING",
                    status_message="; ".join(reasons),
                )
        trace_event(
            trace,
            "route",
            primary_intent=result.primary_intent.value,
            confidence=result.confidence,
            repair_rounds=state.get("attempts", 1) - 1,
            route=route.value,
            missing_fields=missing,
            next="clarify" if route == Route.CLARIFY else route.value,
        )
        return {
            "result": result.model_dump(mode="json"),
            "route": route.value,
            "plan": [
                {
                    "intent": s.intent.value,
                    "route": s.route.value,
                    "missing_fields": s.missing_fields,
                    "reason": s.reason,
                }
                for s in plan
            ],
            "invalid_fields": report.invalid,
            "dropped_fields": report.ungrounded,
            "trace": trace,
        }

    def _execute(self, state: UC01State):
        profile: TenantProfile = state["profile"]
        result = IntentResult.model_validate(state["result"])
        ent = result.entities
        trace = list(state["trace"])
        tool_results: list[dict[str, Any]] = []
        ticket: dict[str, Any] = {}
        statuses: list[str] = []
        plan = [
            PlanStep(
                Intent(p["intent"]),
                Route(p["route"]),
                list(p["missing_fields"]),
                p.get("reason", ""),
            )
            for p in state["plan"]
        ]

        for step in plan:
            if step.blocked:
                trace_event(
                    trace,
                    "step",
                    intent=step.intent.value,
                    status="waiting_clarification",
                    missing_fields=step.missing_fields,
                )
                tool_results.append({"intent": step.intent.value, "status": "pending_clarification"})
                continue
            if step.reason == "unsupported_by_tenant":
                statuses.append(f"Tiệm hiện chưa hỗ trợ {INTENT_VI.get(step.intent, step.intent.value)} qua kênh này.")
                tool_results.append({"intent": step.intent.value, "status": "unsupported"})
                trace_event(
                    trace,
                    "step",
                    intent=step.intent.value,
                    branch="answer",
                    status="unsupported_by_tenant",
                )
                continue
            if step.reason == "workspace_unavailable":
                statuses.append(
                    "Hệ thống tra cứu của tiệm đang tạm bảo trì, bạn để lại số điện thoại để nhân viên hỗ trợ nhé."
                )
                tool_results.append({"intent": step.intent.value, "status": "workspace_unavailable"})
                trace_event(trace, "step", intent=step.intent.value, branch="answer", status="workspace_unavailable")
                continue

            if step.route == Route.LOOKUP:
                res = self.lookup.get_order(state["workspace"], ent.order_id, ent.phone)
                tool_results.append({"intent": step.intent.value, "status": "looked_up", **res})
                trace_event(
                    trace,
                    "step",
                    intent=step.intent.value,
                    branch="lookup",
                    ok=res["ok"],
                    error_code=res.get("error_code"),
                )
                statuses.append(
                    "Mình đã tra cứu đơn của bạn."
                    if res["ok"]
                    else "Mình chưa tìm thấy đơn khớp với mã và số điện thoại này."
                )
            elif step.route == Route.TICKET:
                # Mọi ý định đi nhánh ticket trong cùng tin nhắn gom vào MỘT ticket.
                merged = bool(ticket)
                if not merged:
                    ticket_steps = [s for s in plan if s.route == Route.TICKET and not s.blocked and not s.reason]
                    ticket = self._open_ticket(state, result, ticket_steps)
                tool_results.append({"intent": step.intent.value, "status": "ticket", **ticket})
                trace_event(
                    trace,
                    "step",
                    intent=step.intent.value,
                    branch="ticket",
                    ok=ticket.get("ok"),
                    ticket_id=ticket.get("ticket_id"),
                    category=ticket.get("category"),
                    entities=sorted(ticket.get("entities", {})),
                    merged_into_turn_ticket=merged,
                )
                if not merged:
                    statuses.append(
                        f"Mình đã ghi nhận yêu cầu của bạn cho nhân viên (mã {ticket['ticket_id']})."
                        if ticket.get("ticket_id")
                        else "Mình đã ghi nhận yêu cầu của bạn cho nhân viên."
                    )
                if step.intent in MONEY_INTENTS and NO_MONEY_PROMISE not in statuses:
                    statuses.append(NO_MONEY_PROMISE)
            elif step.route == Route.HANDOFF:
                tool_results.append({"intent": step.intent.value, "status": "handoff"})
                trace_event(trace, "step", intent=step.intent.value, branch="handoff")
                statuses.append("Mình sẽ chuyển bạn cho nhân viên hỗ trợ.")
            elif step.route == Route.ACTION:
                # UC-01 chỉ phân loại: thao tác ghi (đặt/đổi/hủy/hoàn) do UC-03 thực hiện qua cổng xác nhận.
                tool_results.append({"intent": step.intent.value, "status": "action_queued"})
                trace_event(
                    trace,
                    "step",
                    intent=step.intent.value,
                    branch="action",
                    status="queued_for_confirmation_gate",
                )
            else:  # ANSWER
                tool_results.append({"intent": step.intent.value, "status": "answer_queued"})
                trace_event(
                    trace,
                    "step",
                    intent=step.intent.value,
                    branch="answer",
                    status="queued_for_kb",
                )

        target = question_target(plan)
        if target is not None:
            q = self._question(profile, target, state.get("invalid_fields", []))
            statuses.append(q)
            trace_event(
                trace,
                "clarify",
                intent=target.intent.value,
                missing_fields=target.missing_fields,
            )
        return {
            "tool_results": tool_results,
            "ticket": ticket,
            "response": " ".join(statuses),
            "trace": trace,
        }

    def _failure(self, state: UC01State, config: RunnableConfig):
        """Self-repair attempts exhausted (or /meta unreadable): log the error + create a ticket for staff."""
        trace = list(state["trace"])
        error = state.get("last_error", "")
        repair_rounds = max(state.get("attempts", 1) - 1, 0)
        with langfuse_observation(
            "bizcare.uc01.classification_failed",
            as_type="span",
            input={
                "workspace_id": state["workspace"],
                "conversation_id": state.get("conversation_id"),
                "message": state["message"],
            },
            metadata={
                "workspace_id": state["workspace"],
                "conversation_id": state.get("conversation_id"),
                "repair_rounds": repair_rounds,
                "attempts": state.get("attempts", 0),
            },
            trace_callback=config,
        ) as failure_obs:
            logger.error(
                "UC-01 classification failed after %d repair round(s) (workspace=%s, conversation_id=%s): %s",
                repair_rounds,
                state["workspace"],
                state.get("conversation_id"),
                mask_phones(error),
                extra={
                    "uc01_event": "classification_failed",
                    "repair_rounds": repair_rounds,
                    "conversation_id": state.get("conversation_id"),
                },
            )
            trace_event(
                trace,
                "classification_failed",
                repair_rounds=repair_rounds,
                error=error,
            )
            phone = ""
            m = _PHONE_IN_TEXT.search(state["message"])
            if m:
                try:
                    phone = normalize_phone(m.group())
                except ValueError:
                    phone = ""
            ticket: dict[str, Any] = {"status": "pending_phone", "ok": False}
            if phone:
                draft = TicketDraft(
                    category=Category.OTHER,
                    priority=Priority.NORMAL,
                    priority_reason="Hệ thống không phân loại được tin nhắn sau các lần tự sửa",
                    summary=(
                        "Hệ thống tự phân loại tin nhắn của khách thất bại sau các lần tự sửa; "
                        "cần nhân viên đọc và xử lý."
                    ),
                    details=f"Tin nhắn: {mask_phones(state['message'])[:500]} | Lỗi: {mask_phones(error)[:300]}",
                )
                try:
                    ticket = self.ticket_creator(
                        state["workspace"],
                        phone,
                        draft,
                        state["conversation_id"],
                        state["message"],
                        {},
                    )
                except Exception as exc:
                    logger.error(
                        "UC-01 fallback ticket creation failed (workspace=%s, conversation_id=%s): %s",
                        state["workspace"],
                        state.get("conversation_id"),
                        exc,
                        exc_info=True,
                        extra={
                            "uc01_event": "ticket_error",
                            "conversation_id": state.get("conversation_id"),
                        },
                    )
                    ticket = {"ok": False, "status": "ticket_error", "error": str(exc)}
            trace_event(
                trace,
                "ticket",
                ok=ticket.get("ok"),
                ticket_id=ticket.get("ticket_id"),
                status=ticket.get("status"),
            )
            trace_event(trace, "route", route="ticket", next="handoff_staff")
            update_langfuse_observation(
                failure_obs,
                output={
                    "error": error,
                    "repair_rounds": repair_rounds,
                    "ticket_status": ticket.get("status"),
                    "ticket_id": ticket.get("ticket_id"),
                },
                metadata={
                    "workspace_id": state["workspace"],
                    "conversation_id": state.get("conversation_id"),
                    "repair_rounds": repair_rounds,
                    "attempts": state.get("attempts", 0),
                    "ticket_ok": bool(ticket.get("ok")),
                    "ticket_status": ticket.get("status"),
                },
                level="ERROR",
                status_message=error or "classification_failed",
            )
        if ticket.get("ticket_id"):
            response = (
                f"Mình chưa xử lý tự động được yêu cầu này, đã chuyển nhân viên hỗ trợ (mã {ticket['ticket_id']})."
            )
        else:
            response = (
                "Mình chưa xử lý tự động được yêu cầu này. "
                "Bạn cho mình xin số điện thoại để nhân viên liên hệ hỗ trợ nhé?"
            )
        return {
            "result": None,
            "route": Route.TICKET.value,
            "plan": [],
            "ticket": ticket,
            "response": response,
            "trace": trace,
        }

    # ------------------------------------------------------------------ helpers
    def _question(self, profile: TenantProfile, step: PlanStep, invalid: list[str]) -> str:
        what = INTENT_VI.get(step.intent, "yêu cầu của bạn")
        fields = " và ".join(profile.field_label(f) for f in step.missing_fields)
        bad = [f for f in step.missing_fields if f in invalid]
        note = " (thông tin trước đó chưa đúng định dạng)" if bad else ""
        return f"Để {what}, bạn vui lòng cho mình {fields}{note} nhé?"

    def _open_ticket(self, state: UC01State, result: IntentResult, steps: list[PlanStep]) -> dict:
        ent = result.entities
        excerpt = mask_phones(state["safe_message"]).strip().replace("\n", " ")[:180]
        code = ent.order_id or ent.booking_id
        angry = result.sentiment in (Sentiment.ANGRY, Sentiment.NEGATIVE)
        intents = [s.intent for s in steps]
        lead = " + ".join(TICKET_LEAD[i] for i in intents if i in TICKET_LEAD)
        head = (f"[{code}] " if code else "") + f"{lead}: "
        # Validator của ticket giới hạn tóm tắt 300 ký tự: cắt phần trích tin nhắn cho vừa.
        summary = head + excerpt[: max(0, SUMMARY_MAX_CHARS - len(head))]
        category = self._ticket_category(intents, has_order=bool(ent.order_id))
        draft = TicketDraft(
            category=category,
            priority=Priority.HIGH if result.sentiment == Sentiment.ANGRY else Priority.NORMAL,
            priority_reason="Khách đang rất bức xúc, cần phản hồi sớm"
            if angry
            else "Yêu cầu thông thường, khách không nêu hạn gấp",
            summary=summary if len(summary) >= 30 else summary + " (cần nhân viên liên hệ lại)",
            details=mask_phones(state["message"])[:500],
            related_order_or_booking=code or None,
        )
        # Thông tin đã trích xuất đi kèm ticket cho nhân viên (BizCare §1.4.3); SĐT đã là customer_ref.
        entities = {k: v for k, v in ent.filled().items() if k != "phone"}
        try:
            ticket = self.ticket_creator(
                state["workspace"],
                ent.phone,
                draft,
                state["conversation_id"],
                state["message"],
                entities,
            )
        except Exception as exc:
            logger.error(
                "UC-01 ticket creation failed (workspace=%s, conversation_id=%s, category=%s): %s",
                state["workspace"],
                state.get("conversation_id"),
                category.value,
                exc,
                exc_info=True,
                extra={
                    "uc01_event": "ticket_error",
                    "category": category.value,
                    "conversation_id": state.get("conversation_id"),
                },
            )
            ticket = {"ok": False, "status": "ticket_error", "error": str(exc)}
        return {**ticket, "category": category.value, "entities": entities}

    @staticmethod
    def _ticket_category(intents: list[Intent], *, has_order: bool) -> Category:
        """Priority order from skills/ticket-triage: money claims first, then things that already happened."""
        if Intent.REFUND_RETURN in intents:
            return Category.REFUND_RETURN
        if Intent.COMPLAINT in intents:
            return Category.ORDER_PROBLEM if has_order else Category.SERVICE_PROBLEM
        return Category.OTHER
