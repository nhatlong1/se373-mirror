# Backend architecture documentation

This documentation suite catalogues the technical specifications, architectural patterns, and runtime contracts for the BizCare backend service. The documentation focuses on three core subsystems: the application programming interface (API) and data schema layer, the observability infrastructure, and domain services.

## Subsystem index

The documentation is organized into three primary topic areas:

- [API and schema layer](api/README.md): Details the FastAPI route definitions, request validation rules, dependency injection providers, and Request for Comments (RFC) 9457 error responses located in [src/api/](../src/api/) and [src/schemas/](../src/schemas/).
- [Observability infrastructure](observability/README.md): Documents the distributed tracing callback handler, Langfuse SDK v3 integration, personally identifiable information (PII) masking, workspace storage isolation, and token cost estimation located in [src/observability/](../src/observability/).
- [Domain services](services/README.md): Specifies the service layer architecture, centering on the multi-tenant document ingestion pipeline, normalization matrix, structural chunking, Amazon Simple Storage Service (S3) compatible storage, and Qdrant vector store indexing located in [src/services/](../src/services/).

## Core conventions

All subsystems adhere to uniform conventions across the codebase:

- Multi-tenant boundary isolation: Every persistent resource (S3 bucket, Qdrant collection, and local trace file directory) binds to a validated workspace identifier matching `ws-{workspace_id}`.
- Strict data validation: All incoming request bodies, outgoing responses, internal entities, and configuration parameters validate through Pydantic v2 schemas that strip whitespace and forbid undocumented fields.
- RFC 9457 compliance: All HTTP error conditions serialize as standard Problem Details JSON payloads wrapped in an error envelope.
- Safe default behavior: Sensitive customer data undergoes regex-based and key-based masking before disk persistence or cloud transmission.
