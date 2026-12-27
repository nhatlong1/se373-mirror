"""TicketService: the UC-04 ticket lifecycle. Every hard rule lives here, so the LLM cannot bypass it.

    create_ticket()  validator (ticket_rules.py) -> 24h dedup -> new ticket or update of the old one
    get_ticket()     ticket id + phone must match, otherwise nothing is revealed
    list_tickets()   the customer's tickets (by phone), filtered by status / order code
    update_ticket()  agent adds what the customer sent; status changes go through the state machine;
                     a closed ticket takes nothing (TICKET_CLOSED: offer a new ticket instead)
    staff_update()   staff changes status (staff inbox, BizCare §5.3); a real change notifies the
                     customer on their channel (ticket_notify.py, Messenger only within 24 hours)

Every blocked status change leaves the ticket unchanged and is recorded three ways: a warning on
the "bizcare.tickets" logger, a row in blocked_transitions, and the tool output
(error_code=INVALID_TRANSITION) that the tracer stores in the trace.

Dedup (BizCare §3.6.a): same workspace + same phone + ticket not closed + created less than 24h ago
+ same issue (same order / booking code; if one side has no code, same category)
-> update the old ticket and return its id instead of creating a new one.

Tool results reuse ToolResult (result.py) but carry their own next_step texts below.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from functools import cache, wraps

from pydantic import ValidationError

from schemas.ticket import (
    PRIORITY_RANK,
    STATUS_LABELS,
    Actor,
    BlockedTransition,
    Channel,
    HistoryEntry,
    Notification,
    Ticket,
    TicketDraft,
    TicketStatus,
    conversation_channel,
)
from tools.confirmation import TurnContext
from tools.result import ToolResult, ToolStatus
from tools.ticket_notify import TicketNotifier
from tools.ticket_rules import STAFF_ONLY, blocked_reason, check_ticket
from tools.ticket_store import TicketStore, TicketStoreUnavailable
from utils.pii_mask import mask_text
from utils.text import mask_customer_reply, mask_phone

logger = logging.getLogger(__name__)

DUPLICATE_WINDOW = timedelta(hours=24)
LIST_LIMIT = 10
# Fixed text on mismatch: does not reveal whether the ticket id exists.
NOT_FOUND = "No ticket matches this ticket id and phone number."
CLOSED_HINT = (
    "Closed tickets are final: they cannot be reopened or changed. If the problem is still there, "
    "offer to create a new ticket for it."
)
NEXT_STEP: dict[str, str] = {
    "done": (
        "Tell the customer the result, using the exact ticket_id from data. Do not promise an outcome, "
        "refund or deadline."
    ),
    "ok": (
        "Answer only with what is in data. Say the current status in natural Vietnamese: status_label "
        "explains it in English, translate it (e.g. 'nhân viên đang xử lý'), never quote it or the raw "
        "status code. If staff_replies is present, relay the text of the relevant reply verbatim "
        "(quote it); never paraphrase or drop details. This works even in a new chat session. Never "
        "mention internal staff notes or notification bookkeeping. Do not guess progress, dates or amounts."
    ),
    "not_found": (
        "The ticket id and phone do not match. Do not say whether the ticket exists; ask the customer to "
        "check the ticket id and phone number."
    ),
    "invalid_args": (
        "Nothing was saved. Fix exactly the problems listed in message and call the tool again; if "
        "information is missing, ask the customer instead of guessing."
    ),
    "not_allowed": (
        "Nothing changed. Explain to the customer what message says and what they can do instead; never "
        "say the ticket was changed, reopened, resolved or closed."
    ),
    "api_unavailable": (
        "Apologize: the ticket system is down. Do not invent a ticket id or status; suggest trying again "
        "shortly or talking to staff."
    ),
}


class InvalidTransition(Exception):
    """Staff tried an invalid status change (already blocked and logged)."""


def utc_now() -> datetime:
    return datetime.now(UTC)


def ticket_result(status: ToolStatus, message: str, **extra) -> ToolResult:
    return ToolResult(status=status, message=message, next_step=NEXT_STEP[status], **extra)


def ticket_validation_message(exc: ValidationError) -> str:
    """handle_validation_error of the ticket tools: the LLM gets the exact field problems."""
    reasons = [f"{'.'.join(str(p) for p in err['loc'])}: {err['msg']}" for err in exc.errors()]
    return json.dumps(ticket_result("invalid_args", "; ".join(reasons)).dump(), ensure_ascii=False)


def same_issue(old: TicketDraft, new: TicketDraft) -> bool:
    if old.related_order_or_booking and new.related_order_or_booking:
        return old.related_order_or_booking == new.related_order_or_booking
    return old.category == new.category


# Code-only fields the LLM never needs (entities may hold an email; channel data is for notifications).
LLM_HIDDEN = {
    "customer_ref",
    "entities",
    "channel",
    "conversation_id",
    "run_id",
    "verified_customer_info",
}

# History is internal bookkeeping (staff notes, notification outcomes). Only the free-text replies
# staff explicitly wrote for the customer may reach the LLM / customer.
CUSTOMER_VISIBLE_ACTIONS = {"replied"}


def staff_replies(ticket: Ticket) -> list[dict]:
    """Customer-visible staff replies of a ticket, oldest first (identifiers are masked)."""
    return [
        {"at": entry.at.isoformat(), "text": mask_customer_reply((entry.note or "").strip())}
        for entry in ticket.history
        if entry.actor == Actor.STAFF and entry.action in CUSTOMER_VISIBLE_ACTIONS and (entry.note or "").strip()
    ]


def ticket_view(ticket: Ticket, *, full: bool = False) -> dict:
    """What the LLM sees: phone always masked; internal history is never exposed.

    A detail view (``full=True``) adds ``staff_replies``: the texts staff sent to the customer.
    They live on the ticket, so a customer can read them from a later chat session by giving the
    ticket id and phone (P3-T14, BizCare §3.6). Internal notes are not part of this view.
    """
    hidden = LLM_HIDDEN | {"history"}
    if not full:
        hidden |= {"details"}
    data = ticket.model_dump(mode="json", exclude=hidden, exclude_none=True)
    data["customer_phone"] = mask_phone(ticket.customer_ref)
    data["status_label"] = STATUS_LABELS[ticket.status]
    if full:
        data["staff_replies"] = staff_replies(ticket)
    return data


def _store_errors(method: Callable[..., ToolResult]) -> Callable[..., ToolResult]:
    """DB still failing after the retries -> api_unavailable, never a raw error to the LLM."""

    @wraps(method)
    def run(*args, **kwargs) -> ToolResult:
        try:
            return method(*args, **kwargs)
        except TicketStoreUnavailable as err:
            logger.error("Ticket store unavailable: %s", err)
            return ticket_result(
                "api_unavailable",
                "The ticket system is unavailable; nothing was done.",
                error_code="TICKET_STORE_UNAVAILABLE",
            )

    return run


class TicketService:
    def __init__(
        self,
        store: TicketStore,
        *,
        clock: Callable[[], datetime] = utc_now,
        mask: Callable[[str], str] = mask_text,
        notifier: TicketNotifier | None = None,
    ) -> None:
        self.store = store
        self._clock = clock
        self._mask = mask  # masks PII in free text before it is stored
        self.notifier = notifier or TicketNotifier(store, clock=clock)

    # ------------------------------------------------------------------ agent tools
    @_store_errors
    def create_ticket(
        self,
        ctx: TurnContext,
        phone: str,
        draft: TicketDraft,
        *,
        entities: dict[str, str] | None = None,
        channel: Channel | None = None,
        customer_name: str | None = None,
        customer_email: str | None = None,
    ) -> ToolResult:
        """`entities` (UC-01's extraction) and `channel` come from code, never from the LLM.
        Without an explicit channel it is the conversation's (a Messenger conversation id -> MESSENGER)."""
        entities = {k: v for k, v in (entities or {}).items() if v and k != "phone"}
        clean_name = (customer_name or "").strip() or None
        clean_email = (customer_email or "").strip() or (entities.get("email") or "").strip() or None
        problems = check_ticket(draft)
        if problems:
            return ticket_result(
                "invalid_args",
                "The ticket is NOT created yet. " + " ".join(problems),
                error_code="TICKET_INVALID",
            )
        now = self._clock()
        draft = draft.model_copy(update={"details": self._mask(draft.details)})
        old = self._find_duplicate(ctx.workspace_id, phone, draft, now)
        if old:
            ticket = self._follow_up(old, draft, now)
            # keep what was already known, add what is new
            ticket.entities = {**entities, **ticket.entities}
            info = dict(ticket.verified_customer_info or {})
            if clean_name:
                info["customer_name"] = clean_name
            if clean_email:
                info["customer_email"] = clean_email
            ticket.verified_customer_info = info
            self.store.save(ticket)
            return ticket_result(
                "done",
                f"The customer already reported this issue in ticket {ticket.ticket_id} less than 24 hours ago, "
                f"so NO new ticket was created; the new information was added to {ticket.ticket_id}. Give the "
                "customer this ticket id.",
                data={"ticket": ticket_view(ticket), "deduplicated": True},
            )
        verified_info: dict[str, str | None] = {
            "customer_phone": mask_phone(phone),
            "related_order_or_booking": draft.related_order_or_booking,
        }
        if clean_name:
            verified_info["customer_name"] = clean_name
        if clean_email:
            verified_info["customer_email"] = clean_email
        ticket = Ticket(
            **draft.model_dump(),
            ticket_id=self.store.new_ticket_id(),
            workspace_id=ctx.workspace_id,
            customer_ref=phone,
            conversation_id=ctx.conversation_id,
            run_id=ctx.run_id,
            verified_customer_info=verified_info,
            created_at=now,
            updated_at=now,
            history=[HistoryEntry(at=now, actor=Actor.AGENT, action="created")],
            entities=entities,
            channel=channel or conversation_channel(ctx.conversation_id),
        )
        self.store.save(ticket)
        logger.info(
            "Created ticket %s (%s) run=%s",
            ticket.ticket_id,
            ctx.workspace_id,
            ctx.run_id,
        )
        return ticket_result(
            "done",
            f"Created ticket {ticket.ticket_id} ({ticket.category}, priority {ticket.priority}). Give the customer "
            "the ticket id; staff will follow up.",
            data={"ticket": ticket_view(ticket), "deduplicated": False},
        )

    @_store_errors
    def get_ticket(self, ctx: TurnContext, ticket_id: str, phone: str) -> ToolResult:
        ticket = self._customer_ticket(ctx.workspace_id, ticket_id, phone)
        if ticket is None:
            return ticket_result("not_found", NOT_FOUND)
        message = f"Ticket {ticket.ticket_id}: current status is {ticket.status} ({STATUS_LABELS[ticket.status]})."
        replies = staff_replies(ticket)
        if replies:
            message += f" {len(replies)} staff reply/replies in staff_replies (customer-visible)."
        return ticket_result(
            "ok",
            message,
            data={"ticket": ticket_view(ticket, full=True)},
        )

    @_store_errors
    def list_tickets(
        self,
        ctx: TurnContext,
        phone: str,
        status: TicketStatus | None = None,
        related_order_or_booking: str | None = None,
    ) -> ToolResult:
        tickets = [
            t
            for t in self.store.list_for_customer(ctx.workspace_id, phone)
            if (status is None or t.status == status)
            and (related_order_or_booking is None or t.related_order_or_booking == related_order_or_booking)
        ]
        if not tickets:
            return ticket_result("ok", "This phone number has no matching ticket.", data={"tickets": []})
        return ticket_result(
            "ok",
            f"{len(tickets)} ticket(s), newest first. Pick the one matching what the customer asked; if several "
            "match, report all of them; if it is unclear which one, ask the customer.",
            data={"tickets": [ticket_view(t) for t in tickets[:LIST_LIMIT]]},
        )

    @_store_errors
    def update_ticket(
        self,
        ctx: TurnContext,
        ticket_id: str,
        phone: str,
        note: str | None = None,
        status: TicketStatus | None = None,
        *,
        customer_name: str | None = None,
        customer_email: str | None = None,
    ) -> ToolResult:
        ticket = self._customer_ticket(ctx.workspace_id, ticket_id, phone)
        if ticket is None:
            return ticket_result("not_found", NOT_FOUND)
        clean_name = (customer_name or "").strip() or None
        clean_email = (customer_email or "").strip() or None
        if not (note and note.strip()) and status is None and not clean_name and not clean_email:
            return ticket_result("invalid_args", "Give a note (what the customer added) or a status.")
        closed = ticket.status == TicketStatus.CLOSED
        if status is not None:
            reason = self._transition_problem(ticket, status, Actor.AGENT)
            if reason:
                self._log_blocked(ticket, status, Actor.AGENT, reason, ctx)
                return ticket_result(
                    "not_allowed",
                    f"{reason} Ticket {ticket.ticket_id} stays '{ticket.status}'."
                    + (f" {CLOSED_HINT}" if closed else ""),
                    error_code="INVALID_TRANSITION",
                    data={"ticket_id": ticket.ticket_id, "status": ticket.status},
                )
        if closed:  # a note on a closed ticket reaches nobody
            return ticket_result(
                "not_allowed",
                f"Ticket {ticket.ticket_id} is closed; nothing was saved. {CLOSED_HINT}",
                error_code="TICKET_CLOSED",
                data={"ticket_id": ticket.ticket_id, "status": ticket.status},
            )
        now = self._clock()
        ticket = ticket.model_copy(deep=True)
        before = ticket.status
        if note and note.strip():
            self._add_note(ticket, note, Actor.AGENT, now)
        if clean_name or clean_email:
            info = dict(ticket.verified_customer_info or {})
            if clean_name:
                info["customer_name"] = clean_name
            if clean_email:
                info["customer_email"] = clean_email
            ticket.verified_customer_info = info
        if status is not None and status != ticket.status:
            self._set_status(ticket, status, Actor.AGENT, now)
        self.store.save(ticket)
        data: dict = {"ticket": ticket_view(ticket)}
        if ticket.status != before:  # for the trace (BizCare §4.2)
            data["status_change"] = {"from": before, "to": ticket.status}
        return ticket_result(
            "done",
            f"Updated ticket {ticket.ticket_id}; current status: {ticket.status}.",
            data=data,
        )

    # ------------------------------------------------------------------ staff (inbox)
    def staff_update(
        self,
        workspace_id: str,
        ticket_id: str,
        *,
        status: TicketStatus | None = None,
        note: str | None = None,
        notify_customer: bool = True,
    ) -> Ticket:
        """Staff change a ticket (inbox). A real status change tells the customer on their channel
        unless staff untick notify_customer; notes alone are internal and never sent."""
        ticket = self.store.get(workspace_id, ticket_id)
        if ticket is None:
            raise KeyError(ticket_id)
        if status is not None:
            reason = self._transition_problem(ticket, status, Actor.STAFF)
            if reason:
                self._log_blocked(ticket, status, Actor.STAFF, reason)
                raise InvalidTransition(reason)
        now = self._clock()
        ticket = ticket.model_copy(deep=True)
        before = ticket.status
        if note and note.strip():
            self._add_note(ticket, note, Actor.STAFF, now)
        if status is not None and status != ticket.status:
            self._set_status(ticket, status, Actor.STAFF, now)
        if notify_customer and ticket.status != before:
            self._notify_status_change(ticket, before, now)
        self.store.save(ticket)
        return ticket

    def staff_reply(
        self,
        workspace_id: str,
        ticket_id: str,
        *,
        message: str,
        notify_customer: bool = True,
    ) -> tuple[Ticket, Notification | None]:
        """Staff send a free-text reply to the customer (inbox). Closed tickets are final."""
        ticket = self.store.get(workspace_id, ticket_id)
        if ticket is None:
            raise KeyError(ticket_id)
        if ticket.status == TicketStatus.CLOSED:
            raise InvalidTransition("Ticket is closed; reply to a new ticket instead.")

        now = self._clock()
        # Customer-facing text: keep dates/times (PII-Tracer labels "17h" as a private date),
        # mask identifiers that must never be stored or echoed (phone / email / CCCD / card).
        text = mask_customer_reply(message.strip())
        ticket = ticket.model_copy(deep=True)
        ticket.history.append(HistoryEntry(at=now, actor=Actor.STAFF, action="replied", note=text))
        ticket.updated_at = now

        note: Notification | None = None
        if notify_customer:
            try:
                note = self.notifier.reply(ticket, text)
            except TicketStoreUnavailable as err:  # the reply itself is still saved
                logger.error("Could not queue the customer reply: %s", err)
            else:
                outcome = f"{note.status} via {note.channel}" + (f" ({note.reason})" if note.reason else "")
                ticket.history.append(
                    HistoryEntry(
                        at=now,
                        actor=Actor.STAFF,
                        action="customer_notified",
                        note=f"reply: notification {outcome}",
                    )
                )
        self.store.save(ticket)
        return ticket, note

    def _notify_status_change(self, ticket: Ticket, before: TicketStatus, now: datetime) -> None:
        """Queue the customer notification (ticket_notify.py) and note the outcome in the history."""
        try:
            sent = self.notifier.status_changed(ticket, before)
        except TicketStoreUnavailable as err:  # the status change itself is still saved
            logger.error("Could not queue the customer notification: %s", err)
            return
        outcome = f"{sent.status} via {sent.channel}" + (f" ({sent.reason})" if sent.reason else "")
        ticket.history.append(
            HistoryEntry(
                at=now,
                actor=Actor.STAFF,
                action="customer_notified",
                note=f"{before} -> {ticket.status}: notification {outcome}",
            )
        )

    def record_inbound(
        self,
        workspace_id: str,
        conversation_id: str,
        channel: Channel | None = None,
    ) -> datetime | None:
        """The customer just wrote: opens Messenger's 24-hour reply window. Never breaks the chat."""
        now = self._clock()
        try:
            self.store.record_inbound(
                workspace_id,
                conversation_id,
                channel or conversation_channel(conversation_id),
                now,
            )
        except TicketStoreUnavailable as err:
            logger.error("Could not record the customer's last message time: %s", err)
            return None
        return now

    # ------------------------------------------------------------------ internals
    def _customer_ticket(self, workspace_id: str, ticket_id: str, phone: str) -> Ticket | None:
        ticket = self.store.get(workspace_id, ticket_id)
        return ticket if ticket and ticket.customer_ref == phone else None

    def _find_duplicate(self, workspace_id: str, phone: str, draft: TicketDraft, now: datetime) -> Ticket | None:
        for ticket in self.store.list_for_customer(workspace_id, phone):  # newest first
            if (
                ticket.status != TicketStatus.CLOSED
                and now - ticket.created_at < DUPLICATE_WINDOW
                and same_issue(ticket, draft)
            ):
                return ticket
        return None

    def _follow_up(self, old: Ticket, draft: TicketDraft, now: datetime) -> Ticket:
        """The customer reports the same issue again: merge into the old ticket instead of a new one."""
        ticket = old.model_copy(deep=True)
        ticket.details = f"{ticket.details}\n[Customer follow-up] {draft.details}"
        ticket.history.append(
            HistoryEntry(
                at=now,
                actor=Actor.AGENT,
                action="customer_follow_up",
                note=draft.summary,
            )
        )
        if PRIORITY_RANK[draft.priority] > PRIORITY_RANK[ticket.priority]:  # raise only, never lower
            ticket.priority, ticket.priority_reason = (
                draft.priority,
                draft.priority_reason,
            )
        if not ticket.related_order_or_booking:
            ticket.related_order_or_booking = draft.related_order_or_booking
        if ticket.status == TicketStatus.WAITING_CUSTOMER:  # the customer replied: the one step the agent may take
            self._set_status(ticket, TicketStatus.IN_PROGRESS, Actor.AGENT, now)
        ticket.updated_at = now
        return ticket

    def _add_note(self, ticket: Ticket, note: str, actor: Actor, now: datetime) -> None:
        note = self._mask(note.strip())
        if actor == Actor.AGENT:
            ticket.details = f"{ticket.details}\n[Customer added] {note}"
        ticket.history.append(HistoryEntry(at=now, actor=actor, action="note", note=note))
        ticket.updated_at = now

    @staticmethod
    def _set_status(ticket: Ticket, status: TicketStatus, actor: Actor, now: datetime) -> None:
        ticket.history.append(
            HistoryEntry(
                at=now,
                actor=actor,
                action="status_changed",
                from_status=ticket.status,
                to_status=status,
            )
        )
        ticket.status = status
        ticket.updated_at = now

    @staticmethod
    def _transition_problem(ticket: Ticket, target: TicketStatus, actor: Actor) -> str | None:
        if target == ticket.status and not (actor == Actor.AGENT and target in STAFF_ONLY):
            return None  # same status: not a status change
        return blocked_reason(ticket.status, target, actor)

    def _log_blocked(
        self,
        ticket: Ticket,
        target: TicketStatus,
        actor: Actor,
        reason: str,
        ctx: TurnContext | None = None,
    ) -> None:
        record = BlockedTransition(
            at=self._clock(),
            workspace_id=ticket.workspace_id,
            ticket_id=ticket.ticket_id,
            actor=actor,
            from_status=ticket.status,
            to_status=target,
            reason=reason,
            conversation_id=ctx.conversation_id if ctx else None,
            run_id=ctx.run_id if ctx else None,
        )
        logger.warning(
            "Blocked ticket status change %s: %s -> %s (actor=%s, run=%s): %s",
            ticket.ticket_id,
            ticket.status,
            target,
            actor,
            record.run_id,
            reason,
        )
        self.store.log_blocked(record)


@cache
def default_ticket_service() -> TicketService:
    """One TicketService for the whole server (the agent is rebuilt per message, the DB is not).

    Ticket updates for Messenger customers are pushed through the Send API (P3-T12) as soon as staff
    change the status; the widget fetches its own.
    """
    # services imports tools: import here, not at the top of the module
    from services.messenger import deliver_notification

    store = TicketStore()
    notifier = TicketNotifier(store, senders={Channel.MESSENGER: deliver_notification})
    return TicketService(store, notifier=notifier)
