"""Centralized Langfuse SDK v3 client lifecycle, callback factory, and shutdown flush.

Maintains a single process-wide ``Langfuse`` client instance configured with
``mask=make_external_trace_masker()`` (routed through ``security.hook.mask_for_trace``)
so background OpenTelemetry batch workers are not leaked per request and raw PII/secrets
never leave the backend.

All public helpers fail open: missing credentials, disabled flags, unreachable
Langfuse hosts, or SDK exceptions never fail a chat turn or block FastAPI startup.
"""

from __future__ import annotations

import logging
import threading
from typing import Any

from core.config import AgentConfig, load_agent_config
from observability.tracer import make_external_trace_masker

logger = logging.getLogger(__name__)

_lock = threading.Lock()
_client: Any | None = None
_client_public_key: str | None = None


def _resolve_config(config: AgentConfig | None = None) -> AgentConfig | None:
    if config is not None:
        return config
    try:
        return load_agent_config()
    except Exception as exc:  # noqa: BLE001 - telemetry config errors must never break requests
        logger.warning("Failed to load agent config for Langfuse: %s", type(exc).__name__)
        return None


def is_langfuse_configured(config: AgentConfig | None = None) -> bool:
    """Return True when Langfuse tracing is explicitly enabled with public and secret keys."""
    cfg = _resolve_config(config)
    if cfg is None:
        return False
    return bool(
        cfg.langfuse_enabled
        and cfg.langfuse_public_key
        and cfg.langfuse_public_key.strip()
        and cfg.langfuse_secret_key
        and cfg.langfuse_secret_key.strip()
    )


def get_langfuse_client(config: AgentConfig | None = None) -> Any | None:
    """Return the process-wide singleton ``Langfuse`` client, or ``None`` if disabled/unavailable."""
    global _client, _client_public_key

    cfg = _resolve_config(config)
    if cfg is None or not is_langfuse_configured(cfg):
        return None

    with _lock:
        if _client is not None:
            return _client

        try:
            from langfuse import Langfuse

            public_key = (cfg.langfuse_public_key or "").strip()
            secret_key = (cfg.langfuse_secret_key or "").strip()
            host = cfg.langfuse_host.strip()

            client = Langfuse(
                public_key=public_key,
                secret_key=secret_key,
                host=host,
                mask=make_external_trace_masker(),
            )
            _client = client
            _client_public_key = public_key
            return _client
        except Exception as exc:  # noqa: BLE001 - fail open on telemetry initialization errors
            logger.warning(
                "Langfuse client initialization failed; falling back to local tracing only: %s",
                type(exc).__name__,
            )
            return None


def create_langfuse_handler(
    config: AgentConfig | None = None,
    trace_id: str | None = None,
) -> Any | None:
    """Create a Langfuse SDK v3 LangChain ``CallbackHandler`` backed by the singleton client.

    Returns ``None`` silently when Langfuse is disabled or unconfigured, and fails open on errors.
    """
    cfg = _resolve_config(config)
    client = get_langfuse_client(config=cfg)
    if client is None or cfg is None:
        return None

    try:
        from langfuse.langchain import CallbackHandler

        public_key = (cfg.langfuse_public_key or "").strip() or _client_public_key
        normalized_trace_id = trace_id.strip() if isinstance(trace_id, str) and trace_id.strip() else None
        if normalized_trace_id is not None:
            return CallbackHandler(
                public_key=public_key,
                update_trace=True,
                trace_context={"trace_id": normalized_trace_id},
            )
        return CallbackHandler(public_key=public_key, update_trace=True)
    except Exception as exc:  # noqa: BLE001 - fail open on callback handler creation errors
        logger.warning(
            "Langfuse CallbackHandler creation failed; continuing without Langfuse callback: %s",
            type(exc).__name__,
        )
        return None


def verify_langfuse_auth(config: AgentConfig | None = None) -> bool:
    """Run an optional non-blocking Langfuse auth check during application startup.

    Never raises: returns ``False`` silently when disabled, or logs a warning if verification fails.
    """
    client = get_langfuse_client(config=config)
    if client is None:
        return False

    try:
        auth_check = getattr(client, "auth_check", None)
        if not callable(auth_check):
            return False
        ok = bool(auth_check())
        if ok:
            logger.info("Langfuse authentication verified successfully")
        else:
            logger.warning("Langfuse auth_check returned False; traces may not be exported")
        return ok
    except Exception as exc:  # noqa: BLE001 - startup must never fail on telemetry check
        logger.warning("Langfuse startup auth_check failed (continuing fail-open): %s", type(exc).__name__)
        return False


def flush_and_shutdown() -> None:
    """Flush pending Langfuse batches and shut down background workers cleanly."""
    global _client, _client_public_key

    with _lock:
        client = _client
        _client = None
        _client_public_key = None

    if client is None:
        return

    try:
        flush_fn = getattr(client, "flush", None)
        if callable(flush_fn):
            flush_fn()
    except Exception as exc:  # noqa: BLE001 - shutdown must not raise on telemetry flush errors
        logger.warning("Langfuse flush failed during shutdown: %s", type(exc).__name__)

    try:
        shutdown_fn = getattr(client, "shutdown", None)
        if callable(shutdown_fn):
            shutdown_fn()
    except Exception as exc:  # noqa: BLE001 - shutdown must not raise on telemetry shutdown errors
        logger.warning("Langfuse shutdown failed during shutdown: %s", type(exc).__name__)


def reset_langfuse_client() -> None:
    """Reset the cached Langfuse singleton (intended for unit tests)."""
    flush_and_shutdown()
