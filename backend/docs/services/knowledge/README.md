# Knowledge base subsystem architecture

The knowledge base subsystem manages multi-tenant document ingestion, format normalization, structural chunking, dual dense and sparse vector indexing, SeaweedFS S3 object store versioning, and semantic retrieval. The implementation resides under [src/services/knowledge/](../../../src/services/knowledge/).

## Subsystem purpose

The knowledge base enables businesses to ingest domain documentation (such as return policies, product specifications, and branch schedules) and make it retrievable by customer-facing conversational agents. The subsystem guarantees tenant isolation, preserves atomic document formatting, maintains immutable version histories, and purges outdated vector points after document replacements.

It enforces three architectural mandates:

- Atomic structure preservation: Preserves paragraphs, tables, and code blocks intact rather than bisecting them across chunk boundaries.
- Multi-tenant boundary isolation: Every tenant workspace binds to an isolated S3 bucket (`ws-{workspace_id}`) and Qdrant collection (`ws-{workspace_id}`).
- Stale vector point purge: When a document is re-ingested or replaced, older vector points with a different `content_sha256` are purged immediately upon index completion.

## Implementation details and non-obvious behaviors

Detailed symbol signatures, parameter typing, and helper functions are declared directly in Python docstrings within [src/services/knowledge/](../../../src/services/knowledge/). The following non-obvious behaviors govern specific knowledge modules:

- **SeaweedFS bucket naming restriction (`document_store.py`)**: `validate_workspace_id` enforces `^[a-z0-9][a-z0-9-]{1,58}[a-z0-9]$` (3–60 lowercase alphanumeric characters and hyphens only, starting and ending with alphanumeric). SeaweedFS S3 bucket names reject uppercase characters and underscores.
- **Plaintext passthrough boundary (`pipeline.py`, `chunker.py`)**: TXT documents (`.txt`) carry no hierarchical structure and are ingested whole without AST or row splitting. If an oversized TXT document exceeds the context window of the configured embedding model, the embedder invocation fails and the document is marked as `FAILED`.
- **Soft target for structural chunking (`chunker.py`)**: `max_chunk_chars` (default 4000) acts as a soft budget for greedy block accumulation. Cohesive structures (paragraphs, tables, fenced code blocks) are preserved intact and are never bisected mid-paragraph or mid-row to conform to character limits. `StructureAwareChunker` emits lightweight `RawChunk` models decoupled from document identity and metadata stamping.
- **Admission gate concurrency regulation (`admission.py`)**: `AdmissionGate` runs strictly on the asyncio event loop to bound concurrent operations ($G, W, Q, E$) without consuming worker threads while waiting in queues. It enforces a strict acquisition hierarchy (Document Gate $\to$ Workspace Slot $\to$ Global Slot) to prevent deadlocks, claims a swappable shadow slot for directory batch jobs, and schedules global capacity via cross-workspace round-robin fair queueing. `QueueFullError` is a pure domain exception without HTTP dependencies.
- **Operations state machine and retention (`operations.py`)**: `OperationsRegistry` coordinates in-memory execution snapshots, enforces static stage progression per operation kind, guarantees exactly one terminal event, bounds historical finished operations via `max_history` and TTL pruning, and provides SSE streams (`stream_operation_events`, `stream_workspace_operations`) with per-operation event coalescing.
- **Thread-safe progress reporting (`reporter.py`)**: `ThreadSafeReporter` bridges synchronous worker thread execution in the `ThreadPoolExecutor` to the asyncio event loop via `loop.call_soon_threadsafe()`, maintaining monotonic sequence counters and safely swallowing subscriber exceptions.
- **Synchronous execution (`pipeline.py`)**: `IngestionPipeline` operates synchronously across all pipeline stages (`ingest_file`, `ingest_directory`, embedding, S3 storage, and Qdrant indexing) and does not currently expose an asynchronous interface entry point.

## Documentation index

- [Admission gate](admission.md): Concurrency bounding, swappable shadow slots, deadlock prevention, and cross-workspace fair queueing.
- [Operations registry](operations.md): In-memory lifecycle tracking, static stage progression, bounded retention, and SSE event streaming.
- [Reporter protocol](reporter.md): Thread-safe event reporting bridging worker execution to the asyncio event loop.
- [Ingestion pipeline](pipeline.md): End-to-end ingestion orchestrator coordinating normalization, chunking, embedding, storage, and indexing.
- [Hybrid retriever](retriever.md): Hybrid search with RRF fusion, dense similarity relevance gate, and tenant isolation.
- [Document store](document_store.md): S3 SeaweedFS storage adapter managing versioned blobs, directory manifests, and audit events.
- [Vector store](vector_store.md): Qdrant vector database adapter managing collection isolation, hybrid dense/sparse vector indexing, and stale point purges.
- [Embedder service](embedder.md): Dual dense (768d) and FastEmbed BM25 sparse vector generation service.
- [Structural chunker](chunker.md): Structure-aware chunking engine for hierarchical Markdown AST parsing and tabular row batching.
- [Document normalizer](normalizer.md): Format conversion service normalizing Markdown, HTML, PDF, CSV, and XLSX documents.
- [Frontmatter parser](frontmatter.md): Extracts and strips YAML frontmatter metadata from Markdown documents.
- [Data schemas](schemas.md): Data models, lifecycle enumerations, JSON Schemas, and example payloads for the knowledge subsystem.
