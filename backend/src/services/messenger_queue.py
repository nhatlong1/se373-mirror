"""Durable Valkey Stream async job queue for Messenger webhooks and review deliveries.

Provides:
- Durable Valkey Stream enqueue/consume with consumer groups when VALKEY_URL is configured.
- Per-conversation FIFO ordering partitioned by ``workspace_id/conversation_id`` while running
  distinct customer conversations concurrently up to ``worker_concurrency``.
- Pending-entry recovery on startup and periodic reclaim of idle entries from restarted workers.
- Dead-letter stream routing for repeated unhandled failures, while acknowledging terminal
  channel outcomes (including OUTSIDE_24H_WINDOW and post-send timeouts) to prevent duplicates.
- Fail-open fallback to a bounded in-process worker pool when VALKEY_URL is unset or unreachable.

SECURITY: Never serialize or store unsealed Meta page access tokens in Valkey payloads. Workers
read and unseal credentials from ``services.fanpage`` at execution time.
STRICT CONSTRAINT: No regular expressions are used in this module.
"""

from __future__ import annotations

import asyncio
import logging
import os
import socket
import threading
import time
import uuid
from collections import deque
from collections.abc import Callable, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from core.config import get_settings
from core.logging import CorrelationEnvelope, with_current_context
from security.hook import mask_for_dlq
from services import messenger
from services.messenger import EventKind, InboundEvent, OrchestratorFor
from services.valkey_client import create_valkey_client, decode_valkey_str

logger = logging.getLogger(__name__)

WebhookHandler = Callable[[str, InboundEvent, OrchestratorFor], Any]
ReviewHandler = Callable[[str, str, Any], Any]


class QueueMode(StrEnum):
    VALKEY = "valkey"
    IN_PROCESS = "in_process"


class JobType(StrEnum):
    WEBHOOK_EVENT = "webhook_event"
    REVIEW_DELIVERY = "review_delivery"


def _now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def _parse_stream_id(entry_id: str) -> tuple[int, int] | None:
    ms_part, sep, seq_part = entry_id.partition("-")
    if not sep:
        return None
    try:
        return int(ms_part), int(seq_part)
    except ValueError:
        return None


def _next_stream_id(entry_id: str) -> str | None:
    parsed = _parse_stream_id(entry_id)
    if parsed is None:
        return None
    ms, seq = parsed
    return f"{ms}-{seq + 1}"


def _compute_queue_wait_ms(enqueued_at: str) -> float | None:
    if not enqueued_at:
        return None
    try:
        enqueued_dt = datetime.fromisoformat(enqueued_at)
    except ValueError:
        return None
    if enqueued_dt.tzinfo is None:
        enqueued_dt = enqueued_dt.replace(tzinfo=UTC)
    return max(0.0, round((datetime.now(UTC) - enqueued_dt).total_seconds() * 1000.0, 1))


def _default_orchestrator_for(workspace_id: str) -> Any:
    from api.v1.endpoints.chat import get_orchestrator

    return get_orchestrator(workspace_id)


def _default_consumer_name() -> str:
    host = socket.gethostname() or "worker"
    return f"{host}-{os.getpid()}-{uuid.uuid4().hex[:8]}"


@dataclass(frozen=True)
class MessengerJob:
    """Serializable job payload for Valkey Streams (never contains page access tokens)."""

    job_type: JobType
    workspace_id: str
    conversation_id: str
    page_id: str = ""
    psid: str = ""
    kind: str = ""
    text: str = ""
    mid: str = ""
    review_id: str = ""
    attempt: int = 1
    enqueued_at: str = ""
    request_id: str = ""
    trace_id: str = ""
    langfuse_trace_id: str = ""

    @property
    def partition_key(self) -> str:
        return f"{self.workspace_id}/{self.conversation_id}"

    @property
    def correlation(self) -> CorrelationEnvelope:
        return CorrelationEnvelope.from_dict(
            {
                "request_id": self.request_id,
                "workspace_id": self.workspace_id,
                "trace_id": self.trace_id,
                "langfuse_trace_id": self.langfuse_trace_id,
            }
        )

    def to_stream_fields(self) -> dict[str, str]:
        envelope = self.correlation.to_dict()
        return {
            "job_type": str(self.job_type),
            "workspace_id": self.workspace_id,
            "conversation_id": self.conversation_id,
            "page_id": self.page_id,
            "psid": self.psid,
            "kind": self.kind,
            "text": self.text,
            "mid": self.mid,
            "review_id": self.review_id,
            "attempt": str(max(1, self.attempt)),
            "enqueued_at": self.enqueued_at or _now_iso(),
            "request_id": envelope["request_id"],
            "trace_id": envelope["trace_id"],
            "langfuse_trace_id": envelope["langfuse_trace_id"],
        }

    @classmethod
    def from_stream_fields(cls, raw_fields: dict[Any, Any]) -> MessengerJob:
        fields = {decode_valkey_str(k): decode_valkey_str(v) for k, v in raw_fields.items()}
        raw_type = fields.get("job_type", "").strip()
        job_type = JobType(raw_type)
        workspace_id = fields.get("workspace_id", "").strip()
        conversation_id = fields.get("conversation_id", "").strip()
        if not workspace_id or not conversation_id:
            raise ValueError("MessengerJob requires non-empty workspace_id and conversation_id")
        raw_attempt = fields.get("attempt", "1").strip()
        attempt = max(1, int(raw_attempt)) if raw_attempt else 1
        envelope = CorrelationEnvelope.from_dict(fields)
        return cls(
            job_type=job_type,
            workspace_id=workspace_id,
            conversation_id=conversation_id,
            page_id=fields.get("page_id", ""),
            psid=fields.get("psid", ""),
            kind=fields.get("kind", ""),
            text=fields.get("text", ""),
            mid=fields.get("mid", ""),
            review_id=fields.get("review_id", ""),
            attempt=attempt,
            enqueued_at=fields.get("enqueued_at", ""),
            request_id=envelope.request_id or "",
            trace_id=envelope.trace_id or "",
            langfuse_trace_id=envelope.langfuse_trace_id or "",
        )

    @classmethod
    def for_webhook_event(
        cls,
        workspace_id: str,
        event: InboundEvent,
        *,
        request_id: str | None = None,
        trace_id: str | None = None,
        langfuse_trace_id: str | None = None,
    ) -> MessengerJob:
        envelope = CorrelationEnvelope.capture(
            request_id=request_id,
            workspace_id=workspace_id,
            trace_id=trace_id,
            langfuse_trace_id=langfuse_trace_id,
        )
        return cls(
            job_type=JobType.WEBHOOK_EVENT,
            workspace_id=workspace_id,
            conversation_id=event.conversation_id,
            page_id=event.page_id,
            psid=event.psid,
            kind=str(event.kind),
            text=event.text,
            mid=event.mid,
            enqueued_at=_now_iso(),
            request_id=envelope.request_id or "",
            trace_id=envelope.trace_id or "",
            langfuse_trace_id=envelope.langfuse_trace_id or "",
        )

    @classmethod
    def for_review_delivery(
        cls,
        workspace_id: str,
        session_id: str,
        review_id: str = "",
        *,
        request_id: str | None = None,
        trace_id: str | None = None,
        langfuse_trace_id: str | None = None,
    ) -> MessengerJob:
        envelope = CorrelationEnvelope.capture(
            request_id=request_id,
            workspace_id=workspace_id,
            trace_id=trace_id,
            langfuse_trace_id=langfuse_trace_id,
        )
        return cls(
            job_type=JobType.REVIEW_DELIVERY,
            workspace_id=workspace_id,
            conversation_id=session_id,
            review_id=review_id,
            enqueued_at=_now_iso(),
            request_id=envelope.request_id or "",
            trace_id=envelope.trace_id or "",
            langfuse_trace_id=envelope.langfuse_trace_id or "",
        )


@dataclass(frozen=True, slots=True)
class MessengerQueueStats:
    """Thread-safe snapshot of MessengerJobQueue runtime counters."""

    mode: str
    running: bool
    enqueued: int
    succeeded: int
    retried: int
    dead_lettered: int
    dropped: int
    pending: int
    failed: int = 0


@dataclass
class _QueuedWork:
    job: MessengerJob
    entry_id: str | None = None
    delivery_count: int = 1
    orchestrator_for: OrchestratorFor | None = None


class MessengerJobQueue:
    """Valkey-backed async Messenger queue with per-conversation FIFO ordering and fail-open fallback."""

    def __init__(
        self,
        *,
        valkey_url: str | None = None,
        command_client: Any | None = None,
        consumer_client: Any | None = None,
        stream_key: str = "messenger:jobs",
        dlq_stream_key: str = "messenger:jobs:dlq",
        group_name: str = "messenger-workers",
        consumer_name: str | None = None,
        worker_concurrency: int = 8,
        max_in_process_jobs: int = 256,
        max_retries: int = 3,
        claim_idle_ms: int = 60_000,
        block_ms: int = 500,
        socket_timeout_seconds: float = 0.5,
        drain_timeout_seconds: float = 10.0,
        orchestrator_for: OrchestratorFor | None = None,
        webhook_handler: WebhookHandler | None = None,
        review_handler: ReviewHandler | None = None,
    ) -> None:
        self._valkey_url = (valkey_url or "").strip() or None
        self._injected_command_client = command_client
        self._injected_consumer_client = consumer_client
        self._command_client: Any | None = None
        self._consumer_client: Any | None = None
        self._owns_clients = False

        self._stream_key = stream_key
        self._dlq_stream_key = dlq_stream_key
        self._group_name = group_name
        self._consumer_name = consumer_name or _default_consumer_name()
        self._worker_concurrency = max(1, int(worker_concurrency))
        self._max_in_process_jobs = max(1, int(max_in_process_jobs))
        self._max_retries = max(1, int(max_retries))
        self._claim_idle_ms = max(1, int(claim_idle_ms))
        self._block_ms = max(10, int(block_ms))
        self._socket_timeout_seconds = max(0.05, float(socket_timeout_seconds))
        self._drain_timeout_seconds = max(0.1, float(drain_timeout_seconds))

        self._orchestrator_for: OrchestratorFor = orchestrator_for or _default_orchestrator_for
        self._webhook_handler: WebhookHandler = webhook_handler or messenger.handle_event
        self._review_handler: ReviewHandler = review_handler or messenger.deliver_review_updates

        self._mode: QueueMode = QueueMode.IN_PROCESS
        self._running = False
        self._stopping = False

        self._state_lock = threading.Lock()
        self._drain_cond = threading.Condition(self._state_lock)
        self._key_queues: dict[str, deque[_QueuedWork]] = {}
        self._active_keys: set[str] = set()
        self._pending_count = 0
        self._in_flight_entries: set[str] = set()
        self._enqueued_count = 0
        self._succeeded_count = 0
        self._failed_count = 0
        self._retried_count = 0
        self._dead_lettered_count = 0
        self._dropped_count = 0

        self._executor: ThreadPoolExecutor | None = None
        self._stop_event = threading.Event()
        self._consumer_thread: threading.Thread | None = None

    @classmethod
    def from_settings(
        cls,
        *,
        orchestrator_for: OrchestratorFor | None = None,
        webhook_handler: WebhookHandler | None = None,
        review_handler: ReviewHandler | None = None,
    ) -> MessengerJobQueue:
        settings = get_settings()
        return cls(
            valkey_url=settings.valkey_url,
            stream_key=settings.messenger_queue_stream_key,
            dlq_stream_key=settings.messenger_queue_dlq_stream_key,
            group_name=settings.messenger_queue_group_name,
            worker_concurrency=settings.messenger_queue_worker_concurrency,
            max_in_process_jobs=settings.messenger_queue_max_in_process_jobs,
            max_retries=settings.messenger_queue_max_retries,
            claim_idle_ms=settings.messenger_queue_claim_idle_ms,
            block_ms=settings.messenger_queue_block_ms,
            socket_timeout_seconds=settings.valkey_socket_timeout_seconds,
            drain_timeout_seconds=settings.messenger_queue_drain_timeout_seconds,
            orchestrator_for=orchestrator_for,
            webhook_handler=webhook_handler,
            review_handler=review_handler,
        )

    @property
    def mode(self) -> QueueMode:
        return self._mode

    @property
    def is_running(self) -> bool:
        return self._running

    @property
    def consumer_name(self) -> str:
        return self._consumer_name

    @property
    def stream_key(self) -> str:
        return self._stream_key

    @property
    def dlq_stream_key(self) -> str:
        return self._dlq_stream_key

    @property
    def group_name(self) -> str:
        return self._group_name

    def stats(self) -> MessengerQueueStats:
        """Return a thread-safe in-memory snapshot of queue runtime counters."""
        with self._state_lock:
            return MessengerQueueStats(
                mode=str(self._mode),
                running=self._running,
                enqueued=self._enqueued_count,
                succeeded=self._succeeded_count,
                retried=self._retried_count,
                dead_lettered=self._dead_lettered_count,
                dropped=self._dropped_count,
                pending=self._pending_count,
                failed=self._failed_count,
            )

    def start_sync(self) -> None:
        """Start the worker pool and, if Valkey is configured and reachable, the Stream consumer."""
        with self._state_lock:
            if self._running:
                return
            self._stopping = False
            self._stop_event.clear()
            self._executor = ThreadPoolExecutor(
                max_workers=self._worker_concurrency,
                thread_name_prefix="messenger-worker",
            )
            self._running = True

        if self._init_valkey():
            self._mode = QueueMode.VALKEY
            self._consumer_thread = threading.Thread(
                target=self._consume_loop,
                name=f"messenger-valkey-{self._consumer_name}",
                daemon=True,
            )
            self._consumer_thread.start()
            logger.info(
                "Messenger job queue started in Valkey Stream mode (stream=%s group=%s consumer=%s concurrency=%d)",
                self._stream_key,
                self._group_name,
                self._consumer_name,
                self._worker_concurrency,
            )
        else:
            self._mode = QueueMode.IN_PROCESS
            logger.info(
                "Messenger job queue started in bounded in-process fallback mode (concurrency=%d max_jobs=%d)",
                self._worker_concurrency,
                self._max_in_process_jobs,
            )

    async def start(self) -> None:
        await asyncio.to_thread(self.start_sync)

    def stop_sync(self, timeout: float | None = None) -> None:
        """Stop reading new Valkey entries, drain in-flight jobs, and release resources."""
        drain_timeout = self._drain_timeout_seconds if timeout is None else max(0.05, timeout)
        with self._state_lock:
            if not self._running:
                return
            self._stopping = True
        self._stop_event.set()

        consumer_thread = self._consumer_thread
        if consumer_thread is not None and consumer_thread.is_alive():
            consumer_thread.join(timeout=min(drain_timeout, max(1.0, self._block_ms / 1000.0 + 1.0)))
        self._consumer_thread = None

        drained = self.wait_idle(timeout=drain_timeout)
        if not drained:
            logger.warning(
                "Messenger job queue drain timed out after %.2fs with %d pending job(s)",
                drain_timeout,
                self._pending_count,
            )

        executor = self._executor
        self._executor = None
        if executor is not None:
            executor.shutdown(wait=drained, cancel_futures=not drained)

        self._close_valkey_clients()
        with self._state_lock:
            self._running = False
            self._stopping = False
            self._key_queues.clear()
            self._active_keys.clear()
            self._in_flight_entries.clear()
            self._pending_count = 0
            self._drain_cond.notify_all()
        logger.info("Messenger job queue stopped cleanly")

    async def stop(self, timeout: float | None = None) -> None:
        await asyncio.to_thread(self.stop_sync, timeout)

    def wait_idle(self, timeout: float = 5.0) -> bool:
        """Block until all queued and in-flight jobs finish, or return False on timeout."""
        deadline = time.monotonic() + max(0.0, timeout)
        with self._drain_cond:
            while self._pending_count > 0:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                self._drain_cond.wait(timeout=remaining)
            return True

    def _init_valkey(self) -> bool:
        cmd_client = self._injected_command_client
        cons_client = self._injected_consumer_client
        owns = False

        if cmd_client is None:
            if not self._valkey_url:
                return False
            failure_message = "Failed to initialize Valkey Messenger queue client; falling back to in-process pool: %s"
            cmd_client = create_valkey_client(
                self._valkey_url,
                socket_connect_timeout=self._socket_timeout_seconds,
                socket_timeout=self._socket_timeout_seconds,
                caller_logger=logger,
                failure_message=failure_message,
            )
            if cmd_client is None:
                return False
            consumer_socket_timeout = max(self._socket_timeout_seconds, self._block_ms / 1000.0 + 2.0)
            cons_client = create_valkey_client(
                self._valkey_url,
                socket_connect_timeout=self._socket_timeout_seconds,
                socket_timeout=consumer_socket_timeout,
                caller_logger=logger,
                failure_message=failure_message,
            )
            if cons_client is None:
                self._safe_close_client(cmd_client)
                return False
            owns = True
        elif cons_client is None:
            cons_client = cmd_client

        try:
            cmd_client.ping()
            self._ensure_consumer_group(cmd_client)
        except Exception as exc:  # fail open to in-process pool
            logger.warning(
                "Valkey Messenger queue unavailable at startup; falling back to in-process pool: %s",
                exc,
                exc_info=True,
            )
            if owns:
                self._safe_close_client(cmd_client)
                self._safe_close_client(cons_client)
            return False

        self._command_client = cmd_client
        self._consumer_client = cons_client
        self._owns_clients = owns
        return True

    def _ensure_consumer_group(self, client: Any) -> None:
        try:
            client.xgroup_create(self._stream_key, self._group_name, id="0", mkstream=True)
        except Exception as exc:
            # logging-guardrail: ignore[broad-except]: BUSYGROUP means group already exists; other errors re-raise
            if "BUSYGROUP" in str(exc):
                return
            raise

    def _safe_close_client(self, client: Any | None) -> None:
        if client is None:
            return
        close_fn = getattr(client, "close", None)
        if callable(close_fn):
            try:
                close_fn()
            except Exception as exc:
                logger.warning("Error closing Valkey Messenger queue client: %s", exc, exc_info=True)

    def _close_valkey_clients(self) -> None:
        cmd = self._command_client
        cons = self._consumer_client
        owns = self._owns_clients
        self._command_client = None
        self._consumer_client = None
        self._owns_clients = False
        if owns:
            self._safe_close_client(cmd)
            if cons is not cmd:
                self._safe_close_client(cons)

    # ------------------------------------------------------------------ enqueue API
    def enqueue_webhook_batch(
        self,
        items: list[tuple[str, InboundEvent]],
        *,
        orchestrator_for: OrchestratorFor | None = None,
        request_id: str | None = None,
        trace_id: str | None = None,
        langfuse_trace_id: str | None = None,
    ) -> int:
        """Enqueue a batch of accepted Messenger webhook events. Returns count enqueued."""
        if not items:
            return 0
        jobs = [
            MessengerJob.for_webhook_event(
                workspace_id,
                event,
                request_id=request_id,
                trace_id=trace_id,
                langfuse_trace_id=langfuse_trace_id,
            )
            for workspace_id, event in items
        ]
        return self._enqueue_jobs(jobs, orchestrator_for=orchestrator_for)

    def enqueue_review_delivery(
        self,
        workspace_id: str,
        session_id: str,
        *,
        review_id: str = "",
        orchestrator_for: OrchestratorFor | None = None,
        request_id: str | None = None,
        trace_id: str | None = None,
        langfuse_trace_id: str | None = None,
    ) -> bool:
        """Enqueue an async Messenger staff review delivery job."""
        job = MessengerJob.for_review_delivery(
            workspace_id,
            session_id,
            review_id=review_id,
            request_id=request_id,
            trace_id=trace_id,
            langfuse_trace_id=langfuse_trace_id,
        )
        return self._enqueue_jobs([job], orchestrator_for=orchestrator_for) == 1

    def _enqueue_jobs(
        self,
        jobs: list[MessengerJob],
        *,
        orchestrator_for: OrchestratorFor | None = None,
    ) -> int:
        if not jobs:
            return 0
        if self._mode == QueueMode.VALKEY and self._command_client is not None:
            try:
                if len(jobs) == 1:
                    self._command_client.xadd(self._stream_key, jobs[0].to_stream_fields())
                else:
                    pipe = self._command_client.pipeline()
                    for job in jobs:
                        pipe.xadd(self._stream_key, job.to_stream_fields())
                    pipe.execute()
                with self._state_lock:
                    self._enqueued_count += len(jobs)
                return len(jobs)
            except Exception as exc:  # fail open to bounded in-process worker pool
                logger.warning(
                    "Valkey XADD failed for %d Messenger job(s); falling back to in-process pool: %s",
                    len(jobs),
                    exc,
                    exc_info=True,
                )

        accepted = 0
        for job in jobs:
            if self._submit_local(_QueuedWork(job=job, orchestrator_for=orchestrator_for), enforce_bound=True):
                accepted += 1
        if accepted:
            with self._state_lock:
                self._enqueued_count += accepted
        return accepted

    # ------------------------------------------------------------------ per-conversation FIFO mailbox
    def _submit_local(self, work: _QueuedWork, *, enforce_bound: bool) -> bool:
        key = work.job.partition_key
        with self._state_lock:
            if not self._running or self._stopping or self._executor is None:
                if enforce_bound:
                    self._dropped_count += 1
                return False
            if work.entry_id is not None:
                if work.entry_id in self._in_flight_entries:
                    return False
                self._in_flight_entries.add(work.entry_id)
            if enforce_bound and self._pending_count >= self._max_in_process_jobs:
                if work.entry_id is not None:
                    self._in_flight_entries.discard(work.entry_id)
                self._dropped_count += 1
                logger.warning(
                    "In-process Messenger queue full (%d/%d); dropping job for %s",
                    self._pending_count,
                    self._max_in_process_jobs,
                    key,
                )
                return False
            queue = self._key_queues.get(key)
            if queue is None:
                queue = deque()
                self._key_queues[key] = queue
            queue.append(work)
            self._pending_count += 1
            should_spawn = key not in self._active_keys
            if should_spawn:
                self._active_keys.add(key)
            executor = self._executor

        if should_spawn:
            future = executor.submit(with_current_context(self._drain_key, key))
            future.add_done_callback(self._log_worker_future_exception)
        return True

    @staticmethod
    def _log_worker_future_exception(future: Future[Any]) -> None:
        if future.cancelled():
            return
        exc = future.exception()
        if exc is not None:
            logger.error("Messenger queue worker crashed unexpectedly: %s", exc, exc_info=exc)

    def _drain_key(self, key: str) -> None:
        while True:
            with self._state_lock:
                queue = self._key_queues.get(key)
                if not queue:
                    self._key_queues.pop(key, None)
                    self._active_keys.discard(key)
                    self._drain_cond.notify_all()
                    return
                work = queue.popleft()

            try:
                self._execute_work(work)
            finally:
                with self._state_lock:
                    if work.entry_id is not None:
                        self._in_flight_entries.discard(work.entry_id)
                    self._pending_count = max(0, self._pending_count - 1)
                    if self._pending_count == 0:
                        self._drain_cond.notify_all()

    def _execute_work(self, work: _QueuedWork) -> None:
        job = work.job
        orch_for = work.orchestrator_for or self._orchestrator_for
        attempt = max(work.delivery_count, job.attempt)
        queue_wait_ms = _compute_queue_wait_ms(job.enqueued_at)
        started = time.perf_counter()

        with job.correlation.bind():
            try:
                if job.job_type == JobType.WEBHOOK_EVENT:
                    event = InboundEvent(
                        page_id=job.page_id,
                        psid=job.psid,
                        kind=EventKind(job.kind),
                        text=job.text,
                        mid=job.mid,
                    )
                    self._webhook_handler(job.workspace_id, event, orch_for)
                elif job.job_type == JobType.REVIEW_DELIVERY:
                    orchestrator = orch_for(job.workspace_id)
                    self._review_handler(job.workspace_id, job.conversation_id, orchestrator)
                else:
                    raise ValueError(f"Unsupported Messenger job type: {job.job_type}")
            except Exception as exc:  # retry or dead-letter without crashing worker thread
                exec_duration_ms = round((time.perf_counter() - started) * 1000.0, 1)
                with self._state_lock:
                    self._failed_count += 1
                logger.exception(
                    "Messenger queue job failed (type=%s workspace=%s conversation=%s entry_id=%s attempt=%d "
                    "queue_wait_ms=%s exec_duration_ms=%.1f)",
                    job.job_type,
                    job.workspace_id,
                    job.conversation_id,
                    work.entry_id,
                    attempt,
                    queue_wait_ms,
                    exec_duration_ms,
                    extra={
                        "job_type": str(job.job_type),
                        "entry_id": work.entry_id,
                        "attempt": attempt,
                        "queue_wait_ms": queue_wait_ms,
                        "exec_duration_ms": exec_duration_ms,
                    },
                )
                if work.entry_id is not None:
                    self._handle_valkey_failure(work, exc)
                return

            exec_duration_ms = round((time.perf_counter() - started) * 1000.0, 1)
            with self._state_lock:
                self._succeeded_count += 1
            if work.entry_id is not None:
                self._ack(work.entry_id)
            logger.info(
                "Messenger queue job completed (type=%s workspace=%s conversation=%s entry_id=%s attempt=%d "
                "queue_wait_ms=%s exec_duration_ms=%.1f)",
                job.job_type,
                job.workspace_id,
                job.conversation_id,
                work.entry_id,
                attempt,
                queue_wait_ms,
                exec_duration_ms,
                extra={
                    "job_type": str(job.job_type),
                    "entry_id": work.entry_id,
                    "attempt": attempt,
                    "queue_wait_ms": queue_wait_ms,
                    "exec_duration_ms": exec_duration_ms,
                },
            )

    # ------------------------------------------------------------------ Valkey consumer loop & recovery
    def _consume_loop(self) -> None:
        reclaim_interval = max(0.2, min(5.0, (self._claim_idle_ms / 1000.0) / 2.0))
        next_reclaim_at = 0.0

        try:
            self._recover_own_pending()
            self._reclaim_idle_entries()
            next_reclaim_at = time.monotonic() + reclaim_interval
        except Exception as exc:
            logger.warning("Initial Valkey pending recovery failed: %s", exc, exc_info=True)

        while not self._stop_event.is_set():
            if self._pending_count >= self._worker_concurrency * 4:
                self._stop_event.wait(0.02)
                continue

            now = time.monotonic()
            if now >= next_reclaim_at:
                try:
                    self._reclaim_idle_entries()
                except Exception as exc:
                    logger.warning("Periodic Valkey pending reclaim failed: %s", exc, exc_info=True)
                next_reclaim_at = time.monotonic() + reclaim_interval

            client = self._consumer_client
            if client is None:
                break
            try:
                response = client.xreadgroup(
                    self._group_name,
                    self._consumer_name,
                    {self._stream_key: ">"},
                    count=max(1, self._worker_concurrency * 2),
                    block=self._block_ms,
                )
            except Exception as exc:
                if self._stop_event.is_set():
                    break
                if "NOGROUP" in str(exc):
                    try:
                        self._ensure_consumer_group(client)
                    except Exception as group_exc:
                        logger.warning("Failed to recreate Valkey consumer group: %s", group_exc, exc_info=True)
                else:
                    logger.warning("Valkey XREADGROUP failed: %s", exc, exc_info=True)
                self._stop_event.wait(0.2)
                continue

            if not response:
                continue
            for _stream_name, entries in response:
                for entry_id, raw_fields in entries:
                    self._dispatch_valkey_entry(decode_valkey_str(entry_id), raw_fields, delivery_count=1)

    def _recover_own_pending(self) -> None:
        client = self._command_client
        if client is None:
            return
        batch_size = max(1, self._worker_concurrency * 2)
        start_id = "0"
        while not self._stop_event.is_set():
            response = client.xreadgroup(
                self._group_name,
                self._consumer_name,
                {self._stream_key: start_id},
                count=batch_size,
            )
            batch: list[tuple[str, Any]] = []
            for _stream_name, entries in response or ():
                for entry_id, raw_fields in entries:
                    batch.append((decode_valkey_str(entry_id), raw_fields))
            if not batch:
                break
            delivery_counts = self._delivery_counts_for([entry_id for entry_id, _ in batch])
            for decoded_id, raw_fields in batch:
                self._dispatch_valkey_entry(
                    decoded_id,
                    raw_fields,
                    delivery_count=delivery_counts.get(decoded_id, 1),
                )
            if len(batch) < batch_size:
                break
            start_id = batch[-1][0]

    def _reclaim_idle_entries(self) -> None:
        client = self._command_client
        if client is None or self._stop_event.is_set():
            return
        batch_size = max(1, self._worker_concurrency * 2)
        start_id = "0-0"
        if hasattr(client, "xautoclaim"):
            while not self._stop_event.is_set():
                result = client.xautoclaim(
                    self._stream_key,
                    self._group_name,
                    self._consumer_name,
                    min_idle_time=self._claim_idle_ms,
                    start_id=start_id,
                    count=batch_size,
                )
                if not result or len(result) < 2:
                    break
                next_id = decode_valkey_str(result[0])
                claimed = result[1] or []
                batch = [(decode_valkey_str(entry_id), raw_fields) for entry_id, raw_fields in claimed]
                if batch:
                    delivery_counts = self._delivery_counts_for([entry_id for entry_id, _ in batch])
                    for decoded_id, raw_fields in batch:
                        self._dispatch_valkey_entry(
                            decoded_id,
                            raw_fields,
                            delivery_count=delivery_counts.get(decoded_id, 1),
                        )
                if not claimed or next_id == "0-0":
                    break
                start_id = next_id
            return

        if hasattr(client, "xpending_range") and hasattr(client, "xclaim"):
            pending = client.xpending_range(
                self._stream_key,
                self._group_name,
                min="-",
                max="+",
                count=batch_size,
            )
            idle_ids: list[str] = []
            counts: dict[str, int] = {}
            for item in pending or ():
                idle_ms = int(item.get("time_since_delivered", 0))
                if idle_ms >= self._claim_idle_ms:
                    eid = decode_valkey_str(item["message_id"])
                    idle_ids.append(eid)
                    counts[eid] = max(1, int(item.get("times_delivered", 1)))
            if idle_ids:
                claimed = client.xclaim(
                    self._stream_key,
                    self._group_name,
                    self._consumer_name,
                    min_idle_time=self._claim_idle_ms,
                    message_ids=idle_ids,
                )
                for entry_id, raw_fields in claimed or ():
                    decoded_id = decode_valkey_str(entry_id)
                    self._dispatch_valkey_entry(
                        decoded_id,
                        raw_fields,
                        delivery_count=counts.get(decoded_id, 1),
                    )

    def _delivery_counts_for(self, entry_ids: Sequence[str]) -> dict[str, int]:
        targets = list(dict.fromkeys(entry_ids))
        if not targets:
            return {}
        counts: dict[str, int] = dict.fromkeys(targets, 1)
        client = self._command_client
        if client is None or not hasattr(client, "xpending_range"):
            return counts

        parsed_pairs: list[tuple[tuple[int, int], str]] = []
        for eid in targets:
            parsed = _parse_stream_id(eid)
            if parsed is not None:
                parsed_pairs.append((parsed, eid))

        if len(parsed_pairs) == len(targets):
            min_id = min(parsed_pairs, key=lambda pair: pair[0])[1]
            max_parsed: tuple[int, int] | None
            max_parsed, max_id = max(parsed_pairs, key=lambda pair: pair[0])
        else:
            min_id = min(targets)
            max_id = max(targets)
            max_parsed = None

        remaining = set(targets)
        cursor = min_id
        page_size = max(len(remaining), 64)
        max_pages = 32
        try:
            for _ in range(max_pages):
                pending = client.xpending_range(
                    self._stream_key,
                    self._group_name,
                    min=cursor,
                    max=max_id,
                    count=page_size,
                )
                if not pending:
                    break
                last_seen_id: str | None = None
                for item in pending:
                    eid = decode_valkey_str(item["message_id"])
                    last_seen_id = eid
                    if eid in remaining:
                        counts[eid] = max(1, int(item.get("times_delivered", 1)))
                        remaining.discard(eid)
                if not remaining or len(pending) < page_size or last_seen_id is None:
                    break
                next_cursor = _next_stream_id(last_seen_id)
                if next_cursor is None or next_cursor == cursor:
                    break
                next_parsed = _parse_stream_id(next_cursor)
                if max_parsed is not None and next_parsed is not None and next_parsed > max_parsed:
                    break
                cursor = next_cursor
        except Exception as exc:
            logger.warning(
                "Failed to inspect Valkey XPENDING for %d entries: %s",
                len(targets),
                exc,
                exc_info=True,
            )
        return counts

    def _dispatch_valkey_entry(self, entry_id: str, raw_fields: Any, *, delivery_count: int) -> None:
        if not isinstance(raw_fields, dict):
            self._dead_letter_raw(entry_id, {}, ValueError("Malformed Valkey stream entry"), delivery_count)
            self._ack(entry_id)
            return
        try:
            job = MessengerJob.from_stream_fields(raw_fields)
        except Exception as exc:  # dead-letter poison payloads immediately
            logger.warning(
                "Malformed Messenger job in Valkey entry %s; routing to DLQ: %s",
                entry_id,
                exc,
                exc_info=True,
            )
            self._dead_letter_raw(entry_id, raw_fields, exc, delivery_count)
            self._ack(entry_id)
            return
        self._submit_local(
            _QueuedWork(
                job=job,
                entry_id=entry_id,
                delivery_count=max(delivery_count, job.attempt),
            ),
            enforce_bound=False,
        )

    def _handle_valkey_failure(self, work: _QueuedWork, exc: Exception) -> None:
        assert work.entry_id is not None
        attempts = max(work.delivery_count, work.job.attempt)
        if attempts >= self._max_retries:
            self._dead_letter_raw(work.entry_id, work.job.to_stream_fields(), exc, attempts)
            self._ack(work.entry_id)
            return

        client = self._command_client
        if client is None:
            return
        retried = replace(work.job, attempt=attempts + 1)
        try:
            pipe = client.pipeline()
            pipe.xadd(self._stream_key, retried.to_stream_fields())
            pipe.xack(self._stream_key, self._group_name, work.entry_id)
            pipe.execute()
            with self._state_lock:
                self._retried_count += 1
        except Exception as retry_exc:  # leave unacked for pending recovery if re-enqueue fails
            logger.warning(
                "Failed to re-enqueue Messenger job %s (attempt %d/%d): %s",
                work.entry_id,
                attempts,
                self._max_retries,
                retry_exc,
                exc_info=True,
            )

    def _dead_letter_raw(
        self,
        entry_id: str,
        raw_fields: dict[Any, Any],
        exc: Exception,
        attempts: int,
    ) -> None:
        client = self._command_client
        if client is None:
            return
        raw_dlq_fields: dict[str, str] = {
            decode_valkey_str(k): decode_valkey_str(v)
            for k, v in raw_fields.items()
            if "token" not in decode_valkey_str(k).lower() and "secret" not in decode_valkey_str(k).lower()
        }
        workspace_id = raw_dlq_fields.get("workspace_id") or None
        raw_dlq_fields["original_entry_id"] = entry_id
        raw_dlq_fields["error_type"] = type(exc).__name__
        raw_dlq_fields["error_detail"] = str(mask_for_dlq(str(exc), workspace_id=workspace_id))[:300]
        raw_dlq_fields["attempts"] = str(attempts)
        raw_dlq_fields["failed_at"] = _now_iso()
        dlq_fields: dict[str, str] = mask_for_dlq(raw_dlq_fields, workspace_id=workspace_id)
        try:
            client.xadd(self._dlq_stream_key, dlq_fields)
            with self._state_lock:
                self._dead_lettered_count += 1
            logger.warning(
                "Dead-lettered Messenger job %s to %s after %d attempt(s) (%s)",
                entry_id,
                self._dlq_stream_key,
                attempts,
                type(exc).__name__,
            )
        except Exception as dlq_exc:
            logger.warning("Failed to write Messenger job %s to DLQ: %s", entry_id, dlq_exc, exc_info=True)

    def _ack(self, entry_id: str) -> None:
        client = self._command_client
        if client is None:
            return
        try:
            client.xack(self._stream_key, self._group_name, entry_id)
        except Exception as exc:
            logger.warning("Failed to XACK Messenger entry %s: %s", entry_id, exc, exc_info=True)


# ------------------------------------------------------------------ process-level singleton
_queue_lock = threading.Lock()
_queue_instance: MessengerJobQueue | None = None


def get_messenger_queue() -> MessengerJobQueue:
    """Return the process-level MessengerJobQueue singleton (may not be started yet)."""
    global _queue_instance
    with _queue_lock:
        if _queue_instance is None:
            _queue_instance = MessengerJobQueue.from_settings()
        return _queue_instance


async def start_messenger_queue() -> MessengerJobQueue:
    """Create (or rebuild) and start the process-level MessengerJobQueue in FastAPI lifespan."""
    global _queue_instance
    with _queue_lock:
        if _queue_instance is None or not _queue_instance.is_running:
            _queue_instance = MessengerJobQueue.from_settings()
        queue = _queue_instance
    await queue.start()
    return queue


async def stop_messenger_queue(timeout: float | None = None) -> None:
    """Gracefully drain and stop the process-level MessengerJobQueue."""
    global _queue_instance
    with _queue_lock:
        queue = _queue_instance
        _queue_instance = None
    if queue is not None:
        await queue.stop(timeout=timeout)


def set_messenger_queue(queue: MessengerJobQueue | None) -> None:
    """Replace the process-level MessengerJobQueue (primarily for tests)."""
    global _queue_instance
    with _queue_lock:
        _queue_instance = queue
