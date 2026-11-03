"""Thread-safe event reporter and protocols for knowledge operations."""

import asyncio
import logging
import threading
from datetime import UTC, datetime
from typing import Callable, Protocol, runtime_checkable

from services.knowledge.schemas import (
    STAGE_SEQUENCES,
    DocumentState,
    ErrorInfo,
    OperationEvent,
    OperationHandle,
    OperationKind,
    OperationStage,
    OperationStatus,
)

logger = logging.getLogger(__name__)

__all__ = [
    "STAGE_SEQUENCES",
    "ErrorInfo",
    "OperationEvent",
    "OperationHandle",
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
    ) -> None:
        """Report a stage progression update from a worker thread."""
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
        with self._lock:
            self._seq += 1
            return self._seq

    def _compute_stage_indices(self, stage: OperationStage) -> tuple[int, int]:
        count = len(self._stages)
        try:
            index = self._stages.index(stage)
        except ValueError:
            index = 0
        return index, count

    def _safe_dispatch(self, event: OperationEvent) -> None:
        try:
            self.on_event(event)
        except Exception:
            logger.exception("Swallowed unhandled exception in on_event callback for op %s", self.op_id)

    def report(
        self,
        stage: OperationStage,
        *,
        progress: tuple[int, int] | None = None,
        doc_state: DocumentState | None = None,
        version: int | None = None,
    ) -> None:
        """Construct and schedule an OperationEvent on the event loop."""
        self._current_stage = stage
        seq = self._next_seq()
        stage_index, stage_count = self._compute_stage_indices(stage)

        event = OperationEvent(
            op_id=self.op_id,
            parent_id=self.parent_id,
            kind=self.kind,
            workspace_id=self.workspace_id,
            doc_id=self.doc_id,
            seq=seq,
            at=datetime.now(UTC),
            status=OperationStatus.RUNNING,
            stage=stage,
            stage_index=stage_index,
            stage_count=stage_count,
            progress=progress,
            doc_state=doc_state,
            version=version,
        )

        if not self.loop.is_closed():
            self.loop.call_soon_threadsafe(self._safe_dispatch, event)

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
    ) -> None:
        """Construct and schedule a terminal OperationEvent on the event loop."""
        active_stage = stage or self._current_stage
        seq = self._next_seq()
        stage_index, stage_count = self._compute_stage_indices(active_stage)

        event = OperationEvent(
            op_id=self.op_id,
            parent_id=self.parent_id,
            kind=self.kind,
            workspace_id=self.workspace_id,
            doc_id=self.doc_id,
            seq=seq,
            at=datetime.now(UTC),
            status=status,
            stage=active_stage,
            stage_index=stage_index,
            stage_count=stage_count,
            progress=progress,
            failed_stage=failed_stage,
            error=error,
            doc_state=doc_state,
            version=version,
        )

        if not self.loop.is_closed():
            self.loop.call_soon_threadsafe(self._safe_dispatch, event)
