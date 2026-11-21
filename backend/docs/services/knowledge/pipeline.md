# Ingestion pipeline module specification

This document specifies the end-to-end knowledge ingestion pipeline coordinating format normalization, structural chunking, vector embedding, S3 versioning, and Qdrant indexing. The implementation resides in [src/services/knowledge/pipeline.py](../../../src/services/knowledge/pipeline.py).

## Module overview

The `services.knowledge.pipeline` module coordinates the 6-stage knowledge base ingestion lifecycle:

1. Input check: Validates file existence, format support, non-zero file size, and normalized POSIX path.
2. Normalization: Converts source files (Markdown, HTML, PDF, CSV, XLSX, TXT) into clean Markdown or CSV text.
3. Structure-aware chunking: Splits content along heading hierarchies or tabular rows while preserving atomic units and prepending breadcrumbs.
4. Embedding: Generates dual 768-dimensional dense vectors and FastEmbed BM25 sparse vectors.
5. S3 storage and versioning: Uploads content bytes, manifests, and audit events to SeaweedFS S3.
6. Vector indexing: Upserts chunks to Qdrant, deletes stale points, and records status.

- Source path: [src/services/knowledge/pipeline.py](../../../src/services/knowledge/pipeline.py)
- Dependencies: `hashlib`, `logging`, `pathlib.Path`, `datetime`, [src/services/knowledge/chunker.py](../../../src/services/knowledge/chunker.py), [src/services/knowledge/document_store.py](../../../src/services/knowledge/document_store.py), [src/services/knowledge/embedder.py](../../../src/services/knowledge/embedder.py), [src/services/knowledge/frontmatter.py](../../../src/services/knowledge/frontmatter.py), [src/services/knowledge/normalizer.py](../../../src/services/knowledge/normalizer.py), [src/services/knowledge/schemas.py](../../../src/services/knowledge/schemas.py), [src/services/knowledge/vector_store.py](../../../src/services/knowledge/vector_store.py)

## Module-level constants

### Format mapping: SUPPORTED_EXTENSIONS

A dictionary mapping file extensions to `DocType` enumeration values:

```python
SUPPORTED_EXTENSIONS = {
    ".md": DocType.MARKDOWN,
    ".markdown": DocType.MARKDOWN,
    ".html": DocType.HTML,
    ".pdf": DocType.PDF,
    ".csv": DocType.CSV,
    ".xlsx": DocType.XLSX,
    ".txt": DocType.TXT,
}
```

Files with extensions not listed in `SUPPORTED_EXTENSIONS` receive `IngestionStatus.SKIPPED`.

## Class specification: IngestionPipeline

`IngestionPipeline` orchestrates the execution flow synchronously across normalizer, chunker, embedder, document store, and vector store adapters without exposing an asynchronous interface. Detailed method contracts and type annotations are declared in the class docstrings within [src/services/knowledge/pipeline.py](../../../src/services/knowledge/pipeline.py).

```python
class IngestionPipeline:
```

### Initializer: __init__

```python
def __init__(
    self,
    normalizer: DocumentNormalizer | None = None,
    chunker: StructureAwareChunker | None = None,
    embedder: KnowledgeEmbedder | None = None,
    document_store: DocumentStore | None = None,
    vector_store: VectorStore | None = None,
    dry_run: bool = False,
) -> None:
```

- Parameters:
  - `normalizer` (`DocumentNormalizer | None`): Normalization adapter. Defaults to `DocumentNormalizer()`.
  - `chunker` (`StructureAwareChunker | None`): Chunking engine. Defaults to `StructureAwareChunker()`.
  - `embedder` (`KnowledgeEmbedder | None`): Dense/sparse embedding service.
  - `document_store` (`DocumentStore | None`): S3 document storage adapter.
  - `vector_store` (`VectorStore | None`): Qdrant vector database adapter.
  - `dry_run` (`bool`): If `True`, skips S3 uploads, embedding calls, and Qdrant indexing, simulating execution and validating chunking.

### Method specifications

#### Method: ingest_file

```python
def ingest_file(
    self,
    file_path: Path,
    workspace_id: str,
    actor: str,
    ingestion_root: Path,
) -> DocumentIngestionStatus:
    """Process a single document through steps 1 to 6.

    Args:
        file_path: Absolute or relative Path to document.
        workspace_id: Tenant workspace ID.
        actor: Identity of actor performing ingestion.
        ingestion_root: Directory root from which doc_id is derived.

    Returns:
        DocumentIngestionStatus recording the outcome.
    """
```

- Processing sequence:
  1. Path derivation and validation: Rejects in-root and cross-root traversal (`..` segments). Derives relative POSIX path against `ingestion_root` and normalizes `doc_id` via `normalize_doc_id`. Rejects invalid paths or files outside `ingestion_root` with `status=FAILED`.
  2. Input check: Checks file existence, non-empty size, and extension matching `SUPPORTED_EXTENSIONS`.
  3. Idempotency check: Queries `document_store.check_ingest_candidate(workspace_id, doc_id, raw_bytes)`. If content SHA-256 matches active version, returns `status=UNCHANGED` immediately without re-embedding.
  4. Parsing and chunking: Normalizes format and applies structural chunking:
     - Markdown: Strips YAML frontmatter (extracting title if present) and splits via Mistletoe AST.
     - HTML / PDF: Normalizes to Markdown then chunks hierarchically.
     - CSV / XLSX: Normalizes delimiters and batches rows with table headers.
     - TXT: Passed through as a single raw chunk without AST or row splitting. If an oversized TXT document exceeds the context window of the embedding model, the embedder invocation fails and is recorded as an ingestion failure.
  5. Chunk metadata stamping: Pipeline serves as single owner of `ProcessedChunk` and `ChunkMetadata`, generating a per-run `index_generation`, assigning version- and generation-disjoint deterministic IDs via `make_chunk_id(doc_key, i, content_sha256=content_sha256, index_generation=run_generation)`, and prepending hierarchical section breadcrumbs to `ProcessedChunk.text`.
  6. Dry run branch: Returns `status=ACTIVE` with chunk counts without writing to S3 or Qdrant.
  7. Dual embedding: Generates 768-dimensional dense vectors and BM25 sparse vectors.
  8. S3 upload: Calls `document_store.store_document(...)` to commit raw content and audit log in `STORED` state.
  9. Vector indexing (staged cutover): Upserts points to Qdrant with `staging=True` (`is_staging=True`), activates the complete new generation via `activate_document_chunks` (`is_staging=False`, `wait=True`), purges obsolete versions, prior generations, and orphaned staging points via `delete_stale_chunks(..., current_generation=index_generation)`, and transitions document state to `ACTIVE` via `record_indexed`.
  10. Error recovery: If Qdrant indexing fails partway through, existing active points remain intact and servable while partial staged points remain hidden; `document_store.record_index_failed` records failure telemetry.

#### Method: ingest_directory

```python
def ingest_directory(
    self,
    directory_path: Path,
    workspace_id: str,
    actor: str,
) -> IngestionReport:
    """Ingest all supported documents inside a directory for a workspace."""
```

- Parameters:
  - `directory_path` (`Path`): Directory path containing source documents, passed as `ingestion_root` to child file ingestions.
  - `workspace_id` (`str`): Target tenant workspace ID.
  - `actor` (`str`): Actor identity.
- Return value:
  - `IngestionReport`: Aggregated summary report containing `total_documents`, `succeeded_documents`, `failed_documents`, `unchanged_documents`, `skipped_documents`, `total_chunks`, and the detailed list of [DocumentIngestionStatus](schemas.md#class-specification-documentingestionstatus) items.
