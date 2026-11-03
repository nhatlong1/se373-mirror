"""UC-03 Agent Loop for executing multi-tenant customer requests with tools and skills."""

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

from agents.uc03_agent.prompt import build_uc03_system_prompt
from observability.tracer import HelpdeskTraceCallbackHandler
from tools.confirmation import ConfirmationGate, PendingActionStore, TurnContext
from tools.grounding import find_ungrounded_facts
from tools.identity import IdentityGuard
from tools.langchain_tools import build_ticket_tools, build_tools
from tools.service import ToolService
from tools.ticket_service import TicketService, default_ticket_service
from tools.workspace import load_workspace

logger = logging.getLogger("bizcare.agents.uc03")


class UC03Agent:
    """Agent loop for UC-03: binds tools, enforces step limits, traces execution, and loads skills."""

    def __init__(
        self,
        workspace_id: str,
        llm: BaseChatModel | None = None,
        service: ToolService | None = None,
        max_tool_calls: int = 6,
        confirmation_gate: ConfirmationGate | None = None,
        identity_guard: IdentityGuard | None = None,
        ticket_service: TicketService | None = None,
    ):
        self.workspace_id = workspace_id
        self._llm = llm
        self.max_tool_calls = max_tool_calls
        self._gate = confirmation_gate or ConfirmationGate(PendingActionStore())
        self._guard = identity_guard or IdentityGuard()
        # UC-04 tickets live in BizCare's SQLite (data/tickets.db); the file opens on the first ticket tool call.
        self.tickets = ticket_service or default_ticket_service()

        if service is not None:
            self.service = service
            self.workspace = service.workspace
        else:
            self.workspace = load_workspace(workspace_id)
            self.service = ToolService(self.workspace, self._gate, self._guard)

    @property
    def llm(self) -> BaseChatModel:
        if self._llm is None:
            model_name = os.getenv("OPENAI_MODEL", "gpt-4o-mini")
            self._llm = ChatOpenAI(model=model_name, temperature=0.0)
        return self._llm

    def run(
        self,
        message: str,
        session_id: str = "default_session",
        turn_id: int = 1,
        run_id: str | None = None,
        today: str | None = None,
    ) -> dict[str, Any]:
        """Execute a single conversation turn through the agent loop."""
        run_id = run_id or f"run-{uuid.uuid4().hex[:12]}"
        tracer = HelpdeskTraceCallbackHandler(
            workspace_id=self.workspace_id,
            conversation_id=session_id,
            run_id=run_id,
        )
        tracer.user_input = message
        tracer.root_run_id = run_id

        ctx = TurnContext(
            workspace_id=self.workspace_id,
            conversation_id=session_id,
            turn_id=turn_id,
            customer_message=message,
            run_id=run_id,
        )

        tools = build_tools(ctx, self.service) + build_ticket_tools(ctx, self.tickets)
        tool_map = {tool.name: tool for tool in tools}

        system_prompt = build_uc03_system_prompt(self.workspace.meta, today=today)

        # Bind tools to the LLM
        bound_llm = self.llm.bind_tools(tools)

        messages: list[BaseMessage] = [
            SystemMessage(content=system_prompt),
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

                tool = tool_map.get(tool_name)
                if tool is not None:
                    try:
                        res = tool.invoke(tool_args, config={"callbacks": [tracer]})
                        tool_outputs.append(
                            res if isinstance(res, dict) else {"result": res}
                        )
                        res_str = (
                            json.dumps(res, ensure_ascii=False)
                            if isinstance(res, dict)
                            else str(res)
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

        # Grounding check if tools were invoked
        ungrounded = []
        if tool_outputs and final_reply:
            try:
                ungrounded = find_ungrounded_facts(str(final_reply), tool_outputs)
            except Exception as e:  # noqa: BLE001
                logger.debug("Grounding check skipped: %s", e)

        # Finalize and persist observability trace
        try:
            tracer._finalize_and_save(status="success")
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
        }
