# Thread-safe event reporter and lifecycle protocol

The reporter module defines the interface and implementation for bridging synchronous, thread-pool-executed knowledge operations to the `asyncio` event loop. It is implemented in [src/services/knowledge/reporter.py](../../../src/services/knowledge/reporter.py).

## Subsystem purpose and architectural role

Ingestion pipeline operations (file normalization, structural chunking, embedding, S3 writes, Qdrant indexing) run synchronously on dedicated background threads within the service's `ThreadPoolExecutor`.

To notify the asynchronous presentation layer (FastAPI SSE streams and WebSocket connections) without blocking worker threads or corrupting asyncio event loop state, the pipeline communicates exclusively through the `Reporter` protocol.

## Public seams and protocol definitions

### `Reporter` Protocol

A lightweight, `@runtime_checkable` protocol that decouples pipeline logic from event loop mechanics:

```python
@runtime_checkable
class Reporter(Protocol):
    def report(
        self,
        stage: OperationStage,
        *,
        progress: tuple[int, int] | None = None,
        doc_state: DocumentState | None = None,
        version: int | None = None,
    ) -> None:
        """Report a non-terminal stage progression update from a worker thread."""
        ...

    def report_terminal(
        self,
        status: OperationStatus,
        *,
        stage: OperationStage | None = None,
        progress: tuple[int, int] | None = None,
        failed_stage: OperationStage | None = None,
        error: ErrorInfo | None = None,
        doc_state: DocumentState | None = None,
        version: int | None = None,
    ) -> None:
        """Report a terminal completion status (SUCCEEDED, FAILED, UNCHANGED, etc.)."""
        ...
```

### `ThreadSafeReporter` Implementation

Concrete reporter class instantiated per operation by `KnowledgeService`:
- Owns a reference to the active `asyncio.AbstractEventLoop` and an event dispatch callback.
- Computes monotonic sequence numbers (`seq: int`) under an internal thread lock.
- Derives `stage_index` and `stage_count` based on the operation's `STAGE_SEQUENCES` definition.
- Schedules callback dispatch on the event loop via `loop.call_soon_threadsafe()`.

## Non-obvious behaviors and design invariants

1. **Zero Worker Thread Blocking**: Calling `report()` or `report_terminal()` performs synchronous event model construction and hands off the pointer to the event loop. Worker threads never block awaiting subscriber consumption.
2. **Exception Isolation**: If a registered subscriber callback raises an unhandled exception during event processing on the event loop, `ThreadSafeReporter` logs the error and swallows it. Subscriber errors never bubble back to fail an in-flight operation.
3. **Closed-Loop Protection**: If an operation attempts to report after the application event loop has shut down or closed, the dispatch call is cleanly skipped to prevent `RuntimeError` crashes during application teardown.
