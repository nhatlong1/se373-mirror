# Admission gate architecture and concurrency control

The admission gate subsystem manages concurrency regulation, document queue limits, directory task shadow slots, and cross-workspace fair scheduling for the knowledge base. It is implemented in [src/services/knowledge/admission.py](../../../src/services/knowledge/admission.py).

## Subsystem purpose and architectural role

`AdmissionGate` is an **internal concurrency controller** owned by `KnowledgeService`. It is **not** a public domain interface.

- **Unified Public Interface**: `KnowledgeService` is the sole public facade callable by HTTP route handlers for document lifecycles (`ingest_file`, `ingest_directory`, `index`, `rollback`, `retract`, `delete`), reads, queries, and observability.
- **Internal Gatekeeper**: `AdmissionGate` bounds concurrent operations across four parameters ($G, W, Q, E$) before blocking work is dispatched to worker threads.
- **Read Operations Bypass**: Reads (`query`, `list_documents`, `get_document`, `read_version`) do not mutate state and completely bypass `AdmissionGate`, executing without acquiring document gates or concurrency slots.

## Why the admission gate is asynchronous

`AdmissionGate` operates strictly on the Python `asyncio` event loop for two critical architectural reasons:

1. **Zero Worker Threads Consumed While Waiting**:
   - In traditional multi-threaded architectures, tasks waiting for locks or capacity block operating system (OS) worker threads. If ten requests wait on a locked document, a ten-thread worker pool becomes completely exhausted, starving unrelated workloads.
   - In `AdmissionGate`, queueing uses `asyncio.Event` and semaphores. Waiting coroutines suspend on the event loop, consuming zero OS threads from the service's `ThreadPoolExecutor`.
   - Worker threads are only claimed (`loop.run_in_executor`) *after* all admission gates are acquired. Worker threads exclusively perform CPU parsing or synchronous storage I/O and never sit idle in a queue.
2. **Mutex-Free Atomicity**:
   - State checks and queue updates (`len(waiters) >= Q`, `_active_docs.add()`, list manipulations) execute cooperatively on a single event-loop thread with zero `await` expressions in between.
   - State transitions are strictly atomic by construction, completely eliminating in-memory threading mutexes (`_doc_locks`, `_ws_locks`).

## Domain and presentation layer decoupling

`QueueFullError` is a pure domain exception defined in `admission.py`:
- It encapsulates domain context: `workspace_id`, `doc_id`, and `limit`.
- It contains **no** HTTP status codes, response headers (such as `Retry-After`), or Starlette/FastAPI dependencies.
- HTTP mapping (HTTP 429 `Too Many Requests` and Request for Comments (RFC) 9457 Problem Details envelopes) is performed exclusively at the FastAPI route and centralized exception handler layer.

## Concurrency parameters

| Parameter | Scope | Operational Purpose | Enforcement Point |
|---|---|---|---|
| `G` | Global | Maximum active operations across the whole service | `AdmissionGate._acquire_global` |
| `W` | Workspace | Maximum active operations per tenant workspace | `AdmissionGate._ws_semaphores` |
| `Q` | Document | Maximum waiting operations per document key | `AdmissionGate._doc_waiters` |
| `E` | Embedder | Maximum concurrent embedding requests | Worker thread semaphore |

## Resource acquisition hierarchy and deadlock prevention

Mutating operations acquire gates in strict hierarchical order:

```
1. Document Gate ───> 2. Workspace Slot (W) ───> 3. Global Slot (G)
```

Releases occur in strict reverse order (`G` $\to$ `W` $\to$ Document Gate).

### Anti-Deadlock Invariant
*A request waiting on a busy document gate must never hold scarce concurrency permits or workspace capacity.*

If child concurrency permits were claimed prior to the document gate:
- A task waiting on a busy document would consume a workspace concurrency permit.
- If $W$ is saturated by tasks waiting on locked documents, independent child tasks targeting idle documents would be unable to run.
- Furthermore, subsequent requests targeting the busy document would block on the concurrency permit instead of reaching the document queue depth check ($Q$), preventing immediate fast-fail.

Therefore, `acquire` always grants the document gate *before* acquiring workspace concurrency permits or global slots.

## Directory task swappable shadow slots

Ingesting a directory of files introduces a concurrency challenge when $W=1$: if the parent directory task claims 1 workspace slot and a child also requires 1 slot, the child deadlocks waiting for the parent's slot.

To resolve this, `admit_directory` implements a **swappable shadow slot**:
1. When a directory task reaches the head of the workspace FIFO queue, it claims 1 shadow slot in $W$.
2. This shadow slot blocks incoming external single-file requests from stealing workspace capacity.
3. When the first child task runs, it **swaps** into the shadow slot without acquiring an additional permit from the workspace semaphore.
4. If $W > 1$, additional child tasks expand dynamically up to the remaining permits of $W$.
5. When a child completes:
   - If other children are still active, it releases its expanded slot.
   - If it was the sole running child, the shadow slot is reclaimed so external requests remain queued behind the directory task.
6. When the directory session exits, the shadow slot is released back to the workspace semaphore.

## Cross-workspace fair queueing

When global concurrency $G$ is saturated, requests are scheduled using **Workspace-Level Round-Robin Fair Queueing** (quantum = 1 global slot):
- Pending global requests are partitioned into per-workspace wait queues (`_global_waiters`).
- Active workspaces with pending waiters are tracked in a round-robin rotation queue (`_ws_waiter_order`).
- When any global slot is released:
  1. The workspace at the head of `_ws_waiter_order` is popped.
  2. Its oldest waiting task is granted the global slot.
  3. If that workspace still has backlogged requests, it is appended to the back of `_ws_waiter_order`.
- This ensures that a single workspace uploading 100 files cannot monopolize global capacity or starve other workspaces submitting single requests.

## Cooperative cancellation and organic no-op

- **Cooperative Cancellation**: `cancel_directory(parent_id)` sets an atomic cancellation flag on the directory session. Un-admitted files in the producer queue transition immediately to `SKIPPED`. Currently in-flight child tasks past admission continue execution and land safely.
- **Organic No-Op**: Child tasks evaluate their content SHA-256 against `manifest.json`. Files whose hash matches `active_sha256` or `latest_sha256` terminate immediately at stage `ACCEPTED` with status `UNCHANGED`, releasing their workspace and global admission slots without consuming chunking, embedding, or storage resources.
