# Knowledge schemas module specification

This document provides comprehensive specifications for the data contracts, lifecycle enumerations, manifest models, vector payloads, and reporting structures of the knowledge base subsystem. The implementation resides in [src/services/knowledge/schemas.py](../../../src/services/knowledge/schemas.py).

## Module overview

The `services.knowledge.schemas` module declares all structured entities used throughout the ingestion pipeline, SeaweedFS S3 object store versioning, and Qdrant vector database indexing. All model classes inherit from `BaseSchema`, enforcing whitespace stripping and forbidding undocumented fields.

- Source path: [src/services/knowledge/schemas.py](../../../src/services/knowledge/schemas.py)
- Dependencies: `enum.StrEnum`, `typing.Any`, `pydantic.Field`, [src/core/base_schema.py](../../../src/core/base_schema.py)

---

## Contract design principles

The domain data contracts enforce strict boundaries across the service layer:

- Strict field validation: All schema models inherit from `BaseSchema`, which enforces whitespace stripping (`str_strip_whitespace=True`), alias population (`populate_by_name=True`), and rejection of undocumented fields (`extra="forbid"`).
- Fail-fast boundary isolation: Data models validate payloads at the entry point of storage and indexing pipelines, preventing malformed metadata or corrupted states from persisting to S3 or Qdrant.
- Immutability of historical artifacts: Per-version metadata files and audit log events are modeled as immutable records that are write-once and append-only.

## Lifecycle and state machine taxonomy

Discrete states and event names across the service layer are partitioned by operational role:

### DocumentState (Object store state machine)
Governs the authoritative lifecycle state machine recorded in each document's `manifest.json`: `NONE`, `STORED`, `ACTIVE`, `RETRACTED`, `DELETED`.

### IngestionStatus (Operational telemetry outcome)
Records the operational outcome of an ingestion turn for reporting and telemetry: `STORED`, `ACTIVE`, `RETRACTED`, `DELETED`, `FAILED`, `UNCHANGED`, `SKIPPED`.

### AuditEventType (Append-only audit trail)
Defines transition event types recorded in append-only audit logs: `ingest`, `index`, `index_failed`, `rollback`, `retract`, `delete`.

### DocType (Format normalization)
Defines document source formats supported by normalization and parsing engines: `markdown`, `html`, `pdf`, `csv`, `xlsx`, `txt`.

### OperationKind (Lifecycle operation kinds)
Defines supported mutating operation workflows: `ingest`, `index`, `rollback`, `retract`, `delete`, `ingest_directory`.

### OperationStage (Pipeline stage progression)
Defines discrete progress milestones: `ACCEPTED`, `PARSED`, `EMBEDDED`, `STORED`, `ACTIVE`, `RETRACTED`, `DELETED`.

### OperationStatus (Execution state)
Defines current execution outcome: `QUEUED`, `RUNNING`, `SUCCEEDED`, `FAILED`, `UNCHANGED`, `SKIPPED`, `CANCELLED`.

## Storage and manifest contracts architecture

Object store persistence in SeaweedFS is organized around a tripartite metadata model:

1. Authoritative State (`DocumentManifest`): Persisted as `documents/{doc_key}/manifest.json`. Acts as the single source of truth for document state, version counters (`latest_version`, `active_version`, `indexed_version`), content hashes, and last recorded error.
2. Version Snapshot (`DocumentMetadata`): Persisted as `documents/{doc_key}/versions/{n:06d}/meta.json`. An immutable, write-once snapshot capturing source provenance, content hash, byte size, author/actor, and indexing timestamp.
3. Directory Cache (`DirectoryIndex`): Persisted as `index.json` at the root of the tenant bucket. Provides a high-speed workspace-level cache of all document summaries to enable fast listings without scanning individual manifests.

## Retrieval and vector payload contracts architecture

Vector store indexing in Qdrant separates retrieval context from customer-facing citation text:

1. Structural Chunk Envelope (`ProcessedChunk`): Encapsulates each searchable text segment with its deterministic chunk identifier (`{doc_key}_{chunk_index}`), composite text payload with breadcrumbs, and structured metadata.
2. Chunk Metadata (`ChunkMetadata`): Preserves document provenance (`doc_id`, `content_sha256`, `version`), section context (`location` breadcrumb, `heading_path`), and unpolluted source text (`page_content`) used for generating accurate customer citations.
3. Hybrid Representation (`SparseVector`): Captures FastEmbed BM25 sparse vector coordinates (dimension indices and IDF weights) alongside 768-dimensional dense embeddings for hybrid vector retrieval.

## Audit and reporting contracts architecture

1. Audit Trail (`AuditEvent`): Append-only event sourcing record stored at `audit/{doc_key}/{utc_timestamp}-{event_id}.json`. Captures transition event type, timestamp, actor identity, previous and target states, and operational details.
2. Batch Ingestion Telemetry (`IngestionReport`): Aggregated operational summary generated across directory ingestion runs, tracking total documents processed, status distributions, and execution durations.

---

## Enumeration specifications

### Enumeration: DocType

`DocType` defines supported document source formats:

- `MARKDOWN = "markdown"`: Markdown files (`.md`, `.markdown`).
- `HTML = "html"`: HyperText Markup Language files (`.html`).
- `PDF = "pdf"`: Portable Document Format files (`.pdf`).
- `CSV = "csv"`: Comma-Separated Values files (`.csv`).
- `XLSX = "xlsx"`: Microsoft Excel OpenXML spreadsheets (`.xlsx`).
- `TXT = "txt"`: Plain text files (`.txt`).

### Enumeration: DocumentState

`DocumentState` defines lifecycle states in the S3 object store:

- `NONE = "NONE"`: Virtual pre-ingestion or unknown document state.
- `STORED = "STORED"`: Raw content bytes committed to S3; vector indexing pending or failed.
- `ACTIVE = "ACTIVE"`: Successfully embedded and indexed in Qdrant; active in search.
- `RETRACTED = "RETRACTED"`: Temporarily deactivated from retrieval; version history retained.
- `DELETED = "DELETED"`: Archived document; raw content purged, metadata retained.

### Enumeration: IngestionStatus

`IngestionStatus` records the operational outcome of an ingestion turn:

- `STORED = "STORED"`: File stored in S3 without active vector index.
- `ACTIVE = "ACTIVE"`: Successfully parsed, embedded, and indexed.
- `RETRACTED = "RETRACTED"`: Document retracted from search.
- `DELETED = "DELETED"`: Content deleted.
- `FAILED = "FAILED"`: Ingestion halted due to an unhandled exception or validation error.
- `UNCHANGED = "UNCHANGED"`: Content SHA-256 matches active version; ingestion skipped idempotently.
- `SKIPPED = "SKIPPED"`: File format unsupported.

### Enumeration: AuditEventType

`AuditEventType` defines transition event names in append-only audit records:

- `INGEST = "ingest"`: New version allocation or resurrection of a deleted document.
- `INDEX = "index"`: Vector embedding and Qdrant upsert succeeded.
- `INDEX_FAILED = "index_failed"`: Vector indexing failed.
- `ROLLBACK = "rollback"`: Pointer reverted to an earlier version.
- `RETRACT = "retract"`: Active vectors purged from retrieval.
- `DELETE = "delete"`: Content bytes deleted from S3.

## Class specifications: Manifests and storage

### Class specification: DocumentMetadata

Represents immutable metadata for a specific document version, persisted at `documents/{doc_key}/versions/{n:06d}/meta.json`.

#### Class attributes and fields

- `schema_version` (`int`): Schema revision number. Defaults to `1`.
- `doc_id` (`str`): Normalized relative POSIX path from ingestion root. Required.
- `doc_key` (`str`): SHA-256 hex digest of `doc_id`. Required.
- `version` (`int`): Contiguous positive integer version (`ge=1`). Required.
- `filename` (`str`): Original uploaded filename. Required.
- `doc_type` (`DocType`): Document source format. Required.
- `title` (`str`): Customer-facing title for citation generation. Required.
- `size_bytes` (`int`): Raw content size in bytes (`ge=0`). Required.
- `sha256` (`str`): SHA-256 hex digest of the raw content bytes. Required.
- `content_key` (`str`): S3 object key for raw content bytes. Required.
- `created_at` (`str`): ISO-8601 UTC creation timestamp. Required.
- `created_by` (`str`): Actor identifier who initiated ingestion. Required.
- `indexed_at` (`str | None`): ISO-8601 UTC indexing timestamp. Defaults to `None`.
- `chunk_count` (`int | None`): Number of vector chunks indexed. Defaults to `None`.
- `content_deleted_at` (`str | None`): ISO-8601 UTC deletion timestamp. Defaults to `None`.

#### Schema in JSON format

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "title": "DocumentMetadata",
  "type": "object",
  "properties": {
    "schema_version": {"type": "integer", "default": 1},
    "doc_id": {"type": "string"},
    "doc_key": {"type": "string"},
    "version": {"type": "integer", "minimum": 1},
    "filename": {"type": "string"},
    "doc_type": {"type": "string", "enum": ["markdown", "html", "pdf", "csv", "xlsx", "txt"]},
    "title": {"type": "string"},
    "size_bytes": {"type": "integer", "minimum": 0},
    "sha256": {"type": "string"},
    "content_key": {"type": "string"},
    "created_at": {"type": "string"},
    "created_by": {"type": "string"},
    "indexed_at": {"type": ["string", "null"], "default": null},
    "chunk_count": {"type": ["integer", "null"], "default": null},
    "content_deleted_at": {"type": ["string", "null"], "default": null}
  },
  "required": [
    "doc_id", "doc_key", "version", "filename", "doc_type",
    "title", "size_bytes", "sha256", "content_key", "created_at", "created_by"
  ],
  "additionalProperties": false
}
```

#### Example payload

```json
{
  "schema_version": 1,
  "doc_id": "policy/return.md",
  "doc_key": "4a5e1e2f3a4b5c6d7e8f901234567890abcdef1234567890abcdef1234567890",
  "version": 1,
  "filename": "return.md",
  "doc_type": "markdown",
  "title": "Chính sách đổi trả",
  "size_bytes": 1024,
  "sha256": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
  "content_key": "documents/4a5e1e2f3a4b5c6d7e8f901234567890abcdef1234567890abcdef1234567890/versions/000001/content",
  "created_at": "2026-10-28T10:00:00.000000Z",
  "created_by": "admin",
  "indexed_at": "2026-10-28T10:00:01.000000Z",
  "chunk_count": 3,
  "content_deleted_at": null
}
```

### Class specification: DocumentError

Represents an error record embedded in document manifests.

#### Class attributes and fields

- `stage` (`str`): Ingestion stage where the failure occurred (e.g., `"index"`). Required.
- `message` (`str`): Human-readable error description. Required.
- `at` (`str`): ISO-8601 UTC timestamp of the error occurrence. Required.

#### Schema in JSON format

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "title": "DocumentError",
  "type": "object",
  "properties": {
    "stage": {"type": "string"},
    "message": {"type": "string"},
    "at": {"type": "string"}
  },
  "required": ["stage", "message", "at"],
  "additionalProperties": false
}
```

### Class specification: DocumentManifest

Represents the authoritative mutable document state, persisted at `documents/{doc_key}/manifest.json`.

#### Class attributes and fields

- `schema_version` (`int`): Schema revision number. Defaults to `1`.
- `workspace_id` (`str`): Owning tenant workspace ID. Required.
- `doc_id` (`str`): Normalized relative POSIX path. Required.
- `doc_key` (`str`): SHA-256 hex digest of `doc_id`. Required.
- `doc_type` (`DocType`): Document source format. Required.
- `state` (`DocumentState`): Current document lifecycle state. Required.
- `latest_version` (`int`): Highest version allocated (`ge=0`). Required.
- `latest_sha256` (`str`): Content SHA-256 hex of `latest_version`. Required.
- `active_version` (`int`): Currently active search version (`ge=0`). Required.
- `active_sha256` (`str`): Content SHA-256 hex of `active_version`. Required.
- `indexed_version` (`int | None`): Version currently indexed in Qdrant. Defaults to `None`.
- `created_at` (`str`): ISO-8601 UTC creation timestamp. Required.
- `updated_at` (`str`): ISO-8601 UTC update timestamp. Required.
- `retracted_at` (`str | None`): ISO-8601 UTC retraction timestamp. Defaults to `None`.
- `retracted_by` (`str | None`): Actor who retracted the document. Defaults to `None`.
- `deleted_at` (`str | None`): ISO-8601 UTC deletion timestamp. Defaults to `None`.
- `deleted_by` (`str | None`): Actor who deleted the document. Defaults to `None`.
- `last_error` (`DocumentError | None`): Last recorded processing error. Defaults to `None`.

#### Schema in JSON format

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "title": "DocumentManifest",
  "type": "object",
  "properties": {
    "schema_version": {"type": "integer", "default": 1},
    "workspace_id": {"type": "string"},
    "doc_id": {"type": "string"},
    "doc_key": {"type": "string"},
    "doc_type": {"type": "string", "enum": ["markdown", "html", "pdf", "csv", "xlsx", "txt"]},
    "state": {"type": "string", "enum": ["NONE", "STORED", "ACTIVE", "RETRACTED", "DELETED"]},
    "latest_version": {"type": "integer", "minimum": 0},
    "latest_sha256": {"type": "string"},
    "active_version": {"type": "integer", "minimum": 0},
    "active_sha256": {"type": "string"},
    "indexed_version": {"type": ["integer", "null"], "default": null},
    "created_at": {"type": "string"},
    "updated_at": {"type": "string"},
    "retracted_at": {"type": ["string", "null"], "default": null},
    "retracted_by": {"type": ["string", "null"], "default": null},
    "deleted_at": {"type": ["string", "null"], "default": null},
    "deleted_by": {"type": ["string", "null"], "default": null},
    "last_error": {
      "type": ["object", "null"],
      "default": null,
      "properties": {
        "stage": {"type": "string"},
        "message": {"type": "string"},
        "at": {"type": "string"}
      },
      "required": ["stage", "message", "at"]
    }
  },
  "required": [
    "workspace_id", "doc_id", "doc_key", "doc_type", "state",
    "latest_version", "latest_sha256", "active_version", "active_sha256",
    "created_at", "updated_at"
  ],
  "additionalProperties": false
}
```

#### Example payload

```json
{
  "schema_version": 1,
  "workspace_id": "iron-viet-fitness",
  "doc_id": "policy/return.md",
  "doc_key": "4a5e1e2f3a4b5c6d7e8f901234567890abcdef1234567890abcdef1234567890",
  "doc_type": "markdown",
  "state": "ACTIVE",
  "latest_version": 1,
  "latest_sha256": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
  "active_version": 1,
  "active_sha256": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
  "indexed_version": 1,
  "created_at": "2026-10-28T10:00:00.000000Z",
  "updated_at": "2026-10-28T10:00:01.000000Z",
  "retracted_at": null,
  "retracted_by": null,
  "deleted_at": null,
  "deleted_by": null,
  "last_error": null
}
```

### Class specification: IndexDocumentEntry

Represents a single document record inside `DirectoryIndex`.

#### Class attributes and fields

- `doc_id` (`str`): Normalized POSIX relative path. Required.
- `doc_key` (`str`): SHA-256 hex digest of `doc_id`. Required.
- `doc_type` (`DocType`): Document source format. Required.
- `state` (`DocumentState`): Current document state. Required.
- `latest_version` (`int`): Highest contiguous version allocated (`ge=0`). Required.
- `latest_sha256` (`str`): Content SHA-256 hex of `latest_version`. Required.
- `active_version` (`int`): Currently active search version (`ge=0`). Required.
- `active_sha256` (`str`): Content SHA-256 hex of `active_version`. Required.
- `updated_at` (`str`): ISO-8601 UTC update timestamp. Required.

#### Schema in JSON format

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "title": "IndexDocumentEntry",
  "type": "object",
  "properties": {
    "doc_id": {"type": "string"},
    "doc_key": {"type": "string"},
    "doc_type": {"type": "string", "enum": ["markdown", "html", "pdf", "csv", "xlsx", "txt"]},
    "state": {"type": "string", "enum": ["NONE", "STORED", "ACTIVE", "RETRACTED", "DELETED"]},
    "latest_version": {"type": "integer", "minimum": 0},
    "latest_sha256": {"type": "string"},
    "active_version": {"type": "integer", "minimum": 0},
    "active_sha256": {"type": "string"},
    "updated_at": {"type": "string"}
  },
  "required": [
    "doc_id", "doc_key", "doc_type", "state",
    "latest_version", "latest_sha256", "active_version", "active_sha256",
    "updated_at"
  ],
  "additionalProperties": false
}
```

### Class specification: DirectoryIndex

Represents the cached index stored at `index.json` in the root of the workspace bucket.

#### Class attributes and fields

- `schema_version` (`int`): Schema revision number. Defaults to `1`.
- `workspace_id` (`str`): Owning workspace identifier. Required.
- `updated_at` (`str`): ISO-8601 UTC update timestamp. Required.
- `documents` (`list[IndexDocumentEntry]`): Summary list of active and stored document records. Defaults to `[]`.

#### Schema in JSON format

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "title": "DirectoryIndex",
  "type": "object",
  "properties": {
    "schema_version": {"type": "integer", "default": 1},
    "workspace_id": {"type": "string"},
    "updated_at": {"type": "string"},
    "documents": {
      "type": "array",
      "items": {"$ref": "#/$defs/IndexDocumentEntry"},
      "default": []
    }
  },
  "required": ["workspace_id", "updated_at"],
  "additionalProperties": false,
  "$defs": {
    "IndexDocumentEntry": {
      "type": "object",
      "properties": {
        "doc_id": {"type": "string"},
        "doc_key": {"type": "string"},
        "doc_type": {"type": "string", "enum": ["markdown", "html", "pdf", "csv", "xlsx", "txt"]},
        "state": {"type": "string", "enum": ["NONE", "STORED", "ACTIVE", "RETRACTED", "DELETED"]},
        "latest_version": {"type": "integer", "minimum": 0},
        "latest_sha256": {"type": "string"},
        "active_version": {"type": "integer", "minimum": 0},
        "active_sha256": {"type": "string"},
        "updated_at": {"type": "string"}
      },
      "required": [
        "doc_id", "doc_key", "doc_type", "state",
        "latest_version", "latest_sha256", "active_version", "active_sha256",
        "updated_at"
      ]
    }
  }
}
```

---

## Operations and event streaming contracts architecture

The operations registry and SSE streaming layers utilize standardized models for tracking and dispatching asynchronous lifecycle tasks:

### OperationHandle (Asynchronous submission handle)

Returned in HTTP 202 Accepted responses upon admitting an operation to the admission gate.

#### Fields

- `op_id` (`str`): Unique operation identifier (e.g. `op_a1b2c3d4e5f60718`). Required.
- `workspace_id` (`str`): Tenant workspace identifier. Required.
- `doc_id` (`str`): Normalized relative document path. Required.
- `kind` (`OperationKind`): Operation kind (`ingest`, `index`, `rollback`, `retract`, `delete`, `ingest_directory`). Required.
- `parent_id` (`str | None`): Parent operation ID for child directory tasks. Defaults to `None`.
- `status` (`OperationStatus`): Initial admission status, defaults to `QUEUED`.
- `submitted_at` (`datetime`): UTC timestamp when admitted. Required.

### OperationEvent (Snapshot and progress event)

Represents an in-flight progress transition or final terminal event for an operation.

#### Fields

- `op_id` (`str`): Unique operation identifier. Required.
- `parent_id` (`str | None`): Parent operation ID if part of a directory batch. Defaults to `None`.
- `kind` (`OperationKind`): Operation kind. Required.
- `workspace_id` (`str`): Tenant workspace identifier. Required.
- `doc_id` (`str`): Document path. Required.
- `seq` (`int`): Monotonically increasing sequence number per operation. Required.
- `at` (`datetime`): UTC timestamp of the event. Required.
- `status` (`OperationStatus`): Execution status (`QUEUED`, `RUNNING`, `SUCCEEDED`, `FAILED`, `UNCHANGED`, `SKIPPED`, `CANCELLED`). Required.
- `stage` (`OperationStage`): Current pipeline stage. Required.
- `stage_index` (`int`): Zero-based index in the kind's stage sequence. Required.
- `stage_count` (`int`): Total stage count in the kind's sequence. Required.
- `progress` (`tuple[int, int] | None`): Sub-stage counter, e.g. `(completed, total)`. Defaults to `None`.
- `failed_stage` (`OperationStage | None`): Stage where failure occurred if `status == FAILED`. Defaults to `None`.
- `error` (`ErrorInfo | None`): Structured error code and message. Defaults to `None`.
- `doc_state` (`DocumentState | None`): Resulting object store lifecycle state. Defaults to `None`.
- `version` (`int | None`): Target document version number. Defaults to `None`.

### ErrorInfo (Structured error payload)

Captures stable, machine-readable error codes and safe messages:

#### Fields

- `code` (`str`): Machine-readable error code (e.g. `PARSE_FAILED`, `EMBED_REJECTED`, `QUEUE_FULL`). Required.
- `message` (`str`): Safe, human-readable error description. Required.

### Class specification: AuditEvent

Represents an append-only lifecycle event stored under `audit/{doc_key}/{utc_ts}-{event_id}.json`.

#### Class attributes and fields

- `event_id` (`str`): Unique UUID string. Required.
- `at` (`str`): ISO-8601 UTC timestamp. Required.
- `actor` (`str`): Actor or process initiating the transition. Required.
- `doc_id` (`str`): Normalized POSIX path. Required.
- `event` (`AuditEventType`): Lifecycle event name. Required.
- `from_state` (`DocumentState`): Pre-transition lifecycle state. Required.
- `to_state` (`DocumentState`): Post-transition lifecycle state. Required.
- `version` (`int`): Associated version number (`ge=1`). Required.
- `sha256` (`str`): Content SHA-256 hex digest. Required.
- `detail` (`dict[str, Any]`): Diagnostic metadata or transition reasons. Defaults to `{}`.

#### Methods

- `format_key(self, doc_key: str) -> str`: Formats the S3 object key matching `audit/{doc_key}/{utc_ts}-{event_id}.json`.

#### Schema in JSON format

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "title": "AuditEvent",
  "type": "object",
  "properties": {
    "event_id": {"type": "string"},
    "at": {"type": "string"},
    "actor": {"type": "string"},
    "doc_id": {"type": "string"},
    "event": {"type": "string", "enum": ["ingest", "index", "index_failed", "rollback", "retract", "delete"]},
    "from_state": {"type": "string", "enum": ["NONE", "STORED", "ACTIVE", "RETRACTED", "DELETED"]},
    "to_state": {"type": "string", "enum": ["NONE", "STORED", "ACTIVE", "RETRACTED", "DELETED"]},
    "version": {"type": "integer", "minimum": 1},
    "sha256": {"type": "string"},
    "detail": {"type": "object", "default": {}}
  },
  "required": [
    "event_id", "at", "actor", "doc_id", "event",
    "from_state", "to_state", "version", "sha256"
  ],
  "additionalProperties": false
}
```

## Class specifications: Chunks and vectors

### Class specification: ChunkMetadata

Represents structured metadata stored in the Qdrant point payload for citation generation.

#### Class attributes and fields

- `doc_id` (`str`): Relative document POSIX path (indexed as Keyword in Qdrant). Required.
- `content_sha256` (`str`): Content SHA-256 hex digest (indexed as Keyword in Qdrant). Required.
- `version` (`int`): Document version integer (`ge=1`). Required.
- `title` (`str`): Customer-facing title for citations. Required.
- `doc_type` (`DocType`): Document source format. Required.
- `location` (`str`): Hierarchical section breadcrumb (e.g., `"Chính sách > Đổi trả"`). Required.
- `heading_path` (`list[str]`): Hierarchy as an array of heading strings. Defaults to `[]`.
- `chunk_index` (`int`): Sequence index within document (`ge=0`). Required.
- `chunk_count` (`int`): Total chunk count for document (`ge=1`). Required.
- `embedding_model` (`str`): Model identifier generating dense vector. Required.
- `indexed_at` (`str`): ISO-8601 UTC indexing timestamp. Required.
- `page_content` (`str`): Raw chunk text without prepended breadcrumbs. Required.

#### Schema in JSON format

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "title": "ChunkMetadata",
  "type": "object",
  "properties": {
    "doc_id": {"type": "string"},
    "content_sha256": {"type": "string"},
    "version": {"type": "integer", "minimum": 1},
    "title": {"type": "string"},
    "doc_type": {"type": "string", "enum": ["markdown", "html", "pdf", "csv", "xlsx", "txt"]},
    "location": {"type": "string"},
    "heading_path": {"type": "array", "items": {"type": "string"}, "default": []},
    "chunk_index": {"type": "integer", "minimum": 0},
    "chunk_count": {"type": "integer", "minimum": 1},
    "embedding_model": {"type": "string"},
    "indexed_at": {"type": "string"},
    "page_content": {"type": "string"}
  },
  "required": [
    "doc_id", "content_sha256", "version", "title", "doc_type",
    "location", "chunk_index", "chunk_count", "embedding_model",
    "indexed_at", "page_content"
  ],
  "additionalProperties": false
}
```

### Class specification: SparseVector

Represents FastEmbed BM25 sparse vector coordinates.

#### Class attributes and fields

- `indices` (`list[int]`): Sparse vocabulary dimension index array. Required.
- `values` (`list[float]`): Inverse Document Frequency (IDF) weight array. Required.

#### Schema in JSON format

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "title": "SparseVector",
  "type": "object",
  "properties": {
    "indices": {"type": "array", "items": {"type": "integer"}},
    "values": {"type": "array", "items": {"type": "number"}}
  },
  "required": ["indices", "values"],
  "additionalProperties": false
}
```

### Class specification: ProcessedChunk

Represents a processed chunk prepared for embedding and vector upsert.

#### Class attributes and fields

- `chunk_id` (`str`): Deterministic point UUID seed (`{doc_key}_{chunk_index}`). Required.
- `text` (`str`): Embedded text payload containing prepended section breadcrumb. Required.
- `metadata` (`ChunkMetadata`): Structured chunk metadata payload. Required.
- `embedding` (`list[float] | None`): 768-dimensional dense vector coordinates. Defaults to `None`.
- `sparse_embedding` (`SparseVector | None`): Sparse BM25 vector coordinates. Defaults to `None`.

#### Schema in JSON format

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "title": "ProcessedChunk",
  "type": "object",
  "properties": {
    "chunk_id": {"type": "string"},
    "text": {"type": "string"},
    "metadata": {"$ref": "#/$defs/ChunkMetadata"},
    "embedding": {
      "type": ["array", "null"],
      "items": {"type": "number"},
      "default": null
    },
    "sparse_embedding": {
      "type": ["object", "null"],
      "default": null,
      "properties": {
        "indices": {"type": "array", "items": {"type": "integer"}},
        "values": {"type": "array", "items": {"type": "number"}}
      },
      "required": ["indices", "values"]
    }
  },
  "required": ["chunk_id", "text", "metadata"],
  "additionalProperties": false,
  "$defs": {
    "ChunkMetadata": {
      "type": "object",
      "properties": {
        "doc_id": {"type": "string"},
        "content_sha256": {"type": "string"},
        "version": {"type": "integer", "minimum": 1},
        "title": {"type": "string"},
        "doc_type": {"type": "string"},
        "location": {"type": "string"},
        "heading_path": {"type": "array", "items": {"type": "string"}},
        "chunk_index": {"type": "integer", "minimum": 0},
        "chunk_count": {"type": "integer", "minimum": 1},
        "embedding_model": {"type": "string"},
        "indexed_at": {"type": "string"},
        "page_content": {"type": "string"}
      },
      "required": [
        "doc_id", "content_sha256", "version", "title", "doc_type",
        "location", "chunk_index", "chunk_count", "embedding_model",
        "indexed_at", "page_content"
      ]
    }
  }
}
```

---

## Operations and event streaming contracts architecture

The operations registry and SSE streaming layers utilize standardized models for tracking and dispatching asynchronous lifecycle tasks:

### OperationHandle (Asynchronous submission handle)

Returned in HTTP 202 Accepted responses upon admitting an operation to the admission gate.

#### Fields

- `op_id` (`str`): Unique operation identifier (e.g. `op_a1b2c3d4e5f60718`). Required.
- `workspace_id` (`str`): Tenant workspace identifier. Required.
- `doc_id` (`str`): Normalized relative document path. Required.
- `kind` (`OperationKind`): Operation kind (`ingest`, `index`, `rollback`, `retract`, `delete`, `ingest_directory`). Required.
- `parent_id` (`str | None`): Parent operation ID for child directory tasks. Defaults to `None`.
- `status` (`OperationStatus`): Initial admission status, defaults to `QUEUED`.
- `submitted_at` (`datetime`): UTC timestamp when admitted. Required.

### OperationEvent (Snapshot and progress event)

Represents an in-flight progress transition or final terminal event for an operation.

#### Fields

- `op_id` (`str`): Unique operation identifier. Required.
- `parent_id` (`str | None`): Parent operation ID if part of a directory batch. Defaults to `None`.
- `kind` (`OperationKind`): Operation kind. Required.
- `workspace_id` (`str`): Tenant workspace identifier. Required.
- `doc_id` (`str`): Document path. Required.
- `seq` (`int`): Monotonically increasing sequence number per operation. Required.
- `at` (`datetime`): UTC timestamp of the event. Required.
- `status` (`OperationStatus`): Execution status (`QUEUED`, `RUNNING`, `SUCCEEDED`, `FAILED`, `UNCHANGED`, `SKIPPED`, `CANCELLED`). Required.
- `stage` (`OperationStage`): Current pipeline stage. Required.
- `stage_index` (`int`): Zero-based index in the kind's stage sequence. Required.
- `stage_count` (`int`): Total stage count in the kind's sequence. Required.
- `progress` (`tuple[int, int] | None`): Sub-stage counter, e.g. `(completed, total)`. Defaults to `None`.
- `failed_stage` (`OperationStage | None`): Stage where failure occurred if `status == FAILED`. Defaults to `None`.
- `error` (`ErrorInfo | None`): Structured error code and message. Defaults to `None`.
- `doc_state` (`DocumentState | None`): Resulting object store lifecycle state. Defaults to `None`.
- `version` (`int | None`): Target document version number. Defaults to `None`.

### ErrorInfo (Structured error payload)

Captures stable, machine-readable error codes and safe messages:

#### Fields

- `code` (`str`): Machine-readable error code (e.g. `PARSE_FAILED`, `EMBED_REJECTED`, `QUEUE_FULL`). Required.
- `message` (`str`): Safe, human-readable error description. Required.

### Class specification: RawChunk

Represents a structural chunk emitted by StructureAwareChunker before pipeline metadata stamping.

#### Class attributes and fields

- `text` (`str`): Raw chunk text content. Required.
- `location` (`str`): Hierarchical section breadcrumb display string. Required.
- `heading_path` (`list[str]`): Breadcrumb hierarchy as an array of heading strings. Defaults to `[]`.
- `page_content` (`str`): Clean raw chunk text content without prepended breadcrumb. Required.

#### Schema in JSON format

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "title": "RawChunk",
  "type": "object",
  "properties": {
    "text": {"type": "string"},
    "location": {"type": "string"},
    "heading_path": {"type": "array", "items": {"type": "string"}, "default": []},
    "page_content": {"type": "string"}
  },
  "required": ["text", "location", "page_content"],
  "additionalProperties": false
}
```

### Helper function: make_chunk_id

```python
def make_chunk_id(doc_key: str, index: int) -> str:
    """Generate deterministic chunk identifier: {doc_key}_{index}."""
```

- Parameters:
  - `doc_key` (`str`): Non-empty SHA-256 hex digest of `doc_id`.
  - `index` (`int`): Non-negative chunk sequence index.
- Returns:
  - Formatted chunk ID string formatted as `f"{doc_key.strip()}_{index}"`.

## Class specifications: Ingestion reporting

### Class specification: DocumentIngestionStatus

Records the outcome of processing an individual document.

#### Class attributes and fields

- `doc_id` (`str`): Normalized POSIX document identifier. Required.
- `uri` (`str`): Target resource URI. Required.
- `chunks_count` (`int`): Count of indexed chunks produced. Defaults to `0`.
- `status` (`IngestionStatus`): Processing outcome state. Defaults to `IngestionStatus.STORED`.
- `error` (`str | None`): Error message if ingestion failed. Defaults to `None`.

#### Schema in JSON format

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "title": "DocumentIngestionStatus",
  "type": "object",
  "properties": {
    "doc_id": {"type": "string"},
    "uri": {"type": "string"},
    "chunks_count": {"type": "integer", "default": 0},
    "status": {
      "type": "string",
      "enum": ["STORED", "ACTIVE", "RETRACTED", "DELETED", "FAILED", "UNCHANGED", "SKIPPED"],
      "default": "STORED"
    },
    "error": {"type": ["string", "null"], "default": null}
  },
  "required": ["doc_id", "uri"],
  "additionalProperties": false
}
```

### Class specification: IngestionReport

Summarizes the outcome of a batch directory ingestion run.

#### Class attributes and fields

- `workspace_id` (`str`): Owning tenant workspace identifier. Required.
- `total_documents` (`int`): Total documents evaluated. Defaults to `0`.
- `succeeded_documents` (`int`): Count of successfully indexed documents. Defaults to `0`.
- `failed_documents` (`int`): Count of failed documents. Defaults to `0`.
- `unchanged_documents` (`int`): Count of unchanged documents skipped. Defaults to `0`.
- `skipped_documents` (`int`): Count of unsupported documents skipped. Defaults to `0`.
- `total_chunks` (`int`): Total chunks indexed. Defaults to `0`.
- `documents` (`list[DocumentIngestionStatus]`): Per-document status items. Defaults to `[]`.

#### Schema in JSON format

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "title": "IngestionReport",
  "type": "object",
  "properties": {
    "workspace_id": {"type": "string"},
    "total_documents": {"type": "integer", "default": 0},
    "succeeded_documents": {"type": "integer", "default": 0},
    "failed_documents": {"type": "integer", "default": 0},
    "unchanged_documents": {"type": "integer", "default": 0},
    "skipped_documents": {"type": "integer", "default": 0},
    "total_chunks": {"type": "integer", "default": 0},
    "documents": {
      "type": "array",
      "items": {"$ref": "#/$defs/DocumentIngestionStatus"},
      "default": []
    }
  },
  "required": ["workspace_id"],
  "additionalProperties": false,
  "$defs": {
    "DocumentIngestionStatus": {
      "type": "object",
      "properties": {
        "doc_id": {"type": "string"},
        "uri": {"type": "string"},
        "chunks_count": {"type": "integer", "default": 0},
        "status": {"type": "string"},
        "error": {"type": ["string", "null"], "default": null}
      },
      "required": ["doc_id", "uri"]
    }
  }
}
```

---

## Operations and event streaming contracts architecture

The operations registry and SSE streaming layers utilize standardized models for tracking and dispatching asynchronous lifecycle tasks:

### OperationHandle (Asynchronous submission handle)

Returned in HTTP 202 Accepted responses upon admitting an operation to the admission gate.

#### Fields

- `op_id` (`str`): Unique operation identifier (e.g. `op_a1b2c3d4e5f60718`). Required.
- `workspace_id` (`str`): Tenant workspace identifier. Required.
- `doc_id` (`str`): Normalized relative document path. Required.
- `kind` (`OperationKind`): Operation kind (`ingest`, `index`, `rollback`, `retract`, `delete`, `ingest_directory`). Required.
- `parent_id` (`str | None`): Parent operation ID for child directory tasks. Defaults to `None`.
- `status` (`OperationStatus`): Initial admission status, defaults to `QUEUED`.
- `submitted_at` (`datetime`): UTC timestamp when admitted. Required.

### OperationEvent (Snapshot and progress event)

Represents an in-flight progress transition or final terminal event for an operation.

#### Fields

- `op_id` (`str`): Unique operation identifier. Required.
- `parent_id` (`str | None`): Parent operation ID if part of a directory batch. Defaults to `None`.
- `kind` (`OperationKind`): Operation kind. Required.
- `workspace_id` (`str`): Tenant workspace identifier. Required.
- `doc_id` (`str`): Document path. Required.
- `seq` (`int`): Monotonically increasing sequence number per operation. Required.
- `at` (`datetime`): UTC timestamp of the event. Required.
- `status` (`OperationStatus`): Execution status (`QUEUED`, `RUNNING`, `SUCCEEDED`, `FAILED`, `UNCHANGED`, `SKIPPED`, `CANCELLED`). Required.
- `stage` (`OperationStage`): Current pipeline stage. Required.
- `stage_index` (`int`): Zero-based index in the kind's stage sequence. Required.
- `stage_count` (`int`): Total stage count in the kind's sequence. Required.
- `progress` (`tuple[int, int] | None`): Sub-stage counter, e.g. `(completed, total)`. Defaults to `None`.
- `failed_stage` (`OperationStage | None`): Stage where failure occurred if `status == FAILED`. Defaults to `None`.
- `error` (`ErrorInfo | None`): Structured error code and message. Defaults to `None`.
- `doc_state` (`DocumentState | None`): Resulting object store lifecycle state. Defaults to `None`.
- `version` (`int | None`): Target document version number. Defaults to `None`.

### ErrorInfo (Structured error payload)

Captures stable, machine-readable error codes and safe messages:

#### Fields

- `code` (`str`): Machine-readable error code (e.g. `PARSE_FAILED`, `EMBED_REJECTED`, `QUEUE_FULL`). Required.
- `message` (`str`): Safe, human-readable error description. Required.

---

## Class specifications: Retrieval results

### Class specification: RetrievedChunk

Represents an individual retrieved and gated (or bounded-read) source passage chunk.

#### Class attributes and fields

- `similarity` (`float`): Cosine similarity between query dense vector and chunk dense vector, or `0.0` when dense cosine gating is bypassed (`method="sparse"` with `relevance_threshold=0.0`, or `read_chunks`). Required.
- `fused_rank` (`int`): Pre-gate zero-based RRF position in Qdrant's fused response, or zero-based position within a `read_chunks` page (`ge=0`). Required.
- `coalesced_chunk_indices` (`list[int]`): Ordered zero-based chunk indices merged when coalescing is enabled; defaults to `[]` when uncoalesced.
- `chunk_metadata` (`ChunkMetadata`): Structured chunk metadata payload stored in Qdrant. Required.

#### Class methods

- `from_scored_point(cls, point: models.ScoredPoint, similarity: float, fused_rank: int) -> RetrievedChunk`: Strictly deserializes a Qdrant `ScoredPoint` payload into `ChunkMetadata`. Raises `ValueError` if `point.payload` is empty and `ValidationError` if schema validation fails.
- `from_record(cls, record: models.Record, *, similarity: float = 0.0, fused_rank: int = 0) -> RetrievedChunk`: Strictly deserializes a Qdrant scroll `Record` payload into `ChunkMetadata` (used by `KnowledgeRetriever.read_chunks`). Raises `ValueError` if `record.payload` is empty and `ValidationError` if schema validation fails.

### Class specification: ChunkReadResult

Typed result returned by `KnowledgeRetriever.read_chunks` for an ordered, version-pinned bounded chunk read.

#### Class attributes and fields

- `workspace_id` (`str`): Owning tenant workspace identifier. Required.
- `doc_id` (`str`): Requested document identifier. Required.
- `start_chunk` (`int`): Requested zero-based start chunk offset (clamped to `>= 0`). Required.
- `limit` (`int`): Requested maximum number of chunks to return. Required.
- `total_chunks` (`int`): Total number of active, version-pinned chunks available for the document (`ge=0`). Required.
- `chunks` (`list[RetrievedChunk]`): Ordered source passages sorted by `chunk_index` ascending; defaults to `[]` when none match.

