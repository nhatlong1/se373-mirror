# Operations registry, stage state machine, and event streaming

The operations subsystem manages in-memory operation lifecycle tracking, static stage progression validation, bounded history retention, and Server-Sent Events (SSE) streaming for the knowledge base. It is implemented in [src/services/knowledge/operations.py](../../../src/services/knowledge/operations.py).

## Subsystem purpose and architectural role

Asynchronous mutations (`ingest`, `index`, `rollback`, `retract`, `delete`, `ingest_directory`) return an immediate `OperationHandle` (HTTP 202 Accepted) and execute asynchronously across the `AdmissionGate` and worker threads.

The `OperationsRegistry` serves as the central in-memory coordinator for tracking operation execution states:
- **State Machine Enforcement**: Validates that operations transition through strictly defined static stage sequences per operation kind.
- **Terminal Event Guarantee**: Guarantees that each operation produces exactly one terminal event (`SUCCEEDED`, `FAILED`, `UNCHANGED`, `SKIPPED`, `CANCELLED`), ignoring any subsequent updates once a terminal status is reached.
- **Real-Time Streaming**: Provides Server-Sent Events (SSE) streams for observing single-operation progress or all operations across a tenant workspace.
- **Bounded In-Memory Retention**: Automatically prunes historical finished operations based on maximum count and time-to-live (TTL) limits to prevent memory leaks across long server uptimes.

## Static stage progression state machine

Each operation kind defines a strict, immutable sequence of valid stages in `STAGE_SEQUENCES`:

| Operation Kind | Valid Stage Progression |
|---|---|
| `ingest`, `index`, `rollback` | `ACCEPTED` $\to$ `PARSED` $\to$ `EMBEDDED` $\to$ `STORED` $\to$ `ACTIVE` |
| `retract` | `ACCEPTED` $\to$ `RETRACTED` |
| `delete` | `ACCEPTED` $\to$ `DELETED` |

### Transition Invariants

1. **Monotonic Forward Progression**: Operations can only progress forward along their defined stage sequence. Attempting a backward transition (e.g. `STORED` $\to$ `PARSED`) raises `InvalidStageTransitionError`.
2. **Invalid Stage Rejection**: Attempting to record a stage that does not belong to the operation kind's sequence (e.g. `RETRACTED` on an `ingest` operation) raises `InvalidStageTransitionError`.
3. **Failure from Any Stage**: A failure (`status=OperationStatus.FAILED`) can terminate an operation from any in-flight stage, recording `failed_stage` and `error` details.
4. **Idempotent Terminal States**: Once an operation reaches any terminal status (`SUCCEEDED`, `FAILED`, `UNCHANGED`, `SKIPPED`, `CANCELLED`), any further `record()` calls for that operation ID are safely ignored, preventing race conditions or duplicate terminal emissions.

## Operations registry architecture

`OperationsRegistry` maintains thread-safe state storage using an internal reentrant/threading lock:

- `register(kind, workspace_id, doc_id, parent_id=None, op_id=None) -> OperationHandle`: Registers a new operation in the `QUEUED` status and stage `ACCEPTED`, emits an initial event to subscribers, and returns an `OperationHandle`.
- `get(op_id) -> OperationEvent | None`: Retrieves the current snapshot for an operation.
- `is_terminal(op_id) -> bool`: Checks whether an operation exists and has completed.
- `record(event: OperationEvent) -> None`: Validates stage progression, updates the snapshot, enforces terminal guarantees, prunes finished operations, and safely dispatches events to registered subscribers.
- `subscribe(callback, *, op_id=None, workspace_id=None, replay=True) -> Callable[[], None]`: Registers a subscriber callback with optional operation or workspace filtering. When `replay=True`, immediately invokes the callback with current snapshots outside the lock. Returns an unsubscription callable.
- `list_operations(workspace_id=None) -> list[OperationEvent]`: Lists active snapshots, optionally filtered by workspace.
- `prune() -> None`: Manually evicts finished operations exceeding `max_history` (default: 1,000) or older than `ttl_seconds` (default: 3,600s).

## Server-Sent Events (SSE) streaming

The subsystem provides asynchronous generators yielding standard SSE formatted frames (`data: <json>\n\n`):

### Single-Operation Stream (`stream_operation_events`)

```python
async for chunk in stream_operation_events(registry, op_id):
    ...
```

- Subscribes specifically to events for `op_id` with `replay=True`.
- Yields SSE data chunks as the operation advances through pipeline stages.
- **Auto-Closure Invariant**: Automatically terminates (breaks from the loop and unsubscribes) immediately upon yielding a terminal event (`SUCCEEDED`, `FAILED`, `UNCHANGED`, etc.).
- If the operation is already terminal when subscribed, it yields the terminal event and terminates immediately.
- Raises `OperationNotFoundError` if `op_id` is unknown.

### Workspace-Wide Stream (`stream_workspace_operations`)

```python
async for chunk in stream_workspace_operations(registry, workspace_id, keepalive_interval=15.0):
    ...
```

- Subscribes to all operation events matching `workspace_id`.
- Replays all current snapshots in the workspace upon connection.
- **Persistence Invariant**: Remains open continuously across multiple completed operations.
- **Keepalive Heartbeat**: If no operation events occur within `keepalive_interval`, yields an SSE comment (`: keepalive\n\n`) to prevent HTTP proxies and load balancers from closing the connection.
- Cleans up subscriptions automatically when the consumer cancels or disconnects.

### Per-Operation Event Coalescing (`CoalescingQueue`)

To protect slow client connections from memory exhaustion and high latency, internal subscription queues utilize `CoalescingQueue`:
- Intermediate progress events for the same `op_id` within the same stage coalesce in-place into the latest event.
- Terminal events are never coalesced or dropped, guaranteeing clients always receive definitive final outcomes.
