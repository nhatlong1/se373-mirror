"""Tests for workspace staff review SSE stream and chat session SSE stream."""

from __future__ import annotations

import asyncio
import json
from collections.abc import MutableMapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from widget_auth_helper import widget_session_headers

from agents.orchestrator.review_store import Review, ReviewStatus, ReviewStore
from api.v1.endpoints import chat as chat_ep
from main import app
from schemas.ticket import Category, Channel, Priority, Ticket, TicketStatus
from services.sse_events import (
    SseEnvelope,
    SseEventHub,
    StreamLimitExceededError,
    get_sse_event_hub,
    stream_sse_queue,
)
from tools.ticket_notify import TicketNotifier
from tools.ticket_store import TicketStore

WS_A = "moc-mien-florist"
WS_B = "iron-viet-fitness"


class _StubOrchestrator:
    def __init__(self, reviews: ReviewStore) -> None:
        self.reviews = reviews

    def decide(
        self,
        review_id: str,
        decision: str,
        reply: str | None = None,
        note: str = "",
    ) -> Review:
        review = self.reviews.get(review_id)
        if review is None:
            raise LookupError(f"Not found: {review_id}")
        status_map = {
            "approve": ReviewStatus.APPROVED,
            "edit": ReviewStatus.EDITED,
            "reject": ReviewStatus.REJECTED,
        }
        st = status_map[decision]
        final_reply = reply if decision == "edit" and reply else (review.draft_reply if decision == "approve" else "")
        ok = self.reviews.decide(review_id, st, final_reply, note)
        if not ok:
            raise ValueError("Already decided")
        updated = self.reviews.get(review_id)
        assert updated is not None
        return updated

    def take_updates(self, session_id: str) -> list[Review]:
        return self.reviews.take_undelivered(WS_A, session_id)


def _make_review(
    review_id: str,
    workspace_id: str = WS_A,
    session_id: str = "sess-sse-1",
) -> Review:
    return Review(
        review_id=review_id,
        workspace_id=workspace_id,
        session_id=session_id,
        run_id=f"run-{review_id}",
        customer_message="Cho mình hỏi đơn hàng",
        draft_reply="Dạ đơn hàng của anh/chị đang được chuẩn bị ạ.",
        reason="complaint",
        intent="order_complaint",
    )


def _make_ticket(
    ticket_id: str,
    workspace_id: str = WS_A,
    conversation_id: str = "sess-sse-1",
    status: TicketStatus = TicketStatus.IN_PROGRESS,
) -> Ticket:
    now = datetime.now(UTC)
    return Ticket(
        ticket_id=ticket_id,
        workspace_id=workspace_id,
        category=Category.ORDER_PROBLEM,
        priority=Priority.NORMAL,
        priority_reason="normal",
        summary="Khách hỏi tiến độ giao hoa",
        details="Chi tiết yêu cầu",
        status=status,
        channel=Channel.WIDGET,
        customer_ref="0912345678",
        conversation_id=conversation_id,
        created_at=now,
        updated_at=now,
    )


async def _open_asgi_sse_stream(
    path: str,
    *,
    query_string: str = "",
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], asyncio.Queue[str | None], Any]:
    """Open a persistent SSE stream against the ASGI app concurrently and return (status, headers, chunks_q, close)."""
    status_ready: asyncio.Future[tuple[int, dict[str, str]]] = asyncio.get_running_loop().create_future()
    chunks_q: asyncio.Queue[str | None] = asyncio.Queue()
    disconnected = asyncio.Event()

    raw_headers = [(k.lower().encode("latin-1"), v.encode("latin-1")) for k, v in (headers or {}).items()]
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("ascii"),
        "query_string": query_string.encode("ascii"),
        "headers": raw_headers,
        "client": ("127.0.0.1", 12345),
        "server": ("testserver", 80),
    }

    async def receive() -> dict[str, Any]:
        await disconnected.wait()
        return {"type": "http.disconnect"}

    async def send(message: MutableMapping[str, Any]) -> None:
        msg_type = message["type"]
        if msg_type == "http.response.start":
            hdrs = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in message.get("headers", [])}
            if not status_ready.done():
                status_ready.set_result((int(message["status"]), hdrs))
        elif msg_type == "http.response.body":
            body = message.get("body", b"")
            if body:
                await chunks_q.put(body.decode("utf-8"))
            if not message.get("more_body", False):
                await chunks_q.put(None)

    task = asyncio.create_task(app(scope, receive, send))

    async def close() -> None:
        disconnected.set()
        task.cancel()
        try:
            await asyncio.wait_for(task, timeout=1.0)
        except (asyncio.CancelledError, TimeoutError):
            pass

    status_code, resp_headers = await asyncio.wait_for(status_ready, timeout=2.0)
    return status_code, resp_headers, chunks_q, close


def _parse_sse_chunk(chunk: str) -> tuple[str, dict[str, Any]]:
    event_name = "message"
    data_lines: list[str] = []
    for line in chunk.replace("\r\n", "\n").split("\n"):
        if not line or line.startswith(":"):
            continue
        if line.startswith("event:"):
            event_name = line[6:].strip()
        elif line.startswith("data:"):
            val = line[5:]
            data_lines.append(val[1:] if val.startswith(" ") else val)
    return event_name, json.loads("\n".join(data_lines))


@pytest.fixture(autouse=True)
def _reset_hub():
    get_sse_event_hub().reset()
    yield
    get_sse_event_hub().reset()


@pytest.mark.asyncio
async def test_sse_hub_connection_limits_and_cleanup() -> None:
    hub = SseEventHub(
        max_staff_streams_per_workspace=2,
        max_chat_streams_per_workspace=3,
        max_chat_streams_per_session=2,
    )

    _, unsub_s1 = hub.subscribe_staff_reviews(WS_A)
    _, unsub_s2 = hub.subscribe_staff_reviews(WS_A)
    assert hub.active_staff_stream_count(WS_A) == 2

    with pytest.raises(StreamLimitExceededError):
        hub.subscribe_staff_reviews(WS_A)

    # Other workspace has its own quota
    _, unsub_sb = hub.subscribe_staff_reviews(WS_B)
    assert hub.active_staff_stream_count(WS_B) == 1

    # Releasing a slot allows a new connection
    unsub_s1()
    assert hub.active_staff_stream_count(WS_A) == 1
    _, unsub_s3 = hub.subscribe_staff_reviews(WS_A)
    assert hub.active_staff_stream_count(WS_A) == 2
    unsub_s2()
    unsub_s3()
    unsub_sb()
    assert hub.active_staff_stream_count(WS_A) == 0

    # Chat per-session and per-workspace limits
    _, unsub_c1 = hub.subscribe_chat_session(WS_A, "sess-1")
    _, unsub_c2 = hub.subscribe_chat_session(WS_A, "sess-1")
    with pytest.raises(StreamLimitExceededError):
        hub.subscribe_chat_session(WS_A, "sess-1")

    _, unsub_c3 = hub.subscribe_chat_session(WS_A, "sess-2")
    assert hub.active_chat_stream_count(WS_A) == 3
    with pytest.raises(StreamLimitExceededError):
        hub.subscribe_chat_session(WS_A, "sess-3")

    unsub_c1()
    unsub_c2()
    unsub_c3()
    assert hub.active_chat_stream_count(WS_A) == 0
    assert hub.active_chat_stream_count(WS_A, "sess-1") == 0


@pytest.mark.asyncio
async def test_stream_sse_queue_emits_keepalive_and_cleans_up_on_cancel() -> None:
    hub = SseEventHub()
    queue, unsub = hub.subscribe_staff_reviews(WS_A)
    assert hub.active_staff_stream_count(WS_A) == 1

    gen = stream_sse_queue(
        queue,
        unsub,
        initial_envelopes=[SseEnvelope(event="snapshot", data={"type": "snapshot", "pending": 0})],
        keepalive_interval=0.05,
    )

    first = await asyncio.wait_for(gen.__anext__(), timeout=1.0)
    assert "event: snapshot" in first
    keepalive = await asyncio.wait_for(gen.__anext__(), timeout=1.0)
    assert keepalive == ": keepalive\n\n"

    await gen.aclose()
    assert hub.active_staff_stream_count(WS_A) == 0


@pytest.mark.asyncio
async def test_review_create_and_decide_emit_staff_and_chat_sse_events(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = ReviewStore(tmp_path / "reviews.db")
    orch = _StubOrchestrator(store)
    monkeypatch.setattr(chat_ep, "get_orchestrator", lambda _ws: orch)

    hub = get_sse_event_hub()
    staff_q_a, unsub_a = hub.subscribe_staff_reviews(WS_A)
    staff_q_b, unsub_b = hub.subscribe_staff_reviews(WS_B)
    chat_q_1, unsub_c1 = hub.subscribe_chat_session(WS_A, "sess-1")
    chat_q_2, unsub_c2 = hub.subscribe_chat_session(WS_A, "sess-2")

    try:
        # 1. Creating a review notifies WS_A staff, NOT WS_B staff
        store.create(_make_review("rv-live-1", workspace_id=WS_A, session_id="sess-1"))
        env_created = await asyncio.wait_for(staff_q_a.get(), timeout=1.0)
        assert env_created.event == "review_created"
        assert env_created.data["review_id"] == "rv-live-1"
        assert env_created.data["pending"] == 1
        assert staff_q_b.empty()

        # 2. Deciding the review notifies WS_A staff AND sess-1 chat (NOT sess-2)
        orch.decide("rv-live-1", "approve", None, "OK")
        env_decided = await asyncio.wait_for(staff_q_a.get(), timeout=1.0)
        assert env_decided.event == "review_decided"
        assert env_decided.data["review_id"] == "rv-live-1"
        assert env_decided.data["status"] == "approved"
        assert env_decided.data["pending"] == 0
        assert staff_q_b.empty()

        env_chat = await asyncio.wait_for(chat_q_1.get(), timeout=1.0)
        assert env_chat.event == "review_update"
        assert env_chat.data["review_id"] == "rv-live-1"
        assert env_chat.data["status"] == "approved"
        assert env_chat.data["reply"] == "Dạ đơn hàng của anh/chị đang được chuẩn bị ạ."
        assert chat_q_2.empty()
    finally:
        unsub_a()
        unsub_b()
        unsub_c1()
        unsub_c2()


@pytest.mark.asyncio
async def test_ticket_notification_emits_chat_sse_event(tmp_path: Path) -> None:
    ticket_store = TicketStore(tmp_path / "tickets.db")
    notifier = TicketNotifier(ticket_store)

    hub = get_sse_event_hub()
    chat_q, unsub = hub.subscribe_chat_session(WS_A, "sess-notif-1")
    other_q, unsub_other = hub.subscribe_chat_session(WS_A, "sess-notif-2")

    try:
        ticket = _make_ticket("TK-901", workspace_id=WS_A, conversation_id="sess-notif-1")
        note = notifier.status_changed(ticket, TicketStatus.OPEN)

        env = await asyncio.wait_for(chat_q.get(), timeout=1.0)
        assert env.event == "notification"
        assert env.data["notification_id"] == note.notification_id
        assert env.data["ticket_id"] == "TK-901"
        assert "TK-901" in env.data["text"]
        assert other_q.empty()
    finally:
        unsub()
        unsub_other()


@pytest.mark.asyncio
async def test_staff_reviews_sse_endpoint_streams_snapshot_and_live_updates(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = ReviewStore(tmp_path / "reviews.db")
    orch = _StubOrchestrator(store)
    monkeypatch.setattr(chat_ep, "get_orchestrator", lambda _ws: orch)

    status_code, resp_headers, chunks_q, close = await _open_asgi_sse_stream(
        "/api/v1/staff/reviews/events",
        headers={"X-Workspace-ID": WS_A},
    )
    try:
        assert status_code == 200
        assert resp_headers["content-type"].startswith("text/event-stream")

        first = await asyncio.wait_for(chunks_q.get(), timeout=2.0)
        assert first is not None
        ev_name, data = _parse_sse_chunk(first)
        assert ev_name == "snapshot"
        assert data["workspace_id"] == WS_A
        assert data["pending"] == 0

        store.create(_make_review("rv-http-1", workspace_id=WS_A, session_id="sess-http-1"))
        second = await asyncio.wait_for(chunks_q.get(), timeout=2.0)
        assert second is not None
        ev_name, data = _parse_sse_chunk(second)
        assert ev_name == "review_created"
        assert data["review_id"] == "rv-http-1"
        assert data["pending"] == 1
    finally:
        await close()
    assert get_sse_event_hub().active_staff_stream_count(WS_A) == 0


@pytest.mark.asyncio
async def test_chat_events_sse_endpoint_streams_connected_and_events(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = ReviewStore(tmp_path / "reviews.db")
    orch = _StubOrchestrator(store)
    monkeypatch.setattr(chat_ep, "get_orchestrator", lambda _ws: orch)

    ticket_store = TicketStore(tmp_path / "tickets.db")
    notifier = TicketNotifier(ticket_store)

    class _FakeTicketService:
        def __init__(self, n: TicketNotifier) -> None:
            self.notifier = n

    monkeypatch.setattr(chat_ep, "default_ticket_service", lambda: _FakeTicketService(notifier))

    headers = widget_session_headers(WS_A, "sess-chat-sse-1")
    status_code, resp_headers, chunks_q, close = await _open_asgi_sse_stream(
        "/api/v1/chat/events",
        query_string=f"workspace_id={WS_A}&session_id=sess-chat-sse-1",
        headers=headers,
    )
    try:
        assert status_code == 200
        assert resp_headers["content-type"].startswith("text/event-stream")

        first = await asyncio.wait_for(chunks_q.get(), timeout=2.0)
        assert first is not None
        ev_name, data = _parse_sse_chunk(first)
        assert ev_name == "connected"
        assert data["workspace_id"] == WS_A
        assert data["session_id"] == "sess-chat-sse-1"

        # Push a ticket notification
        ticket = _make_ticket("TK-777", workspace_id=WS_A, conversation_id="sess-chat-sse-1")
        notifier.status_changed(ticket, TicketStatus.OPEN)
        second = await asyncio.wait_for(chunks_q.get(), timeout=2.0)
        assert second is not None
        ev_name, data = _parse_sse_chunk(second)
        assert ev_name == "notification"
        assert data["ticket_id"] == "TK-777"

        # Push a review decision
        store.create(_make_review("rv-chat-1", workspace_id=WS_A, session_id="sess-chat-sse-1"))
        orch.decide("rv-chat-1", "approve", None, "")
        third = await asyncio.wait_for(chunks_q.get(), timeout=2.0)
        assert third is not None
        ev_name, data = _parse_sse_chunk(third)
        assert ev_name == "review_update"
        assert data["review_id"] == "rv-chat-1"
        assert data["status"] == "approved"
    finally:
        await close()
    assert get_sse_event_hub().active_chat_stream_count(WS_A, "sess-chat-sse-1") == 0


@pytest.mark.asyncio
async def test_sse_endpoints_return_429_when_stream_limit_exceeded(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = ReviewStore(tmp_path / "reviews.db")
    orch = _StubOrchestrator(store)
    monkeypatch.setattr(chat_ep, "get_orchestrator", lambda _ws: orch)

    limited_hub = SseEventHub(
        max_staff_streams_per_workspace=1,
        max_chat_streams_per_workspace=1,
        max_chat_streams_per_session=1,
    )
    monkeypatch.setattr("api.v1.endpoints.staff_reviews.get_sse_event_hub", lambda: limited_hub)
    monkeypatch.setattr("api.v1.endpoints.chat.get_sse_event_hub", lambda: limited_hub)

    _, unsub_staff = limited_hub.subscribe_staff_reviews(WS_A)
    _, unsub_chat = limited_hub.subscribe_chat_session(WS_A, "sess-lim")

    transport = httpx.ASGITransport(app=app)
    try:
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            resp_staff = await client.get(
                "/api/v1/staff/reviews/events",
                headers={"X-Workspace-ID": WS_A},
            )
            assert resp_staff.status_code == 429

            resp_chat = await client.get(
                "/api/v1/chat/events",
                params={"workspace_id": WS_A, "session_id": "sess-lim"},
                headers=widget_session_headers(WS_A, "sess-lim"),
            )
            assert resp_chat.status_code == 429
    finally:
        unsub_staff()
        unsub_chat()
