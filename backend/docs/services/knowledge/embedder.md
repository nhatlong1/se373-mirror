# Knowledge embedder module specification

This document specifies the dual dense and sparse embedding service that transforms chunk texts into vector representations for hybrid retrieval. The implementation resides in [src/services/knowledge/embedder.py](../../../src/services/knowledge/embedder.py).

## Module overview

The `services.knowledge.embedder` module provides vector generation across dense and sparse models:

- Dense vectors: Generates 768-dimensional semantic embeddings via OpenAI-compatible API endpoints using `langchain_openai.OpenAIEmbeddings`.
- Sparse vectors: Generates BM25 term frequency-inverse document frequency (TF-IDF) sparse coordinate arrays using `fastembed.SparseTextEmbedding("Qdrant/bm25", disable_stemmer=True)` without English stemmer or stopword interference on Vietnamese text.
- Text preparation: Applies strict Vietnamese word segmentation (`ViTokenizer.tokenize` via forked `vendored/pyvi` and `underthesea-core`) plus scoped identifier hyphen normalization (`prepare_sparse_text`) before sparse encoding.
- Concurrency regulation: Priority `EmbeddingSlotGate` ($E$) regulates dense embedding calls, giving high-priority user query embeddings preemption over low-priority document ingestion batches.

- Source path: [src/services/knowledge/embedder.py](../../../src/services/knowledge/embedder.py)
- Dependencies: `collections.abc.Sequence`, `logging`, `re`, `threading`, `unicodedata`, `typing.Any`, `langchain_openai.OpenAIEmbeddings`, `fastembed.SparseTextEmbedding`, `pyvi.ViTokenizer` (`vendored/pyvi` + `underthesea-core`), [src/core/config.py](../../../src/core/config.py), [src/services/knowledge/schemas.py](../../../src/services/knowledge/schemas.py)

## Sparse-text preparation: prepare_sparse_text

A unified preparation function applied identically to document chunk texts in `embed_sparse_texts` and query strings in `embed_sparse_query`. Stored `page_content` and texts sent to the dense embedder remain unmodified.

```python
def prepare_sparse_text(text: str) -> str:
```

### Transformation rules

1. Return empty or whitespace-only inputs unchanged.
2. Segment Vietnamese multi-syllable compound words using `ViTokenizer.tokenize` (VLSP 2013 CRF model with thread-safe `threading.Lock` double-checked initialization in `vendored/pyvi`), then apply Unicode NFC normalization and lowercasing.
3. Apply scoped **Identifier Separator Normalization**: replace `-` with `_` strictly on hyphenated tokens (`[^\W_]+(?:-[^\W_]+)+`) that contain both alphabetic letters and digits (e.g., `BH-06` → `bh_06`, `SP-001` → `sp_001`, `KM-04` → `km_04`, `QĐ-01` → `qđ_01`), so `Qdrant/bm25` retains each SKU as a single atomic token matching underscore variants (`SP_001`).
4. Leave prose hyphens (`no-show`, `pro-rata`) and pure numeric/date hyphens (`14-15`, `2026-10-01`) un-underscored.
5. Emit zero unigram syllable splits, zero Accent Folding duplicates (Accent Folding is permanently deprecated in [GLOSSARY.md](../../../GLOSSARY.md) per [ADR-0006](../../adr/0006-strict-vietnamese-word-segmentation-for-sparse-bm25.md)), and zero hyphen-stripped compactions (`sp001`, `bh06`).
6. Pass raw Markdown/CSV punctuation (`#`, `**`, `|`, commas) literally into `ViTokenizer.tokenize` (bold markers such as `**trước 4 giờ**` tokenize as `* * trước 4 giờ * *`; stripping Markdown/CSV syntax before segmentation remains deferred).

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
    use_task_prompting: bool | None = None,
    indexing_prompt: str | None = None,
    task_prompts: dict[str, str | None] | None = None,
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
  - `use_task_prompting` (`bool | None`): Override toggling instruction prompt interpolation; defaults to `SETTINGS.embedding_use_task_prompting`.
  - `indexing_prompt` (`str | None`): Optional override template for chunk indexing prompts; defaults to `SETTINGS.embedding_task_indexing_prompt`.
  - `task_prompts` (`dict[str, str | None] | None`): Optional override mapping of task identifiers (`search`, `qa`, `factchecking`, `classification`, `clustering`, `similarity`) to query prompt templates.
- Exceptions raised:
  - `ValueError`: If `endpoint_url` or `model_name` is empty or missing.
- Startup side effect:
  - Eagerly pre-warms `ViTokenizer._ensure_model()` and `ViTokenizer._get_patterns()` locally on CPU (populating `ViTokenizer`'s class-level singletons offline without touching `EmbeddingSlotGate`) so the first sparse query does not incur cold-start CRF deserialization latency.

### Method specifications

#### Method: embed_texts

```python
def embed_texts(
    self,
    texts: list[str],
    titles: Sequence[str | None] | None = None,
) -> list[list[float]]:
    """Generate embeddings for a list of document chunk texts in batches.

    Args:
        texts: List of chunk text strings.
        titles: Optional parallel list of document titles for task prompt interpolation.

    Returns:
        List of embedding coordinate vectors (each length 768).
    """
```

- Parameters:
  - `texts` (`list[str]`): Array of text strings to embed.
  - `titles` (`Sequence[str | None] | None`): Optional parallel document titles interpolated into `indexing_prompt` when task prompting is enabled.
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
def embed_query(self, query: str, task: str = "search") -> list[float]:
    """Generate embedding for a single user query."""
```

- Parameters:
  - `query` (`str`): Single search query string.
  - `task` (`str`): Task instruction template key (`"search"`, `"qa"`, etc.; defaults to `"search"`).
- Concurrency:
  - Acquires high-priority `slot_gate.query_slot()`, preempting waiting document ingestion batches.
- Return value:
  - `list[float]`: 768-dimensional dense vector coordinates.

## Mandatory post-deployment re-index requirement

> [!WARNING]
> Sparse preparation changes (`prepare_sparse_text`) and disabling the English Snowball stemmer (`disable_stemmer=True`) alter the sparse token IDs and IDF coordinate spaces generated for BM25 vectors. Previously indexed sparse vectors in Qdrant collections will be incompatible with newly generated query vectors.
>
> Following deployment of these changes, operators MUST trigger a re-index for every `ACTIVE` document across all workspaces using the discrete indexing operation (`POST /api/v1/kb/documents/{doc_id}/index` with `X-Workspace-ID` header). Until re-indexed, sparse keyword ranking on existing documents may experience degraded recall.
