# Knowledge Service API

## Context

The Knowledge Service handles CPU-intensive document parsing (Mistletoe, MarkItDown, PyMuPDF, and OpenPyXL) and synchronous network calls with S3 and Qdrant. Running synchronous blocking operations inside async FastAPI handlers stalls the event loop, while earlier per-document threading mutexes inside `DocumentStore` forced file-by-file serialization across concurrent requests.

## Decision

Adopt a YARN-style concurrency architecture where asynchronous admission control lives at the `KnowledgeService` and `AdmissionGate` layer, paired with two dedicated worker thread pools and a query-preempting embedding gate:

1. **Unified domain facade and read and query bypass**:
   - `KnowledgeService` (`src/services/knowledge/service.py`) is the sole public domain interface for document lifecycles (`ingest_file`, `ingest_directory`, `reindex`, `rollback`, `retract`, `delete`), metadata reads (`list_documents`, `get_document`, `list_versions`, `read_version`), and `query`.
   - `AdmissionGate` (`src/services/knowledge/admission.py`) is an internal concurrency controller owned by `KnowledgeService`, not a public interface.
   - Both metadata reads and `query` bypass `AdmissionGate` so read paths never wait behind mutating admission queues.
   - `KnowledgeService` maintains two dedicated `ThreadPoolExecutor` pools: `_executor` for ingestion, mutations, and S3 reads, and `_query_executor` dedicated exclusively to `query`. Although `AdmissionGate` protects the dense embedding bottleneck, ingestion tasks that finish embedding still hold `_executor` threads briefly during S3 storage and Qdrant indexing before releasing; a separate query pool ensures live customer queries execute immediately without waiting behind trailing ingestion steps.

2. **Event-loop `AdmissionGate` and worker-thread `EmbeddingSlotGate`**:
   - `AdmissionGate` operates strictly on the asyncio event loop for global (`G`), workspace (`W`), and per-document queue (`Q`) limits using `asyncio.Event` and semaphores. Waiting mutations suspend on the event loop without consuming worker threads, and queue-limit checks execute synchronously with zero `await` expressions to guarantee race-free mutations without threading mutexes. Worker threads (`loop.run_in_executor`) execute CPU parsing and synchronous storage calls only after all admission gates are acquired.
   - Dense embedding concurrency (`E`) moved out of the unused `AdmissionGate.embed_semaphore` into `EmbeddingSlotGate` (`src/services/knowledge/embedder.py`), backed by `threading.Lock` and `threading.Condition`. `EmbeddingSlotGate` gives live `Knowledge Query` embeddings strict preemption priority over waiting ingestion batches (`batch_size=32`), acquiring and releasing slots between HTTP batches.

3. **Domain and HTTP presentation layer decoupling**:
   - Domain admission errors such as `QueueFullError` are pure domain exceptions carrying structured context (`workspace_id`, `doc_id`, `limit`) without HTTP status codes, headers, or FastAPI dependencies.
   - HTTP 429 `Too Many Requests` and RFC 9457 Problem Details envelopes are mapped exclusively at the FastAPI route and centralized exception handler layer (`src/core/exceptions.py`).

4. **Thread-safe progress forwarding**:
   - Synchronous pipeline workers report progress non-blockingly via `Reporter` (`ThreadSafeReporter`), bridging to the event loop using `loop.call_soon_threadsafe()`.

## Consequences

- Thread-pool starvation and event-loop lag are eliminated without rewriting underlying parsers or storage clients asynchronously.
- Per-document threading mutexes in `DocumentStore` are eliminated, while a narrow per-workspace `threading.Lock` (`_WORKSPACE_INDEX_LOCKS` in `src/services/knowledge/document_store.py`) remains necessary because `index.json` is a genuinely contested shared S3 object across concurrent operations in the same workspace.
- The domain layer remains transport-agnostic while HTTP presentation owns status codes and error envelopes.
- S3 client `max_pool_connections` must be configured to at least `G` (default `DocumentStore` pool size is `10`) to prevent connection pool exhaustion in worker threads.
- `AdmissionGate`, `EmbeddingSlotGate`, and `_WORKSPACE_INDEX_LOCKS` coordinate concurrency only within one process event loop and interpreter; Qdrant writers in separate processes must be coordinated by storage-side generation, lease, or ownership rules.
