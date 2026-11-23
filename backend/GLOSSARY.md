# Knowledge Service

Unified domain service managing tenant document lifecycle, S3-compatible version storage, vector indexing, and progress observability.

## Language

**Knowledge Service**:
The unified domain service managing workspace document lifecycles, vector indices, S3 document storage, operations tracking, and querying.
_Avoid_: Knowledge Ingestion Service, Knowledge Facade, Ingestion Pipeline

**Admission Gate**:
The in-memory, event-loop-bound concurrency and quota regulator that bounds global operations (G), workspace operations (W), and document queue depth (Q).
_Avoid_: Thread lock, Mutex pool

**Embedding Slot Gate**:
The two-priority concurrency regulator that bounds active dense embedding requests (E) while granting Knowledge Queries priority over waiting document ingestion batches.
_Avoid_: Embedding semaphore, Embedding lock

**Operation**:
A tracked, stateful unit of work within a workspace possessing an operation ID, a monotonic stage progression, and observable progress events.
_Avoid_: Job, Task (when referring to tracked work units)

**Directory Task**:
A composite container operation that orchestrates batch document ingestion across a directory; functions as an internal limit-aware scheduler that meters child file ingestion to at most W concurrent operations without triggering rejection errors.
_Avoid_: Directory job, Batch pipeline

**Document Gate**:
Per-document mutual exclusion construct ensuring only one mutating operation executes per document key at any given time.
_Avoid_: Document lock, File lock

**Document Identity (`doc_id`)**:
The unique identifier of a document, defined strictly as the relative POSIX path from the ingestion root, NFC-normalized.
_Avoid_: Filename, File URI, Document Name

**Shadow Slot**:
A capacity reservation acquired by a composite Directory Task within a workspace's concurrency quota (W), which is swappable with its child file operations to prevent deadlocks between parent orchestration and child execution.
_Avoid_: Lock reservation, Thread token

**Fair Queueing**:
Cross-workspace scheduling mechanism ensuring global concurrency slots (G) and embedding capacity (E) are allocated fairly across active workspaces, preventing large batch uploads in one workspace from starving other workspaces.
_Avoid_: Global FIFO, Greedy scheduling

**No-Op Ingestion (`UNCHANGED`)**:
Organic pipeline fast-path where candidate content whose SHA-256 matches the latest or active version in manifest.json terminates immediately at stage ACCEPTED with status UNCHANGED, bypassing parsing, embedding, and storage writes.
_Avoid_: Skip-check, Cache hit

**Reconcile**:
An idempotent background or maintenance procedure that repairs state drift between S3 manifests, directory caches (index.json), and Qdrant vector collections after process crashes or failed indexing runs.
_Avoid_: Sync, Re-sync, Recovery script

**Completeness Check**:
Invariant verification asserting that the count of Qdrant vector points for a document matches chunk_count in meta.json and that all point content hashes match the manifest active_sha256.
_Avoid_: Healthcheck, Point validation

### Querying

**Knowledge Query**:
A read-only retrieval request for passages from one workspace's indexed knowledge, answered either with ranked Retrieved Chunks or with Insufficient Knowledge.
_Avoid_: Semantic query, Search request, RAG call

**Hybrid Search**:
Retrieval that combines semantic similarity with exact keyword matching and merges both rankings into one order by reciprocal rank fusion.
_Avoid_: Semantic search (when both signals are meant), Keyword search

**Relevance Threshold**:
The minimum semantic similarity between a query and a passage for that passage to be returned; a parameter of each Knowledge Query, independent of fused rank.
_Avoid_: Score cutoff, RRF threshold, Confidence

**Document Coalescing**:
The merge of a document's Retrieved Chunks into a single Retrieved Chunk, so each document occupies at most one slot in a Knowledge Query result.
_Avoid_: Deduplication, Reranking, Chunk aggregation, Coalescing window

**Chunk Cap**:
The maximum number of Retrieved Chunks one document may contribute to Document Coalescing; chunks beyond the cap are discarded before merging and are never returned. It bounds the text carried per document, not the number of documents in a result.
_Avoid_: Coalescing factor, Coalescing window, Diversity limit

**Retrieved Chunk**:
An indexed passage returned by a Knowledge Query that meets the Relevance Threshold, carrying the document identity and section location needed for a citation.
_Avoid_: Hit, Search result, Point

**Insufficient Knowledge**:
The Knowledge Query outcome in which no passage meets the Relevance Threshold; a normal outcome that leads to the "chưa có thông tin" reply and a ticket offer, not a fault.
_Avoid_: No-results error, Out-of-domain error, Empty result

**Knowledge Gate**:
The runtime mediation component sitting between the retriever and the agent loop that bounds safe parameters, transforms internal retrieval payloads into customer-facing tool DTOs, and manages turn-level citation provenance.
_Avoid_: Retrieval middleware, Search wrapper

**Citation**:
An inline provenance anchor formatted as `[Nguồn: {title} | Mục: {section}]` (or `[Nguồn: {title}]` when section breadcrumbs are absent) appended to factual assertions in customer-facing replies, anchoring claims to indexed policy documents.
_Avoid_: Reference, Source tag, Attribution

**Expired Document**:
A document version that can no longer be retrieved because the document was retracted or superseded by a newer indexed version; no date-based expiry exists.
_Avoid_: Outdated document, Stale document

**Word Segmentation**:
Grouping contiguous multi-syllable Vietnamese words into single lexical units (`miễn phí`, `bảo lưu`) while leaving alphanumeric codes unjoined by compound rules, so lexical search matches complete Vietnamese semantic terms rather than isolated syllables.
_Avoid_: Compound Expansion, Unigram Splitting

