# HTTP endpoint index and catalogue

This document provides a catalogue of HTTP endpoints exposed by the BizCare backend application programming interface (API), linking to their modular specifications organized by the `src` directory structure.

## Endpoint catalogue

The service exposes 64 canonical operations across 55 route paths. Every `/api/v1/*` route also mounts at `/api/*`; the table lists the canonical route as the source of truth.

| Method | Canonical route | Alias route | Description | Request schema | Response schema |
|---|---|---|---|---|---|
| POST | `/api/v1/auth/login` | `/api/auth/login` | Log in and issue a bearer session token | LoginRequest | AuthResponse |
| POST | `/api/v1/auth/logout` | `/api/auth/logout` | Log out and revoke the calling bearer session token | None | LogoutResponse |
| GET | `/api/v1/auth/me` | `/api/auth/me` | Get current user profile from bearer token | None | User |
| POST | `/api/v1/auth/register` | `/api/auth/register` | Register a new user account (owner, staff, or customer) | RegisterRequest | AuthResponse |
| GET | `/api/v1/auth/sessions` | `/api/auth/sessions` | List active sessions for the authenticated user | None | JSON object |
| POST | `/api/v1/auth/sessions/revoke` | `/api/auth/sessions/revoke` | Revoke the authenticated user's sessions | RevokeSessionsRequest | RevokeSessionsResponse |
| POST | `/api/v1/chat/message` | `/api/chat/message` | Send Chat Message | ChatRequest | ChatResponse |
| POST | `/api/v1/chat/message/stream` | `/api/chat/message/stream` | Stream Chat Message | ChatRequest | JSON object |
| GET | `/api/v1/chat/notifications` | `/api/chat/notifications` | Fetch Notifications | None | JSON object |
| POST | `/api/v1/chat/tickets` | `/api/chat/tickets` | Create support ticket from widget button (W4) | CreateSupportTicketRequest | CreateSupportTicketResponse |
| GET | `/api/v1/chat/updates` | `/api/chat/updates` | Get Chat Updates | None | ChatUpdatesResponse |
| GET | `/api/v1/chat/widget-config` | `/api/chat/widget-config` | Get Widget Config | None | WidgetConfigResponse |
| GET | `/api/v1/kb/documents` | `/api/kb/documents` | List all documents in workspace index | None | DirectoryIndex |
| POST | `/api/v1/kb/documents/ingest` | `/api/kb/documents/ingest` | Ingest a single document file | Multipart Form Data | OperationHandle |
| POST | `/api/v1/kb/documents/ingest-directory` | `/api/kb/documents/ingest-directory` | Ingest a directory of documents | IngestDirectoryRequest | OperationHandle |
| GET | `/api/v1/kb/documents/{doc_id}` | `/api/kb/documents/{doc_id}` | Get document manifest | None | DocumentManifest |
| DELETE | `/api/v1/kb/documents/{doc_id}` | `/api/kb/documents/{doc_id}` | Delete a retracted document | None | OperationHandle |
| GET | `/api/v1/kb/documents/{doc_id}/audit` | `/api/kb/documents/{doc_id}/audit` | List recent append-only audit trail events for a document | None | JSON object |
| POST | `/api/v1/kb/documents/{doc_id}/edit` | `/api/kb/documents/{doc_id}/edit` | Edit FAQ or policy content and trigger re-indexing (S5) | EditDocumentRequest | OperationHandle |
| POST | `/api/v1/kb/documents/{doc_id}/index` | `/api/kb/documents/{doc_id}/index` | Reindex a stored document | None | OperationHandle |
| POST | `/api/v1/kb/documents/{doc_id}/retract` | `/api/kb/documents/{doc_id}/retract` | Retract document vectors from search index | None | OperationHandle |
| POST | `/api/v1/kb/documents/{doc_id}/rollback` | `/api/kb/documents/{doc_id}/rollback` | Rollback a document to a previous version | RollbackRequest | OperationHandle |
| GET | `/api/v1/kb/documents/{doc_id}/versions` | `/api/kb/documents/{doc_id}/versions` | List all version metadata for a document | None | JSON object |
| GET | `/api/v1/kb/documents/{doc_id}/versions/{v}/content` | `/api/kb/documents/{doc_id}/versions/{v}/content` | Stream raw content bytes for a specific document version | None | JSON object |
| GET | `/api/v1/kb/operations/events` | `/api/kb/operations/events` | Persistent workspace-wide Server-Sent Events stream | None | JSON object |
| GET | `/api/v1/kb/operations/{op_id}` | `/api/kb/operations/{op_id}` | Get operation event snapshot | None | OperationEvent |
| POST | `/api/v1/kb/operations/{op_id}/cancel` | `/api/kb/operations/{op_id}/cancel` | Cancel a directory batch operation | None | CancelOperationResponse |
| GET | `/api/v1/kb/operations/{op_id}/events` | `/api/kb/operations/{op_id}/events` | Subscribe to SSE stream for a single operation until auto-closure | None | JSON object |
| POST | `/api/v1/kb/query` | `/api/kb/query` | Query workspace knowledge base using hybrid search and relevance gate | KnowledgeQueryRequest | KnowledgeQueryResult |
| POST | `/api/v1/kb/reconcile` | `/api/kb/reconcile` | Trigger administrative state reconciliation for workspace | None | ReconcileResponse |
| GET | `/api/v1/portal/assistant` | `/api/portal/assistant` | S6: cấu hình trợ lý | None | AssistantConfigView |
| PUT | `/api/v1/portal/assistant` | `/api/portal/assistant` | S6: lưu cấu hình trợ lý | AssistantConfig | AssistantConfigView |
| GET | `/api/v1/portal/business` | `/api/portal/business` | S7: cấu hình doanh nghiệp | None | BusinessConfigView |
| PUT | `/api/v1/portal/business` | `/api/portal/business` | S7: lưu cấu hình doanh nghiệp | BusinessConfig | BusinessConfigView |
| GET | `/api/v1/portal/dashboard` | `/api/portal/dashboard` | S10: dashboard thống kê | None | JSON object |
| GET | `/api/v1/portal/evals` | `/api/portal/evals` | S10: danh sách lần chạy eval | None | JSON object |
| GET | `/api/v1/portal/evals/{tag}/{stamp}` | `/api/portal/evals/{tag}/{stamp}` | S10: chi tiết một lần chạy eval | None | JSON object |
| GET | `/api/v1/portal/fanpage` | `/api/portal/fanpage` | S9: trạng thái kết nối fanpage | None | FanpageView |
| PUT | `/api/v1/portal/fanpage` | `/api/portal/fanpage` | S9: lưu fanpage + token (mã hoá phía server) | FanpageUpdate | FanpageView |
| DELETE | `/api/v1/portal/fanpage` | `/api/portal/fanpage` | S9: gỡ kết nối fanpage | None | FanpageView |
| POST | `/api/v1/portal/fanpage/check` | `/api/portal/fanpage/check` | S9: kiểm tra kết nối | None | FanpageCheckResult |
| POST | `/api/v1/portal/fanpage/subscribe` | `/api/portal/fanpage/subscribe` | S9: đăng ký nhận tin nhắn | None | FanpageCheckResult |
| POST | `/api/v1/portal/fanpage/webhook-self-test` | `/api/portal/fanpage/webhook-self-test` | S9: thử đường dẫn webhook | None | ConnectionCheck |
| GET | `/api/v1/portal/traces` | `/api/portal/traces` | S11: danh sách run của workspace | None | JSON object |
| GET | `/api/v1/portal/traces/{run_id}` | `/api/portal/traces/{run_id}` | S11: chi tiết trace một run | None | JSON object |
| GET | `/api/v1/portal/widget` | `/api/portal/widget` | S8: public key + allowlist domain | None | WidgetConfigView |
| PUT | `/api/v1/portal/widget` | `/api/portal/widget` | S8: lưu allowlist domain | WidgetConfigUpdate | WidgetConfigView |
| POST | `/api/v1/portal/widget/rotate-key` | `/api/portal/widget/rotate-key` | S8: đổi public key | None | WidgetConfigView |
| GET | `/api/v1/staff/reviews` | `/api/staff/reviews` | List Reviews | None | ReviewListResponse |
| GET | `/api/v1/staff/reviews/{review_id}` | `/api/staff/reviews/{review_id}` | Get Review | None | ReviewOut |
| POST | `/api/v1/staff/reviews/{review_id}/decision` | `/api/staff/reviews/{review_id}/decision` | Decide Review | ReviewDecisionRequest | ReviewOut |
| GET | `/api/v1/staff/tickets` | `/api/staff/tickets` | List Staff Tickets | None | StaffTicketListResponse |
| GET | `/api/v1/staff/tickets/{ticket_id}` | `/api/staff/tickets/{ticket_id}` | Get Staff Ticket Detail | None | StaffTicketDetailResponse |
| POST | `/api/v1/staff/tickets/{ticket_id}/reply` | `/api/staff/tickets/{ticket_id}/reply` | Reply Staff Ticket | StaffReplyRequest | StaffTransitionResponse |
| POST | `/api/v1/staff/tickets/{ticket_id}/transition` | `/api/staff/tickets/{ticket_id}/transition` | Transition Staff Ticket | StaffTransitionRequest | StaffTransitionResponse |
| POST | `/api/v1/webhook/messenger` | `/api/webhook/messenger` | Meta Messenger Webhook receiver | None | JSON object |
| GET | `/api/v1/webhook/messenger` | `/api/webhook/messenger` | Meta Messenger Webhook verification (hub.challenge) | None | JSON object |
| GET | `/api/v1/workspaces` | `/api/workspaces` | List workspaces accessible to the authenticated user | None | JSON object |
| POST | `/api/v1/workspaces` | `/api/workspaces` | Create a new workspace (business owners only) | WorkspaceCreateRequest | WorkspaceInfo |
| GET | `/api/v1/workspaces/{workspace_id}/customers/{customer_id}/profile` | `/api/workspaces/{workspace_id}/customers/{customer_id}/profile` | Get Customer Profile (authenticated workspace staff/owner via `require_staff`) | None | CustomerProfileResponse |
| DELETE | `/api/v1/workspaces/{workspace_id}/customers/{customer_id}/profile` | `/api/workspaces/{workspace_id}/customers/{customer_id}/profile` | Delete Customer Profile (authenticated workspace staff/owner via `require_staff`) | None | DeleteProfileResponse |
| GET | `/health` | `None` | Health Check Probe | None | HealthResponse |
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

### 4. Customer profile endpoints (/api/v1/workspaces/{workspace_id}/customers/{customer_id}/profile)

- Path: `/api/v1/workspaces/{workspace_id}/customers/{customer_id}/profile` (canonical) and `/api/workspaces/{workspace_id}/customers/{customer_id}/profile` (alias)
- HTTP methods: `GET`, `DELETE`
- Module: [src/api/v1/endpoints/profile.py](../../src/api/v1/endpoints/profile.py)
- Authentication: Handler-level `require_staff` enforcing `Authorization: Bearer <token>`, workspace staff or owner RBAC, and `X-Workspace-ID` tenant header matching the path `workspace_id`. Profile views and deletions record the authenticated operator username in the workspace profile audit log.
