"""Unit tests for Single-Operation SSE Stream auto-closure."""

import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

import pytest

from services.knowledge.operations import (
    OperationNotFoundError,
    OperationsRegistry,
    stream_operation_events,
    stream_workspace_operations,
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
    workspace_id: str = "ws-sse",
    doc_id: str = "sse.md",
) -> OperationEvent:
    seq_list = STAGE_SEQUENCES[kind]
    stage_idx = seq_list.index(stage) if stage in seq_list else 0
    return OperationEvent(
        op_id=op_id,
        kind=kind,
        workspace_id=workspace_id,
        doc_id=doc_id,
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


@pytest.mark.asyncio
async def test_stream_workspace_operations_persists_across_multiple_operations():
    """Workspace stream stays open across completed operations and filters by workspace."""
    registry = OperationsRegistry()
    ws_id = "ws-persistent"
    other_ws = "ws-other"

    h1 = registry.register(kind=OperationKind.INGEST, workspace_id=ws_id, doc_id="1.md")

    received_messages: list[str] = []

    async def consume_workspace():
        async for chunk in stream_workspace_operations(
            registry, ws_id, keepalive_interval=0.1
        ):
            received_messages.append(chunk)

    task = asyncio.create_task(consume_workspace())
    await asyncio.sleep(0.01)

    # Complete op 1
    registry.record(
        make_event(
            h1.op_id,
            OperationKind.INGEST,
            OperationStage.ACTIVE,
            status=OperationStatus.SUCCEEDED,
            seq=1,
            doc_state=DocumentState.ACTIVE,
            workspace_id=ws_id,
            doc_id="1.md",
        )
    )
    await asyncio.sleep(0.01)

    # Trigger event in OTHER workspace - should be filtered out
    h_other = registry.register(kind=OperationKind.DELETE, workspace_id=other_ws, doc_id="other.md")
    registry.record(
        OperationEvent(
            op_id=h_other.op_id,
            kind=OperationKind.DELETE,
            workspace_id=other_ws,
            doc_id="other.md",
            seq=1,
            at=datetime.now(UTC),
            status=OperationStatus.SUCCEEDED,
            stage=OperationStage.DELETED,
            stage_index=1,
            stage_count=2,
            doc_state=DocumentState.DELETED,
        )
    )
    await asyncio.sleep(0.01)

    # Now register and complete op 2 in target workspace
    h2 = registry.register(kind=OperationKind.DELETE, workspace_id=ws_id, doc_id="2.md")
    registry.record(
        OperationEvent(
            op_id=h2.op_id,
            kind=OperationKind.DELETE,
            workspace_id=ws_id,
            doc_id="2.md",
            seq=1,
            at=datetime.now(UTC),
            status=OperationStatus.SUCCEEDED,
            stage=OperationStage.DELETED,
            stage_index=1,
            stage_count=2,
            doc_state=DocumentState.DELETED,
        )
    )
    await asyncio.sleep(0.01)

    # Cancel stream consumer
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    # Verify messages
    data_messages = [m for m in received_messages if m.startswith("data: ")]
    # Initial replay of h1 (QUEUED) + h1 SUCCEEDED + h2 SUCCEEDED
    assert len(data_messages) >= 3
    # Ensure other_ws is never present
    for msg in data_messages:
        assert other_ws not in msg
        assert ws_id in msg


@pytest.mark.asyncio
async def test_stream_workspace_operations_emits_keepalive_comments():
    """Workspace stream emits SSE comment keepalive pings when idle."""
    registry = OperationsRegistry()
    ws_id = "ws-idle"

    received_messages: list[str] = []

    async def consume_workspace():
        async for chunk in stream_workspace_operations(
            registry, ws_id, keepalive_interval=0.03
        ):
            received_messages.append(chunk)
            if len([m for m in received_messages if m.startswith(":")]) >= 2:
                break

    await asyncio.wait_for(consume_workspace(), timeout=1.0)

    keepalive_messages = [m for m in received_messages if m.startswith(":")]
    assert len(keepalive_messages) >= 2
    for ping in keepalive_messages:
        assert ping == ": keepalive\n\n"


@pytest.mark.asyncio
async def test_stream_operation_events_thread_safe_emission():
    """Verify stream_operation_events safely consumes events recorded from a background thread."""
    registry = OperationsRegistry()
    handle = registry.register(
        kind=OperationKind.INGEST,
        workspace_id="ws-thread",
        doc_id="thread.md",
    )
    op_id = handle.op_id

    received: list[str] = []

    async def consume():
        async for chunk in stream_operation_events(registry, op_id):
            received.append(chunk)

    stream_task = asyncio.create_task(consume())
    await asyncio.sleep(0.01)

    def worker_record():
        registry.record(
            make_event(
                op_id,
                OperationKind.INGEST,
                OperationStage.PARSED,
                seq=1,
                workspace_id="ws-thread",
                doc_id="thread.md",
            )
        )
        registry.record(
            make_event(
                op_id,
                OperationKind.INGEST,
                OperationStage.ACTIVE,
                status=OperationStatus.SUCCEEDED,
                seq=2,
                workspace_id="ws-thread",
                doc_id="thread.md",
            )
        )

    with ThreadPoolExecutor(max_workers=1) as pool:
        pool.submit(worker_record).result()

    await asyncio.wait_for(stream_task, timeout=1.0)
    assert len(received) == 3  # QUEUED + PARSED + SUCCEEDED


class _StrictWHATWGParser:
    """Minimal WHATWG EventSource state machine parser for verifying SSE wire conformance."""

    def __init__(self) -> None:
        self.buffer = ""
        self.data_buffer: list[str] = []
        self.event_type = ""
        self.dispatched: list[dict] = []
        self.comments: list[str] = []

    def feed(self, chunk: str) -> None:
        self.buffer += chunk
        while "\n" in self.buffer:
            line, self.buffer = self.buffer.split("\n", 1)
            line = line.rstrip("\r")
            if not line:
                if self.data_buffer:
                    self.dispatched.append(
                        {
                            "event": self.event_type or "message",
                            "data": "\n".join(self.data_buffer),
                        }
                    )
                    self.data_buffer = []
                    self.event_type = ""
            elif line.startswith(":"):
                comment = line[1:]
                if comment.startswith(" "):
                    comment = comment[1:]
                self.comments.append(comment)
            elif ":" in line:
                field, _, value = line.partition(":")
                if value.startswith(" "):
                    value = value[1:]
                if field == "event":
                    self.event_type = value
                elif field == "data":
                    self.data_buffer.append(value)


@pytest.mark.asyncio
async def test_stream_operation_events_strict_whatwg_event_source_parsing():
    """Verify single-operation stream conforms to WHATWG EventSource parser and UTF-8 specs."""
    registry = OperationsRegistry()
    doc_id = "hướng_dẫn_bảo_hành_2026.pdf"
    handle = registry.register(
        kind=OperationKind.INGEST,
        workspace_id="ws-whatwg",
        doc_id=doc_id,
    )
    op_id = handle.op_id

    parser = _StrictWHATWGParser()
    raw_chunks: list[str] = []

    async def consume():
        async for chunk in stream_operation_events(registry, op_id):
            raw_chunks.append(chunk)
            parser.feed(chunk)

    task = asyncio.create_task(consume())
    await asyncio.sleep(0.01)

    # Intermediate event
    registry.record(
        make_event(
            op_id,
            OperationKind.INGEST,
            OperationStage.PARSED,
            seq=1,
            workspace_id="ws-whatwg",
            doc_id=doc_id,
        )
    )
    # Terminal event
    registry.record(
        make_event(
            op_id,
            OperationKind.INGEST,
            OperationStage.ACTIVE,
            status=OperationStatus.SUCCEEDED,
            seq=2,
            workspace_id="ws-whatwg",
            doc_id=doc_id,
        )
    )

    await asyncio.wait_for(task, timeout=1.0)

    assert len(raw_chunks) == 3
    for chunk in raw_chunks:
        assert chunk.startswith("data: ")
        assert chunk.endswith("\n\n")

    assert len(parser.dispatched) == 3
    for ev in parser.dispatched:
        assert ev["event"] == "message"
        data = json.loads(ev["data"])
        assert data["op_id"] == op_id
        assert data["doc_id"] == doc_id


@pytest.mark.asyncio
async def test_stream_workspace_operations_strict_whatwg_parsing_and_keepalive():
    """Verify workspace stream keepalive comments produce zero dispatched events in WHATWG parser."""
    registry = OperationsRegistry()
    ws_id = "ws-whatwg-comments"
    parser = _StrictWHATWGParser()

    async def consume():
        async for chunk in stream_workspace_operations(
            registry, ws_id, keepalive_interval=0.03
        ):
            parser.feed(chunk)
            if len(parser.comments) >= 2:
                break

    await asyncio.wait_for(consume(), timeout=1.0)
    assert len(parser.comments) >= 2
    assert parser.comments[0] == "keepalive"
    # Strict WHATWG spec: comments must not dispatch any event
    assert len(parser.dispatched) == 0


@pytest.mark.asyncio
async def test_stream_packet_fragmentation_resilience():
    """Verify stream frames arriving fragmented across arbitrary TCP chunk boundaries reassemble cleanly."""
    registry = OperationsRegistry()
    handle = registry.register(
        kind=OperationKind.INGEST,
        workspace_id="ws-frag",
        doc_id="frag.md",
    )
    op_id = handle.op_id
    registry.record(
        make_event(
            op_id,
            OperationKind.INGEST,
            OperationStage.ACTIVE,
            status=OperationStatus.SUCCEEDED,
            seq=1,
            workspace_id="ws-frag",
            doc_id="frag.md",
        )
    )

    full_stream = ""
    async for chunk in stream_operation_events(registry, op_id):
        full_stream += chunk

    parser = _StrictWHATWGParser()
    # Feed 2 characters at a time simulating extreme packet fragmentation
    for i in range(0, len(full_stream), 2):
        parser.feed(full_stream[i : i + 2])

    assert len(parser.dispatched) == 1
    assert json.loads(parser.dispatched[0]["data"])["status"] == "SUCCEEDED"


@pytest.mark.asyncio
async def test_stream_client_disconnect_deregisters_subscriber():
    """Verify closing consumer generator completely deregisters subscriber with zero leaks."""
    registry = OperationsRegistry()
    ws_id = "ws-leak-check"

    assert len(registry._subscribers) == 0
    gen = stream_workspace_operations(registry, ws_id, keepalive_interval=1.0)
    task = asyncio.create_task(gen.__anext__())
    await asyncio.sleep(0.01)

    assert len(registry._subscribers) == 1
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass
    await gen.aclose()

    assert len(registry._subscribers) == 0



