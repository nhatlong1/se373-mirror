# Tracing middleware module specification

This document specifies the LangGraph configuration middleware that initializes execution context, correlates identifiers, and attaches callback handlers. The implementation resides in [src/observability/middleware.py](../../src/observability/middleware.py).

## Module overview

The `observability.middleware` module provides the `create_traced_config` factory function. This function constructs a standardized `RunnableConfig` dictionary required by LangGraph and LangChain execution methods (`.invoke()` and `.stream()`). It wires together run identifiers, conversation session tracking, workspace boundary isolation, and dual-tracing callback handlers.

- Source path: [src/observability/middleware.py](../../src/observability/middleware.py)
- Dependencies: `inspect`, `uuid`, `typing.Any`, `langchain_core.runnables.RunnableConfig`, [src/observability/langfuse_client.py](../../src/observability/langfuse_client.py), [src/observability/tracer.py](../../src/observability/tracer.py)

## Function specifications

### Function: create_traced_config

```python
def create_traced_config(
    workspace_id: str,
    conversation_id: str,
    run_id: str | None = None,
    user_id: str | None = None,
    base_dir: str | None = None,
    extra_callbacks: list[Any] | None = None,
    extra_metadata: dict[str, Any] | None = None,
    thread_id: str | None = None,
) -> RunnableConfig:
    """Construct a standardized RunnableConfig for LangGraph .invoke() or .stream().

    Enables:
    - Deterministic run UUID linked to conversation_id, workspace_id, and raw run_id.
    - Local JSONL Trace logging partitioned by workspace_id.
    - Langfuse SDK v3 tracing with client-side PII masking (when LANGFUSE_ENABLED=true).
    """
```

- Parameters:
  - `workspace_id` (`str`): Tenant workspace identifier. Falls back to `"default"` if empty.
  - `conversation_id` (`str`): Client conversation session identifier. Falls back to `"default"` if empty.
  - `run_id` (`str | None`): Explicit run UUID string, or `None` to generate a random UUIDv4.
  - `user_id` (`str | None`): Optional end-user identifier attached to metadata if provided.
  - `base_dir` (`str | None`): Custom filesystem root directory for local trace logs.
  - `extra_callbacks` (`list[Any] | None`): Additional LangChain callback handlers to append to the execution lifecycle.
  - `extra_metadata` (`dict[str, Any] | None`): Additional key-value metadata to merge into trace records.
  - `thread_id` (`str | None`): Optional LangGraph checkpoint thread identifier (defaults to `conversation_id`).
- Return value:
  - `RunnableConfig`: Formatted dictionary containing:
    - `"run_id"`: `uuid.UUID` instance for the turn.
    - `"configurable"`: Dictionary mapping `"thread_id": resolved_thread` and `"workspace_id": workspace_id`.
    - `"metadata"`: Dictionary containing `workspace_id`, `conversation_id`, `run_id`, `langfuse_trace_id`, `langfuse_session_id`, `langfuse_tags`, and optional `user_id` / `langfuse_user_id`.
    - `"tags"`: List of strings: `["ws:{workspace_id}", "conv:{conversation_id}"]`.
    - `"callbacks"`: List containing `HelpdeskTraceCallbackHandler`, optional Langfuse SDK v3 `CallbackHandler` (returned by `create_langfuse_handler(trace_id=...)` when `LANGFUSE_ENABLED=true` with `mask=make_external_trace_masker()`), and any `extra_callbacks`.
