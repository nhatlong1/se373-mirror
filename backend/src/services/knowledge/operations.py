"""In-memory operations registry and static stage state machine."""

import asyncio
import logging
import threading
import time
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime
from uuid import uuid4

from services.knowledge.schemas import (
    STAGE_SEQUENCES,
    IndexDocumentEntry,
    OperationEvent,
    OperationHandle,
    OperationKind,
    OperationStage,
    OperationStatus,
)

logger = logging.getLogger(__name__)

TERMINAL_STATUSES: frozenset[OperationStatus] = frozenset(
    {
        OperationStatus.SUCCEEDED,
        OperationStatus.FAILED,
        OperationStatus.UNCHANGED,
        OperationStatus.SKIPPED,
        OperationStatus.CANCELLED,
    }
)


class OperationNotFoundError(KeyError):
    """Raised when an operation cannot be found in the registry."""


class InvalidStageTransitionError(ValueError):
    """Raised when an operation attempts an invalid or backward stage transition."""


class OperationsRegistry:
    """In-memory registry maintaining operation snapshots and stage progression validation."""

    def __init__(
        self,
        max_history: int = 1000,
        ttl_seconds: float = 3600.0,
    ) -> None:
        """Initialize operations registry with bounded retention and TTL for finished operations.

        Args:
            max_history: Maximum finished operations retained in memory before pruning.
            ttl_seconds: Time-to-live in seconds for finished operations before eviction.
        """
        self._max_history = max_history
        self._ttl_seconds = ttl_seconds
        self._operations: dict[str, OperationEvent] = {}
        self._finished_ops: dict[str, float] = {}
        self._subscribers: list[tuple[Callable[[OperationEvent], None], str | None, str | None]] = []
        self._lock = threading.Lock()

    def register(
        self,
        kind: OperationKind,
        workspace_id: str,
        doc_id: str,
        *,
        parent_id: str | None = None,
        op_id: str | None = None,
        document_entry: IndexDocumentEntry | None = None,
    ) -> OperationHandle:
        """Register a new operation in the QUEUED state.

        Args:
            kind: OperationKind describing the pipeline type.
            workspace_id: Unique identifier of the tenant workspace.
            doc_id: Normalized path or identifier of the document.
            parent_id: Optional parent operation identifier for child tasks.
            op_id: Optional predetermined operation identifier.
            document_entry: Optional IndexDocumentEntry snapshot for initial QUEUED event.

        Returns:
            OperationHandle containing initial QUEUED snapshot metadata.
        """
        assigned_op_id = op_id or f"op_{uuid4().hex[:16]}"
        now = datetime.now(UTC)

        stages = STAGE_SEQUENCES.get(
            kind,
            [OperationStage.ACCEPTED, OperationStage.ACTIVE],
        )

        initial_event = OperationEvent(
            op_id=assigned_op_id,
            parent_id=parent_id,
            kind=kind,
            workspace_id=workspace_id,
            doc_id=doc_id,
            seq=0,
            at=now,
            status=OperationStatus.QUEUED,
            stage=stages[0],
            stage_index=0,
            stage_count=len(stages),
            document_entry=document_entry,
        )

        handle = OperationHandle(
            op_id=assigned_op_id,
            parent_id=parent_id,
            kind=kind,
            workspace_id=workspace_id,
            doc_id=doc_id,
            status=OperationStatus.QUEUED,
            submitted_at=now,
        )

        with self._lock:
            self._operations[assigned_op_id] = initial_event

        self._notify(initial_event)
        return handle

    def _notify(self, event: OperationEvent) -> None:
        """Fan out an event to matching subscribers, logging callback failures.

        Args:
            event: OperationEvent delivered to every matching subscription.
        """
        callbacks: list[Callable[[OperationEvent], None]] = []
        with self._lock:
            for cb, target_op_id, target_ws_id in self._subscribers:
                if target_op_id is not None and target_op_id != event.op_id:
                    continue
                if target_ws_id is not None and target_ws_id != event.workspace_id:
                    continue
                callbacks.append(cb)

        for cb in callbacks:
            try:
                cb(event)
            except Exception:
                logger.warning(
                    "Swallowed error in subscriber callback for op %s",
                    event.op_id,
                    exc_info=True,
                )

    def get(self, op_id: str) -> OperationEvent | None:
        """Fetch the current snapshot of an operation.

        Args:
            op_id: Unique identifier of the operation to fetch.

        Returns:
            Current OperationEvent snapshot if found, or None.
        """
        with self._lock:
            return self._operations.get(op_id)

    def is_terminal(self, op_id: str) -> bool:
        """Check if an operation has reached a terminal status.

        Args:
            op_id: Unique identifier of the operation to query.

        Returns:
            True if operation exists and is in a terminal status, False otherwise.
        """
        event = self.get(op_id)
        if event is None:
            return False
        return event.status in TERMINAL_STATUSES

    def record(self, event: OperationEvent) -> None:
        """Record an operation event, validating stage progression and enforcing terminal guarantee.

        Args:
            event: OperationEvent representing the new snapshot state.

        Raises:
            OperationNotFoundError: If the operation is not registered.
            InvalidStageTransitionError: If the stage is invalid or moves backward.
        """
        with self._lock:
            current = self._operations.get(event.op_id)
            if current is None:
                raise OperationNotFoundError(f"Operation {event.op_id} does not exist.")

            # Exactly-one terminal event guarantee: ignore events after reaching terminal status
            if current.status in TERMINAL_STATUSES:
                logger.debug(
                    "Ignoring event for operation %s already in terminal status %s",
                    event.op_id,
                    current.status,
                )
                return

            valid_stages = STAGE_SEQUENCES.get(event.kind)
            if valid_stages is not None:
                if event.stage not in valid_stages:
                    raise InvalidStageTransitionError(f"Stage {event.stage} is not valid for kind {event.kind}.")

                if current.stage in valid_stages:
                    curr_idx = valid_stages.index(current.stage)
                    new_idx = valid_stages.index(event.stage)
                    if new_idx < curr_idx:
                        raise InvalidStageTransitionError(
                            f"Backward stage transition from {current.stage} to {event.stage} is disallowed."
                        )

            self._operations[event.op_id] = event

            if event.status in TERMINAL_STATUSES:
                if event.op_id not in self._finished_ops:
                    self._finished_ops[event.op_id] = time.monotonic()
                self._prune_finished()

        self._notify(event)

    def prune(self, now: float | None = None) -> int:
        """Prune finished operations exceeding max_history or older than TTL.

        Args:
            now: Optional reference timestamp in monotonic seconds for testing.

        Returns:
            Count of pruned operations.
        """
        with self._lock:
            return self._prune_finished(now)

    def _prune_finished(self, now: float | None = None) -> int:
        """Internal helper for pruning finished operations. Must hold self._lock.

        Args:
            now: Optional reference timestamp in monotonic seconds for testing.

        Returns:
            Count of pruned operations.
        """
        if now is None:
            now = time.monotonic()

        pruned_count = 0
        if self._ttl_seconds is not None:
            expired_op_ids = [
                op_id for op_id, finished_at in self._finished_ops.items() if now - finished_at > self._ttl_seconds
            ]
            for op_id in expired_op_ids:
                self._finished_ops.pop(op_id, None)
                self._operations.pop(op_id, None)
                pruned_count += 1

        while len(self._finished_ops) > self._max_history:
            oldest_op_id, _ = next(iter(self._finished_ops.items()))
            self._finished_ops.pop(oldest_op_id, None)
            self._operations.pop(oldest_op_id, None)
            pruned_count += 1

        return pruned_count

    def subscribe(
        self,
        callback: Callable[[OperationEvent], None],
        *,
        op_id: str | None = None,
        workspace_id: str | None = None,
        replay: bool = True,
    ) -> Callable[[], None]:
        """Subscribe to operation events, with optional op_id / workspace_id filtering and initial replay.

        Args:
            callback: Callable invoked with each matching OperationEvent.
            op_id: Optional operation identifier filter.
            workspace_id: Optional workspace identifier filter.
            replay: Whether to synchronously replay current snapshot(s) upon subscribing.

        Returns:
            Unsubscribe callable that deregisters the subscription.

        Raises:
            OperationNotFoundError: If op_id is specified but does not exist in registry.
        """
        with self._lock:
            if op_id is not None and op_id not in self._operations:
                raise OperationNotFoundError(f"Operation {op_id} does not exist.")

            sub_entry = (callback, op_id, workspace_id)
            self._subscribers.append(sub_entry)

            replays: list[OperationEvent] = []
            if replay:
                if op_id is not None:
                    event = self._operations.get(op_id)
                    if event is not None:
                        replays.append(event)
                elif workspace_id is not None:
                    replays.extend(ev for ev in self._operations.values() if ev.workspace_id == workspace_id)

        # Replay outside the lock
        for event in replays:
            try:
                callback(event)
            except Exception:
                logger.warning(
                    "Swallowed error in replay callback for op %s",
                    event.op_id,
                    exc_info=True,
                )

        def unsubscribe() -> None:
            """Deregister this subscription from the registry."""
            with self._lock:
                if sub_entry in self._subscribers:
                    self._subscribers.remove(sub_entry)

        return unsubscribe

    def list_operations(self, workspace_id: str | None = None) -> list[OperationEvent]:
        """List current snapshots, optionally filtered by workspace_id.

        Args:
            workspace_id: Optional workspace identifier filter.

        Returns:
            List of OperationEvent snapshots matching the criteria.
        """
        with self._lock:
            if workspace_id is None:
                return list(self._operations.values())
            return [ev for ev in self._operations.values() if ev.workspace_id == workspace_id]


class CoalescingQueue:
    """Async event queue with per-operation intermediate progress event coalescing."""

    def __init__(self) -> None:
        """Initialize an empty coalescing event queue."""
        self._events: list[OperationEvent] = []
        self._event_ready = asyncio.Event()

    def put(self, event: OperationEvent) -> None:
        """Add an event, coalescing intermediate progress events for the same operation.

        Args:
            event: OperationEvent to enqueue or coalesce into a pending event.
        """
        is_terminal = event.status in TERMINAL_STATUSES

        if not is_terminal:
            for idx, existing in enumerate(self._events):
                if (
                    existing.op_id == event.op_id
                    and existing.status not in TERMINAL_STATUSES
                    and (
                        existing.stage == event.stage or (existing.progress is not None and event.progress is not None)
                    )
                ):
                    if event.document_entry is None and existing.document_entry is not None:
                        event = event.model_copy(update={"document_entry": existing.document_entry})
                    self._events[idx] = event
                    return

        self._events.append(event)
        self._event_ready.set()

    async def get(self) -> OperationEvent:
        """Retrieve next event from the queue.

        Returns:
            Oldest queued OperationEvent, waiting until one is available.
        """
        while not self._events:
            self._event_ready.clear()
            await self._event_ready.wait()

        event = self._events.pop(0)
        if not self._events:
            self._event_ready.clear()
        return event


async def stream_operation_events(
    registry: OperationsRegistry,
    op_id: str,
) -> AsyncIterator[str]:
    """Yield SSE formatted events for a single operation until it reaches a terminal status.

    Args:
        registry: OperationsRegistry instance to observe.
        op_id: Operation identifier to stream events for.

    Yields:
        SSE formatted text chunks for every event of the operation.

    Raises:
        OperationNotFoundError: If op_id does not exist in the registry.
    """
    if registry.get(op_id) is None:
        raise OperationNotFoundError(f"Operation {op_id} does not exist.")

    loop = asyncio.get_running_loop()
    queue = CoalescingQueue()

    def on_event(event: OperationEvent) -> None:
        """Enqueue an event on the loop thread unless the loop is closed.

        Args:
            event: OperationEvent forwarded from the registry subscription.
        """
        try:
            if loop.is_closed():
                logger.debug(
                    "Dropped SSE operation event for op %s (status=%s): event loop is closed",
                    event.op_id,
                    event.status,
                )
                return
            loop.call_soon_threadsafe(queue.put, event)
        except RuntimeError:
            logger.debug(
                "Dropped SSE operation event for op %s (status=%s): event loop closed concurrently",
                event.op_id,
                event.status,
            )

    unsubscribe = registry.subscribe(on_event, op_id=op_id, replay=True)
    try:
        while True:
            event = await queue.get()
            payload = event.model_dump_json()
            yield f"data: {payload}\n\n"
            if event.status in TERMINAL_STATUSES:
                break
    finally:
        unsubscribe()


async def stream_workspace_operations(
    registry: OperationsRegistry,
    workspace_id: str,
    *,
    keepalive_interval: float = 15.0,
) -> AsyncIterator[str]:
    """Yield persistent SSE formatted events for a workspace with keep-alive pings.

    Args:
        registry: OperationsRegistry instance to observe.
        workspace_id: Workspace identifier to stream events for.
        keepalive_interval: Inactivity timeout in seconds before sending keepalive comments.

    Yields:
        SSE formatted event chunks and keepalive comments.
    """
    loop = asyncio.get_running_loop()
    queue = CoalescingQueue()

    def on_event(event: OperationEvent) -> None:
        """Enqueue an event on the loop thread unless the loop is closed.

        Args:
            event: OperationEvent forwarded from the registry subscription.
        """
        try:
            if loop.is_closed():
                logger.debug(
                    "Dropped workspace SSE event for workspace %s op %s (status=%s): event loop is closed",
                    workspace_id,
                    event.op_id,
                    event.status,
                )
                return
            loop.call_soon_threadsafe(queue.put, event)
        except RuntimeError:
            logger.debug(
                "Dropped workspace SSE event for workspace %s op %s (status=%s): event loop closed concurrently",
                workspace_id,
                event.op_id,
                event.status,
            )

    unsubscribe = registry.subscribe(
        on_event,
        workspace_id=workspace_id,
        replay=True,
    )
    try:
        while True:
            try:
                event = await asyncio.wait_for(queue.get(), timeout=keepalive_interval)
                payload = event.model_dump_json()
                yield f"data: {payload}\n\n"
            except TimeoutError:
                yield ": keepalive\n\n"
    finally:
        unsubscribe()
