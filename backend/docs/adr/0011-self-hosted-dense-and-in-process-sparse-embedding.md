# Self-hosted dense endpoint and in-process sparse BM25

## Context

Knowledge Service produces dense semantic vectors and sparse BM25 vectors for hybrid retrieval across experimentation, automated tests, and runtime queries. Spending paid API budget on dense embeddings during early module experimentation and test loops would drain budget needed for downstream agent evaluation.

## Decision

Pair a self-hosted OpenAI-compatible dense embedding endpoint with in-process CPU sparse BM25 generation (`src/services/knowledge/embedder.py`, `src/services/knowledge/vector_store.py`):

- **Self-hosted dense endpoint**: Dense embeddings call a self-hosted OpenAI-compatible HTTP service (`embeddinggemma-2-text-270m`) instead of hosted OpenAI or Gemini embedding APIs.
- **Hardcoded 768d schema and task prompt templates**: `TARGET_VECTOR_DIMENSION = 768` (Cosine distance) is hardcoded across `embedder.py`, `vector_store.py`, and `pipeline.py` because the dense embedding model rarely changes. Gemma-aligned asymmetric task prompting (`EMBEDDING_USE_TASK_PROMPTING=True`) prepends indexing and query templates; all six Gemma task prompt templates (`search`, `qa`, `factchecking`, `classification`, `clustering`, and `similarity`) are exposed in configuration because wiring them is trivial, even though retrieval currently uses only `search`.
- **Client transport settings**: `OpenAIEmbeddings` sets `check_embedding_ctx_length=False` because OpenAI's `tiktoken` tokenizer does not match Gemma tokenization, and sets `max_retries=0` so explicit retries in `_retry_embed_call` emit consistent retry telemetry logs.
- **In-process FastEmbed BM25**: Sparse vectors run in-process using FastEmbed `Qdrant/bm25` (`disable_stemmer=True`, paired with Qdrant server-side `Modifier.IDF` and `vendored/pyvi` per ADR-0006) because `qdrant-client` supports it directly per official guidance and the model is lightweight enough not to warrant a separate service.

## Considered options

- Hosted OpenAI or Gemini embedding APIs: rejected to minimize spend during experimentation and tests and reserve API budget for agent evaluation.
- Running BM25 behind a dedicated microservice: rejected because the model is small and running it in-process avoids extra deployment overhead.
- Parameterizing vector dimension in configuration: deferred because switching dense models rarely happens and already requires rebuilding all collections.

## Consequences

- Iterative ingestion experiments and test runs incur minimal external API cost.
- Changing to a dense model with a different vector dimension requires updating `TARGET_VECTOR_DIMENSION`, recreating every `ws-{workspace_id}` Qdrant collection, recalibrating `kb_relevance_threshold`, and re-indexing all tenants.
- Known technical debt: `embedder.py` initializes `httpx.HTTPTransport(verify=False)` because the current embedding endpoint is not Transport Layer Security (TLS) terminated, and future TLS termination would likely use a Tailscale certificate whose verification setup was deferred; this is acknowledged development debt rather than an intentional security choice.
