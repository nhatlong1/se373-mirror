# Document store module specification

This document specifies the S3 SeaweedFS document storage adapter that manages versioned file blobs, manifests, directory indices, and audit event logs. The implementation resides in [src/services/knowledge/document_store.py](../../../src/services/knowledge/document_store.py).

## Module overview

The `services.knowledge.document_store` module implements immutable versioning and lifecycle state management on top of Amazon Simple Storage Service (S3) compatible storage. Every tenant workspace maps injectively to an isolated bucket named `ws-{workspace_id}`.

- Source path: [src/services/knowledge/document_store.py](../../../src/services/knowledge/document_store.py)
- Dependencies: `hashlib`, `logging`, `threading`, `unicodedata`, `datetime`, `pathlib.PurePosixPath`, `pathlib.PureWindowsPath`, `uuid.uuid4`, `boto3`, `botocore.exceptions.ClientError`, [src/core/config.py](../../../src/core/config.py), [src/services/knowledge/schemas.py](../../../src/services/knowledge/schemas.py)

---

## Storage architecture and naming rules

Each tenant occupies an isolated S3 bucket with deterministic object paths guaranteeing isolation and auditability:

### Workspace bucket validation

Bucket names follow the format `ws-{workspace_id}`, validated by `validate_workspace_id(workspace_id)`:

- Regular expression: `^[a-z0-9][a-z0-9-]{1,58}[a-z0-9]$`
- Length boundary: 3 to 60 characters.
- Constraints: Lowercase alphanumeric characters and hyphens only; cannot start or end with a hyphen.
- Error handling: Raises `ValueError` if the workspace identifier does not conform.

### Document path normalization

The `normalize_doc_id(doc_id: str) -> str` utility sanitizes incoming file paths:

- Unicode normalization: Converts text to Unicode Normalization Form C (NFC) and strips surrounding whitespace.
- Leading slash rejection: Rejects leading forward slashes (`/`) and backslashes (`\`) immediately after Unicode and whitespace normalization and before `pathlib` checks.
- Delimiter standardization: Converts Windows backslashes (`\`) to POSIX forward slashes (`/`), stripping trailing slashes only.
- Absolute path and drive rejection: Rejects any non-empty `PurePosixPath.anchor` or `PureWindowsPath.anchor` (covering POSIX roots, Windows absolute paths such as `C:/docs/...`, UNC paths, and drive-relative paths such as `C:foo` and `1:b` on any OS, independent of whether input passed through router staging).
- Traversal protection: Strictly rejects `.` and `..` segments, empty path components, and null bytes (`\x00`).
- Byte size boundary: Rejects any individual segment whose UTF-8 encoded length exceeds 255 bytes.
- Error handling: Raises `InvalidDocIdError` (a `ValueError` subclass mapped to HTTP `400 Bad Request` in [src/core/exceptions.py](../../../src/core/exceptions.py)).

### S3 bucket object layout

Within each tenant bucket, objects adhere to the following directory layout:

```
ws-{workspace_id}/
|-- index.json
|-- documents/{doc_key}/
|   |-- manifest.json
|   `-- versions/
|       |-- 000001/
|       |   |-- content
|       |   `-- meta.json
|       `-- 000002/
|           |-- content
|           `-- meta.json
`-- audit/{doc_key}/
    `-- {utc_timestamp}-{event_id}.json
```

Key derivation functions:
- `get_doc_key(doc_id)`: SHA-256 hexadecimal digest of normalized `doc_id`.
- `get_manifest_key(doc_key)`: `documents/{doc_key}/manifest.json`.
- `get_content_key(doc_key, version)`: `documents/{doc_key}/versions/{version:06d}/content`.
- `get_meta_key(doc_key, version)`: `documents/{doc_key}/versions/{version:06d}/meta.json`.
- `get_index_key()`: `"index.json"`.

## State machine transitions

Document lifecycles transition across five discrete states recorded in `manifest.json`:

| From state | Operation | Target state | Description |
|---|---|---|---|
| `NONE` | `ingest` | `STORED` | Initial document version bytes and metadata committed to S3. |
| `STORED` | `index` | `ACTIVE` | Vectors indexed into Qdrant; version promoted to active retrieval. |
| `STORED` | `retract` | `RETRACTED` | Version retracted before ever reaching active status. |
| `ACTIVE` | `ingest` | `STORED` | New revision uploaded; advances `latest_version` while active serves search. |
| `ACTIVE` | `retract` | `RETRACTED` | Active document temporarily removed from retrieval; history preserved. |
| `ACTIVE` | `rollback` | `ACTIVE` | Reverts active pointer to an earlier valid version number. |
| `RETRACTED` | `rollback` | `ACTIVE` | Un-retracts document by reactivating a specified prior version. |
| `RETRACTED` | `delete` | `DELETED` | Terminal state; content bytes purged, metadata and audit retained. |
| `DELETED` | `ingest` | `STORED` | Resurrects document path, advancing version counter beyond deleted history. |

## Transactional mutation architecture

Mutations are executed as coordinated transactional sequences against SeaweedFS S3 storage:

### Ingestion candidate evaluation

Determines version allocation and idempotency before any storage mutations occur:

1. Path validation: Normalizes `doc_id` to POSIX NFC form and derives `doc_key`.
2. Existing manifest inspection: Reads `manifest.json` if present.
3. Idempotency evaluation: Computes the SHA-256 checksum of incoming raw bytes. If the document is currently in `ACTIVE` state and its `active_sha256` matches the incoming checksum, the ingestion returns `is_unchanged=True` without allocating a version.
4. Version allocation: Allocates `latest_version + 1`, or reuses a stored version if recovering from a failed index attempt.

### Storage commit lifecycle

Commits raw content bytes and metadata while holding document and workspace synchronization locks:

1. Content write: Stores immutable raw bytes at `versions/{version:06d}/content`.
2. Conditional metadata write: Commits `meta.json` with `If-None-Match: *` to prevent accidental overwrites.
3. Manifest update: Sets state to `STORED`, advancing `latest_version` and updating `latest_sha256`.
4. Audit logging: Emits an append-only `AuditEvent` with event type `ingest`.
5. Directory cache update: Updates tenant-level `index.json` under workspace lock.

### Version promotion and failure handling

Transitions a committed version to active serving after vector indexing succeeds or fails:

1. Promotion: Upon successful Qdrant vector upsert, advances `active_version` and `indexed_version` to the new version, updates `active_sha256`, transitions state to `ACTIVE`, commits indexing timestamp to `meta.json`, logs an `index` audit event, and refreshes `index.json`.
2. Indexing failure: If vector upsert fails, the document remains in `STORED` state with active pointers unchanged. Captures the failure reason under `last_error` in `manifest.json` and logs an `index_failed` audit event.

### Rollback mechanics

Restores a previous valid version without rewriting history:

1. Target validation: Confirms target version exists and its content bytes are intact.
2. Pointer update: Points `active_version` and `active_sha256` to the target version, transitioning state to `ACTIVE`.
3. Audit logging: Records a `rollback` audit event capturing the restored version number.
4. Directory cache: Refreshes `index.json` with the restored active version.

### Retraction mechanics

Temporarily removes an active document from customer retrieval:

1. State transition: Transitions document state to `RETRACTED`.
2. Pointer clearing: Clears `active_version`, `active_sha256`, and `indexed_version` pointers while preserving full version content and history in S3.
3. Audit logging: Records a `retract` audit event.
4. Directory cache: Marks the document entry as `RETRACTED` in `index.json`.

### Deletion and history archiving

Terminally archives a document:

1. Content purge: Permanently deletes raw content bytes across all version directories (`versions/{n:06d}/content`).
2. Metadata preservation: Retains `meta.json` records with a `content_deleted_at` timestamp for audit compliance.
3. Manifest archive: Transitions state to `DELETED` and clears active version pointers.
4. Audit logging: Records a `delete` audit event.
5. Directory cache: Removes the document entry from `index.json`.

## Concurrency control architecture

The store coordinates concurrent mutations across two synchronization lock levels:

- Per-document lock (`get_doc_lock`): Mutex lock acquired for all mutations on a specific document path. Prevents race conditions during version allocation, S3 object writes, and pointer updates.
- Per-workspace lock (`get_ws_lock`): Mutex lock acquired when updating or rebuilding `index.json`. Prevents interleaved writes to the workspace directory index.

---

## Module-level functions and constants

### Constant: WORKSPACE_ID_PATTERN

`WORKSPACE_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{1,58}[a-z0-9]$")`. Enforces valid S3 bucket naming characters.

### Function: validate_workspace_id

```python
def validate_workspace_id(workspace_id: str) -> str:
    """Validate tenant workspace ID against strict security and injective mapping rules."""
```

- Parameters:
  - `workspace_id` (`str`): Target tenant workspace ID.
- Return value:
  - `str`: The validated workspace ID.
- Exceptions raised:
  - `ValueError`: If `workspace_id` fails `WORKSPACE_ID_PATTERN` matching.

### Function: normalize_doc_id

```python
def normalize_doc_id(doc_id: str) -> str:
    """Normalize and validate doc_id as a relative NFC POSIX path."""
```

- Parameters:
  - `doc_id` (`str`): Raw document identifier or path.
- Return value:
  - `str`: Unicode NFC normalized, forward-slash POSIX path without leading or trailing slashes.
- Exceptions raised:
  - `ValueError`: If `doc_id` is empty, contains null bytes (`\x00`), Windows drive letters (`C:`), path traversal tokens (`.` or `..`), or path segments exceeding 255 UTF-8 bytes.

## Class specification: DocumentStore

`DocumentStore` manages version allocation, document state transitions, lock synchronization, and S3 persistence.

```python
class DocumentStore:
```

### Initializer: __init__

```python
def __init__(
    self,
    endpoint_url: str | None = None,
    access_key: str | None = None,
    secret_key: str | None = None,
    region_name: str | None = None,
) -> None:
```

- Initializes `boto3.client("s3", ...)` using runtime configuration settings.
- Sets up two-tier in-memory thread lock registries: `_doc_locks` (per document) and `_ws_locks` (per workspace `index.json`).

### Lock management methods

- `get_doc_lock(self, workspace_id: str, doc_key: str) -> threading.Lock`: Returns the mutex lock for mutating a specific document's manifest, versions, and audit entries.
- `get_ws_lock(self, workspace_id: str) -> threading.Lock`: Returns the mutex lock for updating the tenant `index.json` file.

### Static key derivation methods

- `get_workspace_bucket(workspace_id: str) -> str`: Returns `f"ws-{valid_id}"`.
- `get_doc_key(doc_id: str) -> str`: Returns `hashlib.sha256(normalized_doc_id.encode("utf-8")).hexdigest()`.
- `get_content_key(doc_key: str, version: int) -> str`: Returns `f"documents/{doc_key}/versions/{version:06d}/content"`.
- `get_meta_key(doc_key: str, version: int) -> str`: Returns `f"documents/{doc_key}/versions/{version:06d}/meta.json"`.
- `get_manifest_key(doc_key: str) -> str`: Returns `f"documents/{doc_key}/manifest.json"`.
- `get_index_key() -> str`: Returns `"index.json"`.

### Bucket and manifest inspection methods

#### Method: is_bucket_exists / ensure_bucket_exists

- `is_bucket_exists(workspace_id: str) -> bool`: Executes `head_bucket`, catching 404/NoSuchBucket.
- `ensure_bucket_exists(workspace_id: str) -> str`: Creates the bucket if it does not exist, and returns the bucket name.

#### Method: get_manifest

```python
def get_manifest(self, workspace_id: str, doc_key: str) -> DocumentManifest | None:
    """Retrieve parsed DocumentManifest from S3, returning None if missing."""
```

#### Method: get_version_metadata

```python
def get_version_metadata(
    self, workspace_id: str, doc_key: str, version: int
) -> DocumentMetadata | None:
    """Retrieve DocumentMetadata for a specific version number."""
```

#### Method: get_index

```python
def get_index(self, workspace_id: str) -> DirectoryIndex:
    """Retrieve DirectoryIndex from index.json, creating a new index if absent."""
```

### Ingestion lifecycle mutation methods

#### Method: check_ingest_candidate

```python
def check_ingest_candidate(
    self, workspace_id: str, doc_id: str, raw_bytes: bytes
) -> tuple[int, bool, DocumentState]:
    """Inspect current document state and determine allocated version and idempotency."""
```

- Returns `(allocated_version, is_unchanged, current_state)`.
- If active version SHA-256 matches input bytes, returns `is_unchanged=True`.

#### Method: store_document

```python
def store_document(
    self,
    workspace_id: str,
    doc_id: str,
    version: int,
    filename: str,
    content_bytes: bytes,
    actor: str,
    extra_metadata: dict[str, Any] | None = None,
    doc_type: DocType = DocType.MARKDOWN,
    title: str = "",
) -> tuple[DocumentManifest, DocumentMetadata, AuditEvent]:
    """Upload raw content bytes, version metadata, audit event, and update manifest to STORED."""
```

- Holds `get_doc_lock` and `get_ws_lock`.
- Writes `content` bytes and `meta.json`.
- Appends `AuditEvent` of type `ingest` (`from_state -> STORED`).
- Updates `manifest.json` (`state=DocumentState.STORED`, `latest_version=version`).
- Updates `index.json`.

#### Method: record_indexed

```python
def record_indexed(
    self,
    workspace_id: str,
    doc_id: str,
    version: int,
    chunk_count: int,
    actor: str,
) -> tuple[DocumentManifest, DocumentMetadata, AuditEvent]:
    """Transition document from STORED to ACTIVE after vector upsert."""
```

- Transitions manifest to `DocumentState.ACTIVE`, updating `active_version` and `indexed_version`.
- Updates `meta.json` with `indexed_at` and `chunk_count`.
- Writes `AuditEvent` of type `index`.
- Updates `index.json`.

#### Method: record_index_failed

```python
def record_index_failed(
    self,
    workspace_id: str,
    doc_id: str,
    version: int,
    error_message: str,
    actor: str,
) -> tuple[DocumentManifest, AuditEvent]:
    """Record indexing failure in manifest last_error without advancing active_version."""
```

- Keeps document in `STORED` state, updating `last_error=DocumentError(stage="index", message=error_message, at=now)`.
- Writes `AuditEvent` of type `index_failed`.

#### Method: rollback

```python
def rollback(
    self,
    workspace_id: str,
    doc_key: str,
    target_version: int,
    actor: str = "system",
) -> tuple[DocumentManifest, AuditEvent]:
    """Roll back active pointer to an earlier valid version."""
```

- Verifies `target_version <= latest_version` and that target content exists.
- Updates `active_version = target_version` and `active_sha256`.
- Appends `AuditEvent` of type `rollback`.

#### Method: retract

```python
def retract(
    self,
    workspace_id: str,
    doc_key: str,
    actor: str = "system",
) -> tuple[DocumentManifest, AuditEvent]:
    """Retract active document from search while retaining content and version history in S3."""
```

- Updates manifest to `DocumentState.RETRACTED`, recording `retracted_at` and `retracted_by`.
- Appends `AuditEvent` of type `retract`.

#### Method: delete_document

```python
def delete_document(
    self,
    workspace_id: str,
    doc_key: str,
    actor: str = "system",
) -> tuple[DocumentManifest, AuditEvent]:
    """Delete document content bytes from S3 while retaining metadata and audit logs."""
```

- Updates manifest to `DocumentState.DELETED`.
- Deletes `content` bytes across all versions while preserving `meta.json`.
- Appends `AuditEvent` of type `delete`.
- Removes entry from `index.json`.

### Content retrieval and index rebuild methods

- `read_version_content(workspace_id: str, doc_key: str, version: int) -> bytes`: Returns raw bytes of the specified version.
- `read_active_content(workspace_id: str, doc_id: str) -> bytes`: Returns raw bytes of the current active version.
- `rebuild_index(workspace_id: str) -> DirectoryIndex`: Scans all `manifest.json` files in the bucket and reconstructs `index.json`.
