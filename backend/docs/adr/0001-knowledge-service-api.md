# Knowledge Service API

## Context
The Knowledge Service handles compute-intensive CPU parsing (Mistletoe AST, MarkItDown, PyMuPDF, OpenPyXL) and synchronous network I/O with S3 and Qdrant. Running synchronous blocking operations inside async FastAPI handlers blocks the event loop, while naive in-memory threading mutexes inside `DocumentStore` forced file-by-file serialization across concurrent requests.

## Decision
We adopt a YARN-style architecture where asynchronous concurrency exists strictly at the `KnowledgeService` and `AdmissionGate` layer:

1. **Unified Domain Facade**:
   - `KnowledgeService` is the sole public domain interface for document lifecycles (`ingest_file`, `ingest_directory`, `index`, `rollback`, `retract`, `delete`), read operations (`list_documents`, `get_document`, `list_versions`, `read_version`), and queries.
   - `AdmissionGate` is **not** a public interface; it is an internal concurrency controller owned by `KnowledgeService`.
   - Read operations except query (`list_documents`, `get_document`, `read_version`) completely bypass `AdmissionGate`, executing without acquiring mutation gates.

2. **Why AdmissionGate Operates on the Asyncio Event Loop**:
   - **Zero Worker Threads Consumed While Waiting**: Enqueueing and concurrency bounding ($G, W, Q, E$) occur strictly on the asyncio event loop using `asyncio.Event` and semaphores. If a document or workspace is busy, the waiting request suspends its coroutine on the event loop without claiming an operating system thread from `ThreadPoolExecutor`.
   - **Thread Pool Starvation Prevention**: A dedicated `ThreadPoolExecutor` (capacity $\ge G$) is owned by `KnowledgeService`. OS worker threads are only dispatched (`loop.run_in_executor`) *after* all admission gates are acquired, ensuring worker threads exclusively perform CPU parsing or synchronous storage I/O and never sit idle waiting in a queue.
   - **Mutex-Free Atomicity**: Checking queue limits and updating admission state execute synchronously on the single-threaded event loop with zero `await` expressions, guaranteeing race-free mutations without threading mutexes.

3. **Domain and HTTP Presentation Layer Decoupling**:
   - Domain admission errors such as `QueueFullError` are pure domain exceptions containing structured context (`workspace_id`, `doc_id`, `limit`).
   - They contain no HTTP status codes, headers, or Starlette/FastAPI dependencies.
   - HTTP 429 `Too Many Requests` and RFC 9457 Problem Details envelopes are mapped exclusively at the FastAPI route and centralized exception handler layer.

4. **Thread-Safe Progress Forwarding**:
   - Synchronous pipeline workers report progress non-blockingly via `Reporter` bridging to the event loop using `loop.call_soon_threadsafe()`.

## Consequences
- Eliminates thread starvation and event loop lag without requiring an asynchronous rewrite of underlying parsers or client adapters.
- In-memory threading mutexes in `DocumentStore` are completely eliminated.
- Clean architectural decoupling: domain layer remains transport-agnostic, while HTTP presentation handles HTTP 429 status codes and headers.
- S3 client connection pool must be configured with `max_pool_connections >= G` to prevent pool exhaustion in worker threads.
- `AdmissionGate` coordinates concurrency only within one process event loop. It is not a cross-process or cross-instance lock; Qdrant writers in other processes must be coordinated by storage-side generation, lease, or ownership rules.
