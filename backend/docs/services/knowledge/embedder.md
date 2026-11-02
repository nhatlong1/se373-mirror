# Knowledge embedder module specification

This document specifies the dual dense and sparse embedding service that transforms chunk texts into vector representations for hybrid retrieval. The implementation resides in [src/services/knowledge/embedder.py](../../../src/services/knowledge/embedder.py).

## Module overview

The `services.knowledge.embedder` module provides vector generation across dense and sparse models:

- Dense vectors: Generates 768-dimensional semantic embeddings via OpenAI-compatible API endpoints using `langchain_openai.OpenAIEmbeddings`.
- Sparse vectors: Generates BM25 term frequency-inverse document frequency (TF-IDF) sparse coordinate arrays using `fastembed.SparseTextEmbedding("Qdrant/bm25")`.

- Source path: [src/services/knowledge/embedder.py](../../../src/services/knowledge/embedder.py)
- Dependencies: `logging`, `typing.Any`, `langchain_openai.OpenAIEmbeddings`, `fastembed.SparseTextEmbedding`, [src/core/config.py](../../../src/core/config.py), [src/services/knowledge/schemas.py](../../../src/services/knowledge/schemas.py)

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
) -> None:
```

- Parameters:
  - `endpoint_url` (`str | None`): OpenAI-compatible embedding service base URL. Falls back to `SETTINGS.embedding_endpoint`.
  - `model_name` (`str | None`): Embedding model identifier. Falls back to `SETTINGS.embedding_model`.
  - `api_key` (`str | None`): API authentication key. Falls back to `SETTINGS.openai_api_key` or `"none"`.
  - `batch_size` (`int`): Batch size for text embedding requests (default `32`).
  - `sparse_model` (`Any | None`): Custom or mock sparse model instance. If omitted, initializes `SparseTextEmbedding("Qdrant/bm25")`.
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
  - `texts` (`list[str]`): Array of text strings.
- Return value:
  - `list[SparseVector]`: List of [SparseVector](schemas.md#class-specification-sparsevector) objects containing sparse `indices` (`list[int]`) and `values` (`list[float]`).

#### Method: embed_query

```python
def embed_query(self, query: str) -> list[float]:
    """Generate embedding for a single user query."""
```

- Parameters:
  - `query` (`str`): Single search query string.
- Return value:
  - `list[float]`: 768-dimensional dense vector coordinates.
