import uuid
from typing import Any

from langchain_core.runnables import RunnableConfig

from observability.tracer import (
    HelpdeskTraceCallbackHandler,
    create_langsmith_tracer,
)


def create_traced_config(
    workspace_id: str,
    conversation_id: str,
    run_id: str | None = None,
    user_id: str | None = None,
    base_dir: str | None = None,
    extra_callbacks: list[Any] | None = None,
    extra_metadata: dict[str, Any] | None = None,
) -> RunnableConfig:
    """
    Construct a standardized RunnableConfig for LangGraph .invoke() or .stream().

    Enables:
    - Unique run_id (UUIDv4) linked to conversation_id and workspace_id.
    - Local JSONL Trace logging partitioned by workspace_id.
    - LangSmith Cloud Tracing with client-side PII masking (if configured).
    """
    resolved_run_id = run_id or str(uuid.uuid4())
    resolved_ws = workspace_id or "default"
    resolved_conv = conversation_id or "default"

    # Local JSONL Tracing Callback Handler (Always enabled)
    local_handler = HelpdeskTraceCallbackHandler(
        workspace_id=resolved_ws,
        conversation_id=resolved_conv,
        run_id=resolved_run_id,
        base_dir=base_dir,
    )

    callbacks: list[Any] = [local_handler]

    # Optional LangSmith Tracer (Dual-Tracing)
    langsmith_tracer = create_langsmith_tracer(workspace_id=resolved_ws)
    if langsmith_tracer:
        callbacks.append(langsmith_tracer)

    if extra_callbacks:
        callbacks.extend(extra_callbacks)

    # Standard LangGraph metadata & configuration
    metadata: dict[str, Any] = {
        "workspace_id": resolved_ws,
        "conversation_id": resolved_conv,
        "run_id": resolved_run_id,
    }
    if user_id:
        metadata["user_id"] = user_id
    if extra_metadata:
        metadata.update(extra_metadata)

    config: RunnableConfig = {
        "run_id": uuid.UUID(resolved_run_id),
        "configurable": {
            "thread_id": resolved_conv,
            "workspace_id": resolved_ws,
        },
        "metadata": metadata,
        "tags": [f"ws:{resolved_ws}", f"conv:{resolved_conv}"],
        "callbacks": callbacks,
    }

    return config
