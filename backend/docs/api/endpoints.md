# HTTP endpoint index and catalogue

This document provides a catalogue of HTTP endpoints exposed by the BizCare backend application programming interface (API), linking to their modular specifications organized by the `src` directory structure.

## Endpoint catalogue

The service exposes the following HTTP endpoints across root and versioned prefixes:

| Method | Canonical route | Alias route | Description | Modular documentation | Request schema | Response schema |
|---|---|---|---|---|---|---|
| GET | /health | None | Application liveness probe | [health.md](v1/endpoints/health.md) | None | [HealthResponse](schemas/common.md#class-specification-healthresponse) |
| POST | /api/v1/chat/message | /api/chat/message | Conversational customer turn handler | [chat.md](v1/endpoints/chat.md) | [ChatRequest](v1/endpoints/chat.md#class-specification-chatrequest) | [ChatResponse](v1/endpoints/chat.md#class-specification-chatresponse) |
| GET | /api/v1/kb/documents | /api/kb/documents | List all documents in workspace index | [kb.md](v1/endpoints/kb.md#list-documents) | None | [DirectoryIndex](../../src/services/knowledge/schemas.py) |
| POST | /api/v1/kb/documents/ingest | /api/kb/documents/ingest | Upload and ingest a single document file | [kb.md](v1/endpoints/kb.md#ingest-single-document-file) | multipart/form-data | [OperationHandle](../../src/services/knowledge/schemas.py) |
| POST | /api/v1/kb/documents/ingest-directory | /api/kb/documents/ingest-directory | Schedule batch directory ingestion | [kb.md](v1/endpoints/kb.md#ingest-directory-of-documents) | [IngestDirectoryRequest](schemas/kb.md#class-specification-ingestdirectoryrequest) | [OperationHandle](../../src/services/knowledge/schemas.py) |
| GET | /api/v1/kb/documents/{doc_id}/versions/{v}/content | /api/kb/documents/{doc_id}/versions/{v}/content | Stream raw content bytes for a document version | [kb.md](v1/endpoints/kb.md#download-raw-version-content) | None | application/octet-stream |
| GET | /api/v1/kb/documents/{doc_id}/versions | /api/kb/documents/{doc_id}/versions | List all version metadata records for a document | [kb.md](v1/endpoints/kb.md#list-document-version-metadata) | None | list[DocumentMetadata] |
| GET | /api/v1/kb/documents/{doc_id} | /api/kb/documents/{doc_id} | Fetch document lifecycle manifest | [kb.md](v1/endpoints/kb.md#get-document-manifest) | None | [DocumentManifest](../../src/services/knowledge/schemas.py) |
| POST | /api/v1/kb/documents/{doc_id}/index | /api/kb/documents/{doc_id}/index | Reindex stored document version into vector search | [kb.md](v1/endpoints/kb.md#reindex-stored-document) | None | [OperationHandle](../../src/services/knowledge/schemas.py) |
| POST | /api/v1/kb/documents/{doc_id}/rollback | /api/kb/documents/{doc_id}/rollback | Rollback document to historical version | [kb.md](v1/endpoints/kb.md#rollback-document-version) | [RollbackRequest](schemas/kb.md#class-specification-rollbackrequest) | [OperationHandle](../../src/services/knowledge/schemas.py) |
| POST | /api/v1/kb/documents/{doc_id}/retract | /api/kb/documents/{doc_id}/retract | Retract document vectors from search index | [kb.md](v1/endpoints/kb.md#retract-document-vectors) | None | [OperationHandle](../../src/services/knowledge/schemas.py) |
| DELETE | /api/v1/kb/documents/{doc_id} | /api/kb/documents/{doc_id} | Permanently delete retracted document | [kb.md](v1/endpoints/kb.md#delete-document) | None | [OperationHandle](../../src/services/knowledge/schemas.py) |
| GET | /api/v1/kb/operations/events | /api/kb/operations/events | Workspace-wide Server-Sent Events stream | [kb.md](v1/endpoints/kb.md#workspace-operation-event-stream) | None | text/event-stream |
| GET | /api/v1/kb/operations/{op_id}/events | /api/kb/operations/{op_id}/events | Single operation Server-Sent Events stream | [kb.md](v1/endpoints/kb.md#single-operation-event-stream) | None | text/event-stream |
| POST | /api/v1/kb/operations/{op_id}/cancel | /api/kb/operations/{op_id}/cancel | Signal cooperative cancellation for batch operation | [kb.md](v1/endpoints/kb.md#cancel-running-operation) | None | [CancelOperationResponse](schemas/kb.md#class-specification-canceloperationresponse) |
| GET | /api/v1/kb/operations/{op_id} | /api/kb/operations/{op_id} | Fetch current status snapshot of an operation | [kb.md](v1/endpoints/kb.md#get-operation-snapshot) | None | [OperationEvent](../../src/services/knowledge/schemas.py) |
| POST | /api/v1/kb/reconcile | /api/kb/reconcile | Trigger administrative crash recovery pass | [kb.md](v1/endpoints/kb.md#reconcile-workspace-state) | None | [ReconcileResponse](schemas/kb.md#class-specification-reconcileresponse) |
| POST | /api/v1/kb/query | /api/kb/query | Execute knowledge retrieval query with hybrid search and relevance gate | [kb.md](v1/endpoints/kb.md#query-workspace-knowledge-base) | [KnowledgeQueryRequest](schemas/kb.md#class-specification-knowledgequeryrequest) | [KnowledgeQueryResult](../../src/services/knowledge/schemas.py) |

## Source structure mapping

The endpoint layer implementation is partitioned according to the following file hierarchy:

- [src/api/deps.py](../../src/api/deps.py): Dependency injection providers for workspace context extraction and service singleton access. Documented in [deps.md](deps.md).
- [src/api/v1/router.py](../../src/api/v1/router.py): Version 1 master router consolidating endpoint routers. Documented in [v1/router.md](v1/router.md).
- [src/api/v1/endpoints/health.py](../../src/api/v1/endpoints/health.py): Health check liveness probe handler. Documented in [v1/endpoints/health.md](v1/endpoints/health.md).
- [src/api/v1/endpoints/chat.py](../../src/api/v1/endpoints/chat.py): Customer chat turn handler and agent invocation. Documented in [v1/endpoints/chat.md](v1/endpoints/chat.md).
- [src/api/v1/endpoints/kb.py](../../src/api/v1/endpoints/kb.py): Knowledge base document ingestion, indexing, and lifecycle management handlers. Documented in [v1/endpoints/kb.md](v1/endpoints/kb.md).

## Endpoint summaries

### 1. Health probe (/health)

- Path: `/health`
- HTTP method: `GET`
- Module: [src/api/v1/endpoints/health.py](../../src/api/v1/endpoints/health.py)
- Specification: [health.md](v1/endpoints/health.md)
- Access: Public unauthenticated probe
- Response: 200 OK with `status`, `version`, and `timestamp`.

### 2. Conversational chat (/api/v1/chat/message)

- Path: `/api/v1/chat/message` (canonical) and `/api/chat/message` (alias)
- HTTP method: `POST`
- Module: [src/api/v1/endpoints/chat.py](../../src/api/v1/endpoints/chat.py)
- Specification: [chat.md](v1/endpoints/chat.md)
- Payload: `ChatRequest` (`workspace_id`, `session_id`, `message`)
- Response: 200 OK with `ChatResponse` (`reply`, `timestamp`, `run_id`, `tool_calls_count`).

### 3. Knowledge base endpoints (/api/v1/kb/...)

- Base path: `/api/v1/kb` (canonical) and `/api/kb` (alias)
- HTTP methods: `GET`, `POST`, `DELETE`
- Module: [src/api/v1/endpoints/kb.py](../../src/api/v1/endpoints/kb.py)
- Specification: [kb.md](v1/endpoints/kb.md)
- Authentication: Router-level `require_portal_owner` enforcing `Authorization: Bearer <token>`, owner-only workspace RBAC, and the `X-Workspace-ID` tenant header.
- Concurrency and status codes:
  - Mutating operations return `202 Accepted` with an `OperationHandle`.
  - Queue saturation raises `QueueFullError`, mapped to HTTP 429 Too Many Requests with a `Retry-After: 5` header.
  - Read routes return `200 OK` with JSON models, raw binary streams (`application/octet-stream`), or SSE event streams (`text/event-stream`).
