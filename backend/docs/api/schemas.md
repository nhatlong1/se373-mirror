# API and common schemas catalogue

This document catalogues the data validation schemas used across the API, dependency injection, and error handling layers, organized according to the source file structure.

## Schema index by source module

The schemas are defined across two primary modules:

### 1. Base schemas (src/schemas/base.py)

Detailed documentation: [base.md](schemas/base.md)

- `BaseSchema`: Foundational Pydantic model enforcing whitespace stripping (`str_strip_whitespace=True`), alias population (`populate_by_name=True`), and rejection of undocumented fields (`extra="forbid"`).

### 2. Common models and RFC 9457 errors (src/schemas/common.py)

Detailed documentation: [common.md](schemas/common.md)

- `TenantContext`: Encapsulates verified tenant workspace isolation context (`workspace_id`).
- `HealthResponse`: Schema for the `/health` endpoint response (`status`, `version`, `timestamp`).
- `RFC9457Error`: Conforming RFC 9457 Problem Details object (`type`, `title`, `status`, `detail`, `instance`, `invalid_params`).
- `ErrorEnvelope`: Standardized outer envelope wrapping `RFC9457Error` under an `error` key.

### 3. Endpoint payloads (src/api/v1/endpoints/chat.py)

Detailed documentation: [chat.md](v1/endpoints/chat.md)

- `ChatRequest`: Inbound payload containing `workspace_id`, `session_id`, and `message`.
- `ChatResponse`: Outbound payload containing `reply`, `timestamp`, `run_id`, and `tool_calls_count`.
