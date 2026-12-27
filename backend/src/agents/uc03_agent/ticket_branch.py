"""UC-04 ticket branch inside the UC-03 agent loop (BizCare §4.1 node 4, §4.2 Observability, §6).

The LLM still picks the ticket tools itself (team rule: no forced tool_choice). Code only
    - writes each ticket step into the trace: branch=ticket, ticket_id, created / deduplicated /
      looked_up / listed / updated / status_changed / transition_blocked (from -> to);
    - scans the final reply for promises of money or perks and replaces it (tools/money_guard.py),
      keeping the ticket id opened this turn.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Literal

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage

from observability.langfuse_client import langfuse_observation, update_langfuse_observation
from observability.tracer import HelpdeskTraceCallbackHandler
from tools.langchain_tools import TICKET_TOOLS
from tools.money_guard import guard_money_reply

logger = logging.getLogger(__name__)


def _ticket_event(name: str, args: dict[str, Any], res: dict[str, Any]) -> tuple[str, dict]:
    status = res.get("status")
    raw_data = res.get("data")
    data: dict[str, Any] = raw_data if isinstance(raw_data, dict) else {}
    raw_ticket = data.get("ticket")
    ticket: dict[str, Any] = raw_ticket if isinstance(raw_ticket, dict) else {}
    info: dict[str, Any] = {
        "tool": name,
        "tool_status": status,
        "ticket_id": ticket.get("ticket_id") or data.get("ticket_id") or args.get("ticket_id"),
    }
    if ticket.get("status") or data.get("status"):
        info["ticket_status"] = ticket.get("status") or data.get("status")
    if res.get("error_code"):
        info["error_code"] = res["error_code"]

    if name == "create_ticket":
        if status != "done":
            return "create_rejected", info
        info.update(category=ticket.get("category"), priority=ticket.get("priority"))
        return ("deduplicated" if data.get("deduplicated") else "created"), info
    if name == "get_ticket":
        return "looked_up", info
    if name == "list_tickets":
        tickets = data.get("tickets") or []
        info["tickets"] = [{"ticket_id": t.get("ticket_id"), "status": t.get("status")} for t in tickets]
        return "listed", info
    # update_ticket
    if res.get("error_code") == "INVALID_TRANSITION":
        info.update(from_status=data.get("status"), to_status=args.get("status"))
        return "transition_blocked", info
    change = data.get("status_change")
    if status == "done" and change:
        info.update(from_status=change.get("from"), to_status=change.get("to"))
        return "status_changed", info
    return "updated", info


class TurnTools:
    """The tools that ran in one turn, kept by name (ticket results are written by the LLM)."""

    def __init__(self, tracer: HelpdeskTraceCallbackHandler, *, trace_callback: Any = None) -> None:
        self.tracer = tracer
        self.trace_callback = trace_callback
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def add(self, name: str, args: dict[str, Any], res: Any) -> None:
        if not isinstance(res, dict):
            return
        self.calls.append((name, res))
        if name in TICKET_TOOLS:
            event, info = _ticket_event(name, args or {}, res)
            self.tracer.record_ticket_event(event, info)
            level: Literal["DEBUG", "DEFAULT", "WARNING", "ERROR"] | None = (
                "WARNING" if event in {"create_rejected", "transition_blocked"} else None
            )
            with langfuse_observation(
                f"bizcare.uc03.ticket.{event}",
                as_type="span",
                input={"tool": name, "args": args or {}},
                metadata={
                    "branch": "ticket",
                    "event": event,
                    **info,
                },
                trace_callback=self.trace_callback,
            ) as ticket_obs:
                update_langfuse_observation(
                    ticket_obs,
                    output={"event": event, **info},
                    level=level,
                    status_message=str(info.get("error_code")) if level and info.get("error_code") else None,
                )

    @classmethod
    def from_messages(
        cls,
        tracer: HelpdeskTraceCallbackHandler,
        messages: list[BaseMessage],
        *,
        trace_callback: Any = None,
    ) -> TurnTools:
        """Read this turn's tool calls back from the messages, after the loop.

        Every call the loop ran is an AIMessage tool_call answered by a ToolMessage with the same id,
        so the loop itself needs no hook (and a write run by the confirmation gate counts too).
        This turn = everything after the last customer message.
        """
        turn = cls(tracer, trace_callback=trace_callback)
        start = max(
            (i for i, m in enumerate(messages) if isinstance(m, HumanMessage)),
            default=-1,
        )
        called: dict[str, tuple[str, dict[str, Any]]] = {}
        for message in messages[start + 1 :]:
            if isinstance(message, AIMessage):
                for call in message.tool_calls:
                    called[call.get("id") or ""] = (
                        call["name"],
                        call.get("args") or {},
                    )
            elif isinstance(message, ToolMessage) and message.tool_call_id in called:
                name, args = called[message.tool_call_id]
                if not isinstance(message.content, str | bytes | bytearray):
                    continue
                try:
                    res = json.loads(message.content)
                except (TypeError, ValueError):
                    continue
                turn.add(name, args, res)
        return turn

    @property
    def business_outputs(self) -> list[dict[str, Any]]:
        return [res for name, res in self.calls if name not in TICKET_TOOLS]

    @property
    def money_evidence(self) -> list[dict[str, Any]]:
        """Business API results plus customer-visible staff replies from get_ticket.

        A staff reply is an authorised business decision, not the bot's own promise; it must be
        evidence for the money guard. Do not add the whole ticket: its ``details`` field may contain
        amounts the customer merely requested.
        """
        evidence: list[dict[str, Any]] = list(self.business_outputs)
        for name, res in self.calls:
            if name != "get_ticket" or not isinstance(res, dict):
                continue
            raw_data = res.get("data")
            data: dict[str, Any] = raw_data if isinstance(raw_data, dict) else {}
            raw_ticket = data.get("ticket")
            ticket: dict[str, Any] = raw_ticket if isinstance(raw_ticket, dict) else {}
            replies = ticket.get("staff_replies")
            if replies:
                evidence.append(
                    {
                        "ticket_id": ticket.get("ticket_id"),
                        "staff_replies": replies,
                    }
                )
        return evidence

    @property
    def ticket_id(self) -> str | None:
        """The ticket opened (or merged into) this turn, to keep in a replaced reply."""
        for name, res in reversed(self.calls):
            if name not in {"create_ticket", "get_ticket"}:
                continue
            if not isinstance(res, dict):
                continue
            status = res.get("status")
            if status not in {"done", "ok"}:
                continue
            ticket = (res.get("data") or {}).get("ticket") or {}
            if ticket.get("ticket_id"):
                return ticket.get("ticket_id")
        return None


def guard_reply(reply: str, turn: TurnTools) -> str:
    safe, found = guard_money_reply(reply, business_outputs=turn.money_evidence, ticket_id=turn.ticket_id)
    if found:
        actions = [f.action for f in found]
        findings = [{"action": f.action, "clause": f.clause} for f in found]
        logger.warning(
            "Reply promised money/perks (%s); replaced with the safe reply",
            ", ".join(actions),
        )
        turn.tracer.record_money_guard(findings, replaced=True)
        with langfuse_observation(
            "bizcare.uc03.money_guard",
            as_type="guardrail",
            input={"reply": reply, "ticket_id": turn.ticket_id},
            metadata={
                "replaced": True,
                "findings_count": len(findings),
                "actions": actions,
                "ticket_id": turn.ticket_id,
            },
            trace_callback=turn.trace_callback,
        ) as guard_obs:
            update_langfuse_observation(
                guard_obs,
                output={
                    "replaced": True,
                    "findings": findings,
                    "safe_reply": safe,
                },
                level="WARNING",
                status_message=", ".join(actions),
            )
    return safe
