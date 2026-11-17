# Knowledge base endpoints specification

This document specifies the HTTP endpoints for document ingestion, versioning, indexing lifecycle mutations, event streaming, and administrative reconciliation. The implementation resides in [src/api/v1/endpoints/kb.py](../../../../src/api/v1/endpoints/kb.py).

## Module overview

The `api.v1.endpoints.kb` module exposes HTTP interfaces for managing tenant document collections. It bridges external clients to `KnowledgeService`, regulating concurrency through the admission gate and orchestrating background ingestion, parsing, chunking, and vector indexing.

- Source path: [src/api/v1/endpoints/kb.py](../../../../src/api/v1/endpoints/kb.py)
- Dependencies: `fastapi.APIRouter`, `fastapi.UploadFile`, `fastapi.responses.StreamingResponse`, [src/api/deps.py](../../../../src/api/deps.py), [src/schemas/kb.py](../../../../src/schemas/kb.py), [src/services/knowledge/service.py](../../../../src/services/knowledge/service.py)

## Router instance and mount points

The module initializes an `APIRouter` instance:

```python
router = APIRouter()
```

Mounted onto `api_v1_router` in [src/api/v1/router.py](../../../../src/api/v1/router.py) with prefix `"/kb"` and tags `["Knowledge Base"]`. The root application mounts `api_v1_router` under canonical and legacy paths:

- Canonical prefix: `/api/v1/kb`
- Backward-compatible alias: `/api/kb`

## Tenant isolation and authentication

Every endpoint in this module requires tenant context injected via the `get_tenant_context` dependency provider.

- Required header: `X-Workspace-ID` (string, 1–64 characters matching `^[a-zA-Z0-9_\-]{1,64}$`).
- Multi-tenant isolation: Read and write operations isolate storage to the tenant SeaweedFS bucket (`ws-{workspace_id}`) and Qdrant vector collection (`ws-{workspace_id}`).
- Probing protection: Single-operation endpoints (`GET /operations/{op_id}`, `GET /operations/{op_id}/events`, `POST /operations/{op_id}/cancel`) verify that the requested operation belongs to the caller's workspace. Foreign operation lookups return HTTP 404 `NotFoundError` to prevent tenant probing and information leakage.

## Concurrency control and error responses

Mutating endpoints dispatch jobs to the background admission gate and return `202 Accepted` immediately with an `OperationHandle`.

- Saturated admission queue: When the admission gate queue exceeds capacity, `QueueFullError` is raised. The registered exception handler maps this to HTTP 429 Too Many Requests conforming to RFC 9457, returning a `Retry-After: 5` response header.
- Lifecycle conflicts: Invalid lifecycle transitions (such as deleting an unretracted document) return HTTP 409 Conflict.
- Missing entities: Unmatched documents, versions, or operations return HTTP 404 Not Found.

## Ingestion endpoints

### Ingest single document file

Uploads a document file and schedules asynchronous admission, storage, chunking, and dual-vector indexing.

- Method: `POST`
- Canonical path: `/api/v1/kb/documents/ingest`
- Alias path: `/api/kb/documents/ingest`
- Content type: `multipart/form-data`
- Response status: `202 Accepted`
- Response model: [OperationHandle](../../../services/knowledge/schemas.py)

#### Request parameters

- `file` (`UploadFile`, form-data): Binary document file payload. Required.
- `actor` (`str`, form-data): Identity of the user or service initiating ingestion. Defaults to `"system"`.
- `doc_id` (`str`, form-data): Optional custom document path identifier. If omitted, defaults to the uploaded file name.

#### Example request

```bash
curl -X POST "http://localhost:8000/api/v1/kb/documents/ingest" \
  -H "X-Workspace-ID: iron-viet-fitness" \
  -F "file=@gym_rules.pdf" \
  -F "actor=admin"
```

#### Example response

```json
{
  "op_id": "op-a4b3c2d1e0f9",
  "workspace_id": "iron-viet-fitness",
  "doc_id": "gym_rules.pdf",
  "operation_type": "ingest",
  "status": "queued",
  "created_at": "2026-11-08T01:00:00.000000Z"
}
```

### Ingest directory of documents

Schedules asynchronous batch ingestion for all supported documents located in a server-accessible filesystem directory.

- Method: `POST`
- Canonical path: `/api/v1/kb/documents/ingest-directory`
- Alias path: `/api/kb/documents/ingest-directory`
- Content type: `application/json`
- Request schema: [IngestDirectoryRequest](../../schemas/kb.md#class-specification-ingestdirectoryrequest)
- Response status: `202 Accepted`
- Response model: [OperationHandle](../../../services/knowledge/schemas.py)

#### Example request

```bash
curl -X POST "http://localhost:8000/api/v1/kb/documents/ingest-directory" \
  -H "X-Workspace-ID: iron-viet-fitness" \
  -H "Content-Type: application/json" \
  -d '{
    "dir_path": "/var/data/handbooks",
    "recursive": true,
    "actor": "batch-importer"
  }'
```

#### Example response

```json
{
  "op_id": "op-d9e8f7a6b5c4",
  "workspace_id": "iron-viet-fitness",
  "doc_id": null,
  "operation_type": "ingest_directory",
  "status": "queued",
  "created_at": "2026-11-08T01:00:05.000000Z"
}
```

## Document inspection and versioning endpoints

### List documents

Fetches the directory index listing for the tenant workspace directly from object storage.

- Method: `GET`
- Canonical path: `/api/v1/kb/documents`
- Alias path: `/api/kb/documents`
- Response status: `200 OK`
- Response model: [DirectoryIndex](../../../services/knowledge/schemas.py)

#### Example request

```bash
curl -X GET "http://localhost:8000/api/v1/kb/documents" \
  -H "X-Workspace-ID: iron-viet-fitness"
```

#### Example response

```json
{
  "workspace_id": "iron-viet-fitness",
  "entries": [
    {
      "doc_id": "gym_rules.pdf",
      "latest_version": 1,
      "state": "ACTIVE",
      "updated_at": "2026-11-08T01:00:10.000000Z"
    }
  ]
}
```

### Get document manifest

Retrieves the lifecycle manifest for a specific document, including current version, state, and version history summary.

- Method: `GET`
- Canonical path: `/api/v1/kb/documents/{doc_id}`
- Alias path: `/api/kb/documents/{doc_id}`
- Path parameter: `doc_id` (`str`): Document path identifier (supports multi-segment path via `:path`).
- Response status: `200 OK`
- Response model: [DocumentManifest](../../../services/knowledge/schemas.py)

#### Example request

```bash
curl -X GET "http://localhost:8000/api/v1/kb/documents/policies/refund.md" \
  -H "X-Workspace-ID: iron-viet-fitness"
```

#### Example response

```json
{
  "workspace_id": "iron-viet-fitness",
  "doc_id": "policies/refund.md",
  "state": "ACTIVE",
  "current_version": 2,
  "versions": [1, 2],
  "content_sha256": "8f4e2b...",
  "updated_at": "2026-11-08T01:02:00.000000Z"
}
```

### List document version metadata

Fetches the complete historical array of version metadata records for a document.

- Method: `GET`
- Canonical path: `/api/v1/kb/documents/{doc_id}/versions`
- Alias path: `/api/kb/documents/{doc_id}/versions`
- Path parameter: `doc_id` (`str`): Document path identifier.
- Response status: `200 OK`
- Response model: `list[DocumentMetadata]`

#### Example request

```bash
curl -X GET "http://localhost:8000/api/v1/kb/documents/policies/refund.md/versions" \
  -H "X-Workspace-ID: iron-viet-fitness"
```

#### Example response

```json
[
  {
    "version": 1,
    "state": "SUPERSEDED",
    "content_sha256": "1a2b3c...",
    "created_at": "2026-11-01T08:00:00.000000Z",
    "actor": "system"
  },
  {
    "version": 2,
    "state": "ACTIVE",
    "content_sha256": "8f4e2b...",
    "created_at": "2026-11-08T01:02:00.000000Z",
    "actor": "admin"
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
  -H "X-Workspace-ID: iron-viet-fitness" \
  --output refund_v1.md
```

## Lifecycle mutation endpoints

### Reindex stored document

Schedules discrete re-chunking and vector re-indexing for a previously stored document version without re-uploading content.

- Method: `POST`
- Canonical path: `/api/v1/kb/documents/{doc_id}/index`
- Alias path: `/api/kb/documents/{doc_id}/index`
- Path parameter: `doc_id` (`str`): Document path identifier.
- Query parameter: `actor` (`str`): Identity of actor initiating reindexing. Defaults to `"system"`.
- Response status: `202 Accepted`
- Response model: [OperationHandle](../../../services/knowledge/schemas.py)

#### Example request

```bash
curl -X POST "http://localhost:8000/api/v1/kb/documents/policies/refund.md/index?actor=operator" \
  -H "X-Workspace-ID: iron-viet-fitness"
```

### Rollback document version

Schedules restoration of a historical document version, generating a new current version pointing to the target version payload.

- Method: `POST`
- Canonical path: `/api/v1/kb/documents/{doc_id}/rollback`
- Alias path: `/api/kb/documents/{doc_id}/rollback`
- Path parameter: `doc_id` (`str`): Document path identifier.
- Request schema: [RollbackRequest](../../schemas/kb.md#class-specification-rollbackrequest)
- Response status: `202 Accepted`
- Response model: [OperationHandle](../../../services/knowledge/schemas.py)

#### Example request

```bash
curl -X POST "http://localhost:8000/api/v1/kb/documents/policies/refund.md/rollback" \
  -H "X-Workspace-ID: iron-viet-fitness" \
  -H "Content-Type: application/json" \
  -d '{
    "target_version": 1,
    "actor": "compliance-officer"
  }'
```

### Retract document vectors

Schedules removal of all vector points associated with a document from the Qdrant index, transitioning the document state to `RETRACTED`.

- Method: `POST`
- Canonical path: `/api/v1/kb/documents/{doc_id}/retract`
- Alias path: `/api/kb/documents/{doc_id}/retract`
- Path parameter: `doc_id` (`str`): Document path identifier.
- Query parameter: `actor` (`str`): Identity of actor initiating retraction. Defaults to `"system"`.
- Response status: `202 Accepted`
- Response model: [OperationHandle](../../../services/knowledge/schemas.py)

#### Example request

```bash
curl -X POST "http://localhost:8000/api/v1/kb/documents/policies/old_rules.md/retract?actor=compliance" \
  -H "X-Workspace-ID: iron-viet-fitness"
```

### Delete document

Schedules permanent deletion of document versions, manifests, and index vectors. Documents must be in `RETRACTED` state prior to deletion.

- Method: `DELETE` (and `POST` alias `/documents/{doc_id}/delete`)
- Canonical path: `/api/v1/kb/documents/{doc_id}`
- Alias path: `/api/kb/documents/{doc_id}`
- Path parameter: `doc_id` (`str`): Document path identifier.
- Query parameter: `actor` (`str`): Identity of actor initiating deletion. Defaults to `"system"`.
- Response status: `202 Accepted`
- Response model: [OperationHandle](../../../services/knowledge/schemas.py)

#### Example request

```bash
curl -X DELETE "http://localhost:8000/api/v1/kb/documents/policies/obsolete.md?actor=cleanup-job" \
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
  -H "X-Workspace-ID: iron-viet-fitness"
```

#### Example event payload

```text
data: {"op_id":"op-a4b3c2d1e0f9","workspace_id":"iron-viet-fitness","doc_id":"gym_rules.pdf","kind":"ingest","status":"running","stage":"parsed","progress":0.5}

```

### Single operation event stream

Subscribes to an SSE stream for a specific operation. The stream automatically closes when the operation emits a terminal status event (`succeeded`, `failed`, or `cancelled`).

- Method: `GET`
- Canonical path: `/api/v1/kb/operations/{op_id}/events`
- Alias path: `/api/kb/operations/{op_id}/events`
- Path parameter: `op_id` (`str`): Unique operation identifier.
- Content type: `text/event-stream`
- Connection headers: `Cache-Control: no-cache`, `Connection: keep-alive`, `X-Accel-Buffering: no`

#### Example request

```bash
curl -N -X GET "http://localhost:8000/api/v1/kb/operations/op-a4b3c2d1e0f9/events" \
  -H "X-Workspace-ID: iron-viet-fitness"
```

#### Example event payload

```text
data: {"op_id":"op-a4b3c2d1e0f9","workspace_id":"iron-viet-fitness","doc_id":"gym_rules.pdf","kind":"ingest","status":"succeeded","stage":"active","progress":1.0}

```

### Get operation snapshot

Fetches the latest status snapshot of an operation from the in-memory operations registry.

- Method: `GET`
- Canonical path: `/api/v1/kb/operations/{op_id}`
- Alias path: `/api/kb/operations/{op_id}`
- Path parameter: `op_id` (`str`): Unique operation identifier.
- Response status: `200 OK`
- Response model: [OperationEvent](../../../services/knowledge/schemas.py)

#### Example request

```bash
curl -X GET "http://localhost:8000/api/v1/kb/operations/op-a4b3c2d1e0f9" \
  -H "X-Workspace-ID: iron-viet-fitness"
```

#### Example response

```json
{
  "op_id": "op-a4b3c2d1e0f9",
  "workspace_id": "iron-viet-fitness",
  "doc_id": "gym_rules.pdf",
  "operation_type": "ingest",
  "status": "succeeded",
  "stage": "completed",
  "progress": 1.0,
  "error": null,
  "updated_at": "2026-11-08T01:00:15.000000Z"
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
curl -X POST "http://localhost:8000/api/v1/kb/operations/op-d9e8f7a6b5c4/cancel" \
  -H "X-Workspace-ID: iron-viet-fitness"
```

#### Example response

```json
{
  "op_id": "op-d9e8f7a6b5c4",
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
  -H "X-Workspace-ID: iron-viet-fitness"
```

#### Example response

```json
{
  "workspace_id": "iron-viet-fitness",
  "actor": "recovery-daemon",
  "stats": {
    "scanned": 15,
    "active": 14,
    "retracted": 1,
    "recovered_operations": 0
  }
}
```

## Knowledge query endpoints

### Query workspace knowledge base

Executes a knowledge retrieval query across the workspace collection using hybrid search (dense semantic similarity + sparse BM25 keyword matching), applies the dense relevance gate to drop low-similarity candidates, and coalesces retained chunks per document to diversify top results and prevent document overcrowding.

- Method: `POST`
- Canonical path: `/api/v1/kb/query`
- Alias path: `/api/kb/query`
- Authentication: Mandatory `X-Workspace-ID` tenant header
- Request body: [KnowledgeQueryRequest](../../schemas/kb.md#class-specification-knowledgequeryrequest) (`query_text`, `top_k`, `relevance_threshold`, `prefetch_limit`, `method`, `task`, `coalesce`, `max_chunks_per_doc`)
- Response status: `200 OK` (for both `RETRIEVED` and `INSUFFICIENT_KNOWLEDGE`)
- Response model: [KnowledgeQueryResult](../../../../src/services/knowledge/schemas.py)

#### Example request

```bash
curl -X POST "http://localhost:8000/api/v1/kb/query" \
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

