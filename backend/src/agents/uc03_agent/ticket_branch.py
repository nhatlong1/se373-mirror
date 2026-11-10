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
from typing import Any

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
from observability.tracer import HelpdeskTraceCallbackHandler

from tools.langchain_tools import TICKET_TOOLS
from tools.money_guard import guard_money_reply

logger = logging.getLogger("bizcare.agents.uc03")


def _ticket_event(
    name: str, args: dict[str, Any], res: dict[str, Any]
) -> tuple[str, dict]:
    status = res.get("status")
    data = res.get("data") if isinstance(res.get("data"), dict) else {}
    ticket = data.get("ticket") if isinstance(data.get("ticket"), dict) else {}
    info: dict[str, Any] = {
        "tool": name,
        "tool_status": status,
        "ticket_id": ticket.get("ticket_id")
        or data.get("ticket_id")
        or args.get("ticket_id"),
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
        info["tickets"] = [
            {"ticket_id": t.get("ticket_id"), "status": t.get("status")}
            for t in tickets
        ]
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

    def __init__(self, tracer: HelpdeskTraceCallbackHandler) -> None:
        self.tracer = tracer
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def add(self, name: str, args: dict[str, Any], res: Any) -> None:
        if not isinstance(res, dict):
            return
        self.calls.append((name, res))
        if name in TICKET_TOOLS:
            event, info = _ticket_event(name, args or {}, res)
            self.tracer.record_ticket_event(event, info)

    @classmethod
    def from_messages(
        cls, tracer: HelpdeskTraceCallbackHandler, messages: list[BaseMessage]
    ) -> TurnTools:
        """Read this turn's tool calls back from the messages, after the loop.

        Every call the loop ran is an AIMessage tool_call answered by a ToolMessage with the same id,
        so the loop itself needs no hook (and a write run by the confirmation gate counts too).
        This turn = everything after the last customer message.
        """
        turn = cls(tracer)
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
    def ticket_id(self) -> str | None:
        """The ticket opened (or merged into) this turn, to keep in a replaced reply."""
        for name, res in reversed(self.calls):
            if name == "create_ticket" and res.get("status") == "done":
                ticket = (res.get("data") or {}).get("ticket") or {}
                return ticket.get("ticket_id")
        return None


def guard_reply(reply: str, turn: TurnTools) -> str:
    safe, found = guard_money_reply(
        reply, business_outputs=turn.business_outputs, ticket_id=turn.ticket_id
    )
    if found:
        logger.warning(
            "Reply promised money/perks (%s); replaced with the safe reply",
            ", ".join(f.action for f in found),
        )
        turn.tracer.record_money_guard(
            [{"action": f.action, "clause": f.clause} for f in found], replaced=True
        )
    return safe
