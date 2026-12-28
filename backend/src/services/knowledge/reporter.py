"""Thread-safe event reporter and protocols for knowledge operations."""

import asyncio
import logging
import threading
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Protocol, runtime_checkable

from services.knowledge.schemas import (
    STAGE_SEQUENCES,
    DocumentState,
    ErrorInfo,
    IndexDocumentEntry,
    OperationEvent,
    OperationKind,
    OperationStage,
    OperationStatus,
)

logger = logging.getLogger(__name__)

__all__ = [
    "STAGE_SEQUENCES",
    "ErrorInfo",
    "OperationEvent",
    "OperationKind",
    "OperationStage",
    "OperationStatus",
    "Reporter",
    "ThreadSafeReporter",
]


@runtime_checkable
class Reporter(Protocol):
    """Public seam for reporting operation stage transitions and progress."""

    def report(
        self,
        stage: OperationStage,
        *,
        progress: tuple[int, int] | None = None,
        doc_state: DocumentState | None = None,
        version: int | None = None,
        document_entry: IndexDocumentEntry | None = None,
    ) -> None:
        """Report a stage progression update from a worker thread.

        Args:
            stage: Current pipeline stage reached.
            progress: Optional tuple of (current, total) progress units.
            doc_state: Optional resulting DocumentState.
            version: Optional revision number if document was stored.
            document_entry: Optional IndexDocumentEntry snapshot for incremental client updates.
        """
        ...

    def report_terminal(
        self,
        status: OperationStatus,
        *,
        stage: OperationStage | None = None,
        progress: tuple[int, int] | None = None,
        failed_stage: OperationStage | None = None,
        error: ErrorInfo | None = None,
        doc_state: DocumentState | None = None,
        version: int | None = None,
        document_entry: IndexDocumentEntry | None = None,
    ) -> None:
        """Report a terminal status and progression event from a worker thread.

        Args:
            status: Terminal OperationStatus reached.
            stage: Final OperationStage reached, defaulting to the current active stage.
            progress: Optional tuple of (current, total) progress units.
            failed_stage: The stage at which failure occurred, if failed.
            error: ErrorInfo domain error detail if failed.
            doc_state: Resulting DocumentState if modified.
            version: Revision number if stored.
            document_entry: Optional IndexDocumentEntry snapshot for incremental client updates.
        """
        ...


class ThreadSafeReporter:
    """Thread-safe implementation of Reporter bridging worker threads to asyncio."""

    def __init__(
        self,
        op_id: str,
        kind: OperationKind,
        workspace_id: str,
        doc_id: str,
        loop: asyncio.AbstractEventLoop,
        on_event: Callable[[OperationEvent], None],
        parent_id: str | None = None,
    ) -> None:
        """Initialize thread-safe reporter bridging worker threads to asyncio.

        Args:
            op_id: Unique operation identifier.
            kind: Pipeline operation kind.
            workspace_id: Target workspace identifier.
            doc_id: Target document identifier.
            loop: Target asyncio event loop where callbacks must run.
            on_event: Callback invoked on the event loop for each event.
            parent_id: Optional parent operation identifier.
        """
        self.op_id = op_id
        self.kind = kind
        self.workspace_id = workspace_id
        self.doc_id = doc_id
        self.loop = loop
        self.on_event = on_event
        self.parent_id = parent_id

        self._stages = STAGE_SEQUENCES.get(
            kind,
            [OperationStage.ACCEPTED, OperationStage.ACTIVE],
        )
        self._seq = 0
        self._current_stage = self._stages[0]
        self._lock = threading.Lock()

    def _next_seq(self) -> int:
        """Return the next monotonic event sequence number.

        Returns:
            Incremented sequence number unique to this reporter.
        """
        with self._lock:
            self._seq += 1
            return self._seq

    def _compute_stage_indices(self, stage: OperationStage) -> tuple[int, int]:
        """Resolve the zero-based stage position and total stage count.

        Args:
            stage: Stage to locate within the operation's stage sequence.

        Returns:
            Tuple of (stage index, stage count), defaulting the index to 0
            when the stage is not part of the sequence.
        """
        count = len(self._stages)
        try:
            index = self._stages.index(stage)
        except ValueError:
            index = 0
        return index, count

    def _safe_dispatch(self, event: OperationEvent) -> None:
        """Invoke the event callback while swallowing and logging callback failures.

        Args:
            event: Event to hand to the registered callback.
        """
        try:
            self.on_event(event)
        except Exception:
            logger.warning(
                "Swallowed unhandled exception in on_event callback for op %s",
                self.op_id,
                exc_info=True,
            )

    def _create_event(
        self,
        status: OperationStatus,
        stage: OperationStage,
        *,
        progress: tuple[int, int] | None = None,
        failed_stage: OperationStage | None = None,
        error: ErrorInfo | None = None,
        doc_state: DocumentState | None = None,
        version: int | None = None,
        document_entry: IndexDocumentEntry | None = None,
    ) -> OperationEvent:
        """Build a fully populated operation event with the next sequence number.

        Args:
            status: OperationStatus carried by the event.
            stage: Stage the operation has reached.
            progress: Optional tuple of (current, total) progress units.
            failed_stage: The stage at which failure occurred, if failed.
            error: ErrorInfo domain error detail if failed.
            doc_state: Resulting DocumentState if modified.
            version: Revision number if stored.
            document_entry: Optional IndexDocumentEntry snapshot for incremental client updates.

        Returns:
            Immutable OperationEvent ready for dispatch.
        """
        seq = self._next_seq()
        stage_index, stage_count = self._compute_stage_indices(stage)
        return OperationEvent(
            op_id=self.op_id,
            parent_id=self.parent_id,
            kind=self.kind,
            workspace_id=self.workspace_id,
            doc_id=self.doc_id,
            seq=seq,
            at=datetime.now(UTC),
            status=status,
            stage=stage,
            stage_index=stage_index,
            stage_count=stage_count,
            progress=progress,
            failed_stage=failed_stage,
            error=error,
            doc_state=doc_state,
            version=version,
            document_entry=document_entry,
        )

    def _dispatch_event(self, event: OperationEvent) -> None:
        """Schedule the event on the target loop unless that loop is closed.

        Args:
            event: Event to deliver through the loop callback bridge.
        """
        if self.loop.is_closed():
            logger.debug(
                "Dropped operation event for op %s (status=%s, stage=%s): event loop is closed",
                event.op_id,
                event.status,
                event.stage,
            )
            return
        try:
            self.loop.call_soon_threadsafe(self._safe_dispatch, event)
        except RuntimeError:
            logger.debug(
                "Dropped operation event for op %s (status=%s, stage=%s): event loop closed concurrently",
                event.op_id,
                event.status,
                event.stage,
            )

    def report(
        self,
        stage: OperationStage,
        *,
        progress: tuple[int, int] | None = None,
        doc_state: DocumentState | None = None,
        version: int | None = None,
        document_entry: IndexDocumentEntry | None = None,
    ) -> None:
        """Construct and schedule an OperationEvent on the event loop.

        Args:
            stage: Current pipeline stage reached.
            progress: Optional tuple of (current, total) progress units.
            doc_state: Optional resulting DocumentState.
            version: Optional revision number if document was stored.
            document_entry: Optional IndexDocumentEntry snapshot for incremental client updates.
        """
        self._current_stage = stage
        event = self._create_event(
            status=OperationStatus.RUNNING,
            stage=stage,
            progress=progress,
            doc_state=doc_state,
            version=version,
            document_entry=document_entry,
        )
        self._dispatch_event(event)

    def report_terminal(
        self,
        status: OperationStatus,
        *,
        stage: OperationStage | None = None,
        progress: tuple[int, int] | None = None,
        failed_stage: OperationStage | None = None,
        error: ErrorInfo | None = None,
        doc_state: DocumentState | None = None,
        version: int | None = None,
        document_entry: IndexDocumentEntry | None = None,
    ) -> None:
        """Construct and schedule a terminal OperationEvent on the event loop.

        Args:
            status: Terminal OperationStatus reached.
            stage: Final OperationStage reached, defaulting to the current active stage.
            progress: Optional tuple of (current, total) progress units.
            failed_stage: The stage at which failure occurred, if failed.
            error: ErrorInfo domain error detail if failed.
            doc_state: Resulting DocumentState if modified.
            version: Revision number if stored.
            document_entry: Optional IndexDocumentEntry snapshot for incremental client updates.
        """
        active_stage = stage or self._current_stage
        event = self._create_event(
            status=status,
            stage=active_stage,
            progress=progress,
            failed_stage=failed_stage,
            error=error,
            doc_state=doc_state,
            version=version,
            document_entry=document_entry,
        )
        self._dispatch_event(event)
