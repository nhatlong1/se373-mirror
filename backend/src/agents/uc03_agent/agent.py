"""UC-03 Agent Loop for executing multi-tenant customer requests with tools, skills, checkpointer memory, and security guards."""

from __future__ import annotations

import json
import logging
import os
import uuid
from typing import Any

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import (
    AIMessage,
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)
from langchain_openai import ChatOpenAI
from langgraph.checkpoint.sqlite import SqliteSaver

from agents.uc03_agent.prompt import build_uc03_system_prompt
from memory.manager import ConversationMemoryManager
from memory.compaction import compact_conversation, should_compact
from observability.tracer import HelpdeskTraceCallbackHandler
from security.agent_guard import (
    detect_sensitive_pii,
    enforce_sensitive_reply_guard,
    is_pii_type,
    process_health_consent_turn,
)
from tools.confirmation import ConfirmationGate, PendingActionStore, TurnContext
from tools.grounding import find_ungrounded_facts
from tools.identity import IdentityGuard
from tools.langchain_tools import build_ticket_tools, build_tools
from tools.service import ToolService
from tools.ticket_service import TicketService, default_ticket_service
from agents.uc03_agent.ticket_branch import TurnTools, guard_reply
from tools.workspace import load_workspace

if "PYTEST_CURRENT_TEST" not in os.environ:
    try:
        import dotenv

        dotenv.load_dotenv()
    except Exception:  # noqa: BLE001
        pass

logger = logging.getLogger("bizcare.agents.uc03")


class UC03Agent:
    """Agent loop for UC-03: binds tools, enforces step limits, traces execution, and preserves state via checkpointer."""

    def __init__(
        self,
        workspace_id: str,
        llm: BaseChatModel | None = None,
        service: ToolService | None = None,
        max_tool_calls: int = 6,
        confirmation_gate: ConfirmationGate | None = None,
        identity_guard: IdentityGuard | None = None,
        memory_manager: ConversationMemoryManager | None = None,
        checkpointer: SqliteSaver | None = None,
        ticket_service: TicketService | None = None,
        compaction_threshold: int | None = None,
    ):
        self.workspace_id = workspace_id
        self._llm = llm
        self.max_tool_calls = max_tool_calls
        self.compaction_threshold = compaction_threshold
        self._gate = confirmation_gate or ConfirmationGate(PendingActionStore())
        self._guard = identity_guard or IdentityGuard()
        # UC-04 tickets live in BizCare's SQLite (data/tickets.db); the file opens on the first ticket tool call.
        self.tickets = ticket_service or default_ticket_service()

        # Load workspace first to validate workspace existence and prevent path traversal
        if service is not None:
            self.service = service
            self.workspace = service.workspace
        else:
            self.workspace = load_workspace(workspace_id)
            self.service = ToolService(self.workspace, self._gate, self._guard)

        self._memory = memory_manager or ConversationMemoryManager(
            workspace_id=self.workspace_id,
            checkpointer=checkpointer,
        )

    @property
    def llm(self) -> BaseChatModel:
        if self._llm is None:
            model_name = os.getenv("OPENAI_MODEL", "gpt-4o-mini")
            base_url = os.getenv("OPENAI_BASE_URL")
            api_key = os.getenv("OPENAI_API_KEY")
            kwargs: dict[str, Any] = {"model": model_name, "temperature": 0.0}
            if base_url:
                kwargs["base_url"] = base_url
            if api_key:
                kwargs["api_key"] = api_key
            self._llm = ChatOpenAI(**kwargs)
        return self._llm

    @property
    def memory(self) -> ConversationMemoryManager:
        return self._memory

    @property
    def memory_manager(self) -> ConversationMemoryManager:
        return self._memory

    def run(
        self,
        message: str,
        session_id: str = "default_session",
        turn_id: int = 1,
        run_id: str | None = None,
        today: str | None = None,
    ) -> dict[str, Any]:
        """Execute a single conversation turn through the agent loop, preserving state across restarts via SqliteSaver."""
        run_id = run_id or f"run-{uuid.uuid4().hex[:12]}"
        session_id = session_id or "default_session"

        # 1. Load prior state from LangGraph checkpointer
        conversation_state = self._memory.load_state(session_id)
        state = conversation_state
        is_resumed = self._memory.has_state(session_id)
        actual_turn_id = (
            (state.turn_count + 1)
            if (turn_id == 1 and state.turn_count > 0)
            else turn_id
        )

        # Observability tracer
        tracer = HelpdeskTraceCallbackHandler(
            workspace_id=self.workspace_id,
            conversation_id=session_id,
            run_id=run_id,
        )
        tracer.user_input = message
        tracer.root_run_id = run_id

        # 2. Check for health consent workflow interception
        consent_reply, updated_meta = process_health_consent_turn(
            message=message,
            metadata=state.metadata,
            workspace_id=self.workspace_id,
            conversation_id=session_id,
        )
        state.metadata = updated_meta

        prior_messages = self._memory.load_messages(session_id)
        conversation_history: list[BaseMessage] = [
            m for m in prior_messages if not isinstance(m, SystemMessage)
        ]

        if consent_reply is not None:
            # Direct response for health consent disclosure or decision confirmation
            final_messages = [
                *conversation_history,
                HumanMessage(content=message),
                AIMessage(content=consent_reply),
            ]
            state.turn_count = actual_turn_id
            self._memory.save_state(
                conversation_id=session_id,
                state=state,
                messages=final_messages,
                run_id=run_id,
            )
            try:
                tracer._finalize_and_save(status="success")
            except Exception as e:  # noqa: BLE001
                logger.warning("Failed to finalize trace: %s", e)

            return {
                "reply": consent_reply,
                "run_id": run_id,
                "tool_calls_count": 0,
                "ungrounded_facts": [],
                "messages": [
                    m.model_dump()
                    if hasattr(m, "model_dump")
                    else (m.dict() if hasattr(m, "dict") else str(m))
                    for m in final_messages
                ],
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
        self.tickets.record_inbound(self.workspace_id, session_id)

        tools = build_tools(ctx, self.service) + build_ticket_tools(ctx, self.tickets)
        tool_map = {tool.name: tool for tool in tools}

        base_system_prompt = build_uc03_system_prompt(self.workspace.meta, today=today)

        # 3. Inject verified context if resuming an existing conversation
        context_guidance = ""
        if state.verified_info:
            context_lines = []
            if "order_code" in state.verified_info:
                context_lines.append(
                    f"- Mã đơn hàng: {state.verified_info['order_code']}"
                )
            if "booking_code" in state.verified_info:
                context_lines.append(
                    f"- Mã lịch hẹn: {state.verified_info['booking_code']}"
                )
            if "customer_name" in state.verified_info:
                context_lines.append(
                    f"- Tên khách hàng: {state.verified_info['customer_name']}"
                )
            if "phone" in state.verified_info:
                context_lines.append(
                    f"- Số điện thoại: {state.verified_info['phone']} (Đã xác minh)"
                )
            for k, v in state.verified_info.items():
                if k not in ("order_code", "booking_code", "customer_name", "phone"):
                    context_lines.append(f"- {k}: {v}")
            if context_lines:
                context_guidance = (
                    "\n\n[THÔNG TIN ĐÃ XÁC MINH TRƯỚC ĐÓ - KHÔNG HỎI LẠI]:\n"
                    + "\n".join(context_lines)
                    + "\nTUYỆT ĐỐI KHÔNG hỏi lại khách hàng những thông tin đã xác minh ở trên. Hãy sử dụng trực tiếp để xử lý yêu cầu tiếp theo của khách."
                )
            if state.summary:
                context_guidance = (
                    f"\n\n[BẢN TÓM TẮT NGỮ CẢNH HỘI THOẠI TRƯỚC ĐÓ]:\n{state.summary}\n"
                    + context_guidance
                )
        elif state.summary:
            context_guidance = (
                f"\n\n[BẢN TÓM TẮT NGỮ CẢNH HỘI THOẠI TRƯỚC ĐÓ]:\n{state.summary}\n"
            )

        # 4. Check for unmasked sensitive PII using PII-Tracer model and SensitiveDataType enum
        detected_sensitive = detect_sensitive_pii(message)
        has_pii = any(
            is_pii_type(lbl)
            for lbl, vals in detected_sensitive.items()
            if vals and lbl not in ("cards", "bank_account")
        )
        if has_pii:
            context_guidance += (
                "\n\n[CẢNH BÁO BẢO MẬT DỮ LIỆU CÁ NHÂN]:\n"
                "Khách hàng vừa cung cấp thông tin cá nhân/nhạy cảm (PII). "
                "TUYỆT ĐỐI KHÔNG lặp lại bất kỳ thông tin nhạy cảm nào trong câu trả lời. "
                "Hãy nhắc nhở khách hàng: 'Để bảo đảm an toàn thông tin cá nhân và tài khoản, quý khách vui lòng không cung cấp thông tin nhạy cảm qua chat.'"
            )

        full_system_prompt = base_system_prompt + context_guidance

        # Bind tools to the LLM
        bound_llm = self.llm.bind_tools(tools)

        messages: list[BaseMessage] = [
            SystemMessage(content=full_system_prompt),
            *conversation_history,
            HumanMessage(content=message),
        ]

        tool_calls_count = 0
        tool_outputs: list[dict[str, Any]] = []

        while tool_calls_count < self.max_tool_calls:
            ai_msg: AIMessage = bound_llm.invoke(
                messages, config={"callbacks": [tracer]}
            )
            messages.append(ai_msg)

            if not ai_msg.tool_calls:
                break

            for tool_call in ai_msg.tool_calls:
                if tool_calls_count >= self.max_tool_calls:
                    logger.warning(
                        "Reached max tool calls (%d) for run %s",
                        self.max_tool_calls,
                        run_id,
                    )
                    break

                tool_name = tool_call["name"]
                tool_args = tool_call["args"]
                tool_id = tool_call.get("id", str(uuid.uuid4()))

                # Update primary intent based on tool invoked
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

                tool_fn = tool_map.get(tool_name)
                if tool_fn is not None:
                    try:
                        res = tool_fn.invoke(tool_args, config={"callbacks": [tracer]})
                        res_str = (
                            json.dumps(res, ensure_ascii=False)
                            if isinstance(res, dict)
                            else str(res)
                        )
                        if isinstance(res, dict):
                            tool_outputs.append(res)

                        # Capture verified info into state ONLY when tool execution is successful
                        if isinstance(res, dict) and res.get("status") in (
                            "ok",
                            "done",
                        ):
                            if "order_code" in tool_args:
                                state.update_verified_info(
                                    "order_code", tool_args["order_code"]
                                )
                            if "booking_code" in tool_args:
                                state.update_verified_info(
                                    "booking_code", tool_args["booking_code"]
                                )
                            if "phone" in tool_args:
                                state.update_verified_info("phone", tool_args["phone"])
                            data_field = res.get("data")
                            customer_name = None
                            if isinstance(data_field, dict):
                                order_or_booking = (
                                    data_field.get("order")
                                    or data_field.get("booking")
                                    or data_field
                                )
                                if isinstance(order_or_booking, dict):
                                    cust = order_or_booking.get("customer")
                                    if isinstance(cust, dict):
                                        customer_name = cust.get(
                                            "full_name"
                                        ) or cust.get("name")
                                    elif isinstance(cust, str):
                                        customer_name = cust
                            if not customer_name:
                                customer_name = (
                                    res.get("full_name")
                                    or res.get("customer")
                                    or res.get("customer_name")
                                )
                            if customer_name:
                                state.update_verified_info(
                                    "customer_name", str(customer_name)
                                )
                    except Exception as err:  # noqa: BLE001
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

        final_reply = (
            messages[-1].content
            if messages and isinstance(messages[-1], AIMessage)
            else ""
        )
        if not final_reply and messages:
            final_ai = self.llm.invoke(messages, config={"callbacks": [tracer]})
            final_reply = final_ai.content

        # Enforce security reply guard: anti-repetition of sensitive numbers + customer reminder
        final_reply = enforce_sensitive_reply_guard(
            str(final_reply), detected_sensitive
        )

        # No promise of money or perks (BizCare §6): a reply that promises is replaced as a whole.
        # The turn's tool calls are read back from the messages (ticket trace events + guard input).
        guarded = guard_reply(final_reply, TurnTools.from_messages(tracer, messages))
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
                    tool_outputs,
                )
            except Exception as e:  # noqa: BLE001
                logger.warning("Grounding check failed: %s", e)

        # 4. Check and perform context compaction if exceeding thresholds (UC-06, BizCare §3.7.a, node 7)
        messages_to_save = messages
        if should_compact(
            workspace_id=self.workspace_id,
            turn_count=actual_turn_id,
            message_count=len(messages),
            custom_threshold=self.compaction_threshold,
        ):
            compaction_res = compact_conversation(
                messages=messages,
                verified_info=state.verified_info,
                llm=self.llm,
            )
            if compaction_res.compacted and compaction_res.summary:
                state.summary = compaction_res.summary
                messages_to_save = compaction_res.pruned_messages
                logger.info(
                    "Conversation compacted successfully for session %s (pruned message count: %d)",
                    session_id,
                    len(messages_to_save),
                )
            else:
                logger.warning(
                    "Compaction rejected by validator or failed for session %s: %s. Keeping full history.",
                    session_id,
                    compaction_res.error_message,
                )

        state.turn_count = actual_turn_id
        saved_state = self._memory.save_state(
            conversation_id=session_id,
            state=state,
            messages=messages_to_save,
            run_id=run_id,
        )

        # Finalize and persist trace
        try:
            status = "flagged" if ungrounded else "success"
            tracer._finalize_and_save(status=status)
        except Exception as e:  # noqa: BLE001
            logger.warning("Failed to finalize trace: %s", e)

        return {
            "reply": str(final_reply),
            "run_id": run_id,
            "tool_calls_count": tool_calls_count,
            "ungrounded_facts": ungrounded,
            "messages": [
                m.model_dump()
                if hasattr(m, "model_dump")
                else (m.dict() if hasattr(m, "dict") else str(m))
                for m in messages
            ],
            "trace": tracer.final_trace,
            "verified_info": dict(saved_state.verified_info),
            "primary_intent": saved_state.primary_intent,
            "summary": saved_state.summary,
            "compacted": bool(saved_state.summary),
            "is_resumed": is_resumed,
        }
