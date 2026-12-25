# Lifecycle tracing module specification

This document specifies the local callback handler and external Langfuse SDK v3 tracing integration that capture execution telemetry across LangGraph nodes, business tools, retrieval-augmented generation (RAG) lookups, and large language model (LLM) calls. The local tracer resides in [src/observability/tracer.py](../../src/observability/tracer.py) and the external Langfuse client resides in [src/observability/langfuse_client.py](../../src/observability/langfuse_client.py).

## Module overview

The `observability.tracer` module implements local execution observability for multi-tenant conversational flows via `HelpdeskTraceCallbackHandler`, an event-driven telemetry accumulator. External cloud/self-hosted tracing is provided by `observability.langfuse_client` via `create_langfuse_handler()` with client-side PII masking (`mask=make_external_trace_masker()`, routed through `security.hook.mask_for_trace` with `mask_sensitive_data` fallback).

- Source path: [src/observability/tracer.py](../../src/observability/tracer.py)
- Dependencies: `time`, `uuid`, `datetime.UTC`, `datetime.datetime`, `langchain_core.callbacks.base.BaseCallbackHandler`, `langchain_core.documents.Document`, `langchain_core.outputs.LLMResult`, [src/observability/cost_calculator.py](../../src/observability/cost_calculator.py), [src/observability/pii_masker.py](../../src/observability/pii_masker.py), [src/observability/storage.py](../../src/observability/storage.py)

## Class specification: HelpdeskTraceCallbackHandler

`HelpdeskTraceCallbackHandler` inherits from `BaseCallbackHandler` to capture lifecycle events during graph execution and serialize the resulting telemetry record into tenant-partitioned JSONL files.

```python
class HelpdeskTraceCallbackHandler(BaseCallbackHandler):
```

### Initializer: __init__

```python
def __init__(
    self,
    workspace_id: str,
    conversation_id: str,
    run_id: str | None = None,
    base_dir: str | None = None,
):
```

- Parameters:
  - `workspace_id` (`str`): Target tenant workspace identifier. Defaults to `"default"` if blank.
  - `conversation_id` (`str`): Active conversation session identifier. Defaults to `"default"` if blank.
  - `run_id` (`str | None`): Explicit run UUID string, or `None` to generate a random UUIDv4.
  - `base_dir` (`str | None`): Filesystem storage root override for trace persistence.

### Instance state attributes

- `workspace_id` (`str`): Tenant workspace ID.
- `conversation_id` (`str`): Client conversation ID.
- `run_id` (`str`): UUID string representing turn execution.
- `base_dir` (`str | None`): Custom trace directory.
- `start_time` (`float`): Monotonic start timestamp (`time.perf_counter()`).
- `end_time` (`float | None`): Monotonic completion timestamp.
- `total_latency_ms` (`float`): Turn duration in milliseconds.
- `root_run_id` (`str | None`): Identifier of the top-level LangGraph run.
- `user_input` (`Any | None`): Captured raw customer message.
- `node_timers` (`dict[str, dict[str, Any]]`): In-flight node execution timers.
- `tool_timers` (`dict[str, dict[str, Any]]`): In-flight tool invocation timers.
- `retriever_timers` (`dict[str, dict[str, Any]]`): In-flight retrieval timers.
- `intent_classification` (`dict[str, Any] | None`): Intent, confidence, and extracted entities.
- `nodes_executed` (`list[dict[str, Any]]`): List of executed node records with latencies.
- `tool_calls` (`list[dict[str, Any]]`): List of tool invocation records.
- `rag_retrieval` (`dict[str, Any] | None`): Retrieved document citations and query text.
- `coordination_trace` (`list[dict[str, Any]]`): Multi-agent quality review exchange records.
- `token_usage` (`dict[str, Any]`): Token counts (`prompt_tokens`, `completion_tokens`, `total_tokens`, `estimated_cost_usd`).
- `model_name` (`str`): Active language model identifier (defaulting to `"gpt-4o-mini"`).
- `has_finished` (`bool`): Guard flag preventing duplicate persistence.
- `final_trace` (`dict[str, Any] | None`): Final assembled trace record.

### Method specifications

#### Method: record_retrieval

```python
def record_retrieval(
    self,
    query: str,
    documents: list[dict[str, Any] | Document],
    latency_ms: float | None = None,
) -> None:
    """Explicit helper for recording knowledge retrieval / RAG citations."""
```

- Parameters:
  - `query` (`str`): Retrieval search query string.
  - `documents` (`list[dict[str, Any] | Document]`): Retrieved passages as LangChain `Document` objects or dictionaries.
  - `latency_ms` (`float | None`): Retrieval execution duration in milliseconds.
- Behavior:
  - Extracts `doc_id`, `title`, `source_url`, `section`, `chunk_text`, and `score`.
  - Sanitizes `query` and chunk text through `mask_sensitive_data`.
  - Populates `self.rag_retrieval`.

#### Method: record_agent_coordination

```python
def record_agent_coordination(
    self,
    round_num: int,
    sender: str,
    receiver: str,
    action: str,
    draft_message: str | None = None,
    verdict: str | None = None,
    findings: list[dict[str, Any]] | None = None,
    revised_message: str | None = None,
    latency_ms: float = 0.0,
) -> None:
    """Record multi-agent review exchanges."""
```

- Parameters:
  - `round_num` (`int`): Sequence iteration of review dialogue.
  - `sender` (`str`): Sending agent identifier (e.g., `"PrimaryAgent"` or `"ReviewerAgent"`).
  - `receiver` (`str`): Receiving agent identifier.
  - `action` (`str`): Operation name (e.g., `"review_draft"`, `"propose_revision"`).
  - `draft_message` (`str | None`): Proposed customer-facing message.
  - `verdict` (`str | None`): Reviewer decision (`"approve"` or `"revise"`).
  - `findings` (`list[dict[str, Any]] | None`): Specific defect or policy findings.
  - `revised_message` (`str | None`): Corrected customer reply text.
  - `latency_ms` (`float`): Execution duration of the turn.
- Behavior:
  - Sanitizes draft messages, findings, and revised messages.
  - Appends event to `self.coordination_trace`.

#### Method: on_chain_start

```python
def on_chain_start(
    self,
    serialized: dict[str, Any] | None,
    inputs: dict[str, Any],
    *,
    run_id: uuid.UUID,
    parent_run_id: uuid.UUID | None = None,
    tags: list[str] | None = None,
    metadata: dict[str, Any] | None = None,
    **kwargs: Any,
) -> None:
```

- Intercepts graph and node startup. When `parent_run_id` is `None`, designates root execution and captures `user_input`. Starts a high-resolution timer in `self.node_timers`.

#### Method: on_chain_end

```python
def on_chain_end(
    self,
    outputs: dict[str, Any] | Any,
    *,
    run_id: uuid.UUID,
    parent_run_id: uuid.UUID | None = None,
    **kwargs: Any,
) -> None:
```

- Records node completion latency and outcome status. Extracts intent classification payloads. When the root graph run ends, calls `_finalize_and_save(status="success")`.

#### Method: on_chain_error

```python
def on_chain_error(
    self,
    error: BaseException,
    *,
    run_id: uuid.UUID,
    parent_run_id: uuid.UUID | None = None,
    **kwargs: Any,
) -> None:
```

- Records node execution error and triggers `_finalize_and_save(status="error", error_message=str(error))`.

#### Method: on_tool_start / on_tool_end / on_tool_error

- Intercepts tool execution, records start time, scrubs arguments via `mask_sensitive_data`, measures tool duration, sanitizes outputs, and logs records to `self.tool_calls`.

#### Method: on_retriever_start / on_retriever_end / on_retriever_error

- Intercepts LangChain retriever components, measures lookup latency, extracts citations, scrubs chunk text, and logs records to `self.rag_retrieval`.

#### Method: on_llm_start / on_llm_end

- Tracks model names and aggregates `prompt_tokens`, `completion_tokens`, and `total_tokens` from `llm_output` or `usage_metadata`, invoking `calculate_cost` to compute estimated cost in USD.

#### Method: _finalize_and_save

```python
def _finalize_and_save(
    self,
    status: str = "success",
    error_message: str | None = None,
) -> dict[str, Any]:
```

- Stops monotonic timer, calculates `total_latency_ms`, generates fallback token estimates if 0 tokens were reported, computes multi-agent overhead, sanitizes all fields, persists the trace to `trace.jsonl` via `save_run_trace`, and returns the final dictionary.

## External tracing: Langfuse SDK v3 (`observability.langfuse_client`)

External tracing is handled by [src/observability/langfuse_client.py](../../src/observability/langfuse_client.py), which manages a process-wide singleton `Langfuse` client and exposes fail-open helpers:

```python
def create_langfuse_handler(
    config: AgentConfig | None = None,
    trace_id: str | None = None,
) -> Any | None:
    """Create a Langfuse SDK v3 LangChain CallbackHandler backed by the singleton client.
    Returns None silently when Langfuse is disabled or unconfigured, and fails open on errors.
    """
```

- Configuration environment variables:
  - `LANGFUSE_ENABLED`: Set to `true` to enable external Langfuse tracing (default: `false`).
  - `LANGFUSE_PUBLIC_KEY` and `LANGFUSE_SECRET_KEY`: Required project credentials when enabled.
  - `LANGFUSE_HOST` (or `LANGFUSE_BASE_URL`): Langfuse host URL (default: `https://cloud.langfuse.com`).
- Client-side sanitization:
  - `get_langfuse_client()` initializes `Langfuse(..., mask=make_external_trace_masker())` (routed through `security.hook.mask_for_trace` with `mask_sensitive_data` fallback) so PII and secrets are redacted before leaving the backend.
- Application lifecycle hooks ([src/main.py](../../src/main.py)):
  - Startup: FastAPI `lifespan()` calls `verify_langfuse_auth()` (bounded to 3 seconds, fail-open) to verify Langfuse connectivity without blocking application boot.
  - Shutdown: FastAPI `lifespan()` calls `flush_and_shutdown()` to flush pending telemetry batches and shut down background Langfuse workers cleanly.

## Trace record schema in JSON format

Every trace record saved to JSONL conforms to the following JSON Schema:

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "title": "HelpdeskTraceRecord",
  "type": "object",
  "description": "Comprehensive telemetry log for an agent conversational turn.",
  "properties": {
    "run_id": {
      "type": "string",
      "description": "Unique turn execution run identifier."
    },
    "workspace_id": {
      "type": "string",
      "description": "Tenant workspace identifier."
    },
    "conversation_id": {
      "type": "string",
      "description": "Client conversation session identifier."
    },
    "timestamp": {
      "type": "string",
      "format": "date-time",
      "description": "ISO 8601 UTC timestamp of record creation."
    },
    "status": {
      "type": "string",
      "enum": ["success", "error"],
      "description": "Final execution status."
    },
    "total_latency_ms": {
      "type": "number",
      "description": "Total end-to-end turn latency in milliseconds."
    },
    "input_message": {
      "type": "string",
      "description": "Sanitized customer input message text."
    },
    "intent_classification": {
      "type": "object",
      "properties": {
        "primary_intent": {"type": "string"},
        "confidence": {"type": "number"},
        "route": {"type": "string"},
        "entities": {"type": "object"}
      },
      "required": ["primary_intent", "confidence", "route"]
    },
    "nodes_executed": {
      "type": "array",
      "items": {
        "type": "object",
        "properties": {
          "node": {"type": "string"},
          "latency_ms": {"type": "number"},
          "status": {"type": "string"}
        },
        "required": ["node", "latency_ms", "status"]
      }
    },
    "tool_calls": {
      "type": "array",
      "items": {
        "type": "object",
        "properties": {
          "tool_name": {"type": "string"},
          "arguments": {"type": "object"},
          "output": {},
          "latency_ms": {"type": "number"},
          "status": {"type": "string"}
        },
        "required": ["tool_name", "latency_ms", "status"]
      }
    },
    "retrieval": {
      "type": "object",
      "properties": {
        "query": {"type": "string"},
        "documents_count": {"type": "integer"},
        "latency_ms": {"type": "number"},
        "documents": {
          "type": "array",
          "items": {
            "type": "object",
            "properties": {
              "doc_id": {"type": "string"},
              "title": {"type": "string"},
              "source_url": {"type": "string"},
              "section": {"type": "string"},
              "chunk_text": {"type": "string"},
              "score": {"type": ["number", "null"]}
            },
            "required": ["doc_id", "title"]
          }
        }
      }
    },
    "multi_agent_coordination": {
      "type": "object",
      "properties": {
        "rounds_count": {"type": "integer"},
        "reviewer_overhead_ms": {"type": "number"},
        "events": {
          "type": "array",
          "items": {"type": "object"}
        }
      }
    },
    "token_usage": {
      "type": "object",
      "properties": {
        "prompt_tokens": {"type": "integer"},
        "completion_tokens": {"type": "integer"},
        "total_tokens": {"type": "integer"},
        "estimated_cost_usd": {"type": "number"}
      },
      "required": ["prompt_tokens", "completion_tokens", "total_tokens", "estimated_cost_usd"]
    },
    "error": {
      "type": "string",
      "description": "Error message if turn execution encountered an exception."
    }
  },
  "required": [
    "run_id",
    "workspace_id",
    "conversation_id",
    "timestamp",
    "status",
    "total_latency_ms",
    "intent_classification",
    "nodes_executed",
    "tool_calls",
    "token_usage"
  ],
  "additionalProperties": false
}
```

### Example trace record payload

```json
{
  "run_id": "d1e2f3a4-b5c6-7890-1234-567890abcdef",
  "workspace_id": "iron-viet-fitness",
  "conversation_id": "conv-khach-hang-001",
  "timestamp": "2026-10-28T10:00:00.000000+00:00",
  "status": "success",
  "total_latency_ms": 540.5,
  "input_message": "Kiểm tra đơn hàng DH-1002",
  "intent_classification": {
    "primary_intent": "order_lookup",
    "confidence": 0.97,
    "route": "lookup",
    "entities": {"order_code": "DH-1002"}
  },
  "nodes_executed": [
    {"node": "classify_intent", "latency_ms": 185.3, "status": "success"},
    {"node": "execute_tools", "latency_ms": 220.1, "status": "success"}
  ],
  "tool_calls": [
    {
      "tool_name": "get_order",
      "arguments": {"order_code": "DH-1002"},
      "output": {"status": "DELIVERED"},
      "latency_ms": 218.4,
      "status": "success"
    }
  ],
  "token_usage": {
    "prompt_tokens": 360,
    "completion_tokens": 95,
    "total_tokens": 455,
    "estimated_cost_usd": 0.000111
  }
}
```
