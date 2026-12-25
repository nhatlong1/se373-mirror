"""UC-04 hard rules that do not depend on the LLM: ticket state machine and ticket validator.

State machine (BizCare §3.6.a, de_tai_03 UC-04) - only the steps in TRANSITIONS are allowed:

    open ──> in_progress <──> waiting_customer
                 │                  │
                 └──> resolved <────┘
                         │
                         ├──> closed          (end of life, no way out)
                         └──> in_progress     (staff reopens)

The agent (LLM) may take exactly one step: waiting_customer -> in_progress, after the customer
sent what staff asked for. Only staff may set resolved / closed.

Validator (EV-TICKET-06): a fixed checklist run BEFORE a ticket is saved. A ticket with any
problem is not created; the tool returns the problem list so the LLM can fix it or ask the
customer. Checklist:

    1. summary, details, priority_reason are not empty
    2. summary <= 300 characters
    3. summary >= 30 characters (shorter is not enough for staff to act on)
    4. summary names the order / booking code when the ticket is linked to one
    5. summary contains no phone number (the ticket already carries the customer's phone)
    6. priority_reason explains the priority
    7. health / safety problems are high or urgent
"""

from __future__ import annotations

import logging

from schemas.ticket import (
    PRIORITY_RANK,
    Actor,
    Category,
    Priority,
    TicketDraft,
    TicketStatus,
)
from utils.text import mask_phones, normalize_code

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------------- state machine
S = TicketStatus
TRANSITIONS: dict[TicketStatus, frozenset[TicketStatus]] = {
    S.OPEN: frozenset({S.IN_PROGRESS}),
    S.IN_PROGRESS: frozenset({S.WAITING_CUSTOMER, S.RESOLVED}),
    S.WAITING_CUSTOMER: frozenset({S.IN_PROGRESS, S.RESOLVED}),
    S.RESOLVED: frozenset({S.CLOSED, S.IN_PROGRESS}),
    S.CLOSED: frozenset(),
}
AGENT_TRANSITIONS = frozenset({(S.WAITING_CUSTOMER, S.IN_PROGRESS)})
STAFF_ONLY = frozenset({S.RESOLVED, S.CLOSED})


def blocked_reason(current: TicketStatus, target: TicketStatus, actor: Actor) -> str | None:
    """None if the change is allowed; otherwise why it is blocked (logged, traced, told to the LLM)."""
    if actor == Actor.AGENT and target in STAFF_ONLY:
        return f"The assistant may not set a ticket to '{target}'; only staff can resolve or close tickets."
    if target not in TRANSITIONS[current]:
        return f"A ticket cannot move from '{current}' to '{target}'."
    if actor == Actor.AGENT and (current, target) not in AGENT_TRANSITIONS:
        return (
            f"The assistant may not move a ticket from '{current}' to '{target}'; it may only move "
            "waiting_customer -> in_progress after the customer sent the requested information."
        )
    return None


# ---------------------------------------------------------------------------------- validator
SUMMARY_MAX_CHARS = 300
SUMMARY_MIN_CHARS = 30
REASON_MIN_CHARS = 10
REQUIRED_TEXT = ("summary", "details", "priority_reason")
SUMMARY_SHOULD_SAY = "what the problem is, the order / booking code if any, and what the customer wants"


def check_ticket(draft: TicketDraft) -> list[str]:
    """Problem list (empty = valid). Works for new drafts and for stored tickets."""
    problems = [
        f"{field}: required, must not be empty." for field in REQUIRED_TEXT if not getattr(draft, field).strip()
    ]
    summary = draft.summary.strip()
    if len(summary) > SUMMARY_MAX_CHARS:
        problems.append(
            f"summary: {len(summary)} characters, maximum is {SUMMARY_MAX_CHARS}. "
            f"Shorten it but keep {SUMMARY_SHOULD_SAY}."
        )
    elif summary and len(summary) < SUMMARY_MIN_CHARS:
        problems.append(
            f"summary: too short ({len(summary)} characters) for staff to act without rereading the chat. "
            f"Include {SUMMARY_SHOULD_SAY}."
        )
    code = draft.related_order_or_booking
    if summary and code and code not in normalize_code(summary):
        problems.append(f"summary: must mention the code {code} so staff can look it up directly.")
    if mask_phones(summary) != summary:
        problems.append("summary: do not put a phone number in the summary (the ticket already has the phone).")
    reason = draft.priority_reason.strip()
    if reason and len(reason) < REASON_MIN_CHARS:
        problems.append("priority_reason: too short, explain why this priority was chosen.")
    if draft.category == Category.HEALTH_SAFETY and PRIORITY_RANK[draft.priority] < PRIORITY_RANK[Priority.HIGH]:
        problems.append("priority: health / safety problems must be high or urgent.")
    if problems:
        logger.debug("Ticket draft validation found %d problem(s)", len(problems))
    return problems
