# API and schemas architecture

The API layer provides HTTP interfaces for health monitoring and conversational customer interactions, backed by centralized dependency injection and Pydantic validation schemas. This topic covers the modules under [src/api/](../../src/api/) and [src/schemas/](../../src/schemas/).

## Subsystem purpose

The API layer exposes versioned REST endpoints to external clients while enforcing multi-tenant isolation, request tracing, and payload validation. It guarantees that all requests receive structured validation before invoking underlying agent workflows or business tools, and ensures all error responses adhere to standard RFC 9457 problem detail envelopes.

## Documentation index

### Endpoints and routing

- [Endpoint catalogue](endpoints.md): Catalogue of all exposed HTTP endpoints, methods, paths, and payload models.
- [Dependency injection](deps.md): Header validation and tenant workspace context extraction providers.
- [V1 master router](v1/router.md): Root router aggregating version 1 endpoints under `/api/v1` and `/api`.
- [Health endpoint](v1/endpoints/health.md): Public liveness probe returning service status and version metadata.
- [Chat endpoint](v1/endpoints/chat.md): Conversational turn handler connecting client frontends to the UC-03 agent loop.

### Schemas

- [Schema catalogue](schemas.md): Cross-reference catalogue of API payload schemas and common data contracts.
- [Base schema](schemas/base.md): Foundational Pydantic model enforcing whitespace stripping and forbidding undocumented fields.
- [Common schemas](schemas/common.md): Core shared schemas including tenant context, health response, and RFC 9457 error envelopes.
