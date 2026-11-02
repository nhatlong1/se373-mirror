"""Unit tests for AdmissionGate concurrency bounds and queue limits."""

import asyncio

import pytest

from services.knowledge.admission import AdmissionGate, QueueFullError


@pytest.mark.asyncio
async def test_single_document_admission_succeeds_immediately() -> None:
    """An operation on an idle document is admitted immediately."""
    gate = AdmissionGate(global_limit=10, ws_limit=5, queue_limit=2)
    workspace_id = "ws-test-01"
    doc_id = "policies/leave.md"

    async with gate.admit(workspace_id, doc_id):
        # Successfully in critical section
        assert gate.get_active_doc_count(workspace_id) == 1
        assert gate.get_queue_depth(workspace_id, doc_id) == 0

    assert gate.get_active_doc_count(workspace_id) == 0
    assert gate.get_queue_depth(workspace_id, doc_id) == 0


@pytest.mark.asyncio
async def test_document_queue_depth_limit_fast_fails_with_queue_full_error() -> None:
    """When document wait queue depth reaches Q, additional requests raise QueueFullError immediately."""
    queue_limit = 2
    gate = AdmissionGate(global_limit=10, ws_limit=5, queue_limit=queue_limit)
    workspace_id = "ws-test-02"
    doc_id = "finance/budget.xlsx"

    # Step 1: Claim the active document slot
    active_entered = asyncio.Event()
    release_active = asyncio.Event()

    async def active_worker() -> None:
        async with gate.admit(workspace_id, doc_id):
            active_entered.set()
            await release_active.wait()

    active_task = asyncio.create_task(active_worker())
    await active_entered.wait()

    # Step 2: Queue up to Q=2 waiting requests
    waiter_tasks: list[asyncio.Task[None]] = []
    for _ in range(queue_limit):
        t = asyncio.create_task(gate.acquire(workspace_id, doc_id))
        waiter_tasks.append(t)

    # Allow event loop iteration to enqueue waiters
    await asyncio.sleep(0.01)
    assert gate.get_queue_depth(workspace_id, doc_id) == queue_limit

    # Step 3: Attempting (Q + 1)-th acquisition must raise QueueFullError immediately
    with pytest.raises(QueueFullError) as exc_info:
        await gate.acquire(workspace_id, doc_id)

    assert exc_info.value.workspace_id == workspace_id
    assert exc_info.value.doc_id == doc_id
    assert exc_info.value.limit == queue_limit

    # Cleanup: Release active worker and let queued tasks drain
    release_active.set()
    await active_task

    # Drain first waiter
    await waiter_tasks[0]
    gate.release(workspace_id, doc_id)

    # Drain second waiter
    await waiter_tasks[1]
    gate.release(workspace_id, doc_id)

    assert gate.get_queue_depth(workspace_id, doc_id) == 0
    assert gate.get_active_doc_count(workspace_id) == 0


@pytest.mark.asyncio
async def test_document_fifo_ordering() -> None:
    """Waiters for a document gate are admitted in strict FIFO order."""
    gate = AdmissionGate(global_limit=10, ws_limit=5, queue_limit=5)
    workspace_id = "ws-test-03"
    doc_id = "docs/guide.md"

    order_of_admission: list[int] = []
    active_entered = asyncio.Event()
    release_active = asyncio.Event()

    async def active_worker() -> None:
        async with gate.admit(workspace_id, doc_id):
            active_entered.set()
            await release_active.wait()

    active_task = asyncio.create_task(active_worker())
    await active_entered.wait()

    async def waiter_worker(idx: int) -> None:
        async with gate.admit(workspace_id, doc_id):
            order_of_admission.append(idx)

    t1 = asyncio.create_task(waiter_worker(1))
    await asyncio.sleep(0.01)
    t2 = asyncio.create_task(waiter_worker(2))
    await asyncio.sleep(0.01)
    t3 = asyncio.create_task(waiter_worker(3))
    await asyncio.sleep(0.01)

    assert gate.get_queue_depth(workspace_id, doc_id) == 3

    # Release active worker
    release_active.set()
    await active_task

    # Wait for all waiters to complete in sequence
    await asyncio.gather(t1, t2, t3)
    assert order_of_admission == [1, 2, 3]


@pytest.mark.asyncio
async def test_independent_documents_do_not_block_each_other() -> None:
    """Operations on distinct documents execute concurrently without queueing."""
    gate = AdmissionGate(global_limit=10, ws_limit=5, queue_limit=1)
    workspace_id = "ws-test-04"
    doc_a = "docs/a.md"
    doc_b = "docs/b.md"

    both_running = asyncio.Event()
    a_in = asyncio.Event()
    b_in = asyncio.Event()

    async def worker_a() -> None:
        async with gate.admit(workspace_id, doc_a):
            a_in.set()
            await both_running.wait()

    async def worker_b() -> None:
        async with gate.admit(workspace_id, doc_b):
            b_in.set()
            await both_running.wait()

    t_a = asyncio.create_task(worker_a())
    t_b = asyncio.create_task(worker_b())

    await a_in.wait()
    await b_in.wait()

    assert gate.get_active_doc_count(workspace_id) == 2
    assert gate.get_queue_depth(workspace_id, doc_a) == 0
    assert gate.get_queue_depth(workspace_id, doc_b) == 0

    both_running.set()
    await asyncio.gather(t_a, t_b)
