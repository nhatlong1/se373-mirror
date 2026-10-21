from typing import Any, Dict, List, Optional
import uuid

from langchain_core.runnables import RunnableConfig

from src.observability.tracer import (
    HelpdeskTraceCallbackHandler,
    create_langsmith_tracer,
)


def create_traced_config(
    workspace_id: str,
    conversation_id: str,
    run_id: Optional[str] = None,
    user_id: Optional[str] = None,
    base_dir: Optional[str] = None,
    extra_callbacks: Optional[List[Any]] = None,
    extra_metadata: Optional[Dict[str, Any]] = None,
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

    callbacks: List[Any] = [local_handler]

    # Optional LangSmith Tracer (Dual-Tracing)
    langsmith_tracer = create_langsmith_tracer()
    if langsmith_tracer:
        callbacks.append(langsmith_tracer)

    if extra_callbacks:
        callbacks.extend(extra_callbacks)

    # Standard LangGraph metadata & configuration
    metadata: Dict[str, Any] = {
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
