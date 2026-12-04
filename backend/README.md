# BizCare Backend Service

> Multi-tenant AI helpdesk backend service for BizCare.

This document is the authoritative runtime configuration and API service index for the BizCare backend. For detailed architectural specifications, format normalization matrices, object store versioning lifecycles, and observability systems, refer to the [Documentation Suite](docs/README.md).

---

## Tech Stack

- API Framework: FastAPI + Uvicorn with centralized error handling inspired by RFC 9457 format, CORS, access logging, and request correlation tracing.
- Agent Orchestration: LangChain 1.x + LangGraph for intent classification, stateful workflows, tool calling, and guardrails.
- Document Processing:
  - pymupdf4llm: Designated engine for PDF structural extraction and markdown normalization.
  - markitdown: Designated engine for HTML documents and tabular formats (.csv, .xlsx).
  - mistletoe: Markdown AST parser driving section-aware and heading-hierarchy chunking.
- Vector Database: Qdrant with hybrid retrieval (dense 768-dimensional embeddings via an OpenAI-compatible endpoint + sparse BM25 vectors via FastEmbed `Qdrant/bm25` with `disable_stemmer=True` and strict Vietnamese word segmentation via forked `vendored/pyvi` (`nhatlong1/pyvi`) backed by `underthesea-core`).
- Document & Version Store: S3-compatible SeaweedFS providing tenant-isolated object storage with immutable versioning, metadata manifests, and audit trails.
- State Checkpointing: langchain-checkpoint-sqlite managing workflow checkpoint persistence.
- Data Validation: Pydantic v2 defining every input/output schema, entity model, and configuration contract.
- Testing: pytest for testing and test coverage.

---

## Config

Runtime settings are loaded from environment variables and .env files, validated via Pydantic in [src/core/config.py](src/core/config.py). Operational defaults and placeholders are documented in [operation.env.example](operation.env.example).

| # | Key | Value | Default Value | Required | Description |
|---|---|---|---|---|---|
| 1 | APP_NAME | string | BizCare API | false | Application display name. |
| 2 | APP_VERSION | string (semver) | 0.1.0 | false | Semantic version of the backend service. |
| 3 | APP_ENV | development \| staging \| production | development | false | Runtime environment classification. |
| 4 | APP_DEBUG | boolean string (true/1/yes or false/0/no) | false | false | Controls verbose logging and stack trace generation. |
| 5 | APP_HOST | IPv4 / IPv6 / hostname | 0.0.0.0 | false | Network interface bound by Uvicorn server. |
| 6 | APP_PORT | integer [1-65535] | 8000 | false | Port number bound by Uvicorn server. |
| 7 | APP_CORS_ORIGINS | comma-separated strings or all origins (*) | * | false | Permitted CORS origin domains. |
| 8 | DOCS_URL | relative path string or empty | /docs | false | Route serving Swagger UI documentation. |
| 9 | REDOC_URL | relative path string or empty | /redoc | false | Route serving ReDoc UI documentation. |
| 10 | OPENAPI_URL | relative path string or empty | /openapi.json | false | Route serving OpenAPI JSON specification schema. |
| 11 | QDRANT_URL | HTTP URL without trailing slash | - | true | Qdrant vector database REST endpoint. |
| 12 | QDRANT_GRPC_URL | gRPC URL without trailing slash | - | false | Qdrant vector database gRPC transport endpoint. |
| 13 | QDRANT_API_KEY | string | - | true | Authentication key for Qdrant vector store. |
| 14 | FS_S3_ENDPOINT | HTTP URL without trailing slash | - | true | S3-compatible SeaweedFS object storage endpoint. |
| 15 | FS_S3_REGION | string | us-east-1 | false | Region identifier for S3 client compatibility. |
| 16 | SEAWEEDFS_ACCESS_KEY | string (min 20 chars) | - | true | Master access key for document object storage. |
| 17 | SEAWEEDFS_SECRET_KEY | string (min 40 chars) | - | true | Master secret key for document object storage. |
| 18 | EMBEDDING_ENDPOINT | HTTP URL without /v1 suffix | - | true | OpenAI-compatible text embedding service endpoint. |
| 19 | EMBEDDING_MODEL | string (dense model identifier) | - | true | Dense embedding model producing 768-dimensional vectors. |
| 20 | MODEL_PROVIDER | openai \| gemini \| vertexai | openai | false | LLM backend provider selection. |
| 21 | MODEL_ID | string (model identifier) | - | true | Primary LLM chat model identifier. |
| 22 | OPENAI_API_KEY | string | - | false | API key for OpenAI or OpenAI-compatible provider. |
| 23 | OPENAI_BASE_URL | HTTP URL with or without /v1 | - | false | Base endpoint URL for OpenAI-compatible provider. |
| 24 | GOOGLE_API_KEY | string | - | false | API key for Google Gemini provider. |
| 25 | GOOGLE_PROJECT_ID | string (GCP project ID) | - | false | Google Cloud project ID for Vertex AI provider. |
| 26 | GOOGLE_LOCATION | string (GCP region name) | global | false | Google Cloud region for Vertex AI provider. |
| 27 | EMBEDDING_USE_TASK_PROMPTING | boolean string (true/1/yes or false/0/no) | true | false | Toggle prepending task instruction prompt templates to embedding texts. |
| 28 | EMBEDDING_TASK_INDEXING_PROMPT | string with {content} and optional {title} | title: {title} \| text: {content} | false | Template prepended to document chunk content during indexing. |
| 29 | EMBEDDING_TASK_SEARCH_PROMPT | string with {query} | task: search result \| query: {query} | false | Template prepended to general search queries. |
| 30 | EMBEDDING_TASK_QA_PROMPT | string with {query} | task: question answering \| query: {query} | false | Template prepended to question answering queries. |
| 31 | EMBEDDING_TASK_FACTCHECKING_PROMPT | string with {query} | task: fact checking \| query: {query} | false | Template prepended to fact checking queries. |
| 32 | EMBEDDING_TASK_CLASSIFICATION_PROMPT | string with {query} | task: classification \| query: {query} | false | Template prepended to classification queries. |
| 33 | EMBEDDING_TASK_CLUSTERING_PROMPT | string with {query} | task: clustering \| query: {query} | false | Template prepended to clustering queries. |
| 34 | EMBEDDING_TASK_SIMILARITY_PROMPT | string with {query} | task: sentence similarity \| query: {query} | false | Template prepended to sentence similarity queries. |
| 35 | KNOWLEDGE_RECONCILE_ON_STARTUP | boolean string (true/1/yes or false/0/no) | true | false | Controls automated startup crash recovery and document reconciliation scan across active workspaces. |
| 36 | MESSENGER_APP_SECRET | string | - | false | Meta app secret used to verify webhook signatures; an empty value disables the webhook. |
| 37 | MESSENGER_VERIFY_TOKEN | string | - | false | Meta webhook verification challenge token. |
| 38 | MESSENGER_DEFAULT_WORKSPACE_ID | workspace id | - | false | Workspace used for verified webhook events that carry no workspace identifier. |
| 39 | TOOL_TIMEOUT_SECONDS | number of seconds (greater than 0, at most 60) | 5 | false | Timeout of one business API call. |
| 40 | TOOL_MAX_RETRIES | integer [0-5] | 2 | false | Retry attempts of a business API call. |
| 41 | MAX_TOOL_CALLS | integer [1-20] | 6 | false | Tool calls allowed per customer message. |
| 42 | MAX_REPAIR_ROUNDS | integer [0-5] | 2 | false | Self-repair rounds after an invalid agent output. |
| 43 | KB_RELEVANCE_THRESHOLD | number [0.0-1.0] | 0.65 | false | Retrieval threshold applied to workspaces that do not set kb_relevance_threshold in agent.yaml. |
| 44 | COMPACTION_TURN_THRESHOLD | integer (1 or greater) | 30 | false | Turns between context compactions. |
| 45 | COMPACTION_MESSAGE_THRESHOLD | integer (2 or greater) | 40 | false | Messages between context compactions. |
| 46 | CUSTOMER_PROFILE_RETENTION_DAYS | integer [1-90] | 30 | false | Idle days before a customer profile expires. |
| 47 | STAFF_HOURS | HH:MM-HH:MM | - | false | Staffed hours used when the workspace does not set staff_hours in agent.yaml. |
| 48 | WORKSPACE_CONFIG_DIR | directory path | mock_apis/data | false | Root directory holding one folder per workspace. |
| 49 | WORKSPACE_API_URLS | workspace_id=url pairs separated by commas | - | false | Business API address per workspace. |
| 50 | PII_TRACER_URL | HTTP URL | http://oracle-vps-arm-1:8980 | false | Self-hosted PII masking service endpoint. |
| 51 | PII_TRACER_TIMEOUT | number of seconds (greater than 0) | 15 | false | Timeout of one PII masking call. |
| 52 | LANGCHAIN_ENDPOINT | HTTP URL | https://api.smith.langchain.com | false | LangSmith trace ingestion endpoint. |
| 53 | LANGCHAIN_PROJECT | string | helpdesk-agent-se373 | false | LangSmith project name. |
| 54 | OPENAI_MODEL | model identifier | - | false | Overrides MODEL_ID for agent chat models. |
| 55 | UC02_MODEL | model identifier | - | false | Chat model used by UC-02 when set. |
| 56 | LLM_TIMEOUT_SECONDS | finite number of seconds (greater than 0) | 120 | false | Request timeout of one agent chat model call. |
| 57 | LLM_MAX_RETRIES | integer [1-3] | 2 | false | Retry attempts of an agent chat model call. |
| 58 | AUTH_DB_PATH | file path or :memory: | data/auth.db | false | SQLite database location relative to repository root storing user accounts, workspace bindings, and active bearer sessions. |
| 59 | ENABLE_DEV_AUTH_FIXTURES | boolean string (true/1/yes/on or false/0/no/off) | true | false | Controls seeding preconfigured development user accounts and workspaces outside production and staging; automatically disabled when APP_ENV is not a development or test environment. |

---

## HTTP Endpoints

The API router is assembled in [src/main.py](src/main.py). All tenant endpoints are scoped under canonical API versions. `kb_router` enforces `Authorization: Bearer` authentication, `X-Workspace-ID` validation, and workspace owner access at the router level via `APIRouter(dependencies=[Depends(require_portal_owner)])` across all `/api/v1/kb/*` endpoints (including `/api/v1/kb/query`) and their `/api/kb/*` aliases. For detailed payload models and dependency injection providers, see [docs/api/](docs/api/README.md).

| # | Method | Endpoint | Description | Request Schema | Response Schema |
|---|---|---|---|---|---|
| 1 | GET | /health | Application liveness probe returning service health, version, and UTC timestamp | None | [HealthResponse](src/schemas/common.py#L11-L16) |
| 2 | POST | /api/v1/auth/register | Register a new user account with optional atomic initial owner workspace provisioning and active session (Canonical; /api/auth/register mounted as alias) | [RegisterRequest](src/schemas/auth.py#L62-L98) | [AuthResponse](src/schemas/auth.py#L138-L143) |
| 3 | POST | /api/v1/auth/login | Authenticate with username or email and password to issue a Bearer session token and accessible workspaces (Canonical; /api/auth/login mounted as alias) | [LoginRequest](src/schemas/auth.py#L101-L105) | [AuthResponse](src/schemas/auth.py#L138-L143) |
| 4 | GET | /api/v1/auth/me | Return profile details for the user authenticated via Authorization Bearer token (Canonical; /api/auth/me mounted as alias) | None | [User](src/schemas/auth.py#L51-L59) |
| 5 | GET | /api/v1/workspaces | List workspaces bound to the user authenticated via Authorization Bearer token (Canonical; /api/workspaces mounted as alias) | None | [list[WorkspaceInfo]](src/schemas/auth.py#L108-L116) |
| 6 | POST | /api/v1/workspaces | Create and provision a new workspace owned by the authenticated business owner (owner role required; Canonical; /api/workspaces mounted as alias) | [WorkspaceCreateRequest](src/schemas/auth.py#L119-L135) | [WorkspaceInfo](src/schemas/auth.py#L108-L116) |
| 7 | POST | /api/v1/chat/message | Conversational customer turn processing via UC-03 agent loop (Canonical; /api/chat/message mounted as alias) | [ChatRequest](src/api/v1/endpoints/chat.py#L47-L52) | [ChatResponse](src/api/v1/endpoints/chat.py#L55-L77) |
| 8 | GET | /api/v1/kb/documents | Fetch workspace directory index from S3; requires Authorization Bearer owner token via require_portal_owner (Canonical; /api/kb/documents mounted as alias) | None | [DirectoryIndex](src/services/knowledge/schemas.py#L108-L114) |
| 9 | POST | /api/v1/kb/documents/ingest | Schedule upload and ingestion of a single document file; requires Authorization Bearer owner token via require_portal_owner (Canonical; /api/kb/documents/ingest mounted as alias) | Multipart Form Data | [OperationHandle](src/services/knowledge/schemas.py#L448-L465) |
| 10 | POST | /api/v1/kb/documents/{doc_id}/edit | Edit an existing plaintext FAQ or policy document and schedule re-indexing; requires Authorization Bearer owner token via require_portal_owner (Canonical; /api/kb/documents/{doc_id}/edit mounted as alias) | [EditDocumentRequest](src/schemas/kb.py#L107-L126) | [OperationHandle](src/services/knowledge/schemas.py#L448-L465) |
| 11 | POST | /api/v1/kb/documents/ingest-directory | Schedule batch ingestion for a directory of documents; requires Authorization Bearer owner token via require_portal_owner (Canonical; /api/kb/documents/ingest-directory mounted as alias) | [IngestDirectoryRequest](src/schemas/kb.py#L76-L90) | [OperationHandle](src/services/knowledge/schemas.py#L448-L465) |
| 12 | GET | /api/v1/kb/documents/{doc_id}/versions/{v}/content | Stream raw content bytes for a document version; requires Authorization Bearer owner token via require_portal_owner (Canonical; /api/kb/documents/{doc_id}/versions/{v}/content mounted as alias) | None | Binary Stream (application/octet-stream) |
| 13 | GET | /api/v1/kb/documents/{doc_id}/versions | List complete version metadata history for a document; requires Authorization Bearer owner token via require_portal_owner (Canonical; /api/kb/documents/{doc_id}/versions mounted as alias) | None | [list[DocumentMetadata]](src/services/knowledge/schemas.py#L46-L63) |
| 14 | GET | /api/v1/kb/documents/{doc_id}/audit | List recent append-only audit trail events for a document bounded by limit (default 50, range 1 to 200); requires Authorization Bearer owner token via require_portal_owner (Canonical; /api/kb/documents/{doc_id}/audit mounted as alias) | None | [list[AuditEvent]](src/services/knowledge/schemas.py#L128-L156) |
| 15 | GET | /api/v1/kb/documents/{doc_id} | Fetch document manifest from S3; requires Authorization Bearer owner token via require_portal_owner (Canonical; /api/kb/documents/{doc_id} mounted as alias) | None | [DocumentManifest](src/services/knowledge/schemas.py#L74-L94) |
| 16 | POST | /api/v1/kb/documents/{doc_id}/index | Schedule discrete reindexing for a document; requires Authorization Bearer owner token via require_portal_owner (Canonical; /api/kb/documents/{doc_id}/index mounted as alias) | None | [OperationHandle](src/services/knowledge/schemas.py#L448-L465) |
| 17 | POST | /api/v1/kb/documents/{doc_id}/rollback | Schedule discrete rollback to previous version; requires Authorization Bearer owner token via require_portal_owner (Canonical; /api/kb/documents/{doc_id}/rollback mounted as alias) | [RollbackRequest](src/schemas/kb.py#L93-L104) | [OperationHandle](src/services/knowledge/schemas.py#L448-L465) |
| 18 | POST | /api/v1/kb/documents/{doc_id}/retract | Schedule discrete vector retraction from search index; requires Authorization Bearer owner token via require_portal_owner (Canonical; /api/kb/documents/{doc_id}/retract mounted as alias) | None | [OperationHandle](src/services/knowledge/schemas.py#L448-L465) |
| 19 | DELETE | /api/v1/kb/documents/{doc_id} | Schedule discrete document deletion; requires Authorization Bearer owner token via require_portal_owner (Canonical; POST .../delete and /api/kb/... mounted as aliases) | None | [OperationHandle](src/services/knowledge/schemas.py#L448-L465) |
| 20 | GET | /api/v1/kb/operations/events | Persistent workspace-wide Server-Sent Events stream with keepalive pings; requires Authorization Bearer owner token via require_portal_owner (Canonical; /api/kb/operations/events mounted as alias) | None | SSE Stream (text/event-stream) |
| 21 | GET | /api/v1/kb/operations/{op_id}/events | Single-operation Server-Sent Events stream auto-closing on terminal event; requires Authorization Bearer owner token via require_portal_owner (Canonical; /api/kb/operations/{op_id}/events mounted as alias) | None | SSE Stream (text/event-stream) |
| 22 | POST | /api/v1/kb/operations/{op_id}/cancel | Request cooperative cancellation for directory batch operation; requires Authorization Bearer owner token via require_portal_owner (Canonical; /api/kb/operations/{op_id}/cancel mounted as alias) | None | [CancelOperationResponse](src/schemas/kb.py#L129-L139) |
| 23 | GET | /api/v1/kb/operations/{op_id} | Fetch current status snapshot of an operation; requires Authorization Bearer owner token via require_portal_owner (Canonical; /api/kb/operations/{op_id} mounted as alias) | None | [OperationEvent](src/services/knowledge/schemas.py#L399-L445) |
| 24 | POST | /api/v1/kb/reconcile | Trigger administrative crash recovery and reconciliation pass; requires Authorization Bearer owner token via require_portal_owner (Canonical; /api/kb/reconcile mounted as alias) | None | [ReconcileResponse](src/schemas/kb.py#L142-L156) |
| 25 | POST | /api/v1/kb/query | Execute knowledge retrieval query using hybrid, dense, or sparse search and dense relevance gate; requires Authorization Bearer owner token via require_portal_owner (Canonical; /api/kb/query mounted as alias) | [KnowledgeQueryRequest](src/schemas/kb.py#L16-L73) | [KnowledgeQueryResult](src/services/knowledge/schemas.py#L527-L536) |
| 26 | GET | /api/v1/chat/updates | Poll staff-approved reply updates for a chat session (Canonical; /api/chat/updates mounted as alias) | None | [ChatUpdatesResponse](src/api/v1/endpoints/chat.py#L87-L88) |
| 27 | GET | /api/v1/chat/widget-config | Validate widget workspace public key and host domain allowlist (Canonical; /api/chat/widget-config mounted as alias) | None | [WidgetConfigResponse](src/api/v1/endpoints/chat.py#L91-L95) |
| 28 | POST | /api/v1/chat/tickets | Create an asynchronous support ticket from the widget handoff button (Canonical; /api/chat/tickets mounted as alias) | [CreateSupportTicketRequest](src/api/v1/endpoints/chat.py#L98-L107) | [CreateSupportTicketResponse](src/api/v1/endpoints/chat.py#L110-L114) |
| 29 | POST | /api/v1/webhook/messenger | Receive Meta Messenger webhook events with HMAC-SHA256 signature verification (Canonical; /api/webhook/messenger mounted as alias) | Raw JSON payload | JSON object (status, processed, replies) |
| 30 | GET | /api/v1/webhook/messenger | Respond to Meta Messenger webhook subscription verification challenge (Canonical; /api/webhook/messenger mounted as alias) | None | Plain text challenge (text/plain) |
| 31 | POST | /api/v1/staff/tickets/{ticket_id}/reply | Send a free-text staff reply to the customer on the ticket channel; requires a staff/owner Bearer token and workspace membership (Messenger only inside the 24-hour window) | [StaffReplyRequest](src/api/v1/endpoints/staff_tickets.py#L101-L103) | [StaffTransitionResponse](src/api/v1/endpoints/staff_tickets.py#L99-L101) |
| 32 | GET | /api/v1/staff/traces | List agent runs of the staff's workspace for I5 (filter by conversation / use case / query); requires a staff/owner Bearer token | None | JSON run summaries |
| 33 | GET | /api/v1/staff/traces/{run_id} | Full run detail with workflow nodes, tool calls, UC-08 reviewer rounds, tokens and cost; requires a staff/owner Bearer token | None | JSON run detail |

---

## Core Services

This table catalogues core service subsystems and identifies their async interface entry point callable directly by HTTP route handlers.

| # | Name | Description | Interface Entry Point |
|---|---|---|---|
| 1 | KnowledgeBase | Multi-tenant document ingestion, structural chunking, dense and sparse indexing, retrieval, rollback, retraction, deletion, and bounded audit trail queries | [KnowledgeService](src/services/knowledge/service.py#L56-L1078) (Unified async domain facade managing document lifecycles, background worker execution, admission control, query(), list_audit_events(), list_documents(), get_document(), SSE streaming, and crash recovery) |
| 2 | AgentService (UC03Agent) | Multi-turn conversational agent loop binding business tools, confirmation gating, identity guard, and trace recording | [UC03Agent](src/agents/uc03_agent/agent.py#L69-L704) (Synchronous run(); native async entry point arun() TBD) |
| 3 | ToolService | Unified dispatch pipeline for business operations (order/booking lookup, slot discovery, gated writes with dry-run preview, PII masking) | [ToolService](src/tools/service.py#L62-L272) (Synchronous run(); native async interface TBD) |
| 4 | IntentExtractionService (UC01Workflow) | LangGraph state graph for intent classification, entity extraction, missing field clarification, and routing | [UC01Workflow](src/agents/uc01_intent_extraction/workflow.py#L107-L657) (Supports ainvoke() and invoke()) |
| 5 | ObservabilityTracer | Turn lifecycle tracing, token/cost estimation, PII scrubbing, and multi-tenant file persistence | [HelpdeskTraceCallbackHandler](src/observability/tracer.py#L17-L582) (BaseCallbackHandler) |
| 6 | AuthService | SQLite-backed user registration, PBKDF2-HMAC-SHA256 authentication, 7-day Bearer session validation, workspace ownership and membership RBAC, atomic user and workspace registration, and compensation rollback helpers | [AuthService](src/services/auth.py#L146-L658) (Synchronous SQLite methods offloaded via asyncio.to_thread from FastAPI routes; native async interface TBD) |
| 7 | WorkspaceProvisioner | Per-workspace configuration file bootstrapping (agent.yaml, policy.yaml, brand_voice.md, widget.json) | [WorkspaceProvisioner](src/services/workspace_provisioning.py#L24-L104) (Async provision() offloading config file creation via asyncio.to_thread) |

---

## Business API Tool

Business tools interact with external tenant systems under strict identity verification and confirmation gates:

| Tool / Endpoint | Operation Type | Identity Verification | Confirmation Gate Policy | Description |
|---|---|---|---|---|
| get_order | Read | Yes (Code + Masked Phone) | None (direct read after verification) | Look up customer order status and item details. |
| get_booking | Read | Yes (Code + Masked Phone) | None (direct read after verification) | Look up service booking and appointment details. |
| list_available_slots | Read | No | None (public discovery) | Query available appointment time slots for a branch/date. |
| search_items | Read | No | None (public discovery) | Search product catalogue, pricing, and availability. |
| cancel_order | Gated Write | Yes | Dry-run preview (dry_run=true) -> customer approval -> execute | Cancel an order; requires explicit user confirmation. |
| create_booking | Gated Write | Optional | Dry-run preview (dry_run=true) -> customer approval -> execute | Book an appointment; requires explicit user confirmation. |
| reschedule_booking | Gated Write | Yes | Dry-run preview (dry_run=true) -> customer approval -> execute | Reschedule an existing appointment; requires explicit confirmation. |

---

## External Services and Ports

Module-level constants load endpoints once at startup from environment variables:

| Service | Env Var | Default Port | Tailscale / Remote Port | Local Compose Default |
|---|---|---|---|---|
| Qdrant (REST) | QDRANT_URL | 6333 | http://oracle-vps-arm-1:6333 | http://127.0.0.1:6333 |
| Qdrant (gRPC) | QDRANT_GRPC_URL | 6334 | http://oracle-vps-arm-1:6334 | http://127.0.0.1:6334 |
| SeaweedFS S3 | FS_S3_ENDPOINT | 8333 | http://oracle-vps-arm-1:8333 | http://127.0.0.1:8333 |
| SeaweedFS Admin | FS_ADMIN_PORT | 23646 | - | http://127.0.0.1:23646 |

---

## Architecture and Subsystem Documentation

Comprehensive technical specifications, lifecycle state machines, format normalization matrices, and schemas are partitioned across the [docs/](docs/README.md) suite:

- [API and Schemas](docs/api/README.md): Detailed route specifications, dependency injection providers, RFC 9457 error envelopes, and request/response validation schemas.
- [Observability Infrastructure](docs/observability/README.md): Distributed LangSmith/local tracing, tenant storage isolation, PII sanitization rules, and operational token cost calculations.
- [Domain Services](docs/services/README.md): Multi-tenant knowledge base architecture, format normalization, Mistletoe AST chunking, S3 SeaweedFS versioning, Qdrant hybrid vector indexing, and data contracts.

---

## Local Setup & Submodule Initialization

The backend relies on the forked Vietnamese word tokenizer submodule at `vendored/pyvi` (`backend/vendored/pyvi` from the repository root) wired as an editable dependency in [pyproject.toml](pyproject.toml).

Clone the repository with submodules included:

```bash
git clone --recurse-submodules <repository-url>
```

If the repository was already cloned without submodules, initialize `vendored/pyvi` before installing dependencies with `uv`:

```bash
git submodule update --init --recursive
cd backend
uv sync
```
