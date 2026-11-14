# Knowledge embedder module specification

This document specifies the dual dense and sparse embedding service that transforms chunk texts into vector representations for hybrid retrieval. The implementation resides in [src/services/knowledge/embedder.py](../../../src/services/knowledge/embedder.py).

## Module overview

The `services.knowledge.embedder` module provides vector generation across dense and sparse models:

- Dense vectors: Generates 768-dimensional semantic embeddings via OpenAI-compatible API endpoints using `langchain_openai.OpenAIEmbeddings`.
- Sparse vectors: Generates BM25 term frequency-inverse document frequency (TF-IDF) sparse coordinate arrays using `fastembed.SparseTextEmbedding("Qdrant/bm25", disable_stemmer=True)` without English stemmer or stopword interference on Vietnamese text.
- Text preparation: Normalizes and expands Vietnamese text and identifier tokens (`prepare_sparse_text`) before sparse encoding.
- Concurrency regulation: Priority `EmbeddingSlotGate` ($E$) regulates dense embedding calls, giving high-priority user query embeddings preemption over low-priority document ingestion batches.

- Source path: [src/services/knowledge/embedder.py](../../../src/services/knowledge/embedder.py)
- Dependencies: `logging`, `re`, `threading`, `unicodedata`, `typing.Any`, `langchain_openai.OpenAIEmbeddings`, `fastembed.SparseTextEmbedding`, [src/core/config.py](../../../src/core/config.py), [src/services/knowledge/schemas.py](../../../src/services/knowledge/schemas.py), [src/utils/text.py](../../../src/utils/text.py)

## Sparse-text preparation: prepare_sparse_text

A unified preparation function applied identically to document chunk texts in `embed_sparse_texts` and query strings in `embed_sparse_query`. Stored `page_content` and texts sent to the dense embedder remain unmodified.

```python
def prepare_sparse_text(text: str) -> str:
```

### Transformation rules

1. Unicode NFC normalization and lowercasing.
2. Candidate token spans are extracted matching `[^\W_]+(?:[-/._][^\W_]+)*` (outer punctuation stripped before span evaluation). Underscores in the base text are replaced with spaces so that `SP_001` yields sub-tokens `sp` and `001` identically to `SP-001`.
3. Every original sub-token is retained.
4. For every candidate span:
   - Vietnamese diacritics: appends the accent-folded form (diacritics removed; `đ` becomes `d` via `utils.text.fold`). Example: `đổi trả` appends `doi tra`.
   - Internal separators: for tokens containing `-`, `/`, `.`, or `_` between alphanumeric characters, appends the compacted form with separators removed. Example: `SP-001` and `SP_001` append `sp001`.
   - Both diacritics and separators: for tokens containing both diacritics and internal separators (e.g., `QĐ-01`, `đổi-trả`), appends the combined accent-folded and compacted form (`qd01`, `doitra`).
5. Spans without diacritics or separators remain unchanged.

## Class specification: EmbeddingSlotGate

`EmbeddingSlotGate` regulates concurrent HTTP access to embedding model endpoints up to capacity $E$, prioritizing real-time user query embeddings over background ingestion batches.

```python
class EmbeddingSlotGate:
```

### Initializer: __init__

```python
def __init__(self, capacity: int = 5) -> None:
```

- Parameters:
  - `capacity` (`int`): Maximum concurrent dense embedding calls allowed ($E$). Must be $\ge 1$.

### Concurrency and priority semantics

- Priority preemption: High-priority query calls (`embed_query`) increment `query_waiters` and wait on a condition variable until `active < capacity`. Arriving queries steal the very next freed slot ahead of waiting ingestion batches.
- Per-batch acquisition: Document ingestion (`embed_texts`) acquires and releases an embedding slot per HTTP batch (`batch_size=32`), waiting until `active < capacity and query_waiters == 0`. It releases the slot immediately after each batch request completes so that any waiting query preempts the next batch.
- Operating system sleep: Waiting threads sleep via `threading.Condition(threading.Lock())` (`wait()`), consuming zero CPU cycles (no spinlocks or busy-wait polling).
- CPU sparse bypass: Local CPU sparse encoding (`embed_sparse_texts`, `embed_sparse_query`) executes entirely on the host CPU and does not acquire `EmbeddingSlotGate`.

## Module-level constants

- `TARGET_VECTOR_DIMENSION`: `768`. Strict coordinate dimension for dense embeddings. Enforced by runtime assertions before upserting into Qdrant.

## Class specification: KnowledgeEmbedder

`KnowledgeEmbedder` encapsulates dense and sparse embedding clients.

```python
class KnowledgeEmbedder:
```

### Initializer: __init__

```python
def __init__(
    self,
    endpoint_url: str | None = None,
    model_name: str | None = None,
    api_key: str | None = None,
    batch_size: int = 32,
    sparse_model: Any | None = None,
    slot_gate: EmbeddingSlotGate | None = None,
    embedding_limit: int = 5,
) -> None:
```

- Parameters:
  - `endpoint_url` (`str | None`): OpenAI-compatible embedding service base URL. Falls back to `SETTINGS.embedding_endpoint`.
  - `model_name` (`str | None`): Embedding model identifier. Falls back to `SETTINGS.embedding_model`.
  - `api_key` (`str | None`): API authentication key. Falls back to `SETTINGS.openai_api_key` or `"none"`.
  - `batch_size` (`int`): Batch size for text embedding requests (default `32`).
  - `sparse_model` (`Any | None`): Custom or mock sparse model instance. If omitted, initializes `SparseTextEmbedding("Qdrant/bm25", disable_stemmer=True)`.
  - `slot_gate` (`EmbeddingSlotGate | None`): Shared slot gate instance. If omitted, initializes `EmbeddingSlotGate(capacity=embedding_limit)`.
  - `embedding_limit` (`int`): Concurrency capacity for default slot gate (default `5`).
- Exceptions raised:
  - `ValueError`: If `endpoint_url` or `model_name` is empty or missing.

### Method specifications

#### Method: embed_texts

```python
def embed_texts(self, texts: list[str]) -> list[list[float]]:
    """Generate embeddings for a list of document chunk texts in batches.

    Args:
        texts: List of chunk text strings.

    Returns:
        List of embedding coordinate vectors (each length 768).
    """
```

- Parameters:
  - `texts` (`list[str]`): Array of text strings to embed.
- Concurrency:
  - Acquires and releases `slot_gate.batch_slot()` once per HTTP batch (`batch_size=32`).
- Return value:
  - `list[list[float]]`: Matrix of float coordinates, where each row has length 768.
- Exceptions raised:
  - `ValueError`: If the returned vector dimension differs from `TARGET_VECTOR_DIMENSION` (`768`).

#### Method: embed_sparse_texts

```python
def embed_sparse_texts(self, texts: list[str]) -> list[SparseVector]:
    """Generate sparse BM25 vectors for chunk texts in batches.

    Args:
        texts: List of chunk text strings.

    Returns:
        List of SparseVector objects with indices and values.
    """
```

- Parameters:
  - `texts` (`list[str]`): Array of chunk text strings. Texts are preprocessed via `prepare_sparse_text` before tokenization.
- Concurrency:
  - Executes locally on CPU; does not acquire `EmbeddingSlotGate`.
- Return value:
  - `list[SparseVector]`: List of [SparseVector](schemas.md#class-specification-sparsevector) objects containing sparse `indices` (`list[int]`) and `values` (`list[float]`).

#### Method: embed_sparse_query

```python
def embed_sparse_query(self, query: str) -> SparseVector:
    """Generate sparse BM25 vector for a single query string.

    Args:
        query: User query text string.

    Returns:
        SparseVector with unit weights per distinct token.
    """
```

- Parameters:
  - `query` (`str`): Single query text string. Preprocessed via `prepare_sparse_text` before calling FastEmbed `query_embed`.
- Concurrency:
  - Executes locally on CPU; does not acquire `EmbeddingSlotGate`.
- Return value:
  - [SparseVector](schemas.md#class-specification-sparsevector) with unit weights per distinct token index.

#### Method: embed_query

```python
def embed_query(self, query: str) -> list[float]:
    """Generate embedding for a single user query."""
```

- Parameters:
  - `query` (`str`): Single search query string.
- Concurrency:
  - Acquires high-priority `slot_gate.query_slot()`, preempting waiting document ingestion batches.
- Return value:
  - `list[float]`: 768-dimensional dense vector coordinates.

## Mandatory post-deployment re-index requirement

> [!WARNING]
> Sparse preparation changes (`prepare_sparse_text`) and disabling the English Snowball stemmer (`disable_stemmer=True`) alter the sparse token IDs and IDF coordinate spaces generated for BM25 vectors. Previously indexed sparse vectors in Qdrant collections will be incompatible with newly generated query vectors.
>
> Following deployment of these changes, operators MUST trigger a re-index for every `ACTIVE` document across all workspaces using the existing `reindex` discrete lifecycle operation (`POST /api/v1/workspaces/{workspace_id}/documents/{doc_id}/reindex`). Until re-indexed, sparse keyword ranking on existing documents may experience degraded recall.
