"""Bounded background delivery bookkeeping worker for chat SSE streams.

Decouples SSE frame emission on the asyncio event loop from synchronous SQLite
delivery flag updates (`TicketNotifier` and `ReviewStore`).

Eventual-consistency contract:
- When a `notification` or `review_update` SSE frame is yielded, the endpoint
  enqueues an in-memory bookkeeping record without touching SQLite.
- A single daemon background thread batches records per workspace and commits
  them on a short interval (`flush_interval`, default 25ms) or when `batch_size`
  (default 64) items accumulate.
- During that brief window before the batch commits, a concurrent poll to
  `GET /chat/updates` or `TicketNotifier.fetch_pending` may still observe the
  item as undelivered; both polling endpoints are idempotent.
- If the bounded queue reaches `max_queue_size`, new bookkeeping items are
  dropped with a warning rather than blocking the event loop or growing memory
  unboundedly.
- FastAPI `lifespan` starts the worker on boot and calls `stop()` on shutdown
  (before closing SQLite stores) so queued delivery updates flush without loss.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from collections import defaultdict, deque
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal

from core.logging import CorrelationEnvelope

logger = logging.getLogger(__name__)

DEFAULT_MAX_QUEUE_SIZE = 4096
DEFAULT_BATCH_SIZE = 64
DEFAULT_FLUSH_INTERVAL_SECONDS = 0.025
MAX_LOGGED_REQUEST_IDS = 10


def _normalize_correlation_field(value: str | None) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    return cleaned or None


def _shared_correlation_value(values: list[str | None]) -> str | None:
    if not values:
        return None
    unique = {_normalize_correlation_field(value) for value in values}
    if len(unique) == 1:
        return next(iter(unique))
    return None


def _merge_correlation_envelopes(
    workspace_id: str,
    envelopes: list[CorrelationEnvelope],
) -> CorrelationEnvelope:
    """Merge correlation envelopes for one workspace bucket without false single-request attribution."""
    return CorrelationEnvelope(
        request_id=_shared_correlation_value([env.request_id for env in envelopes]),
        workspace_id=workspace_id,
        trace_id=_shared_correlation_value([env.trace_id for env in envelopes]),
        langfuse_trace_id=_shared_correlation_value([env.langfuse_trace_id for env in envelopes]),
    )


def _bounded_request_ids(
    envelopes: list[CorrelationEnvelope],
    *,
    limit: int = MAX_LOGGED_REQUEST_IDS,
) -> tuple[list[str], int]:
    """Return bounded distinct non-empty request IDs and the total distinct count."""
    distinct = list(
        dict.fromkeys(rid for env in envelopes if (rid := _normalize_correlation_field(env.request_id)) is not None)
    )
    return distinct[:limit], len(distinct)


def _failure_log_extra(envelopes: list[CorrelationEnvelope]) -> dict[str, Any]:
    request_ids, total_request_ids = _bounded_request_ids(envelopes)
    extra: dict[str, Any] = {
        "request_ids": request_ids,
        "request_id_count": total_request_ids,
    }
    if total_request_ids > len(request_ids):
        extra["request_ids_truncated"] = True
    return extra


@dataclass(frozen=True, slots=True)
class _DeliveryItem:
    seq: int
    kind: Literal["notification", "review"]
    workspace_id: str
    session_id: str
    item_id: str
    correlation: CorrelationEnvelope = field(default_factory=CorrelationEnvelope)


@dataclass(frozen=True, slots=True)
class DeliveryWorkerStats:
    """Thread-safe snapshot of SSE delivery worker counters."""

    enqueued: int
    flushed: int
    dropped: int
    batches_flushed: int
    errors: int
    pending: int
    running: bool


def _default_flush_notifications(workspace_id: str, items: list[tuple[str, str]]) -> None:
    from api.v1.endpoints.chat import default_ticket_service

    notifier: Any = default_ticket_service().notifier
    if hasattr(notifier, "mark_delivered_batch"):
        notifier.mark_delivered_batch(workspace_id, items)
    else:
        for session_id, note_id in items:
            notifier.mark_delivered(workspace_id, session_id, note_id)


def _default_flush_reviews(workspace_id: str, review_ids: list[str]) -> None:
    from api.v1.endpoints.chat import get_orchestrator

    get_orchestrator(workspace_id).reviews.mark_delivered(review_ids)


class SseDeliveryWorker:
    """Bounded in-process queue and background thread batching SSE delivery commits."""

    def __init__(
        self,
        *,
        max_queue_size: int = DEFAULT_MAX_QUEUE_SIZE,
        batch_size: int = DEFAULT_BATCH_SIZE,
        flush_interval: float = DEFAULT_FLUSH_INTERVAL_SECONDS,
        auto_start: bool = True,
        flush_notifications_fn: Callable[[str, list[tuple[str, str]]], None] | None = None,
        flush_reviews_fn: Callable[[str, list[str]], None] | None = None,
    ) -> None:
        self._max_queue_size = max(1, int(max_queue_size))
        self._batch_size = max(1, int(batch_size))
        self._flush_interval = max(0.001, float(flush_interval))
        self._auto_start = auto_start
        self._flush_notifications_fn = flush_notifications_fn or _default_flush_notifications
        self._flush_reviews_fn = flush_reviews_fn or _default_flush_reviews

        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._queue: deque[_DeliveryItem] = deque()
        self._thread: threading.Thread | None = None
        self._stopping = False
        self._flush_requested = False

        self._enqueued_seq = 0
        self._flushed_seq = 0
        self._enqueued_count = 0
        self._flushed_count = 0
        self._dropped_count = 0
        self._batches_flushed = 0
        self._error_count = 0

    def start(self) -> None:
        """Start the background delivery worker thread (idempotent)."""
        with self._cond:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stopping = False
            thread = threading.Thread(
                target=self._run_loop,
                name="sse-delivery-worker",
                daemon=True,
            )
            self._thread = thread
            thread.start()
        logger.info(
            "SSE delivery worker started (max_queue_size=%d batch_size=%d flush_interval=%.3fs)",
            self._max_queue_size,
            self._batch_size,
            self._flush_interval,
            extra={
                "max_queue_size": self._max_queue_size,
                "batch_size": self._batch_size,
                "flush_interval_seconds": self._flush_interval,
            },
        )

    def stop(self, timeout: float = 5.0) -> bool:
        """Gracefully drain all queued delivery updates and stop the worker thread."""
        with self._cond:
            thread = self._thread
            if thread is None or not thread.is_alive():
                self._stopping = True
                remaining = list(self._queue)
                self._queue.clear()
                max_seq = remaining[-1].seq if remaining else self._flushed_seq
            else:
                self._stopping = True
                self._flush_requested = True
                self._cond.notify_all()
                remaining = []
                max_seq = self._flushed_seq

        if remaining:
            self._commit_batch(remaining)
            with self._cond:
                self._flushed_seq = max(self._flushed_seq, max_seq)
                flushed = self._flushed_count
                dropped = self._dropped_count
                errors = self._error_count
                self._cond.notify_all()
            logger.info(
                "SSE delivery worker stopped cleanly (drained_inline=%d flushed=%d dropped=%d errors=%d)",
                len(remaining),
                flushed,
                dropped,
                errors,
                extra={
                    "drained_inline": len(remaining),
                    "flushed": flushed,
                    "dropped": dropped,
                    "errors": errors,
                    "pending": 0,
                },
            )
            return True

        if thread is not None and thread.is_alive():
            thread.join(timeout=timeout)
            alive = thread.is_alive()
            with self._cond:
                if not alive and self._thread is thread:
                    self._thread = None
                pending = len(self._queue)
                flushed = self._flushed_count
                dropped = self._dropped_count
                errors = self._error_count
            if alive:
                logger.warning(
                    "SSE delivery worker stop timed out after %.2fs with %d pending item(s)",
                    timeout,
                    pending,
                    extra={
                        "timeout_seconds": timeout,
                        "pending": pending,
                        "flushed": flushed,
                        "dropped": dropped,
                        "errors": errors,
                    },
                )
                return False
            logger.info(
                "SSE delivery worker stopped cleanly (flushed=%d dropped=%d errors=%d)",
                flushed,
                dropped,
                errors,
                extra={
                    "flushed": flushed,
                    "dropped": dropped,
                    "errors": errors,
                    "pending": pending,
                },
            )
            return True
        return True

    def enqueue_notification(self, workspace_id: str, session_id: str, notification_id: str) -> bool:
        """Enqueue a notification delivery update without blocking the caller."""
        return self._enqueue("notification", workspace_id, session_id, notification_id)

    def enqueue_review(self, workspace_id: str, review_id: str) -> bool:
        """Enqueue a review delivery update without blocking the caller."""
        return self._enqueue("review", workspace_id, "", review_id)

    def _enqueue(
        self,
        kind: Literal["notification", "review"],
        workspace_id: str,
        session_id: str,
        item_id: str,
    ) -> bool:
        correlation = CorrelationEnvelope.capture(workspace_id=workspace_id)
        need_start = False
        with self._cond:
            if len(self._queue) >= self._max_queue_size:
                self._dropped_count += 1
                logger.warning(
                    "SSE delivery worker queue full (maxsize=%d); dropped %s delivery "
                    "(workspace_id=%s, item_id=%s, dropped_total=%d)",
                    self._max_queue_size,
                    kind,
                    workspace_id,
                    item_id,
                    self._dropped_count,
                )
                return False
            self._enqueued_seq += 1
            self._enqueued_count += 1
            self._queue.append(
                _DeliveryItem(
                    seq=self._enqueued_seq,
                    kind=kind,
                    workspace_id=workspace_id,
                    session_id=session_id,
                    item_id=item_id,
                    correlation=correlation,
                )
            )
            if self._auto_start and (self._thread is None or not self._thread.is_alive()) and not self._stopping:
                need_start = True
            # Wake immediately if worker was idle (first item) or batch threshold reached.
            if len(self._queue) == 1 or len(self._queue) >= self._batch_size:
                self._cond.notify_all()

        if need_start:
            self.start()
        return True

    def flush(self, timeout: float = 5.0) -> bool:
        """Wait until all items enqueued before this call have been committed to SQLite."""
        deadline = time.monotonic() + max(0.0, timeout)
        with self._cond:
            target_seq = self._enqueued_seq
            if self._flushed_seq >= target_seq:
                return True
            thread = self._thread
            if thread is None or not thread.is_alive():
                # Fallback mode for unit tests where worker thread was not started (auto_start=False).
                items = list(self._queue)
                self._queue.clear()
                max_seq = items[-1].seq if items else self._flushed_seq
            else:
                self._flush_requested = True
                self._cond.notify_all()
                while self._flushed_seq < target_seq:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        return False
                    self._cond.wait(timeout=remaining)
                return True

        if items:
            self._commit_batch(items)
            with self._cond:
                self._flushed_seq = max(self._flushed_seq, max_seq)
                self._cond.notify_all()
        return True

    async def async_flush(self, timeout: float = 5.0) -> bool:
        """Async wrapper around `flush()` for tests and async shutdown hooks."""
        return await asyncio.to_thread(self.flush, timeout)

    def stats(self) -> DeliveryWorkerStats:
        """Return a consistent snapshot of worker metrics."""
        with self._cond:
            running = self._thread is not None and self._thread.is_alive()
            return DeliveryWorkerStats(
                enqueued=self._enqueued_count,
                flushed=self._flushed_count,
                dropped=self._dropped_count,
                batches_flushed=self._batches_flushed,
                errors=self._error_count,
                pending=len(self._queue),
                running=running,
            )

    def reset(self, *, drain: bool = True, timeout: float = 5.0) -> None:
        """Stop/drain worker and reset counters (for test isolation)."""
        if drain:
            self.stop(timeout=timeout)
        with self._cond:
            self._queue.clear()
            self._stopping = False
            self._flush_requested = False
            self._enqueued_seq = 0
            self._flushed_seq = 0
            self._enqueued_count = 0
            self._flushed_count = 0
            self._dropped_count = 0
            self._batches_flushed = 0
            self._error_count = 0

    def _run_loop(self) -> None:
        while True:
            batch: list[_DeliveryItem] = []
            with self._cond:
                while not self._queue and not self._stopping:
                    self._flush_requested = False
                    self._cond.wait()

                if not self._queue and self._stopping:
                    self._flush_requested = False
                    self._cond.notify_all()
                    return

                # Coalesce concurrent burst items up to flush_interval or batch_size.
                if not self._stopping and not self._flush_requested and len(self._queue) < self._batch_size:
                    deadline = time.monotonic() + self._flush_interval
                    while not self._stopping and not self._flush_requested and len(self._queue) < self._batch_size:
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            break
                        self._cond.wait(timeout=remaining)

                count = min(len(self._queue), self._batch_size)
                for _ in range(count):
                    batch.append(self._queue.popleft())

            if batch:
                self._commit_batch(batch)
                with self._cond:
                    self._flushed_seq = max(self._flushed_seq, batch[-1].seq)
                    if not self._queue:
                        self._flush_requested = False
                    self._cond.notify_all()

    def _commit_batch(self, batch: list[_DeliveryItem]) -> None:
        notif_by_ws: dict[str, list[tuple[str, str]]] = defaultdict(list)
        notif_envelopes_by_ws: dict[str, list[CorrelationEnvelope]] = defaultdict(list)
        reviews_by_ws: dict[str, list[str]] = defaultdict(list)
        review_envelopes_by_ws: dict[str, list[CorrelationEnvelope]] = defaultdict(list)

        for item in batch:
            if item.kind == "notification":
                notif_by_ws[item.workspace_id].append((item.session_id, item.item_id))
                notif_envelopes_by_ws[item.workspace_id].append(item.correlation)
            else:
                reviews_by_ws[item.workspace_id].append(item.item_id)
                review_envelopes_by_ws[item.workspace_id].append(item.correlation)

        flushed_items = 0
        errors = 0

        for workspace_id, notif_items in notif_by_ws.items():
            deduped = list(dict.fromkeys(notif_items))
            envelopes = notif_envelopes_by_ws[workspace_id]
            correlation = _merge_correlation_envelopes(workspace_id, envelopes)
            with correlation.bind():
                try:
                    self._flush_notifications_fn(workspace_id, deduped)
                    flushed_items += len(notif_items)
                except Exception:  # worker must never crash on transient SQLite error
                    errors += 1
                    logger.warning(
                        "Failed to flush %d notification delivery update(s) (workspace_id=%s)",
                        len(deduped),
                        workspace_id,
                        exc_info=True,
                        extra=_failure_log_extra(envelopes),
                    )

        for workspace_id, rev_ids in reviews_by_ws.items():
            deduped_reviews = list(dict.fromkeys(rev_ids))
            envelopes = review_envelopes_by_ws[workspace_id]
            correlation = _merge_correlation_envelopes(workspace_id, envelopes)
            with correlation.bind():
                try:
                    self._flush_reviews_fn(workspace_id, deduped_reviews)
                    flushed_items += len(rev_ids)
                except Exception:  # worker must never crash on transient SQLite error
                    errors += 1
                    logger.warning(
                        "Failed to flush %d review delivery update(s) (workspace_id=%s)",
                        len(deduped_reviews),
                        workspace_id,
                        exc_info=True,
                        extra=_failure_log_extra(envelopes),
                    )

        with self._cond:
            self._flushed_count += flushed_items
            self._error_count += errors
            self._batches_flushed += 1


_default_worker = SseDeliveryWorker()


def get_sse_delivery_worker() -> SseDeliveryWorker:
    """Return the process-wide SSE delivery bookkeeping worker singleton."""
    return _default_worker
