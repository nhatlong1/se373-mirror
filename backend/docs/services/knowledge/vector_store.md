# Vector store module specification

This document specifies the Qdrant vector database adapter managing workspace collections, dense/sparse vector indexing, and stale point purges. The implementation resides in [src/services/knowledge/vector_store.py](../../../src/services/knowledge/vector_store.py).

## Module overview

The `services.knowledge.vector_store` module manages multi-tenant vector collections in Qdrant. Each tenant workspace isolates its vectors inside a dedicated collection named `ws-{workspace_id}`. Collections support hybrid search by declaring named `dense` (768-dimensional Cosine) and `sparse` (BM25 IDF modifier) vector configurations.

- Source path: [src/services/knowledge/vector_store.py](../../../src/services/knowledge/vector_store.py)
- Dependencies: `uuid`, `qdrant_client.QdrantClient`, `qdrant_client.models`, [src/core/config.py](../../../src/core/config.py), [src/services/knowledge/schemas.py](../../../src/services/knowledge/schemas.py)

## Class specification: VectorStore

`VectorStore` provides high-level collection management and point indexing operations.

```python
class VectorStore:
```

### Initializer: __init__

```python
def __init__(
    self,
    url: str | None = None,
    api_key: str | None = None,
    client: QdrantClient | None = None,
) -> None:
```

- Parameters:
  - `url` (`str | None`): Qdrant service URL. Falls back to `SETTINGS.qdrant_url`.
  - `api_key` (`str | None`): Qdrant authentication API key. Falls back to `SETTINGS.qdrant_api_key`.
  - `client` (`QdrantClient | None`): Pre-existing client instance for testing or dependency injection.
- Exceptions raised:
  - `ValueError`: If neither `client` is passed nor both `url` and `api_key` are provided.

### Method specifications

#### Static method: get_workspace_collection_name

```python
@staticmethod
def get_workspace_collection_name(workspace_id: str) -> str:
    """Derive standard Qdrant collection name for a tenant workspace matching ws- prefix."""
```

- Parameters:
  - `workspace_id` (`str`): Tenant workspace identifier.
- Return value:
  - `str`: Normalized collection name matching `ws-{workspace_id}`.

#### Method: ensure_collection_exists

```python
def ensure_collection_exists(self, workspace_id: str) -> str:
    """Ensure the collection exists with named dense (768d Cosine) and sparse vector configs."""
```

- Parameters:
  - `workspace_id` (`str`): Tenant workspace identifier.
- Return value:
  - `str`: The collection name (`ws-{workspace_id}`).
- Behavior:
  - Checks if the collection exists. If absent, creates it with:
    - Dense vector parameter: `size=768`, `distance=models.Distance.COSINE`, named `"dense"`.
    - Sparse vector parameter: `modifier=models.Modifier.IDF`, named `"sparse"`.
  - Self-healing payload indexes: Ensures `KEYWORD` indexes exist on `doc_id`, `content_sha256`, and `index_generation`, and a `BOOL` index exists on `is_staging`.

#### Method: upsert_chunks

```python
def upsert_chunks(
    self,
    workspace_id: str,
    chunks: list[ProcessedChunk],
    batch_size: int = 50,
    *,
    staging: bool = False,
) -> int:
    """Upsert a list of embedded processed chunks into the workspace collection.

    Args:
        workspace_id: Tenant workspace ID.
        chunks: List of ProcessedChunk objects with non-None embeddings.
        batch_size: Number of points to upsert per request.
        staging: When True, writes points with is_staging=True so they stay hidden
            from active queries until activate_document_chunks is called.

    Returns:
        Number of points successfully upserted.
    """
```

- Parameters:
  - `workspace_id` (`str`): Target tenant workspace identifier.
  - `chunks` (`list[ProcessedChunk]`): List of chunks containing 768-dimensional dense vectors and optional sparse BM25 vectors.
  - `batch_size` (`int`): Batch size per HTTP request (default `50`).
  - `staging` (`bool`): When `True`, overrides `payload["is_staging"] = True` so points remain excluded from active retrieval queries until activation (default `False`).
- Return value:
  - `int`: Total count of points successfully upserted.
- Point mapping:
  - Deterministic Point ID: `str(uuid.uuid5(uuid.NAMESPACE_DNS, chunk.chunk_id))`, where pipeline chunks derive `chunk.chunk_id` via `make_chunk_id(doc_key, index, content_sha256=..., index_generation=...)` so distinct versions and reindex runs never overwrite active points in place.
  - Vector payload: `{"dense": chunk.embedding}` and optional `{"sparse": models.SparseVector(...)}`.
  - Payload attributes: Serialized [ChunkMetadata](schemas.md#class-specification-chunkmetadata) dictionary (including `is_staging` and optional `index_generation`).

#### Method: activate_document_chunks

```python
def activate_document_chunks(
    self,
    workspace_id: str,
    doc_id: str,
    content_sha256: str,
    index_generation: str | None = None,
) -> None:
    """Flip staged points for a document version/generation to active (is_staging=False)."""
```

- Parameters:
  - `workspace_id` (`str`): Tenant workspace identifier.
  - `doc_id` (`str`): Document POSIX path.
  - `content_sha256` (`str`): Content SHA-256 of the newly staged version.
  - `index_generation` (`str | None`): Optional per-run generation identifier to isolate same-content reindex runs.
- Behavior:
  - Calls `set_payload(payload={"is_staging": False}, wait=True)` on points matching `doc_id`, `content_sha256`, `is_staging == True`, and (when provided) `index_generation`.

#### Method: delete_document_chunks

```python
def delete_document_chunks(self, workspace_id: str, doc_id: str) -> None:
    """Delete all points associated with a specific doc_id in the workspace collection."""
```

- Parameters:
  - `workspace_id` (`str`): Tenant workspace identifier.
  - `doc_id` (`str`): Normalized document path.
- Behavior:
  - Deletes all points (active and staged) matching `doc_id` using a `FieldCondition`.

#### Method: delete_stale_chunks

```python
def delete_stale_chunks(
    self,
    workspace_id: str,
    doc_id: str,
    current_sha256: str,
    current_generation: str | None = None,
) -> None:
    """Delete outdated, superseded-generation, and stranded staging points for doc_id."""
```

- Parameters:
  - `workspace_id` (`str`): Tenant workspace identifier.
  - `doc_id` (`str`): Document POSIX path.
  - `current_sha256` (`str`): Content SHA-256 of the active version.
  - `current_generation` (`str | None`): Optional per-run generation identifier to retain; when provided, older generations of the same `content_sha256` are also purged.
- Behavior:
  - Deletes all points for `doc_id` except active points (`is_staging` is `False` or absent) matching `current_sha256` (and `current_generation` when provided). Purges previous versions, superseded same-content generations, and orphaned staging points without affecting other documents.

#### Method: count_points

```python
def count_points(
    self,
    workspace_id: str,
    doc_id: str | None = None,
    content_sha256: str | None = None,
    *,
    include_staging: bool = False,
) -> int:
    """Count exact points matching optional doc_id and content_sha256 filters in the workspace collection."""
```

- Behavior:
  - Excludes `is_staging == True` points by default (`include_staging=False`) so completeness checks count only active indexed points (including legacy points lacking `is_staging`). Pass `include_staging=True` to include staged points (for example, during retracted-document cleanup).

#### Query methods: `dense_query`, `sparse_query`, `hybrid_query`

- All retrieval query methods apply `must_not=[FieldCondition(key="is_staging", match=MatchValue(value=True))]` to exclude staged points while keeping legacy points without `is_staging` queryable.
- `hybrid_query` applies the active-points filter on both dense and sparse `Prefetch` branches as well as the top-level `query_points` call so staged points cannot consume prefetch budget.

#### Method: get_collection_point_count

```python
def get_collection_point_count(self, workspace_id: str) -> int:
    """Return total point count in the workspace collection."""
```

- Parameters:
  - `workspace_id` (`str`): Tenant workspace identifier.
- Return value:
  - `int`: Number of indexed points in the collection.
