# Observability architecture

The observability subsystem captures runtime telemetry, token consumption metrics, tool execution logs, and multi-agent coordination traces across customer interactions. It is implemented in [src/observability/](../../src/observability/).

## Subsystem purpose

The observability harness provides end-to-end operational visibility into the multi-tenant helpdesk backend without coupling telemetry logic directly to core agent workflow nodes. It enforces three architectural mandates:

- Dual-tracing pipeline: Simultaneously records execution traces locally in tenant-partitioned JSON Lines (JSONL) files and exports them to Langfuse SDK v3 via `create_langfuse_handler()` (configured with `mask=make_external_trace_masker()`, routed through `security.hook.mask_for_trace`) when `LANGFUSE_ENABLED=true`. FastAPI lifespan hooks in [src/main.py](../../src/main.py) run `verify_langfuse_auth` on startup and `flush_and_shutdown` on shutdown.
- Strict data sanitization: Strips personally identifiable information (PII) and secret credentials locally before writing to disk or transmitting to external Langfuse endpoints.
- Strict tenant boundary isolation: Partitions trace storage by tenant workspace identifier and prevents cross-tenant trace retrieval through authorization checks.

## Documentation index

- [Lifecycle tracer](tracer.md): Event-driven telemetry callback handler capturing node latencies, tool calls, RAG citations, and token consumption.
- [Trace storage](storage.md): Workspace-partitioned filesystem persistence and tenant-isolated retrieval for JSONL trace records.
- [PII scrubbing](pii_masker.md): In-memory sanitization of sensitive customer data and secrets via regex matching and key-based redaction.
- [Tracing middleware](middleware.md): Factory constructing standardized RunnableConfig objects with trace correlation metadata for LangGraph.
- [Cost calculator](cost_calculator.md): LLM operational token cost estimation based on model pricing tables.
- [Privacy index](privacy.md): Cross-reference index to PII masking rules and sensitive key definitions.
- [Cost index](cost.md): Cross-reference index to model family pricing tables and rate bases.
