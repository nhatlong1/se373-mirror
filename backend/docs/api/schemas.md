# API and common schemas catalogue

This document catalogues the data validation schemas used across the API, dependency injection, and error handling layers, organized according to the source file structure.

## Schema index by source module

The schemas are partitioned across the following modules:

### 1. Base schemas (src/core/base_schema.py)

Detailed documentation: [base.md](schemas/base.md)

- `BaseSchema`: Foundational Pydantic model enforcing whitespace stripping (`str_strip_whitespace=True`), alias population (`populate_by_name=True`), and rejection of undocumented fields (`extra="forbid"`).

### 2. Common models and RFC 9457 errors (src/schemas/common.py)

Detailed documentation: [common.md](schemas/common.md)

- `TenantContext`: Encapsulates verified tenant workspace isolation context (`workspace_id`).
- `HealthResponse`: Schema for the `/health` endpoint response (`status`, `version`, `timestamp`).
- `RFC9457Error`: Conforming RFC 9457 Problem Details object (`type`, `title`, `status`, `detail`, `instance`, `invalid_params`).
- `ErrorEnvelope`: Standardized outer envelope wrapping `RFC9457Error` under an `error` key.

### 3. Knowledge base schemas (src/schemas/kb.py)

Detailed documentation: [kb.md](schemas/kb.md)

- `IngestDirectoryRequest`: Inbound payload for directory batch ingestion (`dir_path`, `recursive`, `actor`).
- `RollbackRequest`: Inbound payload for document version rollback (`target_version`, `actor`).
- `CancelOperationResponse`: Outbound payload confirming operation cancellation signal (`op_id`, `cancelled`).
- `ReconcileResponse`: Outbound payload returning workspace reconciliation summary statistics (`workspace_id`, `actor`, `stats`).

### 4. Legacy endpoint payloads (src/api/v1/endpoints/chat.py)

Detailed documentation: [chat.md](v1/endpoints/chat.md)

- `ChatRequest`: Inbound payload containing `workspace_id`, `session_id`, and `message`.
- `ChatResponse`: Outbound payload containing `reply`, `timestamp`, `run_id`, and `tool_calls_count`.
