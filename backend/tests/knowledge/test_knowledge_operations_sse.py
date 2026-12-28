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
    DocType,
    DocumentError,
    DocumentManifest,
    DocumentState,
    ErrorInfo,
    IndexDocumentEntry,
    OperationErrorCode,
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
        async for chunk in stream_workspace_operations(registry, ws_id, keepalive_interval=0.1):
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
        async for chunk in stream_workspace_operations(registry, ws_id, keepalive_interval=0.03):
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
        async for chunk in stream_workspace_operations(registry, ws_id, keepalive_interval=0.03):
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


@pytest.mark.asyncio
async def test_stream_operation_events_serializes_optional_document_entry():
    """Verify OperationEvent serializes optional document_entry on enqueue and terminal transitions."""
    registry = OperationsRegistry()
    now_iso = datetime.now(UTC).isoformat()

    queued_entry = IndexDocumentEntry(
        doc_id="docs/guide.md",
        doc_key="a" * 64,
        state=DocumentState.STORED,
        active_version=0,
        latest_version=1,
        updated_at=now_iso,
        source_url="https://example.com/guide",
        show_quote=False,
        has_error=False,
    )
    handle = registry.register(
        kind=OperationKind.INGEST,
        workspace_id="ws-entry",
        doc_id="docs/guide.md",
        document_entry=queued_entry,
    )

    received: list[dict] = []

    async def consume():
        async for chunk in stream_operation_events(registry, handle.op_id):
            if chunk.startswith("data: "):
                received.append(json.loads(chunk[len("data: ") : -2]))

    task = asyncio.create_task(consume())
    await asyncio.sleep(0.01)

    active_entry = queued_entry.model_copy(
        update={
            "state": DocumentState.ACTIVE,
            "active_version": 1,
            "latest_version": 1,
            "has_error": False,
        }
    )
    registry.record(
        OperationEvent(
            op_id=handle.op_id,
            kind=OperationKind.INGEST,
            workspace_id="ws-entry",
            doc_id="docs/guide.md",
            seq=1,
            at=datetime.now(UTC),
            status=OperationStatus.SUCCEEDED,
            stage=OperationStage.ACTIVE,
            stage_index=4,
            stage_count=5,
            doc_state=DocumentState.ACTIVE,
            version=1,
            document_entry=active_entry,
        )
    )

    await asyncio.wait_for(task, timeout=1.0)
    assert len(received) == 2

    expected_keys = {
        "doc_id",
        "doc_key",
        "state",
        "active_version",
        "latest_version",
        "updated_at",
        "source_url",
        "show_quote",
        "has_error",
    }
    assert received[0]["status"] == "QUEUED"
    assert set(received[0]["document_entry"].keys()) == expected_keys
    assert received[0]["document_entry"]["state"] == "STORED"
    assert received[0]["document_entry"]["source_url"] == "https://example.com/guide"
    assert received[0]["document_entry"]["show_quote"] is False

    assert received[1]["status"] == "SUCCEEDED"
    assert set(received[1]["document_entry"].keys()) == expected_keys
    assert received[1]["document_entry"]["state"] == "ACTIVE"
    assert received[1]["document_entry"]["active_version"] == 1
    assert received[1]["document_entry"]["latest_version"] == 1
    assert received[1]["document_entry"]["has_error"] is False


def test_index_document_entry_from_manifest_lifecycle_transitions():
    """Verify IndexDocumentEntry.from_manifest maps ACTIVE, RETRACTED, DELETED, and FAILED manifests."""
    now_iso = datetime.now(UTC).isoformat()
    base_manifest = DocumentManifest(
        workspace_id="ws-1",
        doc_id="faq.md",
        doc_key="b" * 64,
        doc_type=DocType.MARKDOWN,
        state=DocumentState.STORED,
        latest_version=2,
        latest_sha256="c" * 64,
        active_version=1,
        active_sha256="d" * 64,
        created_at=now_iso,
        updated_at=now_iso,
        source_url="https://example.com/faq",
        show_quote=True,
        last_error=DocumentError(stage="index", message="Qdrant timeout", at=now_iso),
    )

    failed_entry = IndexDocumentEntry.from_manifest(base_manifest)
    assert failed_entry.state == DocumentState.STORED
    assert failed_entry.has_error is True
    assert failed_entry.active_version == 1
    assert failed_entry.latest_version == 2

    retracted_manifest = base_manifest.model_copy(update={"state": DocumentState.RETRACTED, "last_error": None})
    retracted_entry = IndexDocumentEntry.from_manifest(retracted_manifest)
    assert retracted_entry.state == DocumentState.RETRACTED
    assert retracted_entry.has_error is False

    deleted_manifest = base_manifest.model_copy(update={"state": DocumentState.DELETED, "last_error": None})
    deleted_entry = IndexDocumentEntry.from_manifest(deleted_manifest)
    assert deleted_entry.state == DocumentState.DELETED
    assert deleted_entry.active_version == 0
    assert deleted_entry.latest_version == 2

    # Ensure OperationEvent remains backward-compatible when document_entry is omitted
    legacy_event = OperationEvent(
        op_id="op_legacy",
        kind=OperationKind.INGEST,
        workspace_id="ws-1",
        doc_id="faq.md",
        seq=1,
        at=datetime.now(UTC),
        status=OperationStatus.FAILED,
        stage=OperationStage.ACTIVE,
        stage_index=4,
        stage_count=5,
        failed_stage=OperationStage.ACTIVE,
        error=ErrorInfo(code=OperationErrorCode.INDEX_FAILED, message="boom"),
    )
    assert legacy_event.document_entry is None


def test_pipeline_emits_document_entry_on_lifecycle_transitions(tmp_path):
    """Verify KnowledgePipeline populates document_entry on STORED, ACTIVE, RETRACTED, DELETED, and FAILED."""
    from unittest.mock import MagicMock

    from services.knowledge.pipeline import IngestionPipeline

    recorded: list[tuple[str, dict]] = []

    class _RecordingReporter:
        def report(self, stage, **kwargs):
            recorded.append(("report", {"stage": stage, **kwargs}))

        def report_terminal(self, status, **kwargs):
            recorded.append(("terminal", {"status": status, **kwargs}))

    now_iso = datetime.now(UTC).isoformat()
    doc_id = "guide.md"
    doc_key = "e" * 64

    stored_entry = IndexDocumentEntry(
        doc_id=doc_id,
        doc_key=doc_key,
        state=DocumentState.STORED,
        active_version=1,
        latest_version=1,
        updated_at=now_iso,
        source_url="https://example.com/guide",
        show_quote=True,
        has_error=False,
    )
    active_entry = stored_entry.model_copy(update={"state": DocumentState.ACTIVE})
    failed_entry = stored_entry.model_copy(update={"has_error": True})

    doc_store = MagicMock()
    doc_store.check_ingest_candidate.return_value = (1, False, DocumentState.NONE)
    doc_store.store_document.side_effect = lambda **kw: (
        kw["index_entry_collector"](stored_entry) if kw.get("index_entry_collector") else "k"
    )
    doc_store.record_indexed.side_effect = lambda **kw: (
        kw["index_entry_collector"](active_entry) if kw.get("index_entry_collector") else None
    )
    doc_store.record_index_failed.side_effect = lambda **kw: (
        kw["index_entry_collector"](failed_entry) if kw.get("index_entry_collector") else None
    )

    retracted_manifest = DocumentManifest(
        workspace_id="ws-1",
        doc_id=doc_id,
        doc_key=doc_key,
        doc_type=DocType.MARKDOWN,
        state=DocumentState.RETRACTED,
        latest_version=1,
        latest_sha256="f" * 64,
        active_version=1,
        active_sha256="f" * 64,
        created_at=now_iso,
        updated_at=now_iso,
        source_url="https://example.com/guide",
        show_quote=True,
    )
    deleted_manifest = retracted_manifest.model_copy(update={"state": DocumentState.DELETED})
    doc_store.get_manifest.return_value = retracted_manifest
    doc_store.retract.return_value = retracted_manifest
    doc_store.delete_document.return_value = deleted_manifest

    from services.knowledge.schemas import SparseVector

    vector_store = MagicMock()
    embedder = MagicMock()
    embedder.model_name = "mock-embed"
    embedder.embed_texts.side_effect = lambda texts, **_: [[0.1] * 768 for _ in texts]
    embedder.embed_sparse_texts.side_effect = lambda texts: [SparseVector(indices=[0], values=[1.0]) for _ in texts]

    pipeline = IngestionPipeline(
        document_store=doc_store,
        vector_store=vector_store,
        embedder=embedder,
    )

    md_file = tmp_path / doc_id
    md_file.write_text("# Guide\n\nSome content for chunking.", encoding="utf-8")

    reporter = _RecordingReporter()
    res = pipeline.ingest(md_file, "ws-1", "owner", tmp_path, reporter=reporter)
    assert res.status.value == "ACTIVE"

    stored_events = [kw for kind, kw in recorded if kind == "report" and kw["stage"] == OperationStage.STORED]
    active_terminal = [kw for kind, kw in recorded if kind == "terminal" and kw["status"] == OperationStatus.SUCCEEDED]
    assert stored_events and stored_events[-1]["document_entry"] == stored_entry
    assert active_terminal and active_terminal[-1]["document_entry"] == active_entry

    # Test FAILED transition during vector upsert
    recorded.clear()
    vector_store.upsert_chunks.side_effect = RuntimeError("Qdrant down")
    res_fail = pipeline.ingest(md_file, "ws-1", "owner", tmp_path, reporter=reporter)
    assert res_fail.status.value == "FAILED"
    failed_terminal = [kw for kind, kw in recorded if kind == "terminal" and kw["status"] == OperationStatus.FAILED]
    assert failed_terminal and failed_terminal[-1]["document_entry"] == failed_entry

    # Test RETRACTED transition
    recorded.clear()
    vector_store.upsert_chunks.side_effect = None
    res_retract = pipeline.retract("ws-1", doc_id, "owner", reporter=reporter)
    assert res_retract.status.value == "RETRACTED"
    retract_terminal = [kw for kind, kw in recorded if kind == "terminal" and kw["status"] == OperationStatus.SUCCEEDED]
    assert retract_terminal and retract_terminal[-1]["document_entry"] == IndexDocumentEntry.from_manifest(
        retracted_manifest
    )

    # Test DELETED transition
    recorded.clear()
    res_delete = pipeline.delete("ws-1", doc_id, "owner", reporter=reporter)
    assert res_delete.status.value == "DELETED"
    delete_terminal = [kw for kind, kw in recorded if kind == "terminal" and kw["status"] == OperationStatus.SUCCEEDED]
    assert delete_terminal and delete_terminal[-1]["document_entry"] == IndexDocumentEntry.from_manifest(
        deleted_manifest
    )
    assert delete_terminal[-1]["document_entry"].active_version == 0


@pytest.mark.asyncio
async def test_sse_stream_on_event_logs_debug_on_loop_close_runtime_error(
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """stream_operation_events and stream_workspace_operations log debug messages when loop closes concurrently."""
    import logging
    from typing import Any, cast
    from unittest.mock import MagicMock

    registry = OperationsRegistry()
    handle = registry.register(kind=OperationKind.INGEST, workspace_id="ws-loop-sse", doc_id="doc.md")

    captured_callbacks: list[Any] = []
    real_subscribe = registry.subscribe

    def _spy_subscribe(cb: Any, **kwargs: Any) -> Any:
        captured_callbacks.append(cb)
        return real_subscribe(cb, **kwargs)

    monkeypatch.setattr(registry, "subscribe", _spy_subscribe)

    op_stream = stream_operation_events(registry, handle.op_id)
    ws_stream = stream_workspace_operations(registry, "ws-loop-sse", keepalive_interval=5.0)
    # Advance each generator once so it subscribes and receives the initial replay event
    first_op = await anext(op_stream)
    first_ws = await anext(ws_stream)
    assert handle.op_id in first_op
    assert handle.op_id in first_ws
    assert len(captured_callbacks) == 2

    loop = asyncio.get_running_loop()
    event = make_event(
        handle.op_id,
        OperationKind.INGEST,
        OperationStage.PARSED,
        status=OperationStatus.RUNNING,
        seq=1,
        workspace_id="ws-loop-sse",
        doc_id="doc.md",
    )

    with (
        caplog.at_level(logging.DEBUG, logger="services.knowledge.operations"),
        monkeypatch.context() as mp,
    ):
        mp.setattr(loop, "call_soon_threadsafe", MagicMock(side_effect=RuntimeError("Event loop is closed")))
        for cb in captured_callbacks:
            cb(event)

    await cast(Any, op_stream).aclose()
    await cast(Any, ws_stream).aclose()

    debug_messages = [r.getMessage() for r in caplog.records if r.levelno == logging.DEBUG]
    assert any("Dropped SSE operation event" in m and handle.op_id in m for m in debug_messages)
    assert any("Dropped workspace SSE event" in m and "ws-loop-sse" in m for m in debug_messages)
