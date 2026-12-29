"""Messenger channel adapter (P3-T12): webhook events in, Send API out.

de_tai_03 §5.b, BizCare §5.2 (webhook, signature, Send API), §4.1 node 6 (answer on the channel the customer
used; Messenger only inside the 24-hour window), §4.3 send_message (only after the reviewer / guardrails).

    Meta ── POST /api/webhook/messenger ──► webhook.py: X-Hub-Signature-256 checked first (403 when missing / wrong)
        intake()        page id of each entry -> workspace (the fanpage the owner connected on portal S9, never
                        anything the customer typed); a message id already taken is dropped (Meta re-delivers
                        until it gets 200, a replayed request is dropped the same way). Meta gets 200 at once.
        handle_event()  in the background, one message of a customer at a time:
                        record the customer's message (opens the 24-hour window) -> AI notice + how to reach staff
                        on a new conversation -> the same workflow as the widget (UC-01 ... UC-08), conversation id
                        "messenger-<PSID>" -> send_text(reply)
    send_text()         the only way out to Messenger. Right before every call it checks the 24-hour window: outside
                        it the message is BLOCKED with reason OUTSIDE_24H_WINDOW (de_tai_03 §1.5.2: no proactive
                        messages, no message tags). Calls POST /{page-id}/messages with messaging_type RESPONSE and
                        the page token from services.fanpage in the Authorization header (never in a URL, log or
                        trace). Every attempt (sent / blocked / failed + reason) is a row in channels.db
                        (messenger_outbound, shown on S9) and a log line; with a run id also a trace line
                        (node "channel_send", tool call send_message), so the run shows whether it reached the customer.

What staff decide later goes out the same way, still only inside the window: replies they approve / edit /
reject in the review queue (deliver_review_updates) and ticket status updates (deliver_notification, plugged
into TicketNotifier by default_ticket_service).

STRICT CONSTRAINT: No regular expressions are used in this module.
"""

from __future__ import annotations

import logging
import sqlite3
import threading
import time
import uuid
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from contextvars import ContextVar, copy_context
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

import httpx

from core.config import load_agent_config
from core.logging import trace_id_var, workspace_id_var
from observability.middleware import supports_kwarg
from schemas.portal_config import has_ai_notice
from schemas.ticket import (
    MESSENGER_SESSION_PREFIX,
    Channel,
    Notification,
    NotificationStatus,
)
from services import fanpage
from services.portal_settings import get_assistant_config, public_profile
from tools.ticket_notify import OUTSIDE_24H_WINDOW, messenger_window_open
from tools.ticket_service import default_ticket_service
from tools.ticket_store import TicketStoreUnavailable

logger = logging.getLogger(__name__)

MAX_TEXT_CHARS = 2000  # Send API: one text message holds at most 2000 characters
MESSAGING_TYPE = "RESPONSE"  # an answer inside the 24-hour window; message tags are never used

# Fixed platform texts (written by code, never by the LLM).
UNSUPPORTED_REPLY = (
    "Dạ, hiện em chỉ đọc được tin nhắn dạng chữ. Anh/chị nhắn giúp em nội dung cần hỗ trợ bằng chữ nhé ạ."
)
ERROR_REPLY = "Dạ, hệ thống của em đang gặp sự cố nên chưa trả lời được. Anh/chị nhắn lại sau ít phút giúp em nhé ạ."
EMPTY_REPLY = "Dạ, em đã nhận được tin nhắn của anh/chị ạ."


class EventKind(StrEnum):
    TEXT = "text"
    POSTBACK = "postback"  # the customer tapped a button (e.g. "Get Started"): its title is read as text
    UNSUPPORTED = "unsupported"  # sticker, image, file...: the agent only reads text


class SendKind(StrEnum):
    GREETING = "greeting"  # AI notice + how to reach staff, first message of a conversation
    REPLY = "reply"  # the workflow's answer to the customer's message
    REVIEW_REPLY = "review_reply"  # the answer staff approved / edited / rejected later
    TICKET_UPDATE = "ticket_update"  # staff changed the status of the customer's ticket
    NOTICE = "notice"  # fixed platform text (message type not supported, system error)
    MANUAL = "manual"  # scripts/messenger_send.py


class SendStatus(StrEnum):
    SENT = "sent"
    BLOCKED = "blocked"  # not allowed (outside the 24-hour window): Meta is not called at all
    FAILED = "failed"  # allowed, but it did not reach the customer


class SendReason(StrEnum):
    OUTSIDE_24H_WINDOW = OUTSIDE_24H_WINDOW
    PAGE_NOT_CONNECTED = "PAGE_NOT_CONNECTED"
    NO_PAGE_TOKEN = "NO_PAGE_TOKEN"
    GRAPH_ERROR = "GRAPH_ERROR"
    NETWORK_ERROR = "NETWORK_ERROR"
    EMPTY_TEXT = "EMPTY_TEXT"


@dataclass(frozen=True)
class InboundEvent:
    """One customer message of a verified webhook payload."""

    page_id: str
    psid: str  # page-scoped id of the customer
    kind: EventKind
    text: str
    mid: str = ""  # Meta's message id ("" when Meta sends none: then it cannot be de-duplicated)

    @property
    def conversation_id(self) -> str:
        return conversation_id_for(self.psid)


@dataclass(frozen=True)
class SendOutcome:
    status: SendStatus
    reason: SendReason | None = None
    detail: str = ""
    message_ids: tuple[str, ...] = ()
    latency_ms: float = 0.0

    @property
    def sent(self) -> bool:
        return self.status == SendStatus.SENT


@dataclass
class Intake:
    """What the webhook does with one verified request."""

    accepted: list[tuple[str, InboundEvent]] = field(default_factory=list)
    duplicates: int = 0
    unrouted: int = 0  # from a page no workspace has connected


# Workspace id -> its BizCareOrchestrator (api.v1.endpoints.chat.get_orchestrator; tests pass a fake).
OrchestratorFor = Callable[[str], Any]


def conversation_id_for(psid: str) -> str:
    return MESSENGER_SESSION_PREFIX + psid


def psid_of(conversation_id: str | None) -> str | None:
    if conversation_id and conversation_id.startswith(MESSENGER_SESSION_PREFIX):
        return conversation_id[len(MESSENGER_SESSION_PREFIX) :] or None
    return None


# ---------------------------------------------------------------------------------------------- webhook -> events
def _dicts(value: Any) -> list[dict[str, Any]]:
    return [v for v in value if isinstance(v, dict)] if isinstance(value, list) else []


def _event(page_id: str, item: dict[str, Any]) -> InboundEvent | None:
    sender = item.get("sender")
    psid = str(sender.get("id") or "").strip() if isinstance(sender, dict) else ""
    if not psid or psid == page_id:  # the page's own messages
        return None
    message = item.get("message")
    if isinstance(message, dict):
        if message.get("is_echo"):
            return None
        text = str(message.get("text") or "").strip()
        kind = EventKind.TEXT if text else EventKind.UNSUPPORTED
        return InboundEvent(page_id, psid, kind, text, str(message.get("mid") or ""))
    postback = item.get("postback")
    if isinstance(postback, dict):
        text = str(postback.get("title") or postback.get("payload") or "").strip()
        timestamp = str(item.get("timestamp") or "")
        mid = str(postback.get("mid") or "") or (f"postback-{psid}-{timestamp}" if timestamp else "")
        kind = EventKind.POSTBACK if text else EventKind.UNSUPPORTED
        return InboundEvent(page_id, psid, kind, text, mid)
    return None  # delivery / read receipts, reactions...


def parse_events(payload: dict[str, Any]) -> list[InboundEvent]:
    """Customer messages of a verified payload. Echoes, receipts and events without a sender are left out."""
    if payload.get("object") != "page":
        return []
    events: list[InboundEvent] = []
    for entry in _dicts(payload.get("entry")):
        page_id = str(entry.get("id") or "").strip()
        for item in _dicts(entry.get("messaging")):
            event = _event(page_id, item)
            if event is not None:
                events.append(event)
    return events


def intake(payload: dict[str, Any]) -> Intake:
    """Which events of a verified request to handle, and for which workspace."""
    out = Intake()
    events = parse_events(payload)
    if not events:
        return out
    store = fanpage.get_store()
    owners = store.owners_of_pages(event.page_id for event in events if event.page_id)

    routed: list[tuple[str, InboundEvent]] = []
    claim_candidates: list[tuple[str, str, str]] = []
    seen_in_batch: set[str] = set()
    for event in events:
        workspace_id = owners.get(event.page_id.strip()) if event.page_id else None
        if workspace_id is None:
            out.unrouted += 1
            logger.warning(
                "Messenger event dropped: page %s is not connected to any workspace",
                event.page_id or "?",
            )
            continue
        routed.append((workspace_id, event))
        if event.mid and event.mid not in seen_in_batch:
            seen_in_batch.add(event.mid)
            claim_candidates.append((event.mid, workspace_id, event.page_id))

    claimed = store.claim_messages(claim_candidates) if claim_candidates else set()
    consumed_mids: set[str] = set()
    for workspace_id, event in routed:
        if event.mid:
            if event.mid not in claimed or event.mid in consumed_mids:
                out.duplicates += 1
                logger.info("Messenger message %s already taken: dropped", event.mid)
                continue
            consumed_mids.add(event.mid)
        out.accepted.append((workspace_id, event))
    return out


# ---------------------------------------------------------------------------------------------- one message
_conversation_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()
_turn_credentials_var: ContextVar[tuple[str, str | None, str | None] | None] = ContextVar(
    "messenger_turn_credentials",
    default=None,
)
_PRE_REPLY_WORKERS = 8
_pre_reply_executor = ThreadPoolExecutor(
    max_workers=_PRE_REPLY_WORKERS,
    thread_name_prefix="messenger-prereply",
)


def _submit_pre_reply[T](fn: Callable[..., T], *args: Any) -> Future[T]:
    """Run a pre-reply Graph API call off the critical path while preserving turn contextvars."""
    ctx = copy_context()
    return _pre_reply_executor.submit(lambda: ctx.run(fn, *args))


def _log_pre_reply_failure(future: Future[Any], *, workspace_id: str, psid: str) -> None:
    if future.cancelled():
        return
    exc = future.exception()
    if exc is not None:
        logger.warning(
            "Messenger pre-reply task failed for …%s in %s: %s",
            psid[-4:],
            workspace_id,
            exc,
            exc_info=exc,
        )


def _run_typing_on(workspace_id: str, psid: str) -> None:
    try:
        typing_on(workspace_id, psid)
    except Exception as exc:
        logger.warning(
            "Messenger typing_on failed for …%s in %s: %s",
            psid[-4:],
            workspace_id,
            exc,
            exc_info=True,
        )


def _send_turn_text(
    workspace_id: str,
    psid: str,
    text: str,
    *,
    kind: SendKind,
    run_id: str | None = None,
    last_inbound: datetime | None = None,
) -> SendOutcome:
    if last_inbound is not None and supports_kwarg(send_text, "last_inbound"):
        return send_text(
            workspace_id,
            psid,
            text,
            kind=kind,
            run_id=run_id,
            last_inbound=last_inbound,
        )
    if run_id is not None:
        return send_text(workspace_id, psid, text, kind=kind, run_id=run_id)
    return send_text(workspace_id, psid, text, kind=kind)


def _run_greeting_and_typing(
    workspace_id: str,
    psid: str,
    last_inbound: datetime | None,
) -> SendOutcome:
    outcome = _send_turn_text(
        workspace_id,
        psid,
        greeting_text(workspace_id),
        kind=SendKind.GREETING,
        last_inbound=last_inbound,
    )
    _run_typing_on(workspace_id, psid)
    return outcome


def _credentials_for(workspace_id: str) -> tuple[str | None, str | None]:
    """Return (page_id, unsealed_token), reusing the current turn's cached lookup when available."""
    cached = _turn_credentials_var.get()
    if cached is not None and cached[0] == workspace_id:
        return cached[1], cached[2]
    return fanpage.page_credentials(workspace_id)


def _conversation_lock(key: str) -> threading.Lock:
    with _locks_guard:
        return _conversation_locks.setdefault(key, threading.Lock())


def _last_inbound(workspace_id: str, conversation_id: str) -> datetime | None:
    """When the customer last wrote (the ticket DB keeps it for every channel). Unknown -> None -> blocked."""
    try:
        return default_ticket_service().store.last_inbound(workspace_id, conversation_id)
    except TicketStoreUnavailable as exc:
        logger.error("Cannot read the customer's last message time: %s", exc)
        return None


def greeting_text(workspace_id: str) -> str:
    """First message of a Messenger conversation (de_tai_03 §1.5.5): the portal greeting, which tells the customer
    they talk to an AI assistant, and how to reach staff (same wording as the widget's welcome message)."""
    try:
        greeting = get_assistant_config(workspace_id).greeting.strip()
        profile = public_profile(workspace_id)
    except Exception as exc:  # a broken config file must not stop the reply
        logger.warning("Cannot read the greeting of %s: %s", workspace_id, exc, exc_info=True)
        greeting, profile = "", {}
    if not has_ai_notice(greeting):
        greeting = (greeting + " Em là trợ lý AI ạ.").strip()
    channels = []
    if profile.get("hotline"):
        channels.append(f"gọi hotline {profile['hotline']}")
    if profile.get("zalo"):
        channels.append(f"nhắn Zalo {profile['zalo']}")
    if channels:
        return f"{greeting} Khi cần gặp nhân viên, anh/chị vui lòng {' hoặc '.join(channels)} ạ."
    return f'{greeting} Khi cần gặp nhân viên, anh/chị nhắn "gặp nhân viên" để em ghi nhận yêu cầu ạ.'


def handle_event(
    workspace_id: str,
    event: InboundEvent,
    orchestrator_for: OrchestratorFor,
    *,
    suppress_errors: bool = False,
) -> SendOutcome | None:
    """One customer message, start to end.

    Unhandled exceptions propagate by default so durable queues (MessengerJobQueue)
    can retry and route persistent failures to the dead-letter stream. Pass
    ``suppress_errors=True`` for fire-and-forget BackgroundTasks fallbacks.
    """
    ws_token = workspace_id_var.set(workspace_id)
    try:
        with _conversation_lock(f"{workspace_id}/{event.conversation_id}"):
            return _handle(workspace_id, event, orchestrator_for)
    except Exception:
        logger.exception(
            "Messenger message of %s in %s was not handled",
            event.conversation_id,
            workspace_id,
        )
        if suppress_errors:
            return None
        raise
    finally:
        workspace_id_var.reset(ws_token)


def _handle(workspace_id: str, event: InboundEvent, orchestrator_for: OrchestratorFor) -> SendOutcome:
    conversation_id = event.conversation_id
    run_id = f"run-{uuid.uuid4().hex[:12]}"
    trace_token = trace_id_var.set(run_id)
    page_id, token = fanpage.page_credentials(workspace_id)
    creds_token = _turn_credentials_var.set((workspace_id, page_id, token))
    try:
        previous = _last_inbound(workspace_id, conversation_id)
        raw_recorded_at = default_ticket_service().record_inbound(workspace_id, conversation_id, Channel.MESSENGER)
        recorded_at = raw_recorded_at if isinstance(raw_recorded_at, datetime) else None
        needs_greeting = not messenger_window_open(previous, recorded_at or datetime.now(UTC))
        if event.kind == EventKind.UNSUPPORTED:
            if needs_greeting:
                # New conversation, or the first message after the window closed.
                _send_turn_text(
                    workspace_id,
                    event.psid,
                    greeting_text(workspace_id),
                    kind=SendKind.GREETING,
                    last_inbound=recorded_at,
                )
            return _send_turn_text(
                workspace_id,
                event.psid,
                UNSUPPORTED_REPLY,
                kind=SendKind.NOTICE,
                last_inbound=recorded_at,
            )

        greeting_future: Future[SendOutcome] | None = None
        if needs_greeting:
            greeting_future = _submit_pre_reply(
                _run_greeting_and_typing,
                workspace_id,
                event.psid,
                recorded_at,
            )
        else:
            typing_future = _submit_pre_reply(_run_typing_on, workspace_id, event.psid)
            typing_future.add_done_callback(
                lambda fut: _log_pre_reply_failure(fut, workspace_id=workspace_id, psid=event.psid)
            )

        try:
            orchestrator = orchestrator_for(workspace_id)
            if supports_kwarg(orchestrator.handle, "run_id"):
                result = orchestrator.handle(message=event.text, session_id=conversation_id, run_id=run_id)
            else:
                result = orchestrator.handle(message=event.text, session_id=conversation_id)
        except Exception:  # the customer still gets an answer
            logger.exception("Workflow failed for %s in %s", conversation_id, workspace_id)
            if greeting_future is not None:
                greeting_future.result()
            return _send_turn_text(
                workspace_id,
                event.psid,
                ERROR_REPLY,
                kind=SendKind.NOTICE,
                last_inbound=recorded_at,
            )
        if greeting_future is not None:
            greeting_future.result()
        # A reply held for staff review is the holding message here; the real one follows via deliver_review_updates.
        return _send_turn_text(
            workspace_id,
            event.psid,
            result.reply or EMPTY_REPLY,
            kind=SendKind.REPLY,
            run_id=result.run_id,
            last_inbound=recorded_at,
        )
    finally:
        _turn_credentials_var.reset(creds_token)
        trace_id_var.reset(trace_token)


# ---------------------------------------------------------------------------------------------- Send API
def plain_text(text: str) -> str:
    """Messenger shows text as typed: drop Markdown bold markers and trailing line-break spaces."""
    lines = [line.rstrip() for line in text.replace("**", "").split("\n")]
    return "\n".join(lines).strip()


def split_text(text: str, limit: int = MAX_TEXT_CHARS) -> list[str]:
    """Pieces of at most `limit` characters, cut at a line break or a space when there is one."""
    chunks: list[str] = []
    rest = text.strip()
    while len(rest) > limit:
        cut = max(rest.rfind("\n", 0, limit), rest.rfind(" ", 0, limit))
        if cut <= 0:
            cut = limit
        chunks.append(rest[:cut].rstrip())
        rest = rest[cut:].lstrip()
    if rest:
        chunks.append(rest)
    return chunks


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _post(
    http: httpx.Client,
    path: str,
    token: str,
    body: dict[str, Any],
    retries: int,
    backoff_seconds: float = 0.3,
) -> httpx.Response:
    """Retry only a request that surely never reached Meta (no connection), at most `retries` more times.
    A timeout after sending is not retried: Meta may already have delivered the message."""
    attempt = 0
    while True:
        try:
            return http.post(path, json=body, headers=_auth(token))
        except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
            if attempt >= retries:
                raise
            attempt += 1
            delay = backoff_seconds * attempt
            logger.warning(
                "Messenger Send API %s on %s (retry %d/%d in %.2fs)",
                type(exc).__name__,
                path,
                attempt,
                retries,
                delay,
                extra={
                    "path": path,
                    "attempt": attempt,
                    "max_retries": retries,
                    "error_type": type(exc).__name__,
                    "backoff_seconds": delay,
                },
            )
            time.sleep(delay)


def _deliver(workspace_id: str, psid: str, text: str, client: httpx.Client | None) -> SendOutcome:
    page_id, token = _credentials_for(workspace_id)
    if page_id is None:
        return SendOutcome(
            SendStatus.FAILED,
            SendReason.PAGE_NOT_CONNECTED,
            "Workspace chưa kết nối fanpage (portal S9).",
        )
    if token is None:
        return SendOutcome(
            SendStatus.FAILED,
            SendReason.NO_PAGE_TOKEN,
            "Chưa có page token hoặc không giải mã được: nhập lại token ở portal S9.",
        )
    retries = load_agent_config(workspace_id).tool_max_retries
    ids: list[str] = []
    with fanpage.borrow_graph_client(client) as http:
        try:
            for chunk in split_text(text):
                body = {
                    "recipient": {"id": psid},
                    "messaging_type": MESSAGING_TYPE,
                    "message": {"text": chunk},
                }
                resp = _post(http, f"/{page_id}/messages", token, body, retries)
                if resp.status_code != 200:
                    return SendOutcome(
                        SendStatus.FAILED,
                        SendReason.GRAPH_ERROR,
                        fanpage.graph_error(resp, token),
                        tuple(ids),
                    )
                try:
                    ids.append(str(resp.json().get("message_id") or ""))
                except ValueError:
                    ids.append("")
        except httpx.HTTPError as exc:
            return SendOutcome(
                SendStatus.FAILED,
                SendReason.NETWORK_ERROR,
                f"Không gọi được Send API: {type(exc).__name__}",
                tuple(ids),
            )
    return SendOutcome(SendStatus.SENT, message_ids=tuple(ids))


def _window_detail(last_inbound: datetime | None) -> str:
    if last_inbound is None:
        return "Khách chưa nhắn tin nào trên Messenger: không được gửi trước (de_tai_03 §1.5.2)."
    return (
        f"Tin cuối của khách lúc {last_inbound.isoformat(timespec='seconds')}, đã quá 24 giờ: "
        "Meta chỉ cho trả lời trong cửa sổ 24 giờ (de_tai_03 §1.5.2)."
    )


def send_text(
    workspace_id: str,
    psid: str,
    text: str,
    *,
    kind: SendKind,
    run_id: str | None = None,
    ref: str | None = None,
    last_inbound: datetime | None = None,
    client: httpx.Client | None = None,
) -> SendOutcome:
    """Send one text to a Messenger customer (BizCare §4.3 send_message), only inside the 24-hour window.

    `last_inbound` is when the customer last wrote; read from the ticket DB when not given.
    """
    started = time.perf_counter()
    if last_inbound is None:
        last_inbound = _last_inbound(workspace_id, conversation_id_for(psid))
    text = plain_text(text)
    if not text:
        outcome = SendOutcome(SendStatus.FAILED, SendReason.EMPTY_TEXT)
    elif not messenger_window_open(last_inbound, datetime.now(UTC)):
        outcome = SendOutcome(
            SendStatus.BLOCKED,
            SendReason.OUTSIDE_24H_WINDOW,
            _window_detail(last_inbound),
        )
    else:
        outcome = _deliver(workspace_id, psid, text, client)
    outcome = replace(outcome, latency_ms=round((time.perf_counter() - started) * 1000, 1))
    _record(workspace_id, psid, kind, outcome, run_id=run_id, ref=ref, chars=len(text))
    return outcome


def typing_on(workspace_id: str, psid: str, client: httpx.Client | None = None) -> None:
    """Best effort "typing..." bubble while the agent works; Meta clears it when the reply arrives.
    Only called right after the customer wrote, so it is inside the window."""
    page_id, token = _credentials_for(workspace_id)
    if page_id is None or token is None:
        return
    with fanpage.borrow_graph_client(client) as http:
        try:
            http.post(
                f"/{page_id}/messages",
                json={"recipient": {"id": psid}, "sender_action": "typing_on"},
                headers=_auth(token),
            )
        except httpx.HTTPError as exc:
            logger.debug(
                "Messenger typing_on HTTP error for …%s in %s: %s",
                psid[-4:],
                workspace_id,
                exc,
            )


# ---------------------------------------------------------------------------------------------- log + trace
def _build_outbound_row(
    workspace_id: str,
    psid: str,
    kind: SendKind,
    outcome: SendOutcome,
    *,
    run_id: str | None,
    ref: str | None,
    chars: int,
    at: str,
) -> dict[str, Any]:
    return {
        "workspace_id": workspace_id,
        "recipient": psid,
        "kind": str(kind),
        "status": str(outcome.status),
        "reason": str(outcome.reason) if outcome.reason else None,
        "detail": outcome.detail,
        "run_id": run_id,
        "ref": ref,
        "chars": chars,
        "message_ids": ",".join(i for i in outcome.message_ids if i),
        "at": at,
    }


def _emit_send_log_and_trace(
    workspace_id: str,
    psid: str,
    kind: SendKind,
    outcome: SendOutcome,
    *,
    run_id: str | None,
    ref: str | None,
    chars: int,
    at: str,
) -> None:
    trace_token = trace_id_var.set(run_id) if run_id else None
    try:
        logger.log(
            logging.INFO if outcome.sent else logging.WARNING,
            "Messenger %s to …%s in %s (run=%s ref=%s latency_ms=%.1f): %s%s",
            kind,
            psid[-4:],
            workspace_id,
            run_id,
            ref,
            outcome.latency_ms,
            outcome.status,
            f" {outcome.reason}: {outcome.detail}" if outcome.reason else "",
            extra={
                "latency_ms": outcome.latency_ms,
                "delivery_status": str(outcome.status),
                "delivery_kind": str(kind),
            },
        )
        if run_id:
            _trace(workspace_id, psid, kind, outcome, run_id, chars, at)
    finally:
        if trace_token is not None:
            trace_id_var.reset(trace_token)


def _record(
    workspace_id: str,
    psid: str,
    kind: SendKind,
    outcome: SendOutcome,
    *,
    run_id: str | None,
    ref: str | None,
    chars: int,
) -> None:
    at = datetime.now(UTC).isoformat(timespec="seconds")
    try:
        fanpage.get_store().log_send(
            _build_outbound_row(
                workspace_id,
                psid,
                kind,
                outcome,
                run_id=run_id,
                ref=ref,
                chars=chars,
                at=at,
            )
        )
    except (OSError, sqlite3.Error) as exc:
        logger.warning("Cannot log the Messenger send: %s", exc)
    _emit_send_log_and_trace(
        workspace_id,
        psid,
        kind,
        outcome,
        run_id=run_id,
        ref=ref,
        chars=chars,
        at=at,
    )


def _record_batch(
    workspace_id: str,
    psid: str,
    kind: SendKind,
    outcome: SendOutcome,
    items: list[tuple[str | None, str | None, int]],
) -> None:
    """Log multiple outbound send attempts in one SQLite transaction."""
    if not items:
        return
    at = datetime.now(UTC).isoformat(timespec="seconds")
    rows = [
        _build_outbound_row(
            workspace_id,
            psid,
            kind,
            outcome,
            run_id=run_id,
            ref=ref,
            chars=chars,
            at=at,
        )
        for run_id, ref, chars in items
    ]
    try:
        fanpage.get_store().log_sends(rows)
    except (OSError, sqlite3.Error) as exc:
        logger.warning("Cannot batch-log %d Messenger sends: %s", len(rows), exc)
    for run_id, ref, chars in items:
        _emit_send_log_and_trace(
            workspace_id,
            psid,
            kind,
            outcome,
            run_id=run_id,
            ref=ref,
            chars=chars,
            at=at,
        )


def _trace(
    workspace_id: str,
    psid: str,
    kind: SendKind,
    outcome: SendOutcome,
    run_id: str,
    chars: int,
    at: str,
) -> None:
    """One more line for the run in traces/<workspace>/trace.jsonl: did the answer reach the customer."""
    from observability.storage import save_run_trace  # masks PII before writing

    record: dict[str, Any] = {
        "run_id": run_id,
        "node": "channel_send",
        "workspace_id": workspace_id,
        "conversation_id": conversation_id_for(psid),
        "timestamp": at,
        "channel": str(Channel.MESSENGER),
        "tool_calls": [
            {
                "tool_name": "send_message",
                "arguments": {
                    "channel": str(Channel.MESSENGER),
                    "kind": str(kind),
                    "chars": chars,
                },
                "output": {
                    "status": str(outcome.status),
                    "reason": str(outcome.reason) if outcome.reason else None,
                    "detail": outcome.detail,
                    "message_ids": [i for i in outcome.message_ids if i],
                },
                "latency_ms": outcome.latency_ms,
                "status": "success" if outcome.sent else str(outcome.status),
            }
        ],
    }
    if outcome.status == SendStatus.FAILED:
        record["error"] = f"send_message {outcome.reason}: {outcome.detail}"
    try:
        save_run_trace(workspace_id, record)
    except Exception as exc:  # a trace failure never breaks the channel
        logger.warning("Cannot write the send trace of %s: %s", run_id, exc, exc_info=True)


# ---------------------------------------------------------------------------------------------- later sends
def deliver_review_updates(workspace_id: str, session_id: str, orchestrator: Any) -> list[SendOutcome]:
    """Staff settled replies that were held for review: send them to the Messenger customer.

    Outside the window nothing is sent: each reply is logged as blocked and stays undelivered.
    """
    ws_token = workspace_id_var.set(workspace_id)
    try:
        psid = psid_of(session_id)
        if psid is None:
            return []
        last = _last_inbound(workspace_id, session_id)
        if not messenger_window_open(last, datetime.now(UTC)):
            if hasattr(orchestrator.reviews, "list_undelivered"):
                waiting = orchestrator.reviews.list_undelivered(workspace_id, session_id)
            else:
                waiting = [
                    r
                    for r in orchestrator.reviews.list(workspace_id, None, 200)
                    if r.session_id == session_id and not r.delivered and r.status != "pending"
                ]
            blocked = SendOutcome(SendStatus.BLOCKED, SendReason.OUTSIDE_24H_WINDOW, _window_detail(last))
            _record_batch(
                workspace_id,
                psid,
                SendKind.REVIEW_REPLY,
                blocked,
                [(review.run_id, review.review_id, len(review.final_reply or "")) for review in waiting],
            )
            return [blocked] * len(waiting)
        page_id, token = fanpage.page_credentials(workspace_id)
        creds_token = _turn_credentials_var.set((workspace_id, page_id, token))
        try:
            outcomes: list[SendOutcome] = []
            for review in orchestrator.take_updates(session_id):
                if not review.final_reply:
                    continue
                trace_token = trace_id_var.set(review.run_id or None)
                try:
                    outcomes.append(
                        send_text(
                            workspace_id,
                            psid,
                            review.final_reply,
                            kind=SendKind.REVIEW_REPLY,
                            run_id=review.run_id,
                            ref=review.review_id,
                            last_inbound=last,
                        )
                    )
                finally:
                    trace_id_var.reset(trace_token)
            return outcomes
        finally:
            _turn_credentials_var.reset(creds_token)
    finally:
        workspace_id_var.reset(ws_token)


def deliver_notification(note: Notification, last_inbound: datetime | None) -> Notification:
    """TicketNotifier's sender for Messenger: push the ticket update now, with the outcome on the notification."""
    psid = psid_of(note.conversation_id)
    if psid is None:
        return note.model_copy(
            update={
                "status": NotificationStatus.FAILED,
                "reason": "NOT_A_MESSENGER_CONVERSATION",
            }
        )
    outcome = send_text(
        note.workspace_id,
        psid,
        note.text,
        kind=SendKind.TICKET_UPDATE,
        ref=note.ticket_id,
        last_inbound=last_inbound,
    )
    if outcome.sent:
        return note.model_copy(
            update={
                "status": NotificationStatus.DELIVERED,
                "delivered_at": datetime.now(UTC),
            }
        )
    status = NotificationStatus.SKIPPED if outcome.status == SendStatus.BLOCKED else NotificationStatus.FAILED
    return note.model_copy(update={"status": status, "reason": str(outcome.reason)})
