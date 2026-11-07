"""Unit tests for AdmissionGate concurrency bounds and queue limits."""

import asyncio

import pytest

from services.knowledge.admission import (
    AdmissionGate,
    DirectoryAdmissionSession,
    QueueFullError,
)


def test_admission_gate_properties_and_aliases() -> None:
    """Verify naming convention compliance and backwards-compatible aliases."""
    gate = AdmissionGate(global_limit=12, ws_limit=6, queue_limit=3, embed_limit=4)
    assert gate.global_limit == 12
    assert gate.G == 12
    assert gate.embed_limit == 4
    assert isinstance(gate.embed_semaphore, asyncio.Semaphore)
    assert gate.E is gate.embed_semaphore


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
async def test_can_admit_boolean_query() -> None:
    """Verify can_admit returns True when capacity exists and False when saturated."""
    gate = AdmissionGate(global_limit=10, ws_limit=2, queue_limit=1)
    workspace_id = "ws-can-admit"
    doc_id = "doc.md"

    # Initially capacity is open
    assert gate.can_admit(workspace_id, doc_id) is True

    # Occupy active document
    active_entered = asyncio.Event()
    release_active = asyncio.Event()

    async def active_worker() -> None:
        async with gate.admit(workspace_id, doc_id):
            active_entered.set()
            await release_active.wait()

    t_active = asyncio.create_task(active_worker())
    await active_entered.wait()

    # Still open because queue_limit is 1 and queue has 0 waiters
    assert gate.can_admit(workspace_id, doc_id) is True

    # Enqueue 1 waiter (reaching queue limit 1)
    t_waiter = asyncio.create_task(gate.acquire(workspace_id, doc_id))
    await asyncio.sleep(0.01)

    # Now document queue is saturated
    assert gate.can_admit(workspace_id, doc_id) is False
    # Another document in the same workspace is still admissible (workspace limit 2)
    assert gate.can_admit(workspace_id, "other.md") is True

    # Clean up
    t_waiter.cancel()
    release_active.set()
    await t_active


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


@pytest.mark.asyncio
async def test_workspace_concurrency_ceiling_enforced() -> None:
    """Workspace concurrency is bounded by W even when documents are distinct."""
    ws_limit = 2
    gate = AdmissionGate(global_limit=10, ws_limit=ws_limit, queue_limit=5)
    workspace_id = "ws-slot-01"

    running = asyncio.Event()
    entered_count = 0
    gate_lock = asyncio.Lock()

    async def worker(doc: str, entered_event: asyncio.Event) -> None:
        nonlocal entered_count
        async with gate.admit(workspace_id, doc):
            async with gate_lock:
                entered_count += 1
            entered_event.set()
            await running.wait()

    e1, e2, e3 = asyncio.Event(), asyncio.Event(), asyncio.Event()
    t1 = asyncio.create_task(worker("doc1.md", e1))
    t2 = asyncio.create_task(worker("doc2.md", e2))

    await e1.wait()
    await e2.wait()

    assert gate.get_active_workspace_count(workspace_id) == ws_limit
    assert entered_count == 2

    # 3rd worker on distinct document must block waiting for W slot
    t3 = asyncio.create_task(worker("doc3.md", e3))
    await asyncio.sleep(0.02)
    assert not e3.is_set()
    assert entered_count == 2

    # Release running workers
    running.set()
    await asyncio.gather(t1, t2, t3)
    assert entered_count == 3
    assert gate.get_active_workspace_count(workspace_id) == 0


@pytest.mark.asyncio
async def test_global_concurrency_ceiling_enforced() -> None:
    """Global concurrency is bounded by G across different workspaces."""
    global_limit = 2
    gate = AdmissionGate(global_limit=global_limit, ws_limit=5, queue_limit=5)

    running = asyncio.Event()
    entered_count = 0
    gate_lock = asyncio.Lock()

    async def worker(ws: str, doc: str, entered_event: asyncio.Event) -> None:
        nonlocal entered_count
        async with gate.admit(ws, doc):
            async with gate_lock:
                entered_count += 1
            entered_event.set()
            await running.wait()

    e1, e2, e3 = asyncio.Event(), asyncio.Event(), asyncio.Event()
    t1 = asyncio.create_task(worker("ws-g-01", "doc.md", e1))
    t2 = asyncio.create_task(worker("ws-g-02", "doc.md", e2))

    await e1.wait()
    await e2.wait()

    assert gate.get_active_global_count() == global_limit
    assert entered_count == 2

    # 3rd worker in separate workspace must block waiting for G slot
    t3 = asyncio.create_task(worker("ws-g-03", "doc.md", e3))
    await asyncio.sleep(0.02)
    assert not e3.is_set()
    assert entered_count == 2

    # Release running workers
    running.set()
    await asyncio.gather(t1, t2, t3)
    assert entered_count == 3
    assert gate.get_active_global_count() == 0


@pytest.mark.asyncio
async def test_waiting_document_does_not_hold_workspace_or_global_slot() -> None:
    """A task blocked on a busy document gate does not steal a workspace or global slot."""
    gate = AdmissionGate(global_limit=2, ws_limit=2, queue_limit=2)
    workspace_id = "ws-starve-01"

    release_doc1 = asyncio.Event()
    doc1_entered = asyncio.Event()

    async def worker_doc1() -> None:
        async with gate.admit(workspace_id, "doc1.md"):
            doc1_entered.set()
            await release_doc1.wait()

    t_doc1 = asyncio.create_task(worker_doc1())
    await doc1_entered.wait()

    assert gate.get_active_workspace_count(workspace_id) == 1
    assert gate.get_active_global_count() == 1

    # Second worker queues for busy doc1.md
    t_doc1_waiter = asyncio.create_task(gate.acquire(workspace_id, "doc1.md"))
    await asyncio.sleep(0.02)
    assert gate.get_queue_depth(workspace_id, "doc1.md") == 1

    # While doc1_waiter is blocked on doc gate, workspace and global count should STILL be 1!
    assert gate.get_active_workspace_count(workspace_id) == 1
    assert gate.get_active_global_count() == 1

    # An independent doc2 in same workspace can acquire the remaining W and G slot!
    doc2_entered = asyncio.Event()
    release_doc2 = asyncio.Event()

    async def worker_doc2() -> None:
        async with gate.admit(workspace_id, "doc2.md"):
            doc2_entered.set()
            await release_doc2.wait()

    t_doc2 = asyncio.create_task(worker_doc2())
    await doc2_entered.wait()

    # Now both W and G slots are fully occupied (by doc1 and doc2, NOT by doc1_waiter)
    assert gate.get_active_workspace_count(workspace_id) == 2
    assert gate.get_active_global_count() == 2

    # Cleanup
    release_doc2.set()
    await t_doc2
    release_doc1.set()
    await t_doc1

    # Let doc1_waiter acquire, then release
    await t_doc1_waiter
    gate.release(workspace_id, "doc1.md")

    assert gate.get_active_workspace_count(workspace_id) == 0
    assert gate.get_active_global_count() == 0


@pytest.mark.asyncio
async def test_directory_shadow_slot_prevents_deadlock_when_w_is_one() -> None:
    """A directory task claims 1 shadow slot in W and allows children to run without deadlock when W=1."""
    ws_limit = 1
    gate = AdmissionGate(global_limit=5, ws_limit=ws_limit, queue_limit=5)
    workspace_id = "ws-shadow-01"

    external_started = asyncio.Event()
    external_completed = False
    children_completed: list[str] = []

    # 1. Directory task claims the workspace shadow slot
    async with gate.admit_directory(workspace_id, parent_id="dir-parent-1") as session:
        assert gate.get_active_workspace_count(workspace_id) == 1

        # 2. External single-file request arrives while directory is active
        async def external_worker() -> None:
            nonlocal external_completed
            external_started.set()
            async with gate.admit(workspace_id, "external.md"):
                external_completed = True

        ext_task = asyncio.create_task(external_worker())
        await external_started.wait()
        await asyncio.sleep(0.02)
        # External task must be blocked because W=1 is held by directory shadow slot
        assert not external_completed

        # 3. Directory admits child 1 (swapping with shadow slot)
        async with session.admit_child("file1.md"):
            assert gate.get_active_workspace_count(workspace_id) == 1
            children_completed.append("file1.md")

        # 4. Directory admits child 2
        async with session.admit_child("file2.md"):
            assert gate.get_active_workspace_count(workspace_id) == 1
            children_completed.append("file2.md")

        # While directory session is still open, external task is still blocked
        assert not external_completed

    # 5. Directory session exited: shadow slot released, external task now proceeds
    await ext_task
    assert children_completed == ["file1.md", "file2.md"]
    assert external_completed
    assert gate.get_active_workspace_count(workspace_id) == 0


@pytest.mark.asyncio
async def test_directory_dynamic_expansion_up_to_w() -> None:
    """Directory task expands dynamically up to W concurrent children."""
    ws_limit = 3
    gate = AdmissionGate(global_limit=10, ws_limit=ws_limit, queue_limit=5)
    workspace_id = "ws-shadow-02"

    max_concurrent_seen = 0
    current_concurrent = 0
    lock = asyncio.Lock()

    async def child_task(session: DirectoryAdmissionSession, doc_id: str) -> None:
        nonlocal max_concurrent_seen, current_concurrent
        async with session.admit_child(doc_id):
            async with lock:
                current_concurrent += 1
                max_concurrent_seen = max(max_concurrent_seen, current_concurrent)
            await asyncio.sleep(0.03)
            async with lock:
                current_concurrent -= 1

    async with gate.admit_directory(workspace_id, parent_id="dir-parent-2") as session:
        # Launch 6 child tasks
        tasks = [asyncio.create_task(child_task(session, f"child_{i}.md")) for i in range(6)]
        await asyncio.gather(*tasks)

    # Max concurrent children should not exceed W=3
    assert max_concurrent_seen == ws_limit
    assert gate.get_active_workspace_count(workspace_id) == 0


@pytest.mark.asyncio
async def test_directory_child_queue_full_and_exception_handling() -> None:
    """Child task respects Q limit and properly cleans up when cancelled."""
    ws_limit = 2
    gate = AdmissionGate(global_limit=5, ws_limit=ws_limit, queue_limit=1)
    workspace_id = "ws-shadow-err"

    async with gate.admit_directory(workspace_id, parent_id="dir-err") as session:
        # Child 1 acquires doc.md
        release_child1 = asyncio.Event()
        child1_in = asyncio.Event()

        async def worker1() -> None:
            async with session.admit_child("doc.md"):
                child1_in.set()
                await release_child1.wait()

        t1 = asyncio.create_task(worker1())
        await child1_in.wait()

        # Child 2 queues for doc.md (Q=1)
        t2 = asyncio.create_task(session.acquire_child("doc.md"))
        await asyncio.sleep(0.01)

        # Child 3 attempting doc.md must fast-fail with QueueFullError
        with pytest.raises(QueueFullError):
            await session.acquire_child("doc.md")

        # Cancel t2 while waiting
        t2.cancel()
        with pytest.raises(asyncio.CancelledError):
            await t2

        release_child1.set()
        await t1

    assert gate.get_active_workspace_count(workspace_id) == 0


@pytest.mark.asyncio
async def test_cross_workspace_fair_queueing_under_contention() -> None:
    """Contending workspaces alternate access to global slots rather than strict FIFO."""
    gate = AdmissionGate(global_limit=1, ws_limit=10, queue_limit=10)
    ws_a = "ws-fair-a"
    ws_b = "ws-fair-b"

    admission_order: list[str] = []
    initial_running = asyncio.Event()
    release_initial = asyncio.Event()

    # Step 1: Claim the 1 global slot
    async def initial_task() -> None:
        async with gate.admit(ws_a, "initial.md"):
            initial_running.set()
            await release_initial.wait()

    t_init = asyncio.create_task(initial_task())
    await initial_running.wait()

    # Step 2: Workspace A enqueues 3 tasks (A1, A2, A3)
    async def worker(ws: str, label: str) -> None:
        async with gate.admit(ws, f"{label}.md"):
            admission_order.append(label)

    t_a1 = asyncio.create_task(worker(ws_a, "A1"))
    t_a2 = asyncio.create_task(worker(ws_a, "A2"))
    t_a3 = asyncio.create_task(worker(ws_a, "A3"))
    await asyncio.sleep(0.02)

    # Step 3: Workspace B arrives later and enqueues 2 tasks (B1, B2)
    t_b1 = asyncio.create_task(worker(ws_b, "B1"))
    t_b2 = asyncio.create_task(worker(ws_b, "B2"))
    await asyncio.sleep(0.02)

    # Step 4: Release initial task and await all queued tasks
    release_initial.set()
    await asyncio.gather(t_init, t_a1, t_a2, t_a3, t_b1, t_b2)

    # In fair round-robin scheduling, B1 must NOT wait behind all A tasks.
    # The order must alternate across workspaces: A1 -> B1 -> A2 -> B2 -> A3.
    assert admission_order == ["A1", "B1", "A2", "B2", "A3"]


@pytest.mark.asyncio
async def test_directory_cooperative_cancellation_marks_unadmitted_skipped() -> None:
    """Cancelling a parent directory marks unadmitted children SKIPPED while in-flight finish."""
    gate = AdmissionGate(global_limit=5, ws_limit=1, queue_limit=5)
    workspace_id = "ws-cancel-01"
    parent_id = "dir-parent-cancel"

    results: dict[str, str] = {}
    child1_started = asyncio.Event()
    release_child1 = asyncio.Event()

    async with gate.admit_directory(workspace_id, parent_id=parent_id) as session:
        # Worker 1: In-flight child
        async def run_child1() -> None:
            async with session.admit_child("file1.md"):
                child1_started.set()
                results["file1.md"] = "IN_FLIGHT"
                await release_child1.wait()
                results["file1.md"] = "SUCCEEDED"

        # Worker 2 & 3: Producer dispatching children
        async def run_child(doc_id: str) -> None:
            if session.is_cancelled:
                results[doc_id] = "SKIPPED"
                return
            try:
                async with session.admit_child(doc_id):
                    results[doc_id] = "SUCCEEDED"
            except (Exception, asyncio.CancelledError):
                if session.is_cancelled:
                    results[doc_id] = "SKIPPED"
                else:
                    raise

        t1 = asyncio.create_task(run_child1())
        await child1_started.wait()

        # Child 2 queues behind child 1 (since W=1)
        t2 = asyncio.create_task(run_child("file2.md"))
        await asyncio.sleep(0.01)

        # External actor cancels the parent directory operation
        assert gate.cancel_directory(parent_id) is True
        assert session.is_cancelled is True

        # Child 3 is dispatched after cancellation was signalled
        t3 = asyncio.create_task(run_child("file3.md"))

        # In-flight child 1 is allowed to finish cleanly
        release_child1.set()
        await asyncio.gather(t1, t2, t3)

    # In-flight child 1 finished successfully; unadmitted children 2 and 3 were SKIPPED
    assert results["file1.md"] == "SUCCEEDED"
    assert results["file2.md"] == "SKIPPED"
    assert results["file3.md"] == "SKIPPED"
    assert gate.get_active_workspace_count(workspace_id) == 0


@pytest.mark.asyncio
async def test_directory_organic_noop_bypasses_downstream_work() -> None:
    """Files matching existing version hash resolve immediately to UNCHANGED at stage ACCEPTED."""
    gate = AdmissionGate(global_limit=5, ws_limit=2, queue_limit=5)
    workspace_id = "ws-noop-01"

    # Mock manifest state: active_sha256 for file1 matches current disk content
    active_hashes = {"file1.md": "hash-abc-123"}
    downstream_work_executed: list[str] = []

    async with gate.admit_directory(workspace_id, parent_id="dir-noop") as session:
        async def process_file(doc_id: str, content_sha: str) -> str:
            async with session.admit_child(doc_id):
                # Stage ACCEPTED: check if hash matches active or latest version
                if active_hashes.get(doc_id) == content_sha:
                    # Organic No-Op bypass: returns UNCHANGED without doing chunk/embed/write
                    return "UNCHANGED"
                # Downstream execution (chunk, embed, write)
                downstream_work_executed.append(doc_id)
                return "ACTIVE"

        res1 = await process_file("file1.md", "hash-abc-123")
        res2 = await process_file("file2.md", "hash-diff-456")

        assert res1 == "UNCHANGED"
        assert res2 == "ACTIVE"
        assert downstream_work_executed == ["file2.md"]


@pytest.mark.asyncio
async def test_directory_child_expansion_deadlock_free_under_workspace_contention() -> None:
    """Directory child expansion does not deadlock when workspace slots are contended."""
    ws_limit = 2
    gate = AdmissionGate(global_limit=10, ws_limit=ws_limit, queue_limit=5)
    workspace_id = "ws-deadlock-01"

    child1_running = asyncio.Event()
    child1_finish = asyncio.Event()
    child2_entered = asyncio.Event()
    ext_running = asyncio.Event()
    ext_finish = asyncio.Event()

    async with gate.admit_directory(workspace_id, parent_id="parent-dl") as session:
        # Child 1 claims shadow slot
        async def run_child1() -> None:
            async with session.admit_child("child1.md"):
                child1_running.set()
                await child1_finish.wait()

        # External task claims second workspace slot
        async def run_external() -> None:
            async with gate.admit(workspace_id, "ext.md"):
                ext_running.set()
                await ext_finish.wait()

        # Child 2 must expand workspace slot when both are in use
        async def run_child2() -> None:
            async with session.admit_child("child2.md"):
                child2_entered.set()

        t_child1 = asyncio.create_task(run_child1())
        await child1_running.wait()

        t_ext = asyncio.create_task(run_external())
        await ext_running.wait()

        # Both slots in workspace are now active
        assert gate.get_active_workspace_count(workspace_id) == ws_limit

        # Child 2 tries to expand; must wait on workspace semaphore
        t_child2 = asyncio.create_task(run_child2())
        await asyncio.sleep(0.02)
        assert not child2_entered.is_set()

        # In-flight child 1 completes and releases slot without deadlock
        child1_finish.set()
        await asyncio.wait_for(t_child1, timeout=1.0)

        # Child 2 receives the freed slot and enters successfully
        await asyncio.wait_for(child2_entered.wait(), timeout=1.0)
        assert child2_entered.is_set()
        await t_child2

        # Finish external task
        ext_finish.set()
        await asyncio.wait_for(t_ext, timeout=1.0)

    assert gate.get_active_workspace_count(workspace_id) == 0


@pytest.mark.asyncio
async def test_directory_child_expansion_cancellation_no_slot_corruption() -> None:
    """Cancelling a child waiting for slot expansion does not corrupt shadow slot or active counts."""
    ws_limit = 2
    gate = AdmissionGate(global_limit=10, ws_limit=ws_limit, queue_limit=5)
    workspace_id = "ws-cancel-slot-01"

    child1_running = asyncio.Event()
    child1_finish = asyncio.Event()
    ext_running = asyncio.Event()
    ext_finish = asyncio.Event()

    async with gate.admit_directory(workspace_id, parent_id="parent-corrupt-check") as session:
        async def run_child1() -> None:
            async with session.admit_child("child1.md"):
                child1_running.set()
                await child1_finish.wait()

        async def run_external() -> None:
            async with gate.admit(workspace_id, "ext.md"):
                ext_running.set()
                await ext_finish.wait()

        t_child1 = asyncio.create_task(run_child1())
        await child1_running.wait()

        t_ext = asyncio.create_task(run_external())
        await ext_running.wait()

        assert gate.get_active_workspace_count(workspace_id) == ws_limit

        # Child 2 starts and blocks waiting for workspace slot expansion
        t_child2 = asyncio.create_task(session.acquire_child("child2.md"))
        await asyncio.sleep(0.02)

        # Cancel child 2 while it is waiting for slot expansion
        t_child2.cancel()
        with pytest.raises(asyncio.CancelledError):
            await t_child2

        # Invariant checks: child 1 is still active, shadow slot NOT restored prematurely
        assert session.active_children_count == 1
        assert session.shadow_slot_held is False

        # Release child 1 and external task
        child1_finish.set()
        await t_child1
        ext_finish.set()
        await t_ext

        # Once child 1 exits, shadow slot is properly reclaimed
        assert session.active_children_count == 0
        assert session.shadow_slot_held is True

    # Upon directory exit, shadow slot is released and total active count is 0
    assert gate.get_active_workspace_count(workspace_id) == 0


@pytest.mark.asyncio
async def test_workspace_queue_saturation_fast_fails_with_queue_full_error() -> None:
    """Workspace-level queue depth saturation immediately fast-fails new requests."""
    ws_limit = 2
    gate = AdmissionGate(global_limit=10, ws_limit=ws_limit, queue_limit=5)
    workspace_id = "ws-sat-test"

    running = asyncio.Event()
    e1, e2 = asyncio.Event(), asyncio.Event()

    async def worker(doc: str, entered: asyncio.Event) -> None:
        async with gate.admit(workspace_id, doc):
            entered.set()
            await running.wait()

    t1 = asyncio.create_task(worker("doc1.md", e1))
    t2 = asyncio.create_task(worker("doc2.md", e2))
    await e1.wait()
    await e2.wait()

    assert gate.get_active_workspace_count(workspace_id) == ws_limit

    # Enqueue 2 requests on distinct documents (saturating the workspace queue depth W=2)
    t3 = asyncio.create_task(gate.acquire(workspace_id, "doc3.md"))
    t4 = asyncio.create_task(gate.acquire(workspace_id, "doc4.md"))
    await asyncio.sleep(0.02)

    assert gate.get_workspace_queue_depth(workspace_id) == ws_limit

    # 5th request across any document must fast-fail with QueueFullError immediately
    with pytest.raises(QueueFullError) as exc_info:
        await gate.acquire(workspace_id, "doc5.md")

    assert exc_info.value.workspace_id == workspace_id
    assert exc_info.value.doc_id == "doc5.md"
    assert exc_info.value.limit == ws_limit

    # Release running tasks and drain queued tasks
    running.set()
    await asyncio.gather(t1, t2)

    await t3
    gate.release(workspace_id, "doc3.md")

    await t4
    gate.release(workspace_id, "doc4.md")

    assert gate.get_workspace_queue_depth(workspace_id) == 0
    assert gate.get_active_workspace_count(workspace_id) == 0




