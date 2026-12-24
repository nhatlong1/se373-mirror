# Knowledge base hybrid retriever

The knowledge retriever coordinates hybrid retrieval (dense semantic search and sparse BM25 keyword matching fused via Reciprocal Rank Fusion) and applies a dense cosine similarity relevance gate. Implementation resides in [src/services/knowledge/retriever.py](../../../src/services/knowledge/retriever.py).

## Retrieval contract

Knowledge retrieval is executed via `KnowledgeRetriever.query`:

```python
def query(
    workspace_id: str,
    query_text: str,
    top_k: int = 5,
    relevance_threshold: float | None = None,
    prefetch_limit: int = DEFAULT_PREFETCH_LIMIT,
    method: Literal["hybrid", "dense", "sparse"] = "hybrid",
    task: str = "search",
    coalesce: bool = True,
    max_chunks_per_doc: int = DEFAULT_MAX_CHUNKS_PER_DOC,
    doc_ids: list[str] | None = None,
) -> KnowledgeQueryResult
```

- Synchronous and thread-safe: The call is stateless and safe to execute across concurrent worker threads in a thread pool.
- Concurrency regulation: The query path bypasses `AdmissionGate` slots ($G, W, Q$) to prevent read starvation. Dense query embedding acquires a high-priority slot in `EmbeddingSlotGate` ($E$) to preempt waiting background ingestion batches. Sparse BM25 query encoding runs locally on CPU and does not acquire $E$.
- Validation rules:
  - `query_text` must not be empty or whitespace-only.
  - `top_k` must be an integer greater than or equal to 1.
  - `relevance_threshold` must be a float bounded in [0.0, 1.0].
  - `prefetch_limit` must be greater than or equal to `top_k`.
  - `method` must be one of `"hybrid"`, `"dense"`, or `"sparse"`.
  - `max_chunks_per_doc` must be a non-boolean integer greater than or equal to 1.
  - `workspace_id` must conform to standard workspace identifier constraints via `validate_workspace_id`.
  - `doc_ids` (optional): Normalized via `normalize_doc_ids` (trimmed, blank-dropped, deduplicated preserving order). When supplied, candidates are restricted to matching documents both in Qdrant query filters and defensively after deserialization, while retaining normal dense relevance gating. Supplying an empty or blank-only list short-circuits immediately to `INSUFFICIENT_KNOWLEDGE` with zero embedding or Qdrant calls.
- Tenant isolation: The target Qdrant collection is derived exclusively as `ws-{workspace_id}`. No cross-workspace queries are permitted. If a collection does not exist, `INSUFFICIENT_KNOWLEDGE` is returned with zero chunks without raising an error.

## Search method routing (`hybrid`, `dense`, `sparse`)

`KnowledgeRetriever.query` dispatches strictly according to `method`:

- **`"hybrid"` (default):** Executes a single Qdrant `query_points` request with dense prefetch (`dense` vector index, limit `prefetch_limit`), sparse prefetch (`sparse` vector index using `prepare_sparse_text`, limit `prefetch_limit`), and Reciprocal Rank Fusion (`models.Fusion.RRF`, k = 2), returning `with_payload=True` and `with_vectors=["dense"]`.
- **`"dense"`:** Executes `VectorStore.dense_query` against the `dense` vector index without invoking `embed_sparse_query`, returning `with_payload=True` and `with_vectors=["dense"]`.
- **`"sparse"`:** Executes `VectorStore.sparse_query` against the `sparse` vector index (with `with_vectors=["dense"]`). When `relevance_threshold > 0.0`, computes dense query embedding (`embed_query`) and filters candidates via dense cosine similarity. When `relevance_threshold == 0.0`, bypasses `embed_query` and dense cosine gating completely for pure CPU sparse retrieval, reporting bounded `similarity = 0.0` on returned `RetrievedChunk` items.

## Relevance gate semantics

As documented in [docs/adr/0004-relevance-gate-on-dense-similarity.md](../../adr/0004-relevance-gate-on-dense-similarity.md), Reciprocal Rank Fusion (RRF) scores are strictly relative to query rank (for k = 2, the top result always receives 1/(2+0) = 0.5) and cannot indicate absolute query relevance or detect out-of-knowledge questions.

The retriever separates ranking from admission (unless bypassed by `method="sparse"` with `relevance_threshold == 0.0`):

1. Cosine similarity computation: For every candidate (at pre-gate zero-based position `fused_rank`), the retriever computes the cosine similarity between the query dense vector and the candidate stored dense vector. This calculation applies to all hybrid and sparse-gated candidates, including those discovered exclusively through sparse BM25 matching.
2. Membership filtering: A candidate is retained if and only if its cosine similarity is greater than or equal to `relevance_threshold` (when `None`, resolved from `load_agent_config(workspace_id).kb_relevance_threshold`, default `0.65`).
3. Order preservation and truncation: Retained candidates maintain their pre-gate RRF/branch ordering and are truncated to `top_k`.
4. Typed outcome: If at least one candidate passes the gate, status `RETRIEVED` is returned with the compact list of `RetrievedChunk` models. If no candidate satisfies the threshold, status `INSUFFICIENT_KNOWLEDGE` is returned with an empty chunk list.

## Chunk coalescing and document diversification

When querying dense and hybrid indexes across diverse policy or catalogue documents, multiple chunks originating from the same verbose or granular document often achieve high similarity scores. In high-prefetch retrieval pipelines, this causes "document overcrowding", where redundant adjacent chunks from a single document exhaust the available `top_k` slots and crowd out other highly relevant documents.

To resolve overcrowding without introducing slow rerankers (such as cross-encoders which add significant CPU/GPU inference latency), `KnowledgeRetriever` incorporates deterministic in-memory chunk coalescing (`coalesce_retrieved_chunks`):

1. **Document grouping and rank preservation**: Gated candidate chunks that pass the relevance threshold are grouped by `doc_id`. The order of distinct documents is determined strictly by the first-seen rank of any chunk from that document, preserving RRF fusion priority.
2. **Capped accumulation and diversification**: For each document, at most `max_chunks_per_doc` (default 2) candidate chunks are retained. Any excess chunks ($> \text{max\_chunks\_per\_doc}$) are dropped from the result set. Dropping redundant chunks naturally promotes subsequent, distinct documents up the ranking queue into the final `top_k` window.
3. **Seam-delimited text merging**: Within each retained document group, chunks are sorted by their original `chunk_index`. Their textual contents are concatenated using explicit seam delimiters designed for clear distinction by downstream RAG LLM readers:
   ```text
   === CHUNK {chunk_index} RELEVANCY SCORE {similarity:.2f} ===
   {location breadcrumb if available}

   {chunk page_content}
   ```
4. **Metadata propagation and coalesced indices**: The resulting synthesized chunk adopts the highest similarity score in the document group, the best fused rank, inherits metadata fields from the primary (highest-ranked) chunk, and populates retrieval-only `RetrievedChunk.coalesced_chunk_indices` with every merged chunk index in seam order (`list[int]`, defaulting to `[]` when uncoalesced) without modifying Qdrant-stored `ChunkMetadata`.
5. **Configurable toggle**: Coalescing is enabled by default (`coalesce=True`). Callers may bypass coalescing (`coalesce=False`) to receive raw, unmerged individual chunks up to `top_k`.

## Single-version isolation and expired documents

Single-version isolation is enforced across both storage and retrieval so a concurrent Knowledge Query never surfaces chunks from two versions of the same document simultaneously and never exposes a partially upserted version:

- **Staged visibility gate**: `VectorStore` query methods (`dense_query`, `sparse_query`, and `hybrid_query`, including both `Prefetch` branches in hybrid search) apply a `must_not` filter on `is_staging == True`. Newly upserted points remain hidden while staging and legacy points lacking the `is_staging` payload field remain queryable without collection backfill.
- **Activate-before-purge cutover**: `IngestionPipeline._index_and_activate` writes disjoint version- and generation-scoped point IDs with `staging=True`, activates the complete new generation via `VectorStore.activate_document_chunks` (`is_staging=False`, `wait=True`), and then purges obsolete versions, prior generations, and orphaned staging points via `VectorStore.delete_stale_chunks`. This eliminates mid-upsert partial exposure and avoids any dark window during replacement, rollback, or same-content reindex.
- **Retriever-side single-version pinning**: During the brief window between activation and `delete_stale_chunks` (or after an interrupted purge), both versions may temporarily have `is_staging=False`. Before coalescing and `top_k` truncation, `KnowledgeRetriever.query` runs `pin_single_version_per_doc` to pin each `doc_id` to the version identity `(content_sha256, index_generation)` of its highest-ranked passing candidate and discard chunks from any other version of that `doc_id`. `coalesce_retrieved_chunks` enforces the same pinning invariant defensively so contradictory passages from two versions are never merged into one `RetrievedChunk`.
- **Retraction**: Retracting a document executes `VectorStore.delete_document_chunks`, immediately purging all active and staged points for that `doc_id` from Qdrant.

## Bounded ordered chunk reader (`read_chunks`)

For targeted reading of a known document without dense cosine similarity gating (such as compact CSV price tables for counting or numeric filtering), `KnowledgeRetriever` exposes `read_chunks`:

```python
def read_chunks(
    workspace_id: str,
    doc_id: str,
    start_chunk: int = 0,
    limit: int = DEFAULT_READ_CHUNKS_LIMIT,
) -> ChunkReadResult
```

- **Default limit and validation**: `DEFAULT_READ_CHUNKS_LIMIT = 10`. Validates `workspace_id` via `validate_workspace_id`. Blank `doc_id`, negative `start_chunk`, or non-positive `limit` short-circuits immediately to an empty `ChunkReadResult` with `total_chunks = 0` and zero Qdrant calls.
- **No embedding or dense gating**: Does not call `embed_query` or `embed_sparse_query`. Returned `RetrievedChunk` items carry `similarity = 0.0` and sequential zero-based `fused_rank` within the returned slice.
- **Two-phase bounded fetch**:
  1. **Metadata-only pin scan**: Calls `VectorStore.scroll_document_chunks(..., with_payload=READ_PIN_PAYLOAD_FIELDS)` fetching only `doc_id`, `content_sha256`, `index_generation`, `version`, `indexed_at`, and `chunk_index` (no `page_content` or vectors). Validates records against `_ChunkPinMetadata`, drops foreign `doc_id` or corrupt entries, and pins globally to the single active version identity `(content_sha256, index_generation)` ordered by `indexed_at` descending (primary, so rollback cutovers `v2 -> v1` with newer `indexed_at` select the rolled-back version), `version` descending (secondary), and `chunk_index` ascending (tertiary). Computes exact `total_chunks` for the pinned version and short-circuits with `chunks = []` if no pinned chunk index falls inside `[start_chunk, start_chunk + limit)`.
  2. **Bounded full-payload fetch**: Calls `VectorStore.scroll_document_chunks(..., start_chunk=safe_start, end_chunk=safe_start + limit, content_sha256=pinned_sha, index_generation=pinned_gen, with_payload=True)` so full chunk bodies are loaded only for the requested window. Deserializes via `RetrievedChunk.from_record`, defensively enforces `doc_id`, pinned `(content_sha256, index_generation)`, and `chunk_index` range, and returns chunks sorted by `chunk_index` ascending.
- **Cutover safety and tenant isolation**: Excludes staged points (`is_staging == True`) and restricts lookups exclusively to `ws-{workspace_id}`. During overlapping shrinking or rollback cutovers, Phase 1 prevents trailing chunks of an older version from leaking into out-of-range slices.

## KnowledgeService integration and HTTP route

The synchronous `KnowledgeRetriever.query` is wrapped and exposed asynchronously by the domain facade:

- `KnowledgeService.query`: An async method that dispatches `KnowledgeRetriever.query` to the service-owned worker pool (`ThreadPoolExecutor`) without acquiring `AdmissionGate` slots ($G, W, Q$).
- Singletons: `KnowledgeService` manages shared instances of `QdrantClient`, `VectorStore`, and `KnowledgeEmbedder` (with `EmbeddingSlotGate(capacity=E)`), injecting them into both `IngestionPipeline` and `KnowledgeRetriever`. On service shutdown, `KnowledgeService.close` gracefully cancels tasks, shuts down the thread pool, and closes the shared `QdrantClient`.
- HTTP route: `POST /api/v1/kb/query` (canonical; `/api/kb/query` mounted as alias), requiring `X-Workspace-ID` tenant header, accepting `KnowledgeQueryRequest` and returning `KnowledgeQueryResult` with HTTP 200 for both `RETRIEVED` and `INSUFFICIENT_KNOWLEDGE`. Invalid request body fields return RFC 9457 HTTP 422, and missing or invalid `X-Workspace-ID` headers return RFC 9457 HTTP 400.

