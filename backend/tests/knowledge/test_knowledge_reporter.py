import asyncio
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest

from services.knowledge.reporter import (
    OperationEvent,
    OperationKind,
    OperationStage,
    OperationStatus,
    Reporter,
    ThreadSafeReporter,
)
from services.knowledge.schemas import DocumentState


class MockReporter:
    """In-memory recording Reporter test double capturing stage and terminal events."""

    def __init__(self) -> None:
        self.stages: list[tuple[OperationStage, dict[str, Any]]] = []
        self.terminals: list[tuple[OperationStatus, dict[str, Any]]] = []

    def report(self, stage: OperationStage, **kwargs: Any) -> None:
        self.stages.append((stage, kwargs))

    def report_terminal(self, status: OperationStatus, **kwargs: Any) -> None:
        self.terminals.append((status, kwargs))


@pytest.fixture
def mock_reporter() -> MockReporter:
    """Provide a fresh MockReporter recording instance."""
    return MockReporter()


def test_reporter_protocol_conformance() -> None:
    """Verify that ThreadSafeReporter implements the Reporter Protocol."""
    reporter = ThreadSafeReporter(
        op_id="op-test",
        kind=OperationKind.INGEST,
        workspace_id="ws-test",
        doc_id="test.md",
        loop=asyncio.new_event_loop(),
        on_event=lambda _: None,
    )
    assert isinstance(reporter, Reporter)
    assert hasattr(reporter, "report")
    assert callable(reporter.report)
    assert hasattr(reporter, "report_terminal")
    assert callable(reporter.report_terminal)


@pytest.mark.asyncio
async def test_thread_safe_reporter_dispatches_via_call_soon_threadsafe() -> None:
    """Verify Reporter.report() called from a worker thread schedules event on asyncio event loop."""
    loop = asyncio.get_running_loop()
    main_thread_id = threading.get_ident()

    received_events: list[OperationEvent] = []
    received_thread_ids: list[int] = []

    def on_event(event: OperationEvent) -> None:
        received_events.append(event)
        received_thread_ids.append(threading.get_ident())

    reporter = ThreadSafeReporter(
        op_id="op-123",
        kind=OperationKind.INGEST,
        workspace_id="ws-alpha",
        doc_id="docs/guide.md",
        loop=loop,
        on_event=on_event,
    )

    def worker_action() -> None:
        worker_thread_id = threading.get_ident()
        assert worker_thread_id != main_thread_id
        # Call report from worker thread
        reporter.report(OperationStage.PARSED)
        reporter.report(OperationStage.EMBEDDED, progress=(5, 10))
        reporter.report(
            OperationStage.STORED,
            doc_state=DocumentState.STORED,
            version=1,
        )

    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(worker_action)
        future.result()

    # Yield control to event loop to process scheduled callbacks
    await asyncio.sleep(0.01)

    assert len(received_events) == 3
    # All callbacks must have executed on the asyncio event loop's thread
    for tid in received_thread_ids:
        assert tid == main_thread_id

    # Verify monotonic sequencing
    assert received_events[0].seq == 1
    assert received_events[0].stage == OperationStage.PARSED
    assert received_events[0].status == OperationStatus.RUNNING
    assert received_events[0].stage_index == 1
    assert received_events[0].stage_count == 5  # ACCEPTED, PARSED, EMBEDDED, STORED, ACTIVE

    assert received_events[1].seq == 2
    assert received_events[1].stage == OperationStage.EMBEDDED
    assert received_events[1].progress == (5, 10)
    assert received_events[1].stage_index == 2

    assert received_events[2].seq == 3
    assert received_events[2].stage == OperationStage.STORED
    assert received_events[2].doc_state == DocumentState.STORED
    assert received_events[2].version == 1
    assert received_events[2].stage_index == 3


@pytest.mark.asyncio
async def test_thread_safe_reporter_terminal_events() -> None:
    """Verify terminal event emissions (SUCCEEDED, FAILED) carry correct status and sequence."""
    loop = asyncio.get_running_loop()
    received_events: list[OperationEvent] = []

    reporter = ThreadSafeReporter(
        op_id="op-456",
        kind=OperationKind.RETRACT,
        workspace_id="ws-beta",
        doc_id="policy.txt",
        loop=loop,
        on_event=lambda ev: received_events.append(ev),
    )

    def worker_action() -> None:
        reporter.report(OperationStage.RETRACTED, doc_state=DocumentState.RETRACTED)
        reporter.report_terminal(
            status=OperationStatus.SUCCEEDED,
            stage=OperationStage.RETRACTED,
            doc_state=DocumentState.RETRACTED,
        )

    with ThreadPoolExecutor(max_workers=1) as pool:
        pool.submit(worker_action).result()

    await asyncio.sleep(0.01)

    assert len(received_events) == 2
    assert received_events[0].status == OperationStatus.RUNNING
    assert received_events[0].stage == OperationStage.RETRACTED
    assert received_events[0].seq == 1

    assert received_events[1].status == OperationStatus.SUCCEEDED
    assert received_events[1].stage == OperationStage.RETRACTED
    assert received_events[1].doc_state == DocumentState.RETRACTED
    assert received_events[1].seq == 2


@pytest.mark.asyncio
async def test_thread_safe_reporter_swallows_callback_exception() -> None:
    """Verify that an exception in on_event callback does not bubble up to caller."""
    loop = asyncio.get_running_loop()
    call_count = 0

    def faulty_callback(_: OperationEvent) -> None:
        nonlocal call_count
        call_count += 1
        raise RuntimeError("Callback explosion!")

    reporter = ThreadSafeReporter(
        op_id="op-error",
        kind=OperationKind.INGEST,
        workspace_id="ws-gamma",
        doc_id="error.md",
        loop=loop,
        on_event=faulty_callback,
    )

    reporter.report(OperationStage.PARSED)
    reporter.report(OperationStage.ACTIVE)

    await asyncio.sleep(0.01)
    assert call_count == 2


def test_thread_safe_reporter_out_of_sequence_stage() -> None:
    """Verify that a stage outside known sequence falls back to index 0 gracefully."""
    loop = asyncio.new_event_loop()
    events: list[OperationEvent] = []

    reporter = ThreadSafeReporter(
        op_id="op-out",
        kind=OperationKind.DELETE,
        workspace_id="ws-delta",
        doc_id="doc.md",
        loop=loop,
        on_event=lambda ev: events.append(ev),
    )

    # DELETE stages are ACCEPTED, DELETED. Test with PARSED
    reporter.report(OperationStage.PARSED)
    loop.run_until_complete(asyncio.sleep(0.01))
    loop.close()

    assert len(events) == 1
    assert events[0].stage == OperationStage.PARSED
    assert events[0].stage_index == 0


def test_thread_safe_reporter_logs_debug_on_closed_or_concurrently_closing_loop(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """ThreadSafeReporter._dispatch_event catches RuntimeError and logs debug messages on loop close."""
    import logging
    from unittest.mock import MagicMock

    closed_loop = MagicMock(spec=asyncio.AbstractEventLoop)
    closed_loop.is_closed.return_value = True

    reporter_closed = ThreadSafeReporter(
        op_id="op-closed",
        kind=OperationKind.INGEST,
        workspace_id="ws-loop",
        doc_id="doc.md",
        loop=closed_loop,
        on_event=lambda _ev: None,
    )

    racing_loop = MagicMock(spec=asyncio.AbstractEventLoop)
    racing_loop.is_closed.return_value = False
    racing_loop.call_soon_threadsafe.side_effect = RuntimeError("Event loop is closed")

    reporter_racing = ThreadSafeReporter(
        op_id="op-racing",
        kind=OperationKind.INGEST,
        workspace_id="ws-loop",
        doc_id="doc.md",
        loop=racing_loop,
        on_event=lambda _ev: None,
    )

    with caplog.at_level(logging.DEBUG, logger="services.knowledge.reporter"):
        reporter_closed.report(OperationStage.PARSED)
        reporter_racing.report(OperationStage.PARSED)

    debug_messages = [r.getMessage() for r in caplog.records if r.levelno == logging.DEBUG]
    assert any("op-closed" in msg and "event loop is closed" in msg for msg in debug_messages)
    assert any("op-racing" in msg and "closed concurrently" in msg for msg in debug_messages)
