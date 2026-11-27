# Knowledge base endpoints specification

This document specifies the HTTP endpoints for document ingestion, versioning, indexing lifecycle mutations, event streaming, and administrative reconciliation. The implementation resides in [src/api/v1/endpoints/kb.py](../../../../src/api/v1/endpoints/kb.py).

## Module overview

The `api.v1.endpoints.kb` module exposes HTTP interfaces for managing tenant document collections. It bridges external clients to `KnowledgeService`, regulating concurrency through the admission gate and orchestrating background ingestion, parsing, chunking, and vector indexing.

- Source path: [src/api/v1/endpoints/kb.py](../../../../src/api/v1/endpoints/kb.py)
- Dependencies: `fastapi.APIRouter`, `fastapi.UploadFile`, `fastapi.responses.StreamingResponse`, [src/api/deps.py](../../../../src/api/deps.py), [src/api/v1/ports.py](../../../../src/api/v1/ports.py), [src/schemas/auth.py](../../../../src/schemas/auth.py), [src/schemas/kb.py](../../../../src/schemas/kb.py), [src/services/knowledge/service.py](../../../../src/services/knowledge/service.py)

## Router instance and mount points

The module initializes an `APIRouter` instance with router-level workspace owner authorization:

```python
router = APIRouter(dependencies=[Depends(require_portal_owner)])
```

`require_portal_owner` executes at the router level before every `/kb` route, enforcing `X-Workspace-ID` validation via `get_tenant_context`, `Authorization: Bearer` authentication, and workspace-owner role-based access control (RBAC). Non-mutating handlers omit the `owner` parameter; the 7 mutating document lifecycle handlers inject `owner` to read `owner.username` from FastAPI's per-request dependency cache without re-running authentication.

Mounted onto `api_v1_router` in [src/api/v1/router.py](../../../../src/api/v1/router.py) with prefix `"/kb"` and tags `["Knowledge Base"]`. The root application mounts `api_v1_router` under canonical and legacy paths:

- Canonical prefix: `/api/v1/kb`.
- Backward-compatible alias: `/api/kb`.

## Tenant isolation and authentication

Router-level `APIRouter(dependencies=[Depends(require_portal_owner)])` enforces both workspace context validation via `get_tenant_context` and portal owner authorization via `require_portal_owner` in [src/api/deps.py](../../../../src/api/deps.py) across every route in `kb.py`, including isolated mounts of `kb_router`.

- Required workspace header: `X-Workspace-ID` (3-60 characters matching `WORKSPACE_ID_RE`: `^[a-z0-9][a-z0-9-]{1,58}[a-z0-9]$`, lowercase alphanumeric and hyphens only, starting and ending with a lowercase letter or digit). Missing or malformed values return HTTP `400 Bad Request`.
- Required authentication header: `Authorization: Bearer <token>`. Unauthenticated callers (including missing, malformed, expired, or invalid Bearer tokens, or alternative headers such as `X-Session-Token`) are rejected with HTTP `401 Unauthorized`.
- Owner-only RBAC and workspace membership: Callers whose role is not `owner` (such as `staff` or `customer`), or `owner` accounts without access to the target `X-Workspace-ID` (cross-workspace access), are rejected with HTTP `403 Forbidden`.
- Server-derived actor attribution: Across all 7 mutating document lifecycle endpoints (`ingest`, `edit`, `ingest-directory`, `index`, `rollback`, `retract`, and `DELETE` and `POST .../delete`), the backend always records the authenticated `owner.username` as the audit actor. Any client-supplied `actor` form field, JSON body field, or query parameter is deprecated and ignored. (`POST /api/v1/kb/reconcile` still accepts an optional `actor` query parameter defaulting to `"reconcile"`, while requiring `Authorization: Bearer <token>` and `require_portal_owner`.)
- Multi-tenant isolation: Read and write operations isolate storage to the tenant SeaweedFS bucket (`ws-{workspace_id}`) and Qdrant vector collection (`ws-{workspace_id}`).
- Probing protection: Single-operation endpoints (`GET /operations/{op_id}`, `GET /operations/{op_id}/events`, `POST /operations/{op_id}/cancel`) verify that the requested operation belongs to the caller's workspace. Foreign operation lookups return HTTP `404 Not Found` to prevent tenant probing and information leakage.

## Concurrency control and error responses

Mutating endpoints dispatch operations to the background admission gate and return `202 Accepted` immediately with an [OperationHandle](../../../../src/services/knowledge/schemas.py#L448-L465).

- Saturated admission queue: When the admission gate queue exceeds capacity, `QueueFullError` is raised. The registered exception handler maps this to HTTP `429 Too Many Requests` conforming to RFC 9457, returning a `Retry-After: 5` response header.
- Lifecycle conflicts: Invalid lifecycle transitions (such as deleting an unretracted document) return HTTP `409 Conflict`.
- Missing entities: Unmatched documents, versions, or operations return HTTP `404 Not Found`.

## Ingestion endpoints

### Ingest single document file

Uploads a document file and schedules asynchronous admission, storage, chunking, and dual-vector indexing.

- Method: `POST`
- Canonical path: `/api/v1/kb/documents/ingest`
- Alias path: `/api/kb/documents/ingest`
- Content type: `multipart/form-data`
- Supported formats (`SUPPORTED_EXTENSIONS` in [src/services/knowledge/pipeline.py](../../../../src/services/knowledge/pipeline.py)):
  - Plaintext: `.txt`, `.md`, `.markdown`, `.html`
  - PDF: `.pdf`
  - CSV: `.csv`
  - XLSX: `.xlsx`
  - Unsupported file extensions are rejected synchronously with HTTP `400 Bad Request`.
- Upload validation: Empty (`0`-byte) files are rejected synchronously with HTTP `400 Bad Request` before creating any temporary staging directory; uploads exceeding `MAX_UPLOAD_SIZE_BYTES` (`50 MiB`) are rejected with HTTP `413 Payload Too Large` and any partial staging directory is cleaned up; invalid, leading-slash, absolute, or path-traversal `doc_id` values raise `InvalidDocIdError` (mapped to HTTP `400 Bad Request` across all KB document routes by [src/core/exceptions.py](../../../../src/core/exceptions.py)).
- Duplicate content handling (`AdmissionGate`): Returns `202 Accepted` immediately with an `OperationHandle`. During asynchronous worker execution:
  - If the raw content SHA-256 matches an existing `ACTIVE` (or other non-`STORED`, non-`DELETED`) document, ingestion is a no-op (`No-Op Ingestion`) and emits a terminal `OperationEvent` with `status: "UNCHANGED"` (`OperationStatus.UNCHANGED`) at `stage: "ACCEPTED"`, without allocating a new version or re-embedding.
  - If the raw content SHA-256 matches a `STORED` document, the worker resumes indexing on the existing stored version via `reindex()` without allocating a new version.
- Response status: `202 Accepted`
- Response model: [OperationHandle](../../../../src/services/knowledge/schemas.py#L448-L465)

#### Request parameters

- `file` (`UploadFile`, form-data): Binary document file payload. Required.
- `doc_id` (`str | None`, form-data): Optional custom relative POSIX document path identifier. If omitted, defaults to the uploaded file name.
- `actor` (`str | None`, form-data): Deprecated and ignored. The backend always records the authenticated `owner.username`.

#### Example request

```bash
curl -X POST "http://localhost:8000/api/v1/kb/documents/ingest" \
  -H "Authorization: Bearer <token>" \
  -H "X-Workspace-ID: iron-viet-fitness" \
  -F "file=@gym_rules.pdf"
```

#### Example response

```json
{
  "op_id": "op_a4b3c2d1e0f90001",
  "workspace_id": "iron-viet-fitness",
  "doc_id": "gym_rules.pdf",
  "kind": "ingest",
  "parent_id": null,
  "status": "QUEUED",
  "submitted_at": "2026-11-08T01:00:00.000000Z"
}
```

### Ingest directory of documents

Schedules asynchronous batch ingestion for all supported documents located in a server-accessible filesystem directory. Client-supplied `actor` in `IngestDirectoryRequest` is deprecated and ignored; the backend always records the authenticated `owner.username`.

- Method: `POST`
- Canonical path: `/api/v1/kb/documents/ingest-directory`
- Alias path: `/api/kb/documents/ingest-directory`
- Content type: `application/json`
- Request schema: [IngestDirectoryRequest](../../schemas/kb.md#class-specification-ingestdirectoryrequest)
- Response status: `202 Accepted`
- Response model: [OperationHandle](../../../../src/services/knowledge/schemas.py#L448-L465)

#### Example request

```bash
curl -X POST "http://localhost:8000/api/v1/kb/documents/ingest-directory" \
  -H "Authorization: Bearer <token>" \
  -H "X-Workspace-ID: iron-viet-fitness" \
  -H "Content-Type: application/json" \
  -d '{
    "dir_path": "/var/data/handbooks",
    "recursive": true
  }'
```

#### Example response

```json
{
  "op_id": "op_d9e8f7a6b5c40002",
  "workspace_id": "iron-viet-fitness",
  "doc_id": "handbooks",
  "kind": "ingest",
  "parent_id": null,
  "status": "QUEUED",
  "submitted_at": "2026-11-08T01:00:05.000000Z"
}
```

## Document inspection and versioning endpoints

### List documents

Fetches the raw workspace directory index persisted in S3 (`index.json`). Live or replayed operation state for in-flight or failed ADR-0009 uploads is served via `GET /api/v1/kb/operations/events`.

- Method: `GET`
- Canonical path: `/api/v1/kb/documents`
- Alias path: `/api/kb/documents`
- Response status: `200 OK`
- Response model: [DirectoryIndex](../../../../src/services/knowledge/schemas.py#L108-L114)

#### Example request

```bash
curl -X GET "http://localhost:8000/api/v1/kb/documents" \
  -H "Authorization: Bearer <token>" \
  -H "X-Workspace-ID: iron-viet-fitness"
```

#### Example response

```json
{
  "schema_version": 1,
  "workspace_id": "iron-viet-fitness",
  "updated_at": "2026-11-08T01:00:10.000000Z",
  "documents": [
    {
      "doc_id": "gym_rules.pdf",
      "doc_key": "9f2a8b1c4d5e6f708192a3b4c5d6e7f8091a2b3c4d5e6f708192a3b4c5d6e7f8",
      "state": "ACTIVE",
      "active_version": 1,
      "latest_version": 1,
      "updated_at": "2026-11-08T01:00:10.000000Z"
    }
  ]
}
```

### Get document manifest

Retrieves the raw S3 document manifest for a specific document, including versioning state (`state`) and persisted error details (`last_error`).

- Method: `GET`
- Canonical path: `/api/v1/kb/documents/{doc_id}`
- Alias path: `/api/kb/documents/{doc_id}`
- Path parameter: `doc_id` (`str`): Document path identifier (supports multi-segment path via `:path`).
- Response status: `200 OK`
- Response model: [DocumentManifest](../../../../src/services/knowledge/schemas.py#L74-L94)

#### Example request

```bash
curl -X GET "http://localhost:8000/api/v1/kb/documents/policies/refund.md" \
  -H "Authorization: Bearer <token>" \
  -H "X-Workspace-ID: iron-viet-fitness"
```

#### Example response

```json
{
  "schema_version": 1,
  "workspace_id": "iron-viet-fitness",
  "doc_id": "policies/refund.md",
  "doc_key": "3b1c2d4e5f60718293a4b5c6d7e8f901a2b3c4d5e6f708192a3b4c5d6e7f8091",
  "doc_type": "markdown",
  "state": "ACTIVE",
  "latest_version": 2,
  "latest_sha256": "8f4e2b...",
  "active_version": 2,
  "active_sha256": "8f4e2b...",
  "indexed_version": 2,
  "created_at": "2026-11-01T08:00:00.000000Z",
  "updated_at": "2026-11-08T01:02:00.000000Z",
  "retracted_at": null,
  "retracted_by": null,
  "deleted_at": null,
  "deleted_by": null,
  "last_error": null
}
```

### List document audit trail

Fetches a bounded chronological list of recent append-only audit trail events for a document from S3 object storage (`audit/{doc_key}/{utc_ts}-{event_id}.json`).

- Method: `GET`
- Canonical path: `/api/v1/kb/documents/{doc_id}/audit`
- Alias path: `/api/kb/documents/{doc_id}/audit`
- Path parameter: `doc_id` (`str`): Document path identifier (supports multi-segment path via `:path`).
- Query parameter:
  - `limit` (`int`): Maximum number of most recent audit events to return. Defaults to `50` (`DEFAULT_AUDIT_EVENTS_LIMIT`), constrained to `1 <= limit <= 200` (`MAX_AUDIT_EVENTS_LIMIT`). Out-of-bounds or invalid values return HTTP `422 Unprocessable Entity`.
- Error responses: Returns HTTP `404 Not Found` if the document manifest does not exist.
- Response status: `200 OK`
- Response model: [list[AuditEvent]](../../../../src/services/knowledge/schemas.py#L128-L156)

#### Example request

```bash
curl -X GET "http://localhost:8000/api/v1/kb/documents/policies/refund.md/audit?limit=50" \
  -H "Authorization: Bearer <token>" \
  -H "X-Workspace-ID: iron-viet-fitness"
```

#### Example response

```json
[
  {
    "event_id": "550e8400-e29b-41d4-a716-446655440000",
    "at": "2026-11-08T01:02:00.000000Z",
    "actor": "owner_admin",
    "doc_id": "policies/refund.md",
    "event": "ingest",
    "from_state": "ACTIVE",
    "to_state": "STORED",
    "version": 2,
    "sha256": "8f4e2b...",
    "detail": {}
  },
  {
    "event_id": "660e8400-e29b-41d4-a716-446655440001",
    "at": "2026-11-08T01:02:05.000000Z",
    "actor": "owner_admin",
    "doc_id": "policies/refund.md",
    "event": "index",
    "from_state": "STORED",
    "to_state": "ACTIVE",
    "version": 2,
    "sha256": "8f4e2b...",
    "detail": {
      "chunk_count": 4
    }
  }
]
```

### List document version metadata

Fetches the complete historical array of version metadata records for a document.

- Method: `GET`
- Canonical path: `/api/v1/kb/documents/{doc_id}/versions`
- Alias path: `/api/kb/documents/{doc_id}/versions`
- Path parameter: `doc_id` (`str`): Document path identifier.
- Response status: `200 OK`
- Response model: [list[DocumentMetadata]](../../../../src/services/knowledge/schemas.py#L46-L63)

#### Example request

```bash
curl -X GET "http://localhost:8000/api/v1/kb/documents/policies/refund.md/versions" \
  -H "Authorization: Bearer <token>" \
  -H "X-Workspace-ID: iron-viet-fitness"
```

#### Example response

```json
[
  {
    "schema_version": 1,
    "doc_id": "policies/refund.md",
    "doc_key": "3b1c2d4e5f60718293a4b5c6d7e8f901a2b3c4d5e6f708192a3b4c5d6e7f8091",
    "version": 1,
    "filename": "refund.md",
    "doc_type": "markdown",
    "title": "Chính sách hoàn tiền",
    "size_bytes": 1024,
    "sha256": "1a2b3c...",
    "content_key": "documents/3b1c.../versions/000001/content",
    "created_at": "2026-11-01T08:00:00.000000Z",
    "created_by": "owner_admin",
    "indexed_at": "2026-11-01T08:00:04.000000Z",
    "chunk_count": 3,
    "content_deleted_at": null
  }
]
```

### Download raw version content

Streams the raw binary content bytes for a specific document version directly from object storage.

- Method: `GET`
- Canonical path: `/api/v1/kb/documents/{doc_id}/versions/{v}/content`
- Alias path: `/api/kb/documents/{doc_id}/versions/{v}/content`
- Path parameters:
  - `doc_id` (`str`): Document path identifier.
  - `v` (`int`): Historical version number.
- Response status: `200 OK`
- Content type: `application/octet-stream`

#### Example request

```bash
curl -X GET "http://localhost:8000/api/v1/kb/documents/policies/refund.md/versions/1/content" \
  -H "Authorization: Bearer <token>" \
  -H "X-Workspace-ID: iron-viet-fitness" \
  --output refund_v1.md
```

## Lifecycle mutation endpoints

### Edit plaintext document

Replaces the content of an existing plaintext FAQ or policy document and schedules asynchronous re-indexing while preserving exact whitespace and newlines. Client-supplied `actor` in `EditDocumentRequest` is deprecated and ignored; the backend always records the authenticated `owner.username`.

- Method: `POST`
- Canonical path: `/api/v1/kb/documents/{doc_id}/edit`
- Alias path: `/api/kb/documents/{doc_id}/edit`
- Path parameter: `doc_id` (`str`): Document path identifier (supports multi-segment path via `:path`).
- Content type: `application/json`
- Request schema: [EditDocumentRequest](../../../../src/schemas/kb.py#L107-L126) (`content` preserves leading/trailing whitespace and newlines via `StringConstraints(strip_whitespace=False)` while rejecting empty or whitespace-only input; `actor` is deprecated and ignored).
- Editable formats: Plaintext formats only (`.txt`, `.md`, `.markdown`, `.html`; `EDITABLE_TEXT_DOC_TYPES`: `txt`, `markdown`, `html`).
- Error responses:
  - `404 Not Found`: Document does not exist or its manifest state is `DELETED`.
  - `400 Bad Request`: Non-editable binary or tabular format (`.pdf`, `.csv`, `.xlsx`) or invalid or traversal `doc_id`.
  - `422 Unprocessable Entity`: `content` fails schema validation (missing, empty, or whitespace-only).
- Duplicate content handling (`AdmissionGate`): Returns `202 Accepted` immediately with an `OperationHandle`. During asynchronous worker execution:
  - If the UTF-8 content SHA-256 matches an existing `ACTIVE` (or other non-`STORED`, non-`DELETED`) document, ingestion is a no-op and emits a terminal `OperationEvent` with `status: "UNCHANGED"` (`OperationStatus.UNCHANGED`) at `stage: "ACCEPTED"`, without allocating a new version or re-embedding.
  - If the UTF-8 content SHA-256 matches a `STORED` document, the worker resumes indexing on the existing stored version via `reindex()` without allocating a new version.
- Response status: `202 Accepted`
- Response model: [OperationHandle](../../../../src/services/knowledge/schemas.py#L448-L465)

#### Example request

```bash
curl -X POST "http://localhost:8000/api/v1/kb/documents/policies/refund.md/edit" \
  -H "Authorization: Bearer <token>" \
  -H "X-Workspace-ID: iron-viet-fitness" \
  -H "Content-Type: application/json" \
  -d '{
    "content": "# Chính sách hoàn tiền\n\nHoàn trả 100% học phí trong vòng 7 ngày đầu tiên.\n"
  }'
```

#### Example response

```json
{
  "op_id": "op_c3d4e5f6a7b80003",
  "workspace_id": "iron-viet-fitness",
  "doc_id": "policies/refund.md",
  "kind": "ingest",
  "parent_id": null,
  "status": "QUEUED",
  "submitted_at": "2026-11-08T01:03:00.000000Z"
}
```

### Reindex stored document

Schedules discrete re-chunking and vector re-indexing for a previously stored document version without re-uploading content.

- Method: `POST`
- Canonical path: `/api/v1/kb/documents/{doc_id}/index`
- Alias path: `/api/kb/documents/{doc_id}/index`
- Path parameter: `doc_id` (`str`): Document path identifier.
- Query parameter: `actor` (`str | None`): Deprecated and ignored. The backend always records the authenticated `owner.username`.
- Response status: `202 Accepted`
- Response model: [OperationHandle](../../../../src/services/knowledge/schemas.py#L448-L465)

#### Example request

```bash
curl -X POST "http://localhost:8000/api/v1/kb/documents/policies/refund.md/index" \
  -H "Authorization: Bearer <token>" \
  -H "X-Workspace-ID: iron-viet-fitness"
```

### Rollback document version

Schedules restoration of a historical document version, restoring the manifest active pointer in place to the target version without allocating a new version. Client-supplied `actor` in `RollbackRequest` is deprecated and ignored; the backend always records the authenticated `owner.username`.

- Method: `POST`
- Canonical path: `/api/v1/kb/documents/{doc_id}/rollback`
- Alias path: `/api/kb/documents/{doc_id}/rollback`
- Path parameter: `doc_id` (`str`): Document path identifier.
- Request schema: [RollbackRequest](../../schemas/kb.md#class-specification-rollbackrequest)
- Response status: `202 Accepted`
- Response model: [OperationHandle](../../../../src/services/knowledge/schemas.py#L448-L465)

#### Example request

```bash
curl -X POST "http://localhost:8000/api/v1/kb/documents/policies/refund.md/rollback" \
  -H "Authorization: Bearer <token>" \
  -H "X-Workspace-ID: iron-viet-fitness" \
  -H "Content-Type: application/json" \
  -d '{
    "target_version": 1
  }'
```

### Retract document vectors

Schedules removal of all vector points associated with a document from the Qdrant index, transitioning the document state to `RETRACTED`.

- Method: `POST`
- Canonical path: `/api/v1/kb/documents/{doc_id}/retract`
- Alias path: `/api/kb/documents/{doc_id}/retract`
- Path parameter: `doc_id` (`str`): Document path identifier.
- Query parameter: `actor` (`str | None`): Deprecated and ignored. The backend always records the authenticated `owner.username`.
- Response status: `202 Accepted`
- Response model: [OperationHandle](../../../../src/services/knowledge/schemas.py#L448-L465)

#### Example request

```bash
curl -X POST "http://localhost:8000/api/v1/kb/documents/policies/old_rules.md/retract" \
  -H "Authorization: Bearer <token>" \
  -H "X-Workspace-ID: iron-viet-fitness"
```

### Delete document

Schedules permanent deletion of document versions, manifests, and index vectors. Documents must be in `RETRACTED` state prior to deletion.

- Method: `DELETE` (and `POST` alias `/documents/{doc_id}/delete`)
- Canonical path: `/api/v1/kb/documents/{doc_id}`
- Alias path: `/api/kb/documents/{doc_id}`
- Path parameter: `doc_id` (`str`): Document path identifier.
- Query parameter: `actor` (`str | None`): Deprecated and ignored. The backend always records the authenticated `owner.username`.
- Response status: `202 Accepted`
- Response model: [OperationHandle](../../../../src/services/knowledge/schemas.py#L448-L465)

#### Example request

```bash
curl -X DELETE "http://localhost:8000/api/v1/kb/documents/policies/obsolete.md" \
  -H "Authorization: Bearer <token>" \
  -H "X-Workspace-ID: iron-viet-fitness"
```

## Observability and event streaming endpoints

### Workspace operation event stream

Subscribes to a persistent workspace-wide Server-Sent Events (SSE) stream receiving real-time progress updates across all operations for the tenant.

- Method: `GET`
- Canonical path: `/api/v1/kb/operations/events`
- Alias path: `/api/kb/operations/events`
- Content type: `text/event-stream`
- Connection headers: `Cache-Control: no-cache`, `Connection: keep-alive`, `X-Accel-Buffering: no`
- Keepalive: Periodic comment ping lines (`: keepalive`) emitted during inactivity intervals.

#### Example request

```bash
curl -N -X GET "http://localhost:8000/api/v1/kb/operations/events" \
  -H "Authorization: Bearer <token>" \
  -H "X-Workspace-ID: iron-viet-fitness"
```

#### Example event payload

```text
data: {"op_id":"op_a4b3c2d1e0f90001","parent_id":null,"kind":"ingest","workspace_id":"iron-viet-fitness","doc_id":"gym_rules.pdf","seq":1,"at":"2026-11-08T01:00:05.000000Z","status":"RUNNING","stage":"PARSED","stage_index":1,"stage_count":5,"progress":[1,4],"failed_stage":null,"error":null,"doc_state":null,"version":null}

```

### Single operation event stream

Subscribes to an SSE stream for a specific operation. The stream automatically closes when the operation emits a terminal status event (`SUCCEEDED`, `FAILED`, `UNCHANGED`, `SKIPPED`, or `CANCELLED`).

- Method: `GET`
- Canonical path: `/api/v1/kb/operations/{op_id}/events`
- Alias path: `/api/kb/operations/{op_id}/events`
- Path parameter: `op_id` (`str`): Unique operation identifier.
- Content type: `text/event-stream`
- Connection headers: `Cache-Control: no-cache`, `Connection: keep-alive`, `X-Accel-Buffering: no`

#### Example request

```bash
curl -N -X GET "http://localhost:8000/api/v1/kb/operations/op_a4b3c2d1e0f90001/events" \
  -H "Authorization: Bearer <token>" \
  -H "X-Workspace-ID: iron-viet-fitness"
```

#### Example event payload

```text
data: {"op_id":"op_a4b3c2d1e0f90001","parent_id":null,"kind":"ingest","workspace_id":"iron-viet-fitness","doc_id":"gym_rules.pdf","seq":5,"at":"2026-11-08T01:00:15.000000Z","status":"SUCCEEDED","stage":"ACTIVE","stage_index":4,"stage_count":5,"progress":null,"failed_stage":null,"error":null,"doc_state":"ACTIVE","version":1}

```

### Get operation snapshot

Fetches the latest status snapshot of an operation from the in-memory operations registry.

- Method: `GET`
- Canonical path: `/api/v1/kb/operations/{op_id}`
- Alias path: `/api/kb/operations/{op_id}`
- Path parameter: `op_id` (`str`): Unique operation identifier.
- Response status: `200 OK`
- Response model: [OperationEvent](../../../../src/services/knowledge/schemas.py#L399-L445)

#### Example request

```bash
curl -X GET "http://localhost:8000/api/v1/kb/operations/op_a4b3c2d1e0f90001" \
  -H "Authorization: Bearer <token>" \
  -H "X-Workspace-ID: iron-viet-fitness"
```

#### Example response

```json
{
  "op_id": "op_a4b3c2d1e0f90001",
  "parent_id": null,
  "kind": "ingest",
  "workspace_id": "iron-viet-fitness",
  "doc_id": "gym_rules.pdf",
  "seq": 5,
  "at": "2026-11-08T01:00:15.000000Z",
  "status": "SUCCEEDED",
  "stage": "ACTIVE",
  "stage_index": 4,
  "stage_count": 5,
  "progress": null,
  "failed_stage": null,
  "error": null,
  "doc_state": "ACTIVE",
  "version": 1
}
```

### Cancel running operation

Signals cooperative cancellation for an in-flight batch directory ingestion operation.

- Method: `POST`
- Canonical path: `/api/v1/kb/operations/{op_id}/cancel`
- Alias path: `/api/kb/operations/{op_id}/cancel`
- Path parameter: `op_id` (`str`): Unique operation identifier.
- Response status: `200 OK`
- Response model: [CancelOperationResponse](../../schemas/kb.md#class-specification-canceloperationresponse)

#### Example request

```bash
curl -X POST "http://localhost:8000/api/v1/kb/operations/op_d9e8f7a6b5c40002/cancel" \
  -H "Authorization: Bearer <token>" \
  -H "X-Workspace-ID: iron-viet-fitness"
```

#### Example response

```json
{
  "op_id": "op_d9e8f7a6b5c40002",
  "cancelled": true
}
```

## Administrative maintenance endpoints

### Reconcile workspace state

Triggers an administrative crash recovery and reconciliation sweep for the tenant workspace, verifying manifest consistency and recovering abandoned operations.

- Method: `POST`
- Canonical path: `/api/v1/kb/reconcile`
- Alias path: `/api/kb/reconcile`
- Query parameter: `actor` (`str`): Identity of actor initiating reconciliation. Defaults to `"reconcile"`.
- Response status: `200 OK`
- Response model: [ReconcileResponse](../../schemas/kb.md#class-specification-reconcileresponse)

#### Example request

```bash
curl -X POST "http://localhost:8000/api/v1/kb/reconcile?actor=recovery-daemon" \
  -H "Authorization: Bearer <token>" \
  -H "X-Workspace-ID: iron-viet-fitness"
```

#### Example response

```json
{
  "workspace_id": "iron-viet-fitness",
  "actor": "recovery-daemon",
  "stats": {
    "workspaces": ["iron-viet-fitness"],
    "documents_checked": 15,
    "resumed_stored": 0,
    "repaired_active": 0,
    "skipped_in_flight": 0,
    "purged_retracted": 1
  }
}
```

## Knowledge query endpoints

### Query workspace knowledge base

Executes a knowledge retrieval query across the workspace collection using hybrid search (dense semantic similarity + sparse BM25 keyword matching), applies the dense relevance gate to drop low-similarity candidates, and coalesces retained chunks per document to diversify top results and prevent document overcrowding.

- Method: `POST`
- Canonical path: `/api/v1/kb/query`
- Alias path: `/api/kb/query`
- Authentication: Mandatory `Authorization: Bearer <token>` owner token (`require_portal_owner`) and `X-Workspace-ID` tenant header
- Request body: [KnowledgeQueryRequest](../../schemas/kb.md#class-specification-knowledgequeryrequest) (`query_text`, `top_k`, `relevance_threshold`, `prefetch_limit`, `method`, `task`, `coalesce`, `max_chunks_per_doc`)
- Response status: `200 OK` (for both `RETRIEVED` and `INSUFFICIENT_KNOWLEDGE`)
- Response model: [KnowledgeQueryResult](../../../../src/services/knowledge/schemas.py#L527-L536)

#### Example request

```bash
curl -X POST "http://localhost:8000/api/v1/kb/query" \
  -H "Authorization: Bearer <token>" \
  -H "X-Workspace-ID: iron-viet-fitness" \
  -H "Content-Type: application/json" \
  -d '{
    "query_text": "chính sách đổi trả khóa học",
    "top_k": 5,
    "relevance_threshold": 0.65,
    "coalesce": true,
    "max_chunks_per_doc": 2
  }'
```

#### Example response (RETRIEVED)

```json
{
  "workspace_id": "iron-viet-fitness",
  "status": "RETRIEVED",
  "relevance_threshold": 0.65,
  "chunks": [
    {
      "similarity": 0.82,
      "fused_rank": 0,
      "coalesced_chunk_indices": [0],
      "chunk_metadata": {
        "doc_id": "policies/refund.md",
        "title": "Chính sách đổi trả",
        "doc_type": "markdown",
        "location": "Khóa học > Hoàn tiền",
        "heading_path": ["Khóa học", "Hoàn tiền"],
        "version": 1,
        "content_sha256": "3a4b5c6d...",
        "chunk_index": 0,
        "chunk_count": 2,
        "embedding_model": "text-embedding-3-small",
        "indexed_at": "2026-11-08T00:00:00Z",
        "page_content": "Học viên được hoàn trả 100% học phí trong vòng 7 ngày đầu tiên."
      }
    }
  ]
}
```

#### Example response (INSUFFICIENT_KNOWLEDGE)

```json
{
  "workspace_id": "iron-viet-fitness",
  "status": "INSUFFICIENT_KNOWLEDGE",
  "relevance_threshold": 0.65,
  "chunks": []
}
```

