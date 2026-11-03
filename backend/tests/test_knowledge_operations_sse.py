"""Unit tests for Single-Operation SSE Stream auto-closure."""

import asyncio
import json
from datetime import UTC, datetime

import pytest

from services.knowledge.operations import (
    OperationNotFoundError,
    OperationsRegistry,
    stream_operation_events,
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
    doc_state: DocumentState | None = None,
    version: int | None = None,
    error: ErrorInfo | None = None,
    failed_stage: OperationStage | None = None,
) -> OperationEvent:
    seq_list = STAGE_SEQUENCES[kind]
    stage_idx = seq_list.index(stage) if stage in seq_list else 0
    return OperationEvent(
        op_id=op_id,
        kind=kind,
        workspace_id="ws-sse",
        doc_id="sse.md",
        seq=seq,
        at=datetime.now(UTC),
        status=status,
        stage=stage,
        stage_index=stage_idx,
        stage_count=len(seq_list),
        doc_state=doc_state,
        version=version,
        error=error,
        failed_stage=failed_stage,
    )


@pytest.mark.asyncio
async def test_stream_operation_events_emits_and_auto_closes_on_terminal():
    """Verify single-operation SSE stream emits queued/running events and auto-closes on SUCCEEDED."""
    registry = OperationsRegistry()
    handle = registry.register(
        kind=OperationKind.INGEST,
        workspace_id="ws-sse",
        doc_id="sse.md",
    )
    op_id = handle.op_id

    received_messages: list[str] = []

    async def consume_stream():
        async for chunk in stream_operation_events(registry, op_id):
            received_messages.append(chunk)

    stream_task = asyncio.create_task(consume_stream())

    # Let consumer register and receive initial replay
    await asyncio.sleep(0.01)

    # Record intermediate running stages
    registry.record(make_event(op_id, OperationKind.INGEST, OperationStage.PARSED, seq=1))
    registry.record(make_event(op_id, OperationKind.INGEST, OperationStage.STORED, seq=2))
    await asyncio.sleep(0.01)

    # Record terminal SUCCEEDED
    registry.record(
        make_event(
            op_id,
            OperationKind.INGEST,
            OperationStage.ACTIVE,
            status=OperationStatus.SUCCEEDED,
            seq=3,
            doc_state=DocumentState.ACTIVE,
            version=1,
        )
    )

    # Stream task should finish automatically without hanging
    await asyncio.wait_for(stream_task, timeout=1.0)

    assert len(received_messages) == 4  # QUEUED (replay) + PARSED + STORED + SUCCEEDED
    parsed_payloads = []
    for msg in received_messages:
        assert msg.startswith("data: ")
        assert msg.endswith("\n\n")
        data_json = msg[len("data: ") : -2]
        payload = json.loads(data_json)
        parsed_payloads.append(payload)

    assert parsed_payloads[0]["status"] == "QUEUED"
    assert parsed_payloads[1]["stage"] == "PARSED"
    assert parsed_payloads[2]["stage"] == "STORED"
    assert parsed_payloads[3]["status"] == "SUCCEEDED"
    assert parsed_payloads[3]["stage"] == "ACTIVE"


@pytest.mark.asyncio
async def test_stream_operation_events_immediate_close_if_already_terminal():
    """Verify that subscribing to an already-terminal operation emits the terminal event and closes immediately."""
    registry = OperationsRegistry()
    handle = registry.register(
        kind=OperationKind.RETRACT,
        workspace_id="ws-sse",
        doc_id="sse.md",
    )
    op_id = handle.op_id

    # Record terminal event immediately
    registry.record(
        make_event(
            op_id,
            OperationKind.RETRACT,
            OperationStage.RETRACTED,
            status=OperationStatus.SUCCEEDED,
            seq=1,
            doc_state=DocumentState.RETRACTED,
        )
    )

    received_messages: list[str] = []
    async for chunk in stream_operation_events(registry, op_id):
        received_messages.append(chunk)

    assert len(received_messages) == 1
    assert "SUCCEEDED" in received_messages[0]
    assert "RETRACTED" in received_messages[0]


@pytest.mark.asyncio
async def test_stream_operation_events_unknown_op_raises_error():
    """Subscribing to stream for non-existent operation raises OperationNotFoundError."""
    registry = OperationsRegistry()
    with pytest.raises(OperationNotFoundError):
        async for _ in stream_operation_events(registry, "non-existent-op"):
            pass
