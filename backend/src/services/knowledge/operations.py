"""In-memory operations registry and static stage state machine."""

import logging
import threading
from datetime import UTC, datetime
from uuid import uuid4

from services.knowledge.schemas import (
    STAGE_SEQUENCES,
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

    def __init__(self) -> None:
        self._operations: dict[str, OperationEvent] = {}
        self._lock = threading.Lock()

    def register(
        self,
        kind: OperationKind,
        workspace_id: str,
        doc_id: str,
        *,
        parent_id: str | None = None,
        op_id: str | None = None,
    ) -> OperationHandle:
        """Register a new operation in the QUEUED state."""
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

        return handle

    def get(self, op_id: str) -> OperationEvent | None:
        """Fetch the current snapshot of an operation."""
        with self._lock:
            return self._operations.get(op_id)

    def is_terminal(self, op_id: str) -> bool:
        """Check if an operation has reached a terminal status."""
        event = self.get(op_id)
        if event is None:
            return False
        return event.status in TERMINAL_STATUSES

    def record(self, event: OperationEvent) -> None:
        """Record an operation event, validating stage progression and enforcing terminal guarantee."""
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
                    raise InvalidStageTransitionError(
                        f"Stage {event.stage} is not valid for kind {event.kind}."
                    )

                if current.stage in valid_stages:
                    curr_idx = valid_stages.index(current.stage)
                    new_idx = valid_stages.index(event.stage)
                    if new_idx < curr_idx:
                        raise InvalidStageTransitionError(
                            f"Backward stage transition from {current.stage} to {event.stage} is disallowed."
                        )

            self._operations[event.op_id] = event

    def list_operations(
        self, workspace_id: str | None = None
    ) -> list[OperationEvent]:
        """List current snapshots, optionally filtered by workspace_id."""
        with self._lock:
            if workspace_id is None:
                return list(self._operations.values())
            return [
                ev
                for ev in self._operations.values()
                if ev.workspace_id == workspace_id
            ]
