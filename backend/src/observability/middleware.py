import inspect
import logging
import uuid
from collections.abc import Callable, Mapping
from typing import Any

from langchain_core.runnables import RunnableConfig

from observability.langfuse_client import create_langfuse_handler, record_langfuse_error
from observability.tracer import HelpdeskTraceCallbackHandler, sanitize_trace_payload

logger = logging.getLogger(__name__)


def _to_run_uuid(run_id: str) -> uuid.UUID:
    """Convert any string run_id to a deterministic UUID for LangChain RunnableConfig."""
    try:
        return uuid.UUID(run_id)
    except ValueError:
        return uuid.uuid5(uuid.NAMESPACE_URL, f"bizcare:{run_id}")


def run_id_to_langfuse_trace_id(run_id: str) -> str:
    """Convert any string run_id to a deterministic 32-character hex Langfuse trace ID."""
    return _to_run_uuid(run_id).hex


def extract_callbacks(config: Mapping[str, Any] | Any | None) -> list[Any]:
    """Return a flat list of callback handlers from a RunnableConfig, CallbackManager, or list."""
    if config is None:
        return []
    raw = config.get("callbacks") if isinstance(config, Mapping) else config
    if raw is None:
        return []
    if isinstance(raw, list | tuple):
        return list(raw)
    handlers = getattr(raw, "handlers", None)
    if isinstance(handlers, list | tuple):
        return list(handlers)
    return [raw]


def get_trace_handler(config: Mapping[str, Any] | Any | None) -> HelpdeskTraceCallbackHandler | None:
    """Find the active HelpdeskTraceCallbackHandler in a RunnableConfig or callback collection."""
    if isinstance(config, HelpdeskTraceCallbackHandler):
        return config
    for cb in extract_callbacks(config):
        if isinstance(cb, HelpdeskTraceCallbackHandler):
            return cb
    return None


def propagate_config(
    config: RunnableConfig | Mapping[str, Any] | None,
    *,
    configurable: dict[str, Any] | None = None,
) -> RunnableConfig | None:
    """Create a child RunnableConfig carrying callbacks, tags, and metadata without colliding on run_id/thread_id."""
    if config is None:
        return None
    child: RunnableConfig = {}
    if config.get("callbacks") is not None:
        child["callbacks"] = config["callbacks"]
    if config.get("tags") is not None:
        child["tags"] = list(config["tags"])
    if config.get("metadata") is not None:
        child["metadata"] = dict(config["metadata"])
    if configurable is not None:
        child["configurable"] = dict(configurable)
    return child


def supports_kwarg(fn: Callable[..., Any], kwarg_name: str, *, allow_var_keyword: bool = False) -> bool:
    """Return True if `fn` explicitly accepts `kwarg_name` as a keyword argument."""
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return False
    for param in sig.parameters.values():
        if allow_var_keyword and param.kind == inspect.Parameter.VAR_KEYWORD:
            return True
        if param.name == kwarg_name and param.kind in (
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
            inspect.Parameter.KEYWORD_ONLY,
        ):
            return True
    return False


def create_traced_config(
    workspace_id: str,
    conversation_id: str,
    run_id: str | None = None,
    user_id: str | None = None,
    base_dir: str | None = None,
    extra_callbacks: list[Any] | None = None,
    extra_metadata: dict[str, Any] | None = None,
    thread_id: str | None = None,
    phase: str = "turn",
) -> RunnableConfig:
    """
    Construct a standardized RunnableConfig for LangGraph .invoke() or .stream().

    Enables:
    - Deterministic run UUID linked to conversation_id, workspace_id, and raw run_id.
    - Local JSONL Trace logging partitioned by workspace_id.
    - Langfuse SDK v3 tracing with client-side PII masking (when LANGFUSE_ENABLED=true).
    """
    resolved_run_id = run_id or str(uuid.uuid4())
    run_uuid = _to_run_uuid(resolved_run_id)
    langfuse_trace_id = run_uuid.hex
    resolved_ws = workspace_id or "default"
    resolved_conv = conversation_id or "default"
    resolved_thread = thread_id or resolved_conv

    # Local JSONL Tracing Callback Handler (Always enabled)
    local_handler = HelpdeskTraceCallbackHandler(
        workspace_id=resolved_ws,
        conversation_id=resolved_conv,
        run_id=resolved_run_id,
        base_dir=base_dir,
        phase=phase,
    )

    callbacks: list[Any] = [local_handler]

    # Native Langfuse SDK v3 CallbackHandler (Dual-Tracing) — must remain offline-safe
    try:
        langfuse_handler = create_langfuse_handler(
            trace_id=langfuse_trace_id,
            update_trace=phase != "review_resume",
        )
    except Exception as exc:  # external tracer errors must never break local execution
        if record_langfuse_error(
            "traced_config_handler",
            exc,
            message=(
                "Langfuse callback handler creation failed in create_traced_config; continuing with local tracing only"
            ),
        ):
            logger.warning(
                "Failed to attach Langfuse callback handler for workspace_id=%s run_id=%s: %s",
                resolved_ws,
                resolved_run_id,
                type(exc).__name__,
                exc_info=True,
            )
        langfuse_handler = None
    if langfuse_handler is not None:
        callbacks.append(langfuse_handler)

    if extra_callbacks:
        callbacks.extend(extra_callbacks)

    tags = [f"ws:{resolved_ws}", f"conv:{resolved_conv}"]

    # Standard LangGraph metadata & Langfuse SDK v3 trace attributes
    metadata: dict[str, Any] = {
        "workspace_id": resolved_ws,
        "conversation_id": resolved_conv,
        "run_id": resolved_run_id,
        "langfuse_trace_id": langfuse_trace_id,
        "langfuse_session_id": resolved_conv,
        "langfuse_tags": list(tags),
    }
    if user_id:
        masked_user_id = sanitize_trace_payload(user_id, workspace_id=resolved_ws)
        metadata["user_id"] = masked_user_id
        metadata["langfuse_user_id"] = masked_user_id
    if extra_metadata:
        metadata.update(extra_metadata)
        for user_key in ("user_id", "langfuse_user_id"):
            if user_key in extra_metadata and metadata.get(user_key):
                metadata[user_key] = sanitize_trace_payload(metadata[user_key], workspace_id=resolved_ws)

    config: RunnableConfig = {
        "run_id": run_uuid,
        "configurable": {
            "thread_id": resolved_thread,
            "workspace_id": resolved_ws,
        },
        "metadata": metadata,
        "tags": tags,
        "callbacks": callbacks,
    }

    return config
