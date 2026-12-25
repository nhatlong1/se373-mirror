"""In-process SSE event hub for staff review updates and chat session push streams.

Provides scoped, thread-safe publish/subscribe channels with:
- Per-workspace connection limits for staff review streams.
- Per-workspace and per-session connection limits for chat session streams.
- Bounded per-subscriber async queues so slow clients cannot cause unbounded memory growth.
- Heartbeat keepalive comments and clean resource release on client disconnect/cancellation.
"""

from __future__ import annotations

import asyncio
import json
import logging
import threading
from collections.abc import AsyncGenerator, Callable
from dataclasses import dataclass
from typing import Any

from fastapi import Request

from core.config import get_settings

logger = logging.getLogger(__name__)

DEFAULT_SUBSCRIBER_QUEUE_SIZE = 100


class StreamLimitExceededError(Exception):
    """Raised when a workspace or session exceeds its concurrent SSE stream limit."""


@dataclass(frozen=True)
class SseEnvelope:
    """Single SSE message consisting of an event name and JSON-serializable payload."""

    event: str
    data: dict[str, Any]


@dataclass(eq=False)
class _Subscriber:
    loop: asyncio.AbstractEventLoop
    queue: asyncio.Queue[SseEnvelope]


def format_sse_frame(event: str, data: dict[str, Any]) -> str:
    """Format an SSE frame with both event name and JSON data line."""
    payload = json.dumps(data, ensure_ascii=False)
    return f"event: {event}\ndata: {payload}\n\n"


class SseEventHub:
    """Thread-safe in-process pub/sub hub for workspace staff reviews and chat sessions."""

    def __init__(
        self,
        *,
        max_staff_streams_per_workspace: int | None = None,
        max_chat_streams_per_workspace: int | None = None,
        max_chat_streams_per_session: int | None = None,
        queue_maxsize: int = DEFAULT_SUBSCRIBER_QUEUE_SIZE,
    ) -> None:
        self._max_staff_ws = max_staff_streams_per_workspace
        self._max_chat_ws = max_chat_streams_per_workspace
        self._max_chat_session = max_chat_streams_per_session
        self._queue_maxsize = max(1, int(queue_maxsize))
        self._lock = threading.Lock()
        # workspace_id -> set[_Subscriber]
        self._staff_subscribers: dict[str, set[_Subscriber]] = {}
        # (workspace_id, session_id) -> set[_Subscriber]
        self._chat_subscribers: dict[tuple[str, str], set[_Subscriber]] = {}
        # workspace_id -> active chat stream count
        self._chat_workspace_counts: dict[str, int] = {}

    def _limits(self) -> tuple[int, int, int]:
        settings = get_settings()
        return (
            self._max_staff_ws if self._max_staff_ws is not None else settings.sse_max_staff_streams_per_workspace,
            self._max_chat_ws if self._max_chat_ws is not None else settings.sse_max_chat_streams_per_workspace,
            self._max_chat_session if self._max_chat_session is not None else settings.sse_max_chat_streams_per_session,
        )

    def _enqueue(self, sub: _Subscriber, envelope: SseEnvelope) -> None:
        def _put() -> None:
            if sub.queue.full():
                try:
                    sub.queue.get_nowait()
                    logger.warning(
                        "SSE subscriber queue full (maxsize=%d); evicted oldest event before enqueuing event=%s",
                        self._queue_maxsize,
                        envelope.event,
                    )
                except asyncio.QueueEmpty:
                    logger.debug("SSE subscriber queue drained before eviction for event=%s", envelope.event)
            try:
                sub.queue.put_nowait(envelope)
            except asyncio.QueueFull:
                logger.warning(
                    "SSE subscriber queue full (maxsize=%d); dropped event=%s",
                    self._queue_maxsize,
                    envelope.event,
                )

        try:
            if not sub.loop.is_closed():
                sub.loop.call_soon_threadsafe(_put)
            else:
                logger.debug("SSE subscriber event loop already closed; dropped event=%s", envelope.event)
        except RuntimeError:
            logger.debug(
                "SSE subscriber event loop unavailable; dropped event=%s",
                envelope.event,
                exc_info=True,
            )

    # ------------------------------------------------------------------ Staff Review Events

    def subscribe_staff_reviews(
        self,
        workspace_id: str,
        loop: asyncio.AbstractEventLoop | None = None,
    ) -> tuple[asyncio.Queue[SseEnvelope], Callable[[], None]]:
        """Register a staff review SSE subscriber for a workspace, enforcing per-workspace limits."""
        target_loop = loop or asyncio.get_running_loop()
        max_staff_ws, _, _ = self._limits()
        sub = _Subscriber(loop=target_loop, queue=asyncio.Queue(maxsize=self._queue_maxsize))

        with self._lock:
            subs = self._staff_subscribers.setdefault(workspace_id, set())
            if len(subs) >= max_staff_ws:
                logger.warning(
                    "SSE staff review stream limit exceeded (workspace_id=%s, active=%d, limit=%d)",
                    workspace_id,
                    len(subs),
                    max_staff_ws,
                )
                raise StreamLimitExceededError(
                    f"Workspace '{workspace_id}' reached maximum concurrent staff review streams ({max_staff_ws})."
                )
            subs.add(sub)

        def unsubscribe() -> None:
            with self._lock:
                ws_subs = self._staff_subscribers.get(workspace_id)
                if ws_subs is not None:
                    ws_subs.discard(sub)
                    if not ws_subs:
                        self._staff_subscribers.pop(workspace_id, None)

        return sub.queue, unsubscribe

    def publish_staff_review(self, workspace_id: str, event: str, data: dict[str, Any]) -> int:
        """Publish a staff review event to all connected staff subscribers in the workspace."""
        envelope = SseEnvelope(event=event, data=data)
        with self._lock:
            targets = list(self._staff_subscribers.get(workspace_id, ()))
        for sub in targets:
            self._enqueue(sub, envelope)
        return len(targets)

    def active_staff_stream_count(self, workspace_id: str) -> int:
        with self._lock:
            return len(self._staff_subscribers.get(workspace_id, ()))

    # ------------------------------------------------------------------ Chat Session Events

    def subscribe_chat_session(
        self,
        workspace_id: str,
        session_id: str,
        loop: asyncio.AbstractEventLoop | None = None,
    ) -> tuple[asyncio.Queue[SseEnvelope], Callable[[], None]]:
        """Register a chat session SSE subscriber, enforcing workspace and session limits."""
        target_loop = loop or asyncio.get_running_loop()
        _, max_chat_ws, max_chat_session = self._limits()
        key = (workspace_id, session_id)
        sub = _Subscriber(loop=target_loop, queue=asyncio.Queue(maxsize=self._queue_maxsize))

        with self._lock:
            ws_count = self._chat_workspace_counts.get(workspace_id, 0)
            if ws_count >= max_chat_ws:
                logger.warning(
                    "SSE chat workspace stream limit exceeded (workspace_id=%s, active=%d, limit=%d)",
                    workspace_id,
                    ws_count,
                    max_chat_ws,
                )
                raise StreamLimitExceededError(
                    f"Workspace '{workspace_id}' reached maximum concurrent chat streams ({max_chat_ws})."
                )
            sess_subs = self._chat_subscribers.setdefault(key, set())
            if len(sess_subs) >= max_chat_session:
                logger.warning(
                    "SSE chat session stream limit exceeded (workspace_id=%s, session_id=%s, active=%d, limit=%d)",
                    workspace_id,
                    session_id,
                    len(sess_subs),
                    max_chat_session,
                )
                raise StreamLimitExceededError(
                    f"Session '{session_id}' reached maximum concurrent chat streams ({max_chat_session})."
                )
            sess_subs.add(sub)
            self._chat_workspace_counts[workspace_id] = ws_count + 1

        def unsubscribe() -> None:
            with self._lock:
                current_subs = self._chat_subscribers.get(key)
                if current_subs is not None and sub in current_subs:
                    current_subs.discard(sub)
                    if not current_subs:
                        self._chat_subscribers.pop(key, None)
                    remaining = self._chat_workspace_counts.get(workspace_id, 0) - 1
                    if remaining <= 0:
                        self._chat_workspace_counts.pop(workspace_id, None)
                    else:
                        self._chat_workspace_counts[workspace_id] = remaining

        return sub.queue, unsubscribe

    def publish_chat_event(
        self,
        workspace_id: str,
        session_id: str,
        event: str,
        data: dict[str, Any],
    ) -> int:
        """Publish a notification or review_update event to all subscribers of (workspace_id, session_id)."""
        envelope = SseEnvelope(event=event, data=data)
        key = (workspace_id, session_id)
        with self._lock:
            targets = list(self._chat_subscribers.get(key, ()))
        for sub in targets:
            self._enqueue(sub, envelope)
        return len(targets)

    def active_chat_stream_count(self, workspace_id: str, session_id: str | None = None) -> int:
        with self._lock:
            if session_id is not None:
                return len(self._chat_subscribers.get((workspace_id, session_id), ()))
            return self._chat_workspace_counts.get(workspace_id, 0)

    def reset(self) -> None:
        """Clear all active subscriptions (primarily for test isolation)."""
        with self._lock:
            self._staff_subscribers.clear()
            self._chat_subscribers.clear()
            self._chat_workspace_counts.clear()


async def stream_sse_queue(
    queue: asyncio.Queue[SseEnvelope],
    unsubscribe: Callable[[], None],
    *,
    request: Request | None = None,
    initial_envelopes: list[SseEnvelope] | None = None,
    keepalive_interval: float | None = None,
    on_yield: Callable[[SseEnvelope], None] | None = None,
) -> AsyncGenerator[str, None]:
    """Yield SSE frames from a subscriber queue with keepalive heartbeats and disconnect cleanup."""
    interval = keepalive_interval if keepalive_interval is not None else get_settings().sse_keepalive_seconds
    try:
        for env in initial_envelopes or ():
            yield format_sse_frame(env.event, env.data)
            if on_yield is not None:
                on_yield(env)

        while True:
            if request is not None and await request.is_disconnected():
                break
            try:
                env = await asyncio.wait_for(queue.get(), timeout=interval)
            except TimeoutError:
                if request is not None and await request.is_disconnected():
                    break
                yield ": keepalive\n\n"
                continue
            yield format_sse_frame(env.event, env.data)
            if on_yield is not None:
                on_yield(env)
    except asyncio.CancelledError:
        raise
    finally:
        unsubscribe()


_default_hub = SseEventHub()


def get_sse_event_hub() -> SseEventHub:
    """Return the process-wide SSE event hub singleton."""
    return _default_hub
