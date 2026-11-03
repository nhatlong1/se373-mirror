"""Unit tests for Operations in-memory registry and stage progression state machine."""

from datetime import UTC, datetime

import pytest

from services.knowledge.operations import (
    InvalidStageTransitionError,
    OperationNotFoundError,
    OperationsRegistry,
)
from services.knowledge.schemas import (
    STAGE_SEQUENCES,
    DocumentState,
    ErrorInfo,
    OperationEvent,
    OperationKind,
    OperationStage,
    OperationStatus,
)


def make_event(
    op_id: str,
    kind: OperationKind,
    stage: OperationStage,
    status: OperationStatus = OperationStatus.RUNNING,
    seq: int = 1,
    progress: tuple[int, int] | None = None,
    failed_stage: OperationStage | None = None,
    error: ErrorInfo | None = None,
    doc_state: DocumentState | None = None,
    version: int | None = None,
) -> OperationEvent:
    seq_list = STAGE_SEQUENCES[kind]
    stage_idx = seq_list.index(stage) if stage in seq_list else 0
    return OperationEvent(
        op_id=op_id,
        kind=kind,
        workspace_id="ws-test",
        doc_id="docs/test.md",
        seq=seq,
        at=datetime.now(UTC),
        status=status,
        stage=stage,
        stage_index=stage_idx,
        stage_count=len(seq_list),
        progress=progress,
        failed_stage=failed_stage,
        error=error,
        doc_state=doc_state,
        version=version,
    )


def test_operation_registration_and_retrieval():
    """Operations can be registered and retrieved by op_id."""
    registry = OperationsRegistry()
    handle = registry.register(
        kind=OperationKind.INGEST,
        workspace_id="ws-1",
        doc_id="folder/doc.md",
    )

    assert handle.op_id
    assert handle.kind == OperationKind.INGEST
    assert handle.workspace_id == "ws-1"
    assert handle.doc_id == "folder/doc.md"
    assert handle.status == OperationStatus.QUEUED

    snapshot = registry.get(handle.op_id)
    assert snapshot is not None
    assert snapshot.op_id == handle.op_id
    assert snapshot.status == OperationStatus.QUEUED
    assert snapshot.stage == OperationStage.ACCEPTED
    assert snapshot.seq == 0


def test_ingest_stage_progression_valid():
    """Ingest progresses cleanly through ACCEPTED -> PARSED -> EMBEDDED -> STORED -> ACTIVE -> SUCCEEDED."""
    registry = OperationsRegistry()
    handle = registry.register(
        kind=OperationKind.INGEST,
        workspace_id="ws-1",
        doc_id="doc.md",
    )
    op_id = handle.op_id

    # Running stages
    stages = [
        OperationStage.ACCEPTED,
        OperationStage.PARSED,
        OperationStage.EMBEDDED,
        OperationStage.STORED,
        OperationStage.ACTIVE,
    ]
    for i, stage in enumerate(stages, start=1):
        registry.record(make_event(op_id, OperationKind.INGEST, stage, seq=i))
        current = registry.get(op_id)
        assert current is not None
        assert current.stage == stage
        assert current.status == OperationStatus.RUNNING

    # Terminal SUCCEEDED
    registry.record(
        make_event(
            op_id,
            OperationKind.INGEST,
            OperationStage.ACTIVE,
            status=OperationStatus.SUCCEEDED,
            seq=6,
            doc_state=DocumentState.ACTIVE,
            version=1,
        )
    )
    terminal = registry.get(op_id)
    assert terminal is not None
    assert terminal.status == OperationStatus.SUCCEEDED
    assert terminal.stage == OperationStage.ACTIVE
    assert terminal.doc_state == DocumentState.ACTIVE


def test_retract_stage_progression_valid():
    """Retract progresses ACCEPTED -> RETRACTED -> SUCCEEDED."""
    registry = OperationsRegistry()
    handle = registry.register(
        kind=OperationKind.RETRACT,
        workspace_id="ws-1",
        doc_id="doc.md",
    )
    op_id = handle.op_id

    registry.record(
        make_event(op_id, OperationKind.RETRACT, OperationStage.RETRACTED, seq=1)
    )
    registry.record(
        make_event(
            op_id,
            OperationKind.RETRACT,
            OperationStage.RETRACTED,
            status=OperationStatus.SUCCEEDED,
            seq=2,
            doc_state=DocumentState.RETRACTED,
        )
    )

    current = registry.get(op_id)
    assert current is not None
    assert current.status == OperationStatus.SUCCEEDED
    assert current.stage == OperationStage.RETRACTED


def test_delete_stage_progression_valid():
    """Delete progresses ACCEPTED -> DELETED -> SUCCEEDED."""
    registry = OperationsRegistry()
    handle = registry.register(
        kind=OperationKind.DELETE,
        workspace_id="ws-1",
        doc_id="doc.md",
    )
    op_id = handle.op_id

    registry.record(
        make_event(op_id, OperationKind.DELETE, OperationStage.DELETED, seq=1)
    )
    registry.record(
        make_event(
            op_id,
            OperationKind.DELETE,
            OperationStage.DELETED,
            status=OperationStatus.SUCCEEDED,
            seq=2,
            doc_state=DocumentState.DELETED,
        )
    )

    current = registry.get(op_id)
    assert current is not None
    assert current.status == OperationStatus.SUCCEEDED
    assert current.stage == OperationStage.DELETED


def test_invalid_stage_transition_rejection():
    """Registry rejects stages outside sequence or backward transitions."""
    registry = OperationsRegistry()
    handle = registry.register(
        kind=OperationKind.INGEST,
        workspace_id="ws-1",
        doc_id="doc.md",
    )
    op_id = handle.op_id

    # 1. Reject stage not in kind sequence (RETRACTED not in INGEST)
    with pytest.raises(InvalidStageTransitionError, match="Stage RETRACTED is not valid"):
        registry.record(
            make_event(op_id, OperationKind.INGEST, OperationStage.RETRACTED, seq=1)
        )

    # Progress to STORED
    registry.record(
        make_event(op_id, OperationKind.INGEST, OperationStage.STORED, seq=2)
    )

    # 2. Reject backward transition from STORED to PARSED
    with pytest.raises(InvalidStageTransitionError, match="Backward stage transition"):
        registry.record(
            make_event(op_id, OperationKind.INGEST, OperationStage.PARSED, seq=3)
        )


def test_failure_transition_allowed_from_any_stage():
    """A failure can terminate the operation from any in-flight stage."""
    registry = OperationsRegistry()
    handle = registry.register(
        kind=OperationKind.INGEST,
        workspace_id="ws-1",
        doc_id="doc.md",
    )
    op_id = handle.op_id

    registry.record(
        make_event(op_id, OperationKind.INGEST, OperationStage.PARSED, seq=1)
    )

    # Fail during embedding
    err = ErrorInfo(code="EMBED_REJECTED", message="Quota exceeded")
    registry.record(
        make_event(
            op_id,
            OperationKind.INGEST,
            OperationStage.PARSED,
            status=OperationStatus.FAILED,
            failed_stage=OperationStage.EMBEDDED,
            error=err,
            seq=2,
        )
    )

    current = registry.get(op_id)
    assert current is not None
    assert current.status == OperationStatus.FAILED
    assert current.failed_stage == OperationStage.EMBEDDED
    assert current.error == err


def test_exactly_one_terminal_event_guarantee():
    """Once an operation reaches a terminal state, subsequent updates are ignored."""
    registry = OperationsRegistry()
    handle = registry.register(
        kind=OperationKind.INGEST,
        workspace_id="ws-1",
        doc_id="doc.md",
    )
    op_id = handle.op_id

    # Terminal SUCCEEDED
    registry.record(
        make_event(
            op_id,
            OperationKind.INGEST,
            OperationStage.ACTIVE,
            status=OperationStatus.SUCCEEDED,
            seq=1,
            doc_state=DocumentState.ACTIVE,
            version=1,
        )
    )

    # Subsequent record attempt after terminal should be ignored
    ignored_event = make_event(
        op_id,
        OperationKind.INGEST,
        OperationStage.ACTIVE,
        status=OperationStatus.FAILED,
        seq=2,
    )
    registry.record(ignored_event)

    snapshot = registry.get(op_id)
    assert snapshot is not None
    assert snapshot.status == OperationStatus.SUCCEEDED
    assert snapshot.seq == 1


def test_unknown_operation_raises_error():
    """Recording against non-existent operation raises OperationNotFoundError."""
    registry = OperationsRegistry()
    event = make_event("non-existent-op", OperationKind.INGEST, OperationStage.PARSED)
    with pytest.raises(OperationNotFoundError):
        registry.record(event)


def test_is_terminal_queries():
    """is_terminal correctly reflects whether an operation is terminal or missing."""
    registry = OperationsRegistry()
    assert not registry.is_terminal("non-existent")

    handle = registry.register(
        kind=OperationKind.INGEST,
        workspace_id="ws-1",
        doc_id="doc.md",
    )
    assert not registry.is_terminal(handle.op_id)

    registry.record(
        make_event(
            handle.op_id,
            OperationKind.INGEST,
            OperationStage.ACTIVE,
            status=OperationStatus.SUCCEEDED,
            seq=1,
        )
    )
    assert registry.is_terminal(handle.op_id)


def test_list_operations_and_workspace_filtering():
    """list_operations returns all operations or filters by workspace_id."""
    registry = OperationsRegistry()
    h1 = registry.register(kind=OperationKind.INGEST, workspace_id="ws-A", doc_id="1.md")
    h2 = registry.register(kind=OperationKind.INGEST, workspace_id="ws-B", doc_id="2.md")

    all_ops = registry.list_operations()
    assert len(all_ops) == 2

    ws_a_ops = registry.list_operations(workspace_id="ws-A")
    assert len(ws_a_ops) == 1
    assert ws_a_ops[0].op_id == h1.op_id

    ws_b_ops = registry.list_operations(workspace_id="ws-B")
    assert len(ws_b_ops) == 1
    assert ws_b_ops[0].op_id == h2.op_id

    ws_c_ops = registry.list_operations(workspace_id="ws-C")
    assert len(ws_c_ops) == 0

