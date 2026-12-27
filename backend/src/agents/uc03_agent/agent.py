"""UC-03 Agent Loop: multi-tenant tool use, skills, checkpointer memory, and security guards."""

from __future__ import annotations

import asyncio
import datetime
import json
import logging
import os
import re
import time
import uuid
from collections.abc import Mapping, Sequence
from contextlib import nullcontext
from typing import Any

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import (
    AIMessage,
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.sqlite import SqliteSaver

from agents.uc03_agent.prompt import build_uc03_context, build_uc03_system_prompt
from agents.uc03_agent.ticket_branch import TurnTools, guard_reply
from core.async_utils import acall_maybe_async, ainvoke_runnable, run_coro_sync
from core.config import (
    AgentConfig,
    configured_workspaces,
    contact_phrase,
    load_agent_config,
    load_brand_voice,
)
from core.llm import build_chat_model
from core.logging import langfuse_trace_id_var, trace_id_var, workspace_id_var
from memory.compaction import compact_conversation, should_compact
from memory.config import get_checkpoint_dir
from memory.customer_profile import (
    CustomerProfile,
    CustomerProfileStore,
    default_profile_store,
)
from memory.manager import ConversationMemoryManager
from memory.state import ConversationState
from observability.langfuse_client import (
    create_langfuse_handler,
    langfuse_observation,
    update_langfuse_observation,
)
from observability.middleware import (
    extract_callbacks,
    get_trace_handler,
    propagate_config,
    run_id_to_langfuse_trace_id,
    supports_kwarg,
)
from observability.tracer import HelpdeskTraceCallbackHandler
from security.agent_guard import (
    SENSITIVE_REPLY_GUARD_LABELS,
    detect_sensitive_pii,
    enforce_sensitive_reply_guard,
    process_health_consent_turn,
)
from security.constants import CUSTOMER_CONTEXT_METADATA_KEY
from tools.confirmation import (
    ConfirmationGate,
    PendingActionStore,
    TurnContext,
    confirmation_question,
)
from tools.grounding import find_ungrounded_facts, grounding_evidence
from tools.identity import IdentityGuard
from tools.langchain_tools import build_ticket_tools, build_tools
from tools.service import ToolService
from tools.ticket_service import TicketService, default_ticket_service
from tools.workspace import WorkspaceUnavailable, load_workspace, offline_workspace

logger = logging.getLogger(__name__)

if "PYTEST_CURRENT_TEST" not in os.environ:
    try:
        import dotenv

        dotenv.load_dotenv()
    except Exception:
        logger.debug("Optional dotenv.load_dotenv() failed during uc03_agent import", exc_info=True)

SKIPPED_WHILE_PAUSED = "Chưa chạy vì đang dừng chờ khách xác nhận thao tác ghi ở trên."
SKIPPED_AT_LIMIT = "Chưa chạy vì đã tới giới hạn {max} lời gọi tool trong lượt này. Trả lời khách bằng thông tin đã có."
# Deterministic read fast path: only high-confidence, single-intent, read-only lookups
# where UC-01 already extracted both the lookup code and the phone number.
FAST_PATH_MIN_CONFIDENCE = 0.75


_TICKET_TOOL_NAMES: frozenset[str] = frozenset({"create_ticket", "get_ticket", "list_tickets", "update_ticket"})
_READ_ONLY_TOOLS: frozenset[str] = frozenset(
    {
        "get_order",
        "get_booking",
        "list_available_slots",
        "list_products",
        "check_stock",
        "get_ticket",
        "list_tickets",
    }
)
DEFAULT_MAX_TOOL_CONCURRENCY = 5

# Guarded tool-pruning subsets for high-confidence single-intent turns (keeps prompt tokens lean).
_INTENT_TOOL_ALLOWLIST: dict[str, frozenset[str]] = {
    "product_catalog": frozenset({"list_products", "check_stock"}) | _TICKET_TOOL_NAMES,
    "pricing": frozenset({"list_products", "check_stock"}) | _TICKET_TOOL_NAMES,
    "faq": frozenset({"list_products", "check_stock"}) | _TICKET_TOOL_NAMES,
    "order_status": frozenset({"get_order", "get_booking"}) | _TICKET_TOOL_NAMES,
    "booking": frozenset({"list_available_slots", "create_booking", "get_booking"}) | _TICKET_TOOL_NAMES,
    "reschedule_cancel": frozenset({"get_booking", "list_available_slots", "reschedule_booking", "cancel_booking"})
    | _TICKET_TOOL_NAMES,
}
_TOOL_PRUNE_MIN_CONFIDENCE = 0.85


_DSML_BLOCK_RE = re.compile(
    r"<\s*[|｜]\s*DSML\s*[|｜]\s*((?:function_)?calls)\s*>.*?</\s*[|｜]\s*DSML\s*[|｜]\s*\1\s*>",
    re.DOTALL | re.IGNORECASE,
)
_DSML_INVOKE_RE = re.compile(
    r'<\s*[|｜]\s*DSML\s*[|｜]\s*invoke\s+name="([^"]+)"[^>]*>(.*?)</\s*[|｜]\s*DSML\s*[|｜]\s*invoke\s*>',
    re.DOTALL | re.IGNORECASE,
)
_DSML_PARAM_RE = re.compile(
    r'<\s*[|｜]\s*DSML\s*[|｜]\s*parameter\s+name="([^"]+)"([^>]*)>(.*?)</\s*[|｜]\s*DSML\s*[|｜]\s*parameter\s*>',
    re.DOTALL | re.IGNORECASE,
)
_DSML_TAG_RE = re.compile(
    r"</?\s*[|｜]\s*DSML\s*[|｜][^>]*>",
    re.IGNORECASE,
)


def _strip_dsml_markup(text: str) -> str:
    """Remove full DSML call blocks, standalone invoke blocks, and any stray DSML XML tags."""
    cleaned = _DSML_BLOCK_RE.sub("", text)
    cleaned = _DSML_INVOKE_RE.sub("", cleaned)
    cleaned = _DSML_TAG_RE.sub("", cleaned)
    return cleaned.strip()


def _recover_leaked_dsml_tool_calls(ai_msg: AIMessage) -> AIMessage:
    """Recover DeepSeek DSML tool calls when the gateway fails to parse them into structured `tool_calls`."""
    if not isinstance(ai_msg.content, str) or "DSML" not in ai_msg.content:
        return ai_msg
    cleaned = _strip_dsml_markup(ai_msg.content)
    if ai_msg.tool_calls:
        if cleaned != ai_msg.content:
            return AIMessage(content=cleaned, tool_calls=ai_msg.tool_calls)
        return ai_msg
    recovered: list[dict[str, Any]] = []
    for invoke_match in _DSML_INVOKE_RE.finditer(ai_msg.content):
        tool_name = invoke_match.group(1).strip()
        body = invoke_match.group(2)
        args: dict[str, Any] = {}
        for param_match in _DSML_PARAM_RE.finditer(body):
            key = param_match.group(1).strip()
            attrs = param_match.group(2) or ""
            raw_val = param_match.group(3).strip()
            if 'string="false"' in attrs.lower():
                try:
                    args[key] = json.loads(raw_val)
                except ValueError:
                    args[key] = raw_val
            else:
                args[key] = raw_val
        if tool_name:
            recovered.append({"name": tool_name, "args": args, "id": f"dsml-{uuid.uuid4().hex[:12]}"})
    if recovered:
        logger.warning("Recovered %d leaked DSML tool call(s) from LLM content", len(recovered))
        return AIMessage(content=cleaned, tool_calls=recovered)
    if cleaned != ai_msg.content:
        return AIMessage(content=cleaned)
    return ai_msg


def _prune_tools_for_intent(tools: list[Any], intent_result: dict[str, Any] | None) -> list[Any]:
    """Bind only relevant tools on high-confidence single-intent turns; fall back to all tools otherwise."""
    if not intent_result:
        return tools
    confidence = float(intent_result.get("confidence") or 0.0)
    if confidence < _TOOL_PRUNE_MIN_CONFIDENCE:
        return tools
    raw_intents = [str(i) for i in (intent_result.get("intents") or []) if i and str(i) != "chitchat"]
    primary = str(intent_result.get("primary_intent") or "")
    if not raw_intents and primary and primary != "chitchat":
        raw_intents = [primary]
    if len(set(raw_intents)) != 1:
        return tools
    allow = _INTENT_TOOL_ALLOWLIST.get(raw_intents[0])
    if not allow:
        return tools
    pruned = [t for t in tools if t.name in allow]
    return pruned if pruned else tools


class UC03Agent:
    """UC-03 agent loop: tools, step limits, traces, checkpoint state, and returning-customer profiles."""

    def __init__(
        self,
        workspace_id: str,
        llm: BaseChatModel | None = None,
        service: ToolService | None = None,
        max_tool_calls: int | None = None,
        confirmation_gate: ConfirmationGate | None = None,
        identity_guard: IdentityGuard | None = None,
        memory_manager: ConversationMemoryManager | None = None,
        checkpointer: BaseCheckpointSaver | None = None,
        ticket_service: TicketService | None = None,
        compaction_threshold: int | None = None,
        profile_store: CustomerProfileStore | None = None,
        config: AgentConfig | None = None,
        max_tool_concurrency: int = DEFAULT_MAX_TOOL_CONCURRENCY,
    ):
        self.workspace_id = workspace_id
        self._llm = llm
        # Limits, model and staff hours come from .env + the workspace's agent.yaml (core/config.py).
        self.config = config or load_agent_config(workspace_id)
        self.max_tool_calls = self.config.max_tool_calls if max_tool_calls is None else max_tool_calls
        self.max_tool_concurrency = max(1, int(max_tool_concurrency))
        self.compaction_threshold = compaction_threshold
        self._guard = identity_guard or IdentityGuard()
        # UC-04 tickets live in BizCare's SQLite (data/tickets.db); the file opens on the first ticket tool call.
        self.tickets = ticket_service or default_ticket_service()
        # UC-06 long-term customer profiles store
        self._profile_store = profile_store or default_profile_store()

        # Load workspace first to validate workspace existence and prevent path traversal
        self._meta_unavailable = False  # /meta unreadable: no tools for now, which is not "not supported"
        if service is not None:
            self.service = service
            self.workspace = service.workspace
            self._service_from_config = False
        else:
            self._service_from_config = True
            try:
                self.workspace = load_workspace(workspace_id)
            except WorkspaceUnavailable as exc:
                # A workspace registered on the portal that has not connected (or cannot reach) its Business
                # API still serves UC-03: no business tools, but the 4 UC-04 ticket tools stay available.
                if workspace_id not in configured_workspaces():
                    raise
                logger.warning("UC-03 starts offline for %s: %s", workspace_id, exc)
                self.workspace = offline_workspace(workspace_id)
                self._meta_unavailable = True

        self._memory = memory_manager or ConversationMemoryManager(
            workspace_id=self.workspace_id,
            checkpointer=checkpointer if isinstance(checkpointer, SqliteSaver) else None,
        )

        if service is None:
            # Reuse the workspace PendingActionStore and ConfirmationGate when UC03Agent is cached.
            gate = confirmation_gate or ConfirmationGate(
                PendingActionStore(get_checkpoint_dir(workspace_id) / "pending_actions.db"),
                checkpointer=checkpointer or self._memory.checkpointer,
            )
            self.service = ToolService(self.workspace, gate, self._guard)

    def close(self) -> None:
        """Release SQLite handles owned by this agent's confirmation gate."""
        service = getattr(self, "service", None)
        gate = getattr(service, "gate", None)
        store = getattr(gate, "store", None)
        if store is not None and hasattr(store, "close"):
            store.close()

    async def aclose(self) -> None:
        """Close async HTTP resources and SQLite handles owned by this agent."""
        service = getattr(self, "service", None)
        if service is not None and hasattr(service, "aclose"):
            await service.aclose()
        self.close()

    @property
    def llm(self) -> BaseChatModel:
        if self._llm is None:
            self._llm = build_chat_model(self.config)
        return self._llm

    def _refresh_workspace(self) -> None:
        """Pick up a portal change (new URL/key, synced /meta) without restarting the process.

        load_workspace() drops its cache when the URL/key changes, and every /meta sync invalidates it, so the
        first turn afterwards sees a different Workspace (or a rebuilt meta). Rebuild the workspace + its tools
        then, keeping the confirmation gate (pending writes and their SQLite handles) as they are.
        """
        if not getattr(self, "_service_from_config", False):
            return  # a ToolService injected by a caller owns its workspace
        try:
            fresh = load_workspace(self.workspace_id)
        except WorkspaceUnavailable as exc:
            logger.warning("UC-03 keeps the last workspace of %s: %s", self.workspace_id, exc)
            return
        if fresh.meta == self.workspace.meta and fresh.api_header_signature == self.workspace.api_header_signature:
            return
        self.workspace = fresh
        self._meta_unavailable = False
        self.service = ToolService(fresh, self.service.gate, self._guard)

    @property
    def memory(self) -> ConversationMemoryManager:
        return self._memory

    @property
    def memory_manager(self) -> ConversationMemoryManager:
        return self._memory

    @property
    def profile_store(self) -> CustomerProfileStore:
        return self._profile_store

    @staticmethod
    def _is_masked_placeholder(value: Any) -> bool:
        """True when an LLM arg is empty or a masked PII token like '[REDACTED_PHONE]', '[SĐT]', '0909 xxx 777'."""
        if not isinstance(value, str):
            return value is None
        s = value.strip()
        if not s:
            return True
        if "[" in s and "]" in s:
            return True
        lower = s.lower()
        return "xxx" in lower or "***" in lower

    @classmethod
    def _hydrate_verified_placeholders(cls, tool_args: dict[str, Any], verified_info: dict[str, Any]) -> dict[str, Any]:
        """Restore verified phone/name when the LLM copies a masked placeholder from chat history."""
        if not isinstance(tool_args, dict) or not verified_info:
            return tool_args
        v_phone = verified_info.get("phone")
        v_name = verified_info.get("customer_name")
        updated = dict(tool_args)
        if v_phone and "phone" in updated and cls._is_masked_placeholder(updated.get("phone")):
            updated["phone"] = v_phone
        cust = updated.get("customer")
        if isinstance(cust, dict):
            new_cust = dict(cust)
            if v_phone and ("phone" not in new_cust or cls._is_masked_placeholder(new_cust.get("phone"))):
                new_cust["phone"] = v_phone
            if v_name and "full_name" in new_cust and cls._is_masked_placeholder(new_cust.get("full_name")):
                new_cust["full_name"] = v_name
            updated["customer"] = new_cust
        return updated

    @staticmethod
    def _remember_verified(state: ConversationState, tool_args: dict[str, Any], res: Any) -> None:
        """Capture verified info into state ONLY when tool execution is successful.

        confirmation_required counts: the preview already matched code + phone on the business's
        side, and the customer may change details next turn without being asked for them again.
        """
        if not (isinstance(res, dict) and res.get("status") in ("ok", "done", "confirmation_required")):
            return
        if "order_code" in tool_args:
            state.update_verified_info("order_code", tool_args["order_code"])
        if "booking_code" in tool_args:
            state.update_verified_info("booking_code", tool_args["booking_code"])
        cust_arg = tool_args.get("customer") if isinstance(tool_args.get("customer"), dict) else {}
        phone_val = tool_args.get("phone") or cust_arg.get("phone")
        if phone_val and not UC03Agent._is_masked_placeholder(phone_val):
            state.update_verified_info("phone", str(phone_val))
        data_field = res.get("data")
        customer_name = None
        if isinstance(data_field, dict):
            order_or_booking = data_field.get("order") or data_field.get("booking") or data_field
            if isinstance(order_or_booking, dict):
                cust = order_or_booking.get("customer")
                if isinstance(cust, dict):
                    customer_name = cust.get("full_name") or cust.get("name")
                elif isinstance(cust, str):
                    customer_name = cust
        if not customer_name:
            customer_name = (
                cust_arg.get("full_name") or res.get("full_name") or res.get("customer") or res.get("customer_name")
            )
        if customer_name and not UC03Agent._is_masked_placeholder(customer_name):
            state.update_verified_info("customer_name", str(customer_name))

    @staticmethod
    def _deterministic_read_call(
        intent_result: dict[str, Any], tool_map: dict[str, Any]
    ) -> tuple[str, dict[str, str]] | None:
        """Choose a read-only lookup tool by code when UC-01 is confident and has code + phone.

        Returns None on anything ambiguous, so the normal LLM loop handles it.
        """
        try:
            confidence = float(intent_result.get("confidence") or 0)
        except (TypeError, ValueError):
            return None
        if confidence < FAST_PATH_MIN_CONFIDENCE:
            return None

        intents = intent_result.get("intents") or []
        if len(intents) != 1 or intent_result.get("missing_fields"):
            return None
        if intent_result.get("route") in {"clarify", "ticket", "handoff"}:
            return None

        entities = intent_result.get("entities") or {}
        primary = str(intent_result.get("primary_intent") or "")
        order_id = str(entities.get("order_id") or "").strip()
        booking_id = str(entities.get("booking_id") or "").strip()
        phone = str(entities.get("phone") or "").strip()
        if not phone:
            return None

        if primary == "order_status" and order_id:
            tool_name = "get_order"
            args = {"order_code": order_id, "phone": phone}
        elif primary in {"booking", "order_status"} and booking_id:
            tool_name = "get_booking"
            args = {"booking_code": booking_id, "phone": phone}
        else:
            return None

        tool = tool_map.get(tool_name)
        if tool is None or getattr(tool, "args_schema", None) is None:
            return None
        try:
            tool.args_schema.model_validate(args)
        except Exception:  # invalid args must fall back to the LLM
            logger.debug(
                "Deterministic fast-path args validation failed for tool=%s; falling back to LLM",
                tool_name,
                exc_info=True,
            )
            return None
        return tool_name, args

    @staticmethod
    def _update_primary_intent(state: ConversationState, tool_name: str) -> None:
        if tool_name in ("get_order", "check_stock"):
            state.primary_intent = "order_status"
        elif tool_name in (
            "get_booking",
            "list_available_slots",
            "create_booking",
            "reschedule_booking",
            "cancel_booking",
        ):
            state.primary_intent = "booking_management"

    @staticmethod
    def _partition_tool_calls(
        tool_calls: Sequence[Mapping[str, Any]],
        tool_map: dict[str, Any],
    ) -> list[tuple[bool, list[dict[str, Any]]]]:
        """Group tool calls into contiguous read-only segments and sequential write/barrier calls."""
        segments: list[tuple[bool, list[dict[str, Any]]]] = []
        for raw_call in tool_calls:
            tool_call = dict(raw_call)
            name = str(tool_call.get("name") or "")
            is_read_only = name in _READ_ONLY_TOOLS or name not in tool_map
            if is_read_only and segments and segments[-1][0]:
                segments[-1][1].append(tool_call)
            else:
                segments.append((is_read_only, [tool_call]))
        return segments

    async def _aexecute_read_segment(
        self,
        segment: list[dict[str, Any]],
        *,
        tool_map: dict[str, Any],
        state: ConversationState,
        messages: list[BaseMessage],
        tool_outputs: list[dict[str, Any]],
        tool_calls_count: int,
        paused_question: str | None,
        tracer: HelpdeskTraceCallbackHandler,
        invoke_config: RunnableConfig,
        run_id: str,
    ) -> tuple[int, str | None]:
        """Run a contiguous read-only tool segment concurrently and commit outputs in exact call order."""
        if paused_question is not None:
            for tool_call in segment:
                tool_name = tool_call["name"]
                tool_id = tool_call.get("id", str(uuid.uuid4()))
                logger.warning("Skipped %s in run %s: %s", tool_name, run_id, SKIPPED_WHILE_PAUSED)
                messages.append(
                    ToolMessage(
                        content=json.dumps({"status": "skipped", "message": SKIPPED_WHILE_PAUSED}, ensure_ascii=False),
                        tool_call_id=tool_id,
                    )
                )
            return tool_calls_count, paused_question

        remaining = max(0, self.max_tool_calls - tool_calls_count)
        admitted = segment[:remaining]
        overflow = segment[remaining:]

        semaphore = asyncio.Semaphore(self.max_tool_concurrency)
        prepared: list[tuple[dict[str, Any], str, dict[str, Any], Any]] = []
        for tool_call in admitted:
            tool_name = tool_call["name"]
            tool_args = tool_call["args"]
            tool_id = tool_call.get("id", str(uuid.uuid4()))
            tool_fn = tool_map.get(tool_name)
            hydrated_args = self._hydrate_verified_placeholders(tool_args, state.verified_info)
            prepared.append((tool_call, tool_id, hydrated_args, tool_fn))

        async def _run_one(
            tool_name: str,
            hydrated_args: dict[str, Any],
            tool_fn: Any,
        ) -> tuple[str, Any]:
            if tool_fn is None:
                return ("missing", None)
            async with semaphore:
                res = await ainvoke_runnable(tool_fn, hydrated_args, config=invoke_config)
                return ("ok", res)

        outcomes = await asyncio.gather(
            *(_run_one(tc["name"], h_args, t_fn) for tc, _, h_args, t_fn in prepared),
            return_exceptions=True,
        )

        for (tool_call, tool_id, hydrated_args, _tool_fn), outcome in zip(prepared, outcomes, strict=True):
            tool_name = tool_call["name"]
            self._update_primary_intent(state, tool_name)
            if isinstance(outcome, BaseException):
                if not isinstance(outcome, Exception):
                    raise outcome
                logger.error(
                    "UC03 tool execution failed: tool=%s run_id=%s error_type=%s",
                    tool_name,
                    run_id,
                    type(outcome).__name__,
                    exc_info=(type(outcome), outcome, outcome.__traceback__),
                )
                res_str = json.dumps({"status": "error", "message": str(outcome)}, ensure_ascii=False)
            else:
                kind, res = outcome
                if kind == "missing":
                    res_str = json.dumps(
                        {"status": "invalid_args", "message": f"Tool '{tool_name}' not available."},
                        ensure_ascii=False,
                    )
                else:
                    res_str = json.dumps(res, ensure_ascii=False) if isinstance(res, dict) else str(res)
                    if isinstance(res, dict):
                        tool_outputs.append(res)
                        if res.get("status") == "confirmation_required" and paused_question is None:
                            tracer.record_confirmation("proposed", res["confirmation"])
                            paused_question = confirmation_question(res["message"])
                    self._remember_verified(state, hydrated_args, res)

            messages.append(ToolMessage(content=res_str, tool_call_id=tool_id))
            tool_calls_count += 1

        for tool_call in overflow:
            tool_name = tool_call["name"]
            tool_id = tool_call.get("id", str(uuid.uuid4()))
            skipped = (
                SKIPPED_WHILE_PAUSED
                if paused_question is not None
                else SKIPPED_AT_LIMIT.format(max=self.max_tool_calls)
            )
            logger.warning("Skipped %s in run %s: %s", tool_name, run_id, skipped)
            messages.append(
                ToolMessage(
                    content=json.dumps({"status": "skipped", "message": skipped}, ensure_ascii=False),
                    tool_call_id=tool_id,
                )
            )

        return tool_calls_count, paused_question

    def run(
        self,
        message: str,
        session_id: str = "default_session",
        turn_id: int = 1,
        run_id: str | None = None,
        today: str | None = None,
        intent_hint: str | None = None,
        intent_result: dict[str, Any] | None = None,
        defer_confirmation_reminder: bool = False,
        config: RunnableConfig | None = None,
    ) -> dict[str, Any]:
        """Execute a single conversation turn through the agent loop, preserving state across restarts via SqliteSaver.

        `intent_hint`: the UC-01 classification passed in by the main workflow (agents/orchestrator); it is
        added to the system prompt as a hint, and the agent still decides which tools to call.

        `intent_result`: the structured UC-01 result. When it is a high-confidence, single-intent
        read lookup with both the code and phone number, the first read-only tool call is made by
        code instead of the LLM. Everything after that (final reply, reviewer, grounding) is unchanged.
        """
        return run_coro_sync(
            self.arun(
                message=message,
                session_id=session_id,
                turn_id=turn_id,
                run_id=run_id,
                today=today,
                intent_hint=intent_hint,
                intent_result=intent_result,
                defer_confirmation_reminder=defer_confirmation_reminder,
                config=config,
            )
        )

    async def arun(
        self,
        message: str,
        session_id: str = "default_session",
        turn_id: int = 1,
        run_id: str | None = None,
        today: str | None = None,
        intent_hint: str | None = None,
        intent_result: dict[str, Any] | None = None,
        defer_confirmation_reminder: bool = False,
        config: RunnableConfig | None = None,
    ) -> dict[str, Any]:
        """Async conversation turn executing contiguous read-only tool batches concurrently."""
        run_id = run_id or f"run-{uuid.uuid4().hex[:12]}"
        session_id = session_id or "default_session"
        config_meta = config.get("metadata") if isinstance(config, Mapping) else None
        raw_lf_trace_id = config_meta.get("langfuse_trace_id") if isinstance(config_meta, Mapping) else None
        if isinstance(raw_lf_trace_id, str) and raw_lf_trace_id.strip():
            lf_trace_id = raw_lf_trace_id.strip()
        else:
            existing_lf_trace_id = langfuse_trace_id_var.get()
            lf_trace_id = (
                existing_lf_trace_id.strip()
                if isinstance(existing_lf_trace_id, str) and existing_lf_trace_id.strip()
                else run_id_to_langfuse_trace_id(run_id)
            )
        trace_token = trace_id_var.set(run_id)
        ws_token = workspace_id_var.set(self.workspace_id)
        lf_trace_token = langfuse_trace_id_var.set(lf_trace_id)
        try:
            with self._memory.session_scope(session_id):
                return await self._arun_turn(
                    message=message,
                    session_id=session_id,
                    turn_id=turn_id,
                    run_id=run_id,
                    today=today,
                    intent_hint=intent_hint,
                    intent_result=intent_result,
                    defer_confirmation_reminder=defer_confirmation_reminder,
                    config=config,
                )
        finally:
            langfuse_trace_id_var.reset(lf_trace_token)
            workspace_id_var.reset(ws_token)
            trace_id_var.reset(trace_token)

    def _run_turn(
        self,
        *,
        message: str,
        session_id: str,
        turn_id: int,
        run_id: str,
        today: str | None,
        intent_hint: str | None,
        intent_result: dict[str, Any] | None,
        defer_confirmation_reminder: bool,
        config: RunnableConfig | None,
    ) -> dict[str, Any]:
        return run_coro_sync(
            self._arun_turn(
                message=message,
                session_id=session_id,
                turn_id=turn_id,
                run_id=run_id,
                today=today,
                intent_hint=intent_hint,
                intent_result=intent_result,
                defer_confirmation_reminder=defer_confirmation_reminder,
                config=config,
            )
        )

    async def _arun_turn(
        self,
        *,
        message: str,
        session_id: str,
        turn_id: int,
        run_id: str,
        today: str | None,
        intent_hint: str | None,
        intent_result: dict[str, Any] | None,
        defer_confirmation_reminder: bool,
        config: RunnableConfig | None,
    ) -> dict[str, Any]:

        # A portal change (new URL/key, synced /meta) applies to this turn, no restart needed.
        await asyncio.to_thread(self._refresh_workspace)

        # 1. Load prior state from LangGraph checkpointer
        conversation_state = await asyncio.to_thread(self._memory.load_state, session_id)
        state = conversation_state
        is_resumed = await asyncio.to_thread(self._memory.has_state, session_id)
        actual_turn_id = (state.turn_count + 1) if (turn_id == 1 and state.turn_count > 0) else turn_id

        # Observability tracer: reuse the parent config's HelpdeskTraceCallbackHandler when propagated
        # so orchestrator + UC-03 share one run_id without duplicate local JSONL trace writes.
        parent_tracer = get_trace_handler(config)
        owns_tracer = parent_tracer is None
        root_obs_cm: Any = nullcontext(None)
        if parent_tracer is not None:
            tracer = parent_tracer
            if tracer.user_input is None:
                tracer.user_input = message
            invoke_config: RunnableConfig = propagate_config(config) or {"callbacks": [tracer]}
            gate_callbacks: Any = invoke_config.get("callbacks") or [tracer]
        else:
            tracer = HelpdeskTraceCallbackHandler(
                workspace_id=self.workspace_id,
                conversation_id=session_id,
                run_id=run_id,
            )
            tracer.user_input = message
            tracer.root_run_id = run_id
            inherited = extract_callbacks(config)
            merged_callbacks: list[Any] = [tracer, *[cb for cb in inherited if cb is not tracer]]
            lf_trace_id = langfuse_trace_id_var.get() or run_id_to_langfuse_trace_id(run_id)
            has_langfuse_cb = any(
                getattr(cb, "trace_context", None) is not None or hasattr(cb, "last_trace_id")
                for cb in merged_callbacks
                if cb is not tracer
            )
            if not has_langfuse_cb:
                try:
                    lf_handler = create_langfuse_handler(trace_id=lf_trace_id)
                except Exception as exc:
                    logger.warning(
                        "Failed to create Langfuse CallbackHandler for standalone UC03 turn: %s",
                        type(exc).__name__,
                        exc_info=True,
                    )
                    lf_handler = None
                if lf_handler is not None:
                    merged_callbacks.append(lf_handler)

            base_propagated: RunnableConfig = propagate_config(config) or {}
            base_propagated["callbacks"] = merged_callbacks
            existing_tags = list(base_propagated.get("tags") or [])
            default_tags = [f"ws:{self.workspace_id}", f"conv:{session_id}", "uc03:standalone"]
            trace_tags = list(dict.fromkeys([*existing_tags, *default_tags]))
            base_propagated["tags"] = trace_tags
            existing_meta = dict(base_propagated.get("metadata") or {})
            trace_metadata: dict[str, Any] = {
                **existing_meta,
                "workspace_id": self.workspace_id,
                "conversation_id": session_id,
                "run_id": run_id,
                "langfuse_trace_id": lf_trace_id,
                "langfuse_session_id": session_id,
                "langfuse_tags": list(trace_tags),
            }
            base_propagated["metadata"] = trace_metadata
            invoke_config = base_propagated
            gate_callbacks = merged_callbacks
            root_obs_cm = langfuse_observation(
                "bizcare.uc03.turn",
                as_type="span",
                input={
                    "workspace_id": self.workspace_id,
                    "session_id": session_id,
                    "run_id": run_id,
                    "turn_id": actual_turn_id,
                    "message": message,
                },
                metadata={
                    "workspace_id": self.workspace_id,
                    "conversation_id": session_id,
                    "run_id": run_id,
                    "turn_id": actual_turn_id,
                    "standalone": True,
                },
                trace_callback=invoke_config,
                trace_name="bizcare.uc03.turn",
                trace_session_id=session_id,
                trace_tags=trace_tags,
                trace_metadata=trace_metadata,
            )

        with root_obs_cm as root_obs:
            return await self._aexecute_turn(
                message=message,
                session_id=session_id,
                actual_turn_id=actual_turn_id,
                run_id=run_id,
                today=today,
                intent_hint=intent_hint,
                intent_result=intent_result,
                defer_confirmation_reminder=defer_confirmation_reminder,
                state=state,
                is_resumed=is_resumed,
                tracer=tracer,
                owns_tracer=owns_tracer,
                invoke_config=invoke_config,
                gate_callbacks=gate_callbacks,
                root_obs=root_obs,
            )

    async def _aexecute_turn(
        self,
        *,
        message: str,
        session_id: str,
        actual_turn_id: int,
        run_id: str,
        today: str | None,
        intent_hint: str | None,
        intent_result: dict[str, Any] | None,
        defer_confirmation_reminder: bool,
        state: ConversationState,
        is_resumed: bool,
        tracer: HelpdeskTraceCallbackHandler,
        owns_tracer: bool,
        invoke_config: RunnableConfig,
        gate_callbacks: Any,
        root_obs: Any,
    ) -> dict[str, Any]:

        # 1.1. Check for customer data erasure request (BizCare §3.7.a, EV-MEMORY-06, de_tai_03 UC-06)
        erasure_pattern = re.compile(
            r"\b(?:xóa|xoá|hủy|huỷ|quên)\s+(?:toàn bộ\s+|hết\s+|tất cả\s+)?(?:thông tin|dữ liệu|hồ sơ)\b|"
            r"\b(?:yêu cầu\s+)?(?:xóa|xoá|hủy|huỷ)\s+(?:toàn bộ\s+|hết\s+|tất cả\s+)?(?:dữ liệu|hồ sơ|thông tin)\b",
            re.IGNORECASE,
        )
        if erasure_pattern.search(message):
            phone_num = state.verified_info.get("phone")
            if not phone_num:
                m_digits = re.search(r"(?<!\d)(?:(?:\+84|0)\d{9})(?!\d)", re.sub(r"[ -]", "", message))
                if m_digits:
                    phone_num = m_digits.group(0)

            if phone_num:
                await asyncio.to_thread(
                    self._profile_store.delete_profile,
                    workspace_id=self.workspace_id,
                    customer_id=phone_num,
                    reason="customer_request",
                    operator="customer",
                )

            # Purge session state and checkpoints completely (agent forgets old information)
            state.verified_info.clear()
            state.summary = None
            state.metadata.clear()
            state.primary_intent = None
            await asyncio.to_thread(self._memory.clear_state, session_id)

            erasure_reply = (
                "Dạ, em đã thực hiện xóa toàn bộ thông tin cá nhân và hồ sơ của anh/chị trên hệ thống theo yêu cầu ạ. "
                "Em rất tiếc và hy vọng có cơ hội phục vụ anh/chị lần sau."
            )
            if owns_tracer:
                update_langfuse_observation(
                    root_obs,
                    output={"outcome": "data_erasure", "tool_calls_count": 0},
                )
                try:
                    await asyncio.to_thread(tracer._finalize_and_save, status="success")
                except Exception as e:
                    logger.warning("Failed to finalize trace: %s", e, exc_info=True)

            return {
                "reply": erasure_reply,
                "run_id": run_id,
                "tool_calls_count": 0,
                "ungrounded_facts": [],
                "messages": [
                    HumanMessage(content=message).model_dump(),
                    AIMessage(content=erasure_reply).model_dump(),
                ],
                "trace": tracer.final_trace,
                "verified_info": {},
                "primary_intent": None,
                "is_resumed": False,
            }

        # 2. Check for health consent workflow interception
        consent_reply, updated_meta = process_health_consent_turn(
            message=message,
            metadata=state.metadata,
            workspace_id=self.workspace_id,
            conversation_id=session_id,
        )
        state.metadata = updated_meta

        prior_messages = await asyncio.to_thread(self._memory.load_messages, session_id)
        conversation_history: list[BaseMessage] = [m for m in prior_messages if not isinstance(m, SystemMessage)]

        if consent_reply is not None:
            # Direct response for health consent disclosure or decision confirmation
            final_messages = [
                *conversation_history,
                HumanMessage(content=message),
                AIMessage(content=consent_reply),
            ]
            state.turn_count = actual_turn_id
            await asyncio.to_thread(
                self._memory.save_state,
                conversation_id=session_id,
                state=state,
                messages=final_messages,
                run_id=run_id,
            )
            if owns_tracer:
                update_langfuse_observation(
                    root_obs,
                    output={"outcome": "health_consent", "tool_calls_count": 0},
                )
                try:
                    await asyncio.to_thread(tracer._finalize_and_save, status="success")
                except Exception as e:
                    logger.warning("Failed to finalize trace: %s", e, exc_info=True)

            return {
                "reply": consent_reply,
                "run_id": run_id,
                "tool_calls_count": 0,
                "ungrounded_facts": [],
                "messages": [m.model_dump() if hasattr(m, "model_dump") else str(m) for m in final_messages],
                "trace": tracer.final_trace,
                "verified_info": dict(state.verified_info),
                "primary_intent": state.primary_intent,
                "is_resumed": is_resumed,
            }

        ctx = TurnContext(
            workspace_id=self.workspace_id,
            conversation_id=session_id,
            turn_id=actual_turn_id,
            customer_message=message,
            run_id=run_id,
        )
        # The customer just wrote: Messenger may answer (and notify ticket updates) for 24 hours.
        await asyncio.to_thread(self.tickets.record_inbound, self.workspace_id, session_id)

        # 3. The customer may be answering a write paused for confirmation. Code decides this,
        # before the LLM runs, and the write itself runs here (inside the gate's graph).
        write_started = time.perf_counter()
        aanswer_pending = getattr(self.service, "aanswer_pending", None)
        pending_target = aanswer_pending if aanswer_pending is not None else self.service.answer_pending
        if supports_kwarg(pending_target, "config"):
            write_reply = await acall_maybe_async(
                aanswer_pending,
                self.service.answer_pending,
                ctx,
                callbacks=gate_callbacks,
                config=invoke_config,
            )
        else:
            write_reply = await acall_maybe_async(
                aanswer_pending,
                self.service.answer_pending,
                ctx,
                callbacks=gate_callbacks,
            )
        write_latency_ms = (time.perf_counter() - write_started) * 1000
        write_messages: list[BaseMessage] = []
        tool_calls_count = 0
        tool_outputs: list[dict[str, Any]] = []
        if write_reply is not None:
            action = write_reply.action
            tracer.record_confirmation(write_reply.verdict, action.trace_info())
            if write_reply.result is not None:
                # Shown to the LLM as a finished tool call, so it only has to report the result.
                output = write_reply.result.dump()
                call_id = f"call_{action.action_id}"
                write_messages = [
                    AIMessage(
                        content="",
                        tool_calls=[
                            {
                                "name": action.tool_name,
                                "args": action.args,
                                "id": call_id,
                            }
                        ],
                    ),
                    ToolMessage(
                        content=json.dumps(output, ensure_ascii=False),
                        tool_call_id=call_id,
                    ),
                ]
                tool_outputs.append(output)
                if write_reply.args is not None:  # the write tool really ran
                    tool_calls_count += 1
                    tracer.record_tool_call(action.tool_name, action.args, output, write_latency_ms)
                    self._remember_verified(state, write_reply.args, output)

        if supports_kwarg(build_tools, "config"):
            uc03_tools = build_tools(ctx, self.service, callbacks=gate_callbacks, config=invoke_config)
        else:
            uc03_tools = build_tools(ctx, self.service, callbacks=gate_callbacks)
        tools = uc03_tools + build_ticket_tools(ctx, self.tickets)
        tool_map = {tool.name: tool for tool in tools}

        base_system_prompt = build_uc03_system_prompt(
            self.workspace.meta,
            today=today,
            brand_voice=load_brand_voice(self.workspace_id),
            staff_hours=self.config.staff_hours,
            contacts=contact_phrase(self.workspace_id),
            meta_unavailable=self._meta_unavailable,
        )

        # 3.1. Check returning customer profile in long-term memory (BizCare §3.7.a, EV-MEMORY-03, EV-MEMORY-04)
        active_phone = state.verified_info.get("phone")
        if not active_phone:
            m_phone = re.search(r"(?<!\d)(?:(?:\+84|0)\d{9})(?!\d)", re.sub(r"[ -]", "", message))
            if m_phone:
                active_phone = m_phone.group(0)

        customer_profile: CustomerProfile | None = None
        loaded_profile_phone: str | None = None
        checked_profile_phone: str | None = None
        if active_phone:
            checked_profile_phone = active_phone.strip()
            customer_profile = await asyncio.to_thread(
                self._profile_store.get_profile,
                workspace_id=self.workspace_id,
                customer_id=active_phone,
                check_retention=True,
            )
            if customer_profile:
                loaded_profile_phone = checked_profile_phone
                # Refresh interaction date in memory (extends retention window; persisted once at turn end)
                customer_profile.last_interaction_at = datetime.datetime.now(datetime.UTC).isoformat()

        # 5. Check for unmasked sensitive credentials (CCCD, card/bank account, OTP, password, secret)
        detected_sensitive = detect_sensitive_pii(message, workspace_id=self.workspace_id)
        has_pii = any(lbl in SENSITIVE_REPLY_GUARD_LABELS and bool(vals) for lbl, vals in detected_sensitive.items())

        # 6. Per-turn context blocks (summary, verified info, profile, PII warning, pending write, UC-01 hint)
        pending_summary = write_reply.summary if write_reply is not None and write_reply.verdict == "unclear" else None
        context_guidance = build_uc03_context(
            summary=state.summary,
            verified_info=state.verified_info,
            profile=customer_profile,
            has_pii=has_pii,
            pending_summary=pending_summary,
            intent_hint=intent_hint,
        )

        # Bind tools to the LLM (prune irrelevant schemas on high-confidence single-intent turns)
        active_tools = tools if write_reply is not None else _prune_tools_for_intent(tools, intent_result)
        bound_llm = self.llm.bind_tools(active_tools)

        system_messages: list[BaseMessage] = [SystemMessage(content=base_system_prompt)]
        if context_guidance.strip():
            system_messages.append(
                SystemMessage(
                    content=context_guidance.strip(),
                    additional_kwargs={CUSTOMER_CONTEXT_METADATA_KEY: True},
                )
            )

        messages: list[BaseMessage] = [
            *system_messages,
            *conversation_history,
            HumanMessage(content=message),
            *write_messages,
        ]

        # Deterministic read fast path: save one LLM tool-selection call when UC-01 already
        # extracted a lookup code + phone. Read-only tools only; everything else falls back.
        prefetched_ai_msg: AIMessage | None = None
        if intent_result and write_reply is None:
            if supports_kwarg(self.service.gate.pending, "config"):
                pending_check = await asyncio.to_thread(
                    self.service.gate.pending, ctx, callbacks=gate_callbacks, config=invoke_config
                )
            else:
                pending_check = await asyncio.to_thread(self.service.gate.pending, ctx, callbacks=gate_callbacks)
        else:
            pending_check = None
        if intent_result and write_reply is None and pending_check is None:
            fast_call = self._deterministic_read_call(intent_result, tool_map)
            if fast_call is not None:
                tool_name, tool_args = fast_call
                prefetched_ai_msg = AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": tool_name,
                            "args": tool_args,
                            "id": f"call_fast_{uuid.uuid4().hex[:8]}",
                        }
                    ],
                )
                fast_path_info = {
                    "used": True,
                    "tool": tool_name,
                    "intent": intent_result.get("primary_intent"),
                    "confidence": intent_result.get("confidence"),
                }
                tracer.record_fast_path(fast_path_info)
                with langfuse_observation(
                    "bizcare.uc03.fast_path",
                    as_type="span",
                    input={
                        "tool": tool_name,
                        "args": tool_args,
                        "intent": intent_result.get("primary_intent"),
                        "confidence": intent_result.get("confidence"),
                    },
                    metadata={
                        "workspace_id": self.workspace_id,
                        "conversation_id": session_id,
                        "run_id": run_id,
                        **fast_path_info,
                    },
                    trace_callback=invoke_config,
                ) as fast_obs:
                    update_langfuse_observation(fast_obs, output=fast_path_info)

        run_error: Exception | None = None
        paused_question: str | None = None
        try:
            while tool_calls_count < self.max_tool_calls:
                if prefetched_ai_msg is not None:
                    ai_msg = prefetched_ai_msg
                    prefetched_ai_msg = None
                else:
                    ai_msg = _recover_leaked_dsml_tool_calls(
                        await ainvoke_runnable(bound_llm, messages, config=invoke_config)
                    )
                messages.append(ai_msg)

                if not ai_msg.tool_calls:
                    break

                for is_read_only, segment in self._partition_tool_calls(ai_msg.tool_calls, tool_map):
                    if is_read_only:
                        tool_calls_count, paused_question = await self._aexecute_read_segment(
                            segment,
                            tool_map=tool_map,
                            state=state,
                            messages=messages,
                            tool_outputs=tool_outputs,
                            tool_calls_count=tool_calls_count,
                            paused_question=paused_question,
                            tracer=tracer,
                            invoke_config=invoke_config,
                            run_id=run_id,
                        )
                        continue

                    for tool_call in segment:
                        tool_name = tool_call["name"]
                        tool_args = tool_call["args"]
                        tool_id = tool_call.get("id", str(uuid.uuid4()))

                        # Every tool call must get an answer, or the next LLM request is rejected.
                        if paused_question is not None or tool_calls_count >= self.max_tool_calls:
                            skipped = (
                                SKIPPED_WHILE_PAUSED
                                if paused_question is not None
                                else SKIPPED_AT_LIMIT.format(max=self.max_tool_calls)
                            )
                            logger.warning("Skipped %s in run %s: %s", tool_name, run_id, skipped)
                            messages.append(
                                ToolMessage(
                                    content=json.dumps(
                                        {"status": "skipped", "message": skipped},
                                        ensure_ascii=False,
                                    ),
                                    tool_call_id=tool_id,
                                )
                            )
                            continue

                        self._update_primary_intent(state, tool_name)

                        tool_fn = tool_map.get(tool_name)
                        if tool_fn is not None:
                            try:
                                hydrated_args = self._hydrate_verified_placeholders(tool_args, state.verified_info)
                                res = await ainvoke_runnable(tool_fn, hydrated_args, config=invoke_config)
                                res_str = json.dumps(res, ensure_ascii=False) if isinstance(res, dict) else str(res)
                                if isinstance(res, dict):
                                    tool_outputs.append(res)
                                    if res.get("status") == "confirmation_required":
                                        # The gate's graph is now paused: the turn ends with the question,
                                        # written by code from the business's own preview text.
                                        tracer.record_confirmation("proposed", res["confirmation"])
                                        paused_question = confirmation_question(res["message"])
                                self._remember_verified(state, hydrated_args, res)
                            except Exception as err:
                                logger.exception(
                                    "UC03 tool execution failed: tool=%s run_id=%s error_type=%s",
                                    tool_name,
                                    run_id,
                                    type(err).__name__,
                                )
                                res_str = json.dumps(
                                    {"status": "error", "message": str(err)},
                                    ensure_ascii=False,
                                )
                        else:
                            res_str = json.dumps(
                                {
                                    "status": "invalid_args",
                                    "message": f"Tool '{tool_name}' not available.",
                                },
                                ensure_ascii=False,
                            )

                        messages.append(ToolMessage(content=res_str, tool_call_id=tool_id))
                        tool_calls_count += 1

                if paused_question is not None:
                    messages.append(AIMessage(content=paused_question))
                    break

            final_reply = messages[-1].content if messages and isinstance(messages[-1], AIMessage) else ""
            if not final_reply and messages:
                final_ai = _recover_leaked_dsml_tool_calls(
                    await ainvoke_runnable(self.llm, messages, config=invoke_config)
                )
                final_reply = final_ai.content
                messages.append(AIMessage(content=str(final_reply)))
        except Exception as exc:
            run_error = exc
            update_langfuse_observation(
                root_obs,
                level="ERROR",
                status_message=type(exc).__name__,
            )
            logger.error(
                "UC03Agent.run failed during LLM/tool loop: workspace_id=%s session_id=%s run_id=%s error_type=%s",
                self.workspace_id,
                session_id,
                run_id,
                type(exc).__name__,
                exc_info=True,
            )
            raise
        finally:
            if run_error is not None and owns_tracer and not tracer.has_finished:
                try:
                    await asyncio.to_thread(
                        tracer._finalize_and_save,
                        status="error",
                        error_message=f"{type(run_error).__name__}: {run_error}",
                    )
                except Exception as finalize_err:
                    logger.warning("Failed to finalize error trace: %s", finalize_err, exc_info=True)

        # Enforce security reply guard: anti-repetition of sensitive credentials + customer reminder
        final_reply = enforce_sensitive_reply_guard(
            str(final_reply), detected_sensitive, workspace_id=self.workspace_id
        )

        # No promise of money or perks (BizCare §6): a reply that promises is replaced as a whole.
        # The turn's tool calls are read back from the messages (ticket trace events + guard input).
        guarded = guard_reply(
            final_reply,
            TurnTools.from_messages(tracer, messages, trace_callback=invoke_config),
        )
        if guarded != final_reply:
            final_reply = guarded
            if messages and isinstance(messages[-1], AIMessage):
                messages[-1] = AIMessage(content=guarded)
            else:
                messages.append(AIMessage(content=guarded))

        # Grounding check if tools were invoked
        ungrounded = []
        if tool_outputs and final_reply:
            try:
                ungrounded = find_ungrounded_facts(
                    str(final_reply),
                    grounding_evidence(self.workspace_id, tool_outputs),
                    customer_text=message,
                )
            except Exception as e:
                logger.warning("Grounding check failed: %s", e, exc_info=True)

        # A vague answer leaves the write paused, so ask again: the customer's next "ok" must be
        # answering this question and not whatever the LLM just said.
        pending_confirmation_reminder = False
        if supports_kwarg(self.service.gate.pending, "config"):
            still_paused = await asyncio.to_thread(
                self.service.gate.pending, ctx, callbacks=gate_callbacks, config=invoke_config
            )
        else:
            still_paused = await asyncio.to_thread(self.service.gate.pending, ctx, callbacks=gate_callbacks)
        if (
            write_reply is not None
            and write_reply.verdict == "unclear"
            and paused_question is None
            and still_paused is not None
            and still_paused.action.action_id == write_reply.action.action_id
        ):
            if defer_confirmation_reminder:
                pending_confirmation_reminder = True
            else:
                final_reply = f"{final_reply}\n\n{confirmation_question(still_paused.summary)}"
                messages[-1] = AIMessage(content=str(final_reply))
        state.next_step = f"awaiting_confirmation:{still_paused.action.action_id}" if still_paused is not None else None

        # 6. Check and perform context compaction if exceeding thresholds (UC-06, BizCare §3.7.a, node 7)
        messages_to_save = messages
        history_msgs = [m for m in messages if not isinstance(m, SystemMessage)]
        last_compacted_turn = int((state.metadata or {}).get("last_compacted_turn") or 0)
        compaction_info: dict[str, Any] = {"compacted": False}
        if should_compact(
            workspace_id=self.workspace_id,
            turn_count=actual_turn_id - last_compacted_turn,  # turns since the last compaction
            message_count=len(history_msgs),
            custom_threshold=self.compaction_threshold,
        ):
            compaction_res = await asyncio.to_thread(
                compact_conversation,
                messages=history_msgs,
                verified_info=state.verified_info,
                llm=self.llm,
                previous_summary=state.summary,
                config=invoke_config,
            )
            if compaction_res.compacted and compaction_res.summary:
                state.summary = compaction_res.summary
                messages_to_save = compaction_res.pruned_messages
                state.metadata = {
                    **(state.metadata or {}),
                    "last_compacted_turn": actual_turn_id,
                }
                compaction_info = {
                    "compacted": True,
                    "turn": actual_turn_id,
                    "messages_before": len(history_msgs),
                    "messages_after": len(messages_to_save),
                    "latency_ms": compaction_res.latency_ms,
                }
                logger.info(
                    "UC-06 context compacted for session %s at turn %d: %d -> %d messages",
                    session_id,
                    actual_turn_id,
                    len(history_msgs),
                    len(messages_to_save),
                )
            else:
                compaction_info = {
                    "compacted": False,
                    "rejected": compaction_res.error_message or "compaction failed",
                    "messages_before": len(history_msgs),
                    "latency_ms": compaction_res.latency_ms,
                }
                logger.warning(
                    "Compaction rejected by validator or failed for session %s: %s. Keeping full history.",
                    session_id,
                    compaction_res.error_message,
                )
            tracer.record_compaction(compaction_info)

        # 7. Save state & message history back to SQLite checkpointer
        state.turn_count = actual_turn_id
        saved_state = await asyncio.to_thread(
            self._memory.save_state,
            conversation_id=session_id,
            state=state,
            messages=messages_to_save,
            run_id=run_id,
        )

        # 5. Automatically record/update verified identity into CustomerProfileStore (coalesced single write)
        verified_phone = saved_state.verified_info.get("phone")
        if verified_phone:
            try:
                clean_verified_phone = verified_phone.strip()
                if customer_profile is not None and clean_verified_phone == loaded_profile_phone:
                    prof = customer_profile
                elif customer_profile is None and clean_verified_phone == checked_profile_phone:
                    prof = CustomerProfile(
                        workspace_id=self.workspace_id,
                        customer_id=verified_phone,
                        full_name=saved_state.verified_info.get("customer_name"),
                    )
                else:
                    prof = await asyncio.to_thread(
                        self._profile_store.get_profile, self.workspace_id, verified_phone, check_retention=False
                    )
                    if not prof:
                        prof = CustomerProfile(
                            workspace_id=self.workspace_id,
                            customer_id=verified_phone,
                            full_name=saved_state.verified_info.get("customer_name"),
                        )

                if saved_state.verified_info.get("customer_name") and not prof.full_name:
                    prof.full_name = saved_state.verified_info.get("customer_name")

                # If tickets were generated in this turn, record to profile ticket history
                for t_out in tool_outputs:
                    t_data = t_out.get("data") if isinstance(t_out.get("data"), dict) else t_out
                    t_id: str | None = None
                    if isinstance(t_data, dict):
                        t_id = t_data.get("ticket_id")
                        if not t_id and isinstance(t_data.get("ticket"), dict):
                            t_id = t_data["ticket"].get("ticket_id")
                    if t_id and t_id not in prof.ticket_history:
                        prof.ticket_history.append(t_id)

                await asyncio.to_thread(self._profile_store.save_profile, prof)
            except Exception as prof_err:
                logger.warning("Failed to auto-update customer profile: %s", prof_err, exc_info=True)
        elif customer_profile is not None:
            try:
                await asyncio.to_thread(self._profile_store.save_profile, customer_profile)
            except Exception as prof_err:
                logger.warning("Failed to persist refreshed customer profile: %s", prof_err, exc_info=True)

        # Finalize and persist trace only when this agent owns the tracer lifecycle
        if owns_tracer:
            if ungrounded:
                status = "flagged"
            elif compaction_info.get("rejected"):
                status = "degraded"
            else:
                status = "success"
            update_langfuse_observation(
                root_obs,
                output={
                    "status": status,
                    "tool_calls_count": tool_calls_count,
                    "primary_intent": saved_state.primary_intent,
                    "fast_path_used": bool((tracer.fast_path or {}).get("used")),
                },
            )
            try:
                await asyncio.to_thread(tracer._finalize_and_save, status=status)
            except Exception as e:
                logger.warning("Failed to finalize trace: %s", e, exc_info=True)

        return {
            "reply": str(final_reply),
            "run_id": run_id,
            "tool_calls_count": tool_calls_count,
            "tool_outputs": tool_outputs,
            "ungrounded_facts": ungrounded,
            "messages": [m.model_dump() if hasattr(m, "model_dump") else str(m) for m in messages],
            "trace": tracer.final_trace,
            "verified_info": dict(saved_state.verified_info),
            "primary_intent": saved_state.primary_intent,
            "summary": saved_state.summary,
            "compacted": compaction_info["compacted"],  # compacted in THIS turn
            "compaction": {
                **compaction_info,
                "summary": saved_state.summary if compaction_info["compacted"] else None,
            },
            "is_resumed": is_resumed,
            "fast_path": tracer.fast_path or {},
            "pending_confirmation_reminder": pending_confirmation_reminder,
        }
