"""Centralized Langfuse SDK v3 client lifecycle, callback factory, and shutdown flush.

Maintains a single process-wide ``Langfuse`` client instance configured with
``mask=make_external_trace_masker()`` (routed through ``security.hook.mask_for_trace``)
so background OpenTelemetry batch workers are not leaked per request and raw PII/secrets
never leave the backend.

All public helpers fail open: missing credentials, disabled flags, unreachable
Langfuse hosts, or SDK exceptions never fail a chat turn or block FastAPI startup.
"""

from __future__ import annotations

import asyncio
import contextvars
import logging
import threading
import time
from collections import deque
from collections.abc import Callable, Generator, Mapping
from contextlib import contextmanager
from typing import Any, Literal

from core.config import AgentConfig, load_agent_config
from core.logging import langfuse_trace_id_var
from observability.tracer import make_external_trace_masker

logger = logging.getLogger(__name__)

ObservationType = Literal[
    "span",
    "generation",
    "embedding",
    "agent",
    "tool",
    "chain",
    "retriever",
    "evaluator",
    "guardrail",
]

DEFAULT_WARNING_COOLDOWN_SECONDS: float = 60.0
DEFAULT_ERROR_WINDOW_SECONDS: float = 300.0
DEFAULT_RECOVERY_SUCCESS_STREAK: int = 3
DEFAULT_RECOVERY_INITIAL_BACKOFF_SECONDS: float = 5.0
DEFAULT_RECOVERY_MAX_BACKOFF_SECONDS: float = 60.0
DEFAULT_RECOVERY_AUTH_TIMEOUT_SECONDS: float = 3.0
MAX_RECENT_ERROR_TIMESTAMPS: int = 1000

_lock = threading.Lock()
_client: Any | None = None
_client_public_key: str | None = None
_shutting_down: bool = False

_status_lock = threading.Lock()
_auth_verified: bool | None = None
_error_count: int = 0
_last_error: str | None = None
_last_warn_monotonic: dict[str, float] = {}
_warning_cooldown_seconds: float = DEFAULT_WARNING_COOLDOWN_SECONDS
_error_window_seconds: float = DEFAULT_ERROR_WINDOW_SECONDS
_recovery_success_streak: int = DEFAULT_RECOVERY_SUCCESS_STREAK
_recent_error_timestamps: deque[float] = deque(maxlen=MAX_RECENT_ERROR_TIMESTAMPS)
_consecutive_error_count: int = 0
_consecutive_success_count: int = 0
_degraded: bool = False
_auth_generation: int = 0
_auth_completed_generation: int | None = None
_startup_auth_timed_out_generation: int | None = None
_startup_auth_error_timestamp: float | None = None


def _prune_recent_errors_locked(now: float) -> None:
    """Drop error timestamps outside the sliding window and clear degradation if none remain.

    Must be called while holding ``_status_lock``.
    """
    global _consecutive_error_count, _degraded
    while _recent_error_timestamps and (now - _recent_error_timestamps[0]) >= _error_window_seconds:
        _recent_error_timestamps.popleft()
    if _degraded and not _recent_error_timestamps:
        _degraded = False
        _consecutive_error_count = 0


def set_langfuse_warning_cooldown(seconds: float) -> None:
    """Configure the minimum cooldown window (in seconds) between WARNING logs per error category."""
    global _warning_cooldown_seconds
    with _status_lock:
        _warning_cooldown_seconds = max(0.0, float(seconds))


def set_langfuse_health_policy(
    *,
    error_window_seconds: float | None = None,
    recovery_success_streak: int | None = None,
) -> None:
    """Configure the sliding error window duration and consecutive healthy-operation recovery streak."""
    global _error_window_seconds, _recovery_success_streak
    with _status_lock:
        if error_window_seconds is not None:
            _error_window_seconds = max(0.0, float(error_window_seconds))
        if recovery_success_streak is not None:
            _recovery_success_streak = max(1, int(recovery_success_streak))


def set_langfuse_auth_verified(verified: bool | None) -> None:
    """Store the startup ``verify_langfuse_auth()`` result in the in-memory telemetry status tracker."""
    global _auth_verified
    with _status_lock:
        _auth_verified = verified


def begin_langfuse_auth_check() -> int:
    """Start a new serialized startup auth verification attempt and return its generation token."""
    global _auth_generation, _auth_completed_generation
    global _startup_auth_timed_out_generation, _startup_auth_error_timestamp
    with _status_lock:
        _auth_generation += 1
        _auth_completed_generation = None
        _startup_auth_timed_out_generation = None
        _startup_auth_error_timestamp = None
        return _auth_generation


def complete_langfuse_auth_check(verified: bool, *, generation: int | None = None) -> bool:
    """Atomically record a network-backed auth verification result for ``generation``.

    Ignores stale workers from superseded generations. When a verified network auth check succeeds
    (``verified=True``), atomically sets ``_auth_verified=True`` and clears active degradation so
    readiness recovers cleanly after transient startup or runtime outages.
    Returns ``True`` when the update was applied and ``False`` if ignored as stale.
    """
    global _auth_verified, _auth_completed_generation
    global _startup_auth_timed_out_generation, _startup_auth_error_timestamp
    global _consecutive_error_count, _consecutive_success_count, _degraded

    now = time.monotonic()
    with _status_lock:
        if generation is not None and generation != _auth_generation:
            return False
        _auth_verified = verified
        if generation is not None:
            _auth_completed_generation = generation
        if verified:
            _startup_auth_timed_out_generation = None
            _startup_auth_error_timestamp = None
            _recent_error_timestamps.clear()
            _degraded = False
            _consecutive_error_count = 0
            _consecutive_success_count = 0
        else:
            _prune_recent_errors_locked(now)
        return True


def record_langfuse_startup_auth_failure(
    exc: BaseException,
    *,
    generation: int | None = None,
    message: str = "Langfuse startup verification skipped",
) -> bool:
    """Atomically record a startup auth timeout/failure for ``generation`` with one sanitized warning.

    If the worker thread for ``generation`` already finished with ``auth_verified=True`` before this
    handler acquired ``_status_lock``, the failure is ignored so readiness never enters a
    contradictory state. Returns ``True`` when the sanitized WARNING log was emitted.
    """
    global _auth_verified, _error_count, _last_error
    global _consecutive_error_count, _consecutive_success_count, _degraded
    global _startup_auth_timed_out_generation, _startup_auth_error_timestamp

    category = "startup_auth_check"
    error_type = type(exc).__name__
    summary = f"{category}: {error_type}"
    now = time.monotonic()

    should_warn = False
    with _status_lock:
        if generation is not None and generation != _auth_generation:
            return False
        if generation is not None and _auth_completed_generation == generation and _auth_verified is True:
            return False

        _prune_recent_errors_locked(now)
        _error_count += 1
        _last_error = summary
        _recent_error_timestamps.append(now)
        _consecutive_error_count += 1
        _consecutive_success_count = 0
        _degraded = True
        _auth_verified = False

        if isinstance(exc, TimeoutError) and generation is not None:
            _startup_auth_timed_out_generation = generation
            _startup_auth_error_timestamp = now

        total_errors = _error_count
        last_warned = _last_warn_monotonic.get(category)
        if last_warned is None or (now - last_warned) >= _warning_cooldown_seconds:
            _last_warn_monotonic[category] = now
            should_warn = True

    if should_warn:
        logger.warning(
            "%s (category=%s, error=%s, total_errors=%d)",
            message,
            category,
            error_type,
            total_errors,
        )
    logger.debug("%s (category=%s)", message, category, exc_info=exc)
    return should_warn


def record_langfuse_success() -> None:
    """Record an explicit verified Langfuse export/network success and clear degradation after a healthy streak."""
    global _consecutive_error_count, _consecutive_success_count, _degraded

    now = time.monotonic()
    with _status_lock:
        _prune_recent_errors_locked(now)
        _consecutive_error_count = 0
        _consecutive_success_count += 1
        if _degraded and _consecutive_success_count >= _recovery_success_streak:
            _degraded = False
            _recent_error_timestamps.clear()


def needs_langfuse_recovery(config: AgentConfig | None = None) -> bool:
    """Return True when Langfuse is enabled and either auth is unverified or telemetry is degraded."""
    if not is_langfuse_configured(config):
        return False
    now = time.monotonic()
    with _status_lock:
        _prune_recent_errors_locked(now)
        return _auth_verified is False or _degraded


async def run_langfuse_recovery_loop(
    *,
    stop_event: asyncio.Event,
    initial_backoff_seconds: float = DEFAULT_RECOVERY_INITIAL_BACKOFF_SECONDS,
    max_backoff_seconds: float = DEFAULT_RECOVERY_MAX_BACKOFF_SECONDS,
    poll_interval_seconds: float | None = None,
    auth_timeout_seconds: float = DEFAULT_RECOVERY_AUTH_TIMEOUT_SECONDS,
    verify_fn: Callable[..., bool] | None = None,
) -> None:
    """Periodically re-verify Langfuse authentication with exponential backoff while degraded or unverified.

    Designed to run as a FastAPI lifespan background task and exit promptly when ``stop_event`` is set.
    """
    base_backoff = max(0.01, float(initial_backoff_seconds))
    max_backoff = max(base_backoff, float(max_backoff_seconds))
    idle_poll = max(0.01, float(poll_interval_seconds if poll_interval_seconds is not None else base_backoff))
    timeout = max(0.05, float(auth_timeout_seconds))
    current_backoff = base_backoff

    while not stop_event.is_set():
        if not needs_langfuse_recovery():
            current_backoff = base_backoff
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=idle_poll)
                break
            except TimeoutError:
                continue

        try:
            await asyncio.wait_for(stop_event.wait(), timeout=current_backoff)
            break
        except TimeoutError:  # logging-guardrail: ignore[silent-except]: expected backoff sleep wakeup
            pass

        if stop_event.is_set() or not needs_langfuse_recovery():
            continue

        generation = begin_langfuse_auth_check()
        target_fn = verify_fn or verify_langfuse_auth
        try:
            if target_fn is verify_langfuse_auth:
                auth_coro = asyncio.to_thread(target_fn, auth_generation=generation)
            else:
                auth_coro = asyncio.to_thread(target_fn)
            ok = bool(await asyncio.wait_for(auth_coro, timeout=timeout))
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - recovery loop must never crash the application
            # logging-guardrail: ignore[broad-except]: delegated to record_langfuse_error
            applied = complete_langfuse_auth_check(False, generation=generation)
            if applied:
                record_langfuse_error(
                    "auth_recovery",
                    exc,
                    message="Langfuse background auth recovery check failed",
                )
            ok = False
        else:
            complete_langfuse_auth_check(ok, generation=generation)

        if ok:
            logger.info("Langfuse telemetry recovered via background auth verification")
            current_backoff = base_backoff
        else:
            current_backoff = min(max_backoff, current_backoff * 2.0)


def record_langfuse_error(
    category: str,
    exc: BaseException,
    *,
    message: str,
    cooldown_seconds: float | None = None,
) -> bool:
    """Record a runtime Langfuse error and emit a rate-limited WARNING plus DEBUG stack trace.

    Only records ``category`` and ``type(exc).__name__`` in the status tracker and WARNING log so
    secret keys, raw PII, and internal stack traces never leak into readiness responses or INFO logs.
    Returns ``True`` when the rate-limited WARNING window fired for ``category``.
    """
    global _error_count, _last_error, _consecutive_error_count, _consecutive_success_count, _degraded

    error_type = type(exc).__name__
    summary = f"{category}: {error_type}"
    now = time.monotonic()

    should_warn = False
    with _status_lock:
        _prune_recent_errors_locked(now)
        _error_count += 1
        _last_error = summary
        _recent_error_timestamps.append(now)
        _consecutive_error_count += 1
        _consecutive_success_count = 0
        _degraded = True
        total_errors = _error_count
        cooldown = _warning_cooldown_seconds if cooldown_seconds is None else max(0.0, float(cooldown_seconds))
        last_warned = _last_warn_monotonic.get(category)
        if last_warned is None or (now - last_warned) >= cooldown:
            _last_warn_monotonic[category] = now
            should_warn = True

    if should_warn:
        logger.warning(
            "%s (category=%s, error=%s, total_errors=%d)",
            message,
            category,
            error_type,
            total_errors,
        )
    logger.debug("%s (category=%s)", message, category, exc_info=exc)
    return should_warn


def reset_langfuse_status() -> None:
    """Reset in-memory telemetry status counters and warning cooldown state (intended for unit tests)."""
    global _auth_verified, _error_count, _last_error, _warning_cooldown_seconds
    global _error_window_seconds, _recovery_success_streak
    global _consecutive_error_count, _consecutive_success_count, _degraded
    global _auth_generation, _auth_completed_generation
    global _startup_auth_timed_out_generation, _startup_auth_error_timestamp
    with _status_lock:
        _auth_verified = None
        _error_count = 0
        _last_error = None
        _last_warn_monotonic.clear()
        _warning_cooldown_seconds = DEFAULT_WARNING_COOLDOWN_SECONDS
        _error_window_seconds = DEFAULT_ERROR_WINDOW_SECONDS
        _recovery_success_streak = DEFAULT_RECOVERY_SUCCESS_STREAK
        _recent_error_timestamps.clear()
        _consecutive_error_count = 0
        _consecutive_success_count = 0
        _degraded = False
        _auth_generation += 1
        _auth_completed_generation = None
        _startup_auth_timed_out_generation = None
        _startup_auth_error_timestamp = None


def get_langfuse_status(config: AgentConfig | None = None) -> dict[str, Any]:
    """Return a sanitized snapshot of Langfuse configuration, startup auth, and runtime error state."""
    enabled = is_langfuse_configured(config)
    now = time.monotonic()
    with _status_lock:
        _prune_recent_errors_locked(now)
        return {
            "enabled": enabled,
            "auth_verified": _auth_verified,
            "error_count": _error_count,
            "last_error": _last_error,
            "degraded": _degraded,
        }


def _resolve_config(config: AgentConfig | None = None) -> AgentConfig | None:
    if config is not None:
        return config
    try:
        return load_agent_config()
    except Exception as exc:  # noqa: BLE001 - telemetry config errors must never break requests
        # logging-guardrail: ignore[broad-except]: delegated to record_langfuse_error
        record_langfuse_error(
            "config_load",
            exc,
            message="Failed to load agent config for Langfuse",
        )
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

    with _lock:
        if _shutting_down:
            return None

    cfg = _resolve_config(config)
    if cfg is None or not is_langfuse_configured(cfg):
        return None

    with _lock:
        if _shutting_down:
            return None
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
            # logging-guardrail: ignore[broad-except]: delegated to record_langfuse_error
            record_langfuse_error(
                "client_init",
                exc,
                message="Langfuse client initialization failed; falling back to local tracing only",
            )
            return None


def create_langfuse_handler(
    config: AgentConfig | None = None,
    trace_id: str | None = None,
    *,
    update_trace: bool = True,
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
            handler = CallbackHandler(
                public_key=public_key,
                update_trace=update_trace,
                trace_context={"trace_id": normalized_trace_id},
            )
        else:
            handler = CallbackHandler(public_key=public_key, update_trace=update_trace)
        return handler
    except Exception as exc:  # noqa: BLE001 - fail open on callback handler creation errors
        # logging-guardrail: ignore[broad-except]: delegated to record_langfuse_error
        record_langfuse_error(
            "callback_handler_init",
            exc,
            message="Langfuse CallbackHandler creation failed; continuing without Langfuse callback",
        )
        return None


def verify_langfuse_auth(
    config: AgentConfig | None = None,
    *,
    auth_generation: int | None = None,
) -> bool:
    """Run an optional non-blocking Langfuse auth check during application startup.

    Never raises: returns ``False`` silently when disabled, or logs a warning if verification fails.
    """
    if auth_generation is None:
        with _status_lock:
            generation = _auth_generation
    else:
        generation = auth_generation

    client = get_langfuse_client(config=config)
    if client is None:
        complete_langfuse_auth_check(False, generation=generation)
        return False

    try:
        auth_check = getattr(client, "auth_check", None)
        if not callable(auth_check):
            complete_langfuse_auth_check(False, generation=generation)
            return False
        ok = bool(auth_check())
        complete_langfuse_auth_check(ok, generation=generation)
        if ok:
            logger.info("Langfuse authentication verified successfully")
        else:
            logger.warning("Langfuse auth_check returned False; traces may not be exported")
        return ok
    except Exception as exc:  # noqa: BLE001 - startup must never fail on telemetry check
        # logging-guardrail: ignore[broad-except]: delegated to record_langfuse_error
        applied = complete_langfuse_auth_check(False, generation=generation)
        if applied:
            record_langfuse_error(
                "auth_check",
                exc,
                message="Langfuse startup auth_check failed (continuing fail-open)",
            )
        return False


def flush_and_shutdown() -> None:
    """Flush pending Langfuse batches, shut down background workers cleanly, and prevent re-init."""
    global _client, _client_public_key, _shutting_down

    with _lock:
        _shutting_down = True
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
        # logging-guardrail: ignore[broad-except]: delegated to record_langfuse_error
        record_langfuse_error(
            "shutdown_flush",
            exc,
            message="Langfuse flush failed during shutdown",
        )

    try:
        shutdown_fn = getattr(client, "shutdown", None)
        if callable(shutdown_fn):
            shutdown_fn()
    except Exception as exc:  # noqa: BLE001 - shutdown must not raise on telemetry shutdown errors
        # logging-guardrail: ignore[broad-except]: delegated to record_langfuse_error
        record_langfuse_error(
            "shutdown_close",
            exc,
            message="Langfuse shutdown failed during shutdown",
        )


def reset_langfuse_client() -> None:
    """Reset the cached Langfuse singleton, shutdown guard, and telemetry status (intended for unit tests)."""
    global _shutting_down

    flush_and_shutdown()
    with _lock:
        _shutting_down = False
    reset_langfuse_status()


def has_active_langfuse_trace(client: Any | None = None) -> bool:
    """Return True when an active Langfuse/OpenTelemetry trace exists in the current context."""
    lf = client if client is not None else get_langfuse_client()
    if lf is None:
        return False
    try:
        getter = getattr(lf, "get_current_trace_id", None)
        if not callable(getter):
            return False
        trace_id = getter()
        return isinstance(trace_id, str) and bool(trace_id.strip())
    except Exception as exc:  # noqa: BLE001 - fail open on telemetry inspection errors
        # logging-guardrail: ignore[broad-except]: delegated to record_langfuse_error
        record_langfuse_error(
            "active_trace_check",
            exc,
            message="Failed to inspect active Langfuse trace",
        )
        return False


def _iter_callback_objects(trace_callback: Any) -> list[Any]:
    """Extract callback objects from a RunnableConfig, CallbackManager, list, or single handler."""
    if trace_callback is None:
        return []
    raw = trace_callback.get("callbacks") if isinstance(trace_callback, Mapping) else trace_callback
    if raw is None:
        return []
    if isinstance(raw, list | tuple):
        return list(raw)
    handlers = getattr(raw, "handlers", None)
    if isinstance(handlers, list | tuple):
        return list(handlers)
    return [raw]


def _extract_trace_context_from_callback(trace_callback: Any) -> dict[str, Any] | None:
    """Extract a fallback Langfuse TraceContext from a Langfuse CallbackHandler or RunnableConfig if available."""
    for cb in _iter_callback_objects(trace_callback):
        last_trace_id = getattr(cb, "last_trace_id", None)
        if isinstance(last_trace_id, str) and last_trace_id.strip():
            return {"trace_id": last_trace_id.strip()}
        trace_context = getattr(cb, "trace_context", None)
        if isinstance(trace_context, Mapping):
            ctx_trace_id = trace_context.get("trace_id")
            if isinstance(ctx_trace_id, str) and ctx_trace_id.strip():
                return {"trace_id": ctx_trace_id.strip()}
    if isinstance(trace_callback, Mapping):
        metadata = trace_callback.get("metadata")
        if isinstance(metadata, Mapping):
            meta_trace_id = metadata.get("langfuse_trace_id")
            if isinstance(meta_trace_id, str) and meta_trace_id.strip():
                return {"trace_id": meta_trace_id.strip()}
    return None


def _mask_payload(payload: Any) -> Any:
    """Mask observation and trace payloads through the central PII security hook."""
    return make_external_trace_masker()(payload)


def _client_has_central_mask_hook(client: Any | None) -> bool:
    """Return True when ``client`` has the central BizCare trace masker registered on ``_mask``."""
    if client is None:
        return False
    mask_fn = getattr(client, "_mask", None)
    return callable(mask_fn) and getattr(mask_fn, "_is_external_trace_masker", False) is True


def _observation_has_central_mask_hook(observation: Any | None) -> bool:
    """Return True when ``observation`` belongs to a Langfuse client with the central mask hook."""
    if observation is None:
        return False
    return _client_has_central_mask_hook(getattr(observation, "_langfuse_client", None))


_active_obs_level_trackers_var: contextvars.ContextVar[tuple[tuple[int, list[bool]], ...]] = contextvars.ContextVar(
    "langfuse_active_obs_level_trackers",
    default=(),
)


def _mark_observation_level_recorded(observation: Any) -> None:
    """Record that an explicit level was already written to an active observation."""
    obs_id = id(observation)
    for tracked_id, flag in reversed(_active_obs_level_trackers_var.get()):
        if tracked_id == obs_id:
            flag[0] = True
            return


def update_langfuse_observation(
    observation: Any | None,
    *,
    output: Any = None,
    metadata: dict[str, Any] | None = None,
    level: Literal["DEBUG", "DEFAULT", "WARNING", "ERROR"] | None = None,
    status_message: str | None = None,
    model: str | None = None,
    usage_details: dict[str, int] | None = None,
    cost_details: dict[str, float] | None = None,
) -> None:
    """Safely update an active Langfuse SDK v3 observation with PII-masked payloads."""
    if observation is None:
        return
    try:
        update_fn = getattr(observation, "update", None)
        if not callable(update_fn):
            return
        sdk_masks = _observation_has_central_mask_hook(observation)
        kwargs: dict[str, Any] = {}
        if output is not None:
            kwargs["output"] = output if sdk_masks else _mask_payload(output)
        if metadata is not None:
            kwargs["metadata"] = metadata if sdk_masks else _mask_payload(metadata)
        if level is not None:
            kwargs["level"] = level
        if status_message is not None:
            # Langfuse SDK v3 mask hook does not cover status_message; always mask explicitly.
            kwargs["status_message"] = _mask_payload(status_message)
        if model is not None:
            kwargs["model"] = model
        if usage_details is not None:
            kwargs["usage_details"] = usage_details
        if cost_details is not None:
            kwargs["cost_details"] = cost_details
        if not kwargs:
            return
        update_fn(**kwargs)
        if level is not None:
            _mark_observation_level_recorded(observation)
    except Exception as exc:  # noqa: BLE001 - fail open on telemetry update errors
        # logging-guardrail: ignore[broad-except]: delegated to record_langfuse_error
        record_langfuse_error(
            "observation_update",
            exc,
            message="Langfuse observation update failed",
        )


def update_langfuse_trace(
    observation: Any | None,
    *,
    name: str | None = None,
    user_id: str | None = None,
    session_id: str | None = None,
    tags: list[str] | None = None,
    metadata: dict[str, Any] | None = None,
    input: Any = None,
    output: Any = None,
    _input_already_masked: bool = False,
    _metadata_already_masked: bool = False,
) -> None:
    """Safely update trace-level attributes on a Langfuse SDK v3 observation."""
    if observation is None:
        return
    try:
        update_trace_fn = getattr(observation, "update_trace", None)
        if not callable(update_trace_fn):
            return
        sdk_masks = _observation_has_central_mask_hook(observation)
        kwargs: dict[str, Any] = {}
        if name is not None:
            kwargs["name"] = name
        if user_id is not None:
            # Langfuse SDK v3 mask hook does not cover user_id; always mask explicitly.
            kwargs["user_id"] = _mask_payload(user_id)
        if session_id is not None:
            kwargs["session_id"] = session_id
        if tags is not None:
            kwargs["tags"] = list(tags)
        if metadata is not None:
            kwargs["metadata"] = metadata if (sdk_masks or _metadata_already_masked) else _mask_payload(metadata)
        if input is not None:
            kwargs["input"] = input if (sdk_masks or _input_already_masked) else _mask_payload(input)
        if output is not None:
            kwargs["output"] = output if sdk_masks else _mask_payload(output)
        if not kwargs:
            return
        update_trace_fn(**kwargs)
    except Exception as exc:  # noqa: BLE001 - fail open on telemetry trace update errors
        # logging-guardrail: ignore[broad-except]: delegated to record_langfuse_error
        record_langfuse_error(
            "trace_update",
            exc,
            message="Langfuse trace update failed",
        )


def _prepare_observation_start_kwargs(
    client: Any,
    name: str,
    *,
    as_type: ObservationType,
    input: Any,
    metadata: dict[str, Any] | None,
    model: str | None,
    trace_callback: Any,
    active_trace: bool | None = None,
    fallback_ctx: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], bool, Any, Any]:
    """Build masked ``start_*_observation`` kwargs and optional fallback ``trace_context``."""
    sdk_masks = _client_has_central_mask_hook(client)
    prepared_input = input if (input is None or sdk_masks) else _mask_payload(input)
    prepared_metadata = metadata if (metadata is None or sdk_masks) else _mask_payload(metadata)

    start_kwargs: dict[str, Any] = {
        "name": name,
        "as_type": as_type,
    }
    if input is not None:
        start_kwargs["input"] = prepared_input
    if metadata is not None:
        start_kwargs["metadata"] = prepared_metadata
    if model is not None:
        start_kwargs["model"] = model

    if active_trace is None:
        if not has_active_langfuse_trace(client):
            resolved_fallback = _extract_trace_context_from_callback(trace_callback)
            if resolved_fallback is None:
                ambient_trace_id = langfuse_trace_id_var.get()
                if isinstance(ambient_trace_id, str) and ambient_trace_id.strip():
                    resolved_fallback = {"trace_id": ambient_trace_id.strip()}
            if resolved_fallback is not None:
                start_kwargs["trace_context"] = resolved_fallback
    elif not active_trace and fallback_ctx is not None:
        start_kwargs["trace_context"] = fallback_ctx

    return start_kwargs, sdk_masks, prepared_input, prepared_metadata


def _apply_observation_trace_updates(
    observation: Any | None,
    *,
    name: str,
    sdk_masks: bool,
    input: Any,
    metadata: dict[str, Any] | None,
    prepared_input: Any,
    prepared_metadata: Any,
    trace_name: str | None,
    trace_tags: list[str] | None,
    trace_user_id: str | None,
    trace_session_id: str | None,
    trace_metadata: dict[str, Any] | None,
    trace_input: Any,
) -> None:
    """Apply optional trace-level updates fail-open after starting an observation."""
    if observation is None or not any(
        val is not None
        for val in (trace_name, trace_tags, trace_user_id, trace_session_id, trace_metadata, trace_input)
    ):
        return
    try:
        reuse_masked_metadata = not sdk_masks and trace_metadata is not None and trace_metadata is metadata
        reuse_masked_input = not sdk_masks and trace_input is not None and trace_input is input
        update_langfuse_trace(
            observation,
            name=trace_name,
            user_id=trace_user_id,
            session_id=trace_session_id,
            tags=trace_tags,
            metadata=prepared_metadata if reuse_masked_metadata else trace_metadata,
            input=prepared_input if reuse_masked_input else trace_input,
            _input_already_masked=reuse_masked_input,
            _metadata_already_masked=reuse_masked_metadata,
        )
    except Exception as exc:  # noqa: BLE001 - fail open on telemetry trace update errors
        # logging-guardrail: ignore[broad-except]: delegated to record_langfuse_error
        record_langfuse_error(
            "trace_update",
            exc,
            message=f"Failed to update Langfuse trace for observation '{name}'",
        )


@contextmanager
def langfuse_observation(
    name: str,
    *,
    as_type: ObservationType = "span",
    input: Any = None,
    metadata: dict[str, Any] | None = None,
    model: str | None = None,
    trace_callback: Any = None,
    trace_name: str | None = None,
    trace_tags: list[str] | None = None,
    trace_user_id: str | None = None,
    trace_session_id: str | None = None,
    trace_metadata: dict[str, Any] | None = None,
    trace_input: Any = None,
    only_if_no_active_trace: bool = False,
    require_active_trace: bool = False,
    record_exception_as_error: bool = True,
) -> Generator[Any | None, None, None]:
    """Open a fail-open Langfuse SDK v3 observation bound to the current OpenTelemetry context.

    Reuses the process-wide singleton client from ``get_langfuse_client()`` and delegates
    input/metadata masking to the client's central SDK mask hook when registered (falling back
    to single-pass eager masking for custom/test clients without the hook). If Langfuse is
    disabled or raises any error during enter/exit, yields ``None`` (or swallows telemetry exit
    errors) without affecting callers. When ``require_active_trace`` is ``True``, skips opening
    an observation unless an active Langfuse trace or fallback trace ID (from ``trace_callback``
    or ``langfuse_trace_id_var``) exists in context. When ``record_exception_as_error`` is
    ``True`` (default), any unhandled ``Exception`` raised inside the ``with`` block
    automatically marks the observation with ``level="ERROR"`` unless an explicit level was
    already recorded.
    """
    if only_if_no_active_trace and require_active_trace:
        yield None
        return

    client = get_langfuse_client()
    if client is None:
        yield None
        return

    active_trace = has_active_langfuse_trace(client)
    if only_if_no_active_trace and active_trace:
        yield None
        return

    fallback_ctx: dict[str, Any] | None = None
    if not active_trace:
        try:
            fallback_ctx = _extract_trace_context_from_callback(trace_callback)
            if fallback_ctx is None:
                ambient_trace_id = langfuse_trace_id_var.get()
                if isinstance(ambient_trace_id, str) and ambient_trace_id.strip():
                    fallback_ctx = {"trace_id": ambient_trace_id.strip()}
        except Exception as exc:  # noqa: BLE001 - fail open on trace context resolution errors
            # logging-guardrail: ignore[broad-except]: delegated to record_langfuse_error
            record_langfuse_error(
                "trace_context_extract",
                exc,
                message=f"Failed to resolve fallback Langfuse trace context for '{name}'",
            )
            fallback_ctx = None

        if require_active_trace and fallback_ctx is None:
            yield None
            return

    start_fn = getattr(client, "start_as_current_observation", None)
    if not callable(start_fn):
        yield None
        return

    sdk_masks = False
    prepared_input: Any = input
    prepared_metadata: Any = metadata
    cm: Any | None = None
    observation: Any | None = None
    try:
        start_kwargs, sdk_masks, prepared_input, prepared_metadata = _prepare_observation_start_kwargs(
            client,
            name,
            as_type=as_type,
            input=input,
            metadata=metadata,
            model=model,
            trace_callback=trace_callback,
            active_trace=active_trace,
            fallback_ctx=fallback_ctx,
        )
        cm = start_fn(**start_kwargs)
        observation = cm.__enter__()
    except Exception as exc:  # noqa: BLE001 - fail open on telemetry start errors
        # logging-guardrail: ignore[broad-except]: delegated to record_langfuse_error
        record_langfuse_error(
            "observation_start",
            exc,
            message=f"Failed to start Langfuse observation '{name}'",
        )
        cm = None
        observation = None

    level_tracker: list[bool] | None = None
    tracker_token: contextvars.Token[tuple[tuple[int, list[bool]], ...]] | None = None
    exc_info: tuple[Any, Any, Any] = (None, None, None)
    try:
        _apply_observation_trace_updates(
            observation,
            name=name,
            sdk_masks=sdk_masks,
            input=input,
            metadata=metadata,
            prepared_input=prepared_input,
            prepared_metadata=prepared_metadata,
            trace_name=trace_name,
            trace_tags=trace_tags,
            trace_user_id=trace_user_id,
            trace_session_id=trace_session_id,
            trace_metadata=trace_metadata,
            trace_input=trace_input,
        )

        if observation is not None:
            level_tracker = [False]
            active_trackers = _active_obs_level_trackers_var.get()
            tracker_token = _active_obs_level_trackers_var.set((*active_trackers, (id(observation), level_tracker)))

        yield observation
    except BaseException as exc:
        exc_info = (type(exc), exc, exc.__traceback__)
        if (
            isinstance(exc, Exception)
            and record_exception_as_error
            and observation is not None
            and not (level_tracker is not None and level_tracker[0])
        ):
            update_langfuse_observation(
                observation,
                level="ERROR",
                status_message=type(exc).__name__,
            )
        raise
    finally:
        if tracker_token is not None:
            _active_obs_level_trackers_var.reset(tracker_token)
        if cm is not None:
            try:
                cm.__exit__(*exc_info)
            except Exception as exc:  # noqa: BLE001 - fail open on telemetry exit errors
                # logging-guardrail: ignore[broad-except]: delegated to record_langfuse_error
                record_langfuse_error(
                    "observation_exit",
                    exc,
                    message=f"Failed to close Langfuse observation '{name}'",
                )


class DeferredLangfuseObservation:
    """Handle yielded by ``langfuse_deferred_observation`` for decoupled OTel activation and end-time recording."""

    def __init__(
        self,
        observation: Any | None,
        *,
        name: str = "",
        already_active: bool = False,
    ) -> None:
        self.observation: Any | None = observation
        self._name = name
        self._already_active = already_active
        self.end_time_ns: int | None = None

    def set_end_time(self, end_time_ns: int | None) -> None:
        """Record an explicit span end timestamp in nanoseconds since epoch."""
        self.end_time_ns = end_time_ns

    @contextmanager
    def activate(self) -> Generator[Any | None, None, None]:
        """Temporarily bind this observation's OTel span as active without ending it on exit."""
        if self.observation is None or self._already_active:
            yield self.observation
            return
        otel_span = getattr(self.observation, "_otel_span", None)
        if otel_span is None:
            yield self.observation
            return

        span_cm: Any | None = None
        try:
            from opentelemetry import trace as otel_trace

            span_cm = otel_trace.use_span(otel_span, end_on_exit=False)
            span_cm.__enter__()
        except Exception as exc:  # noqa: BLE001 - fail open on telemetry activation errors
            # logging-guardrail: ignore[broad-except]: delegated to record_langfuse_error
            record_langfuse_error(
                "observation_activate",
                exc,
                message=f"Failed to activate Langfuse observation '{self._name}'",
            )
            span_cm = None

        exc_info: tuple[Any, Any, Any] = (None, None, None)
        try:
            yield self.observation
        except BaseException as exc:
            exc_info = (type(exc), exc, exc.__traceback__)
            raise
        finally:
            if span_cm is not None:
                try:
                    span_cm.__exit__(*exc_info)
                except Exception as exc:  # noqa: BLE001 - fail open on telemetry deactivation errors
                    # logging-guardrail: ignore[broad-except]: delegated to record_langfuse_error
                    record_langfuse_error(
                        "observation_deactivate",
                        exc,
                        message=f"Failed to deactivate Langfuse observation '{self._name}'",
                    )


@contextmanager
def langfuse_deferred_observation(
    name: str,
    *,
    as_type: ObservationType = "span",
    input: Any = None,
    metadata: dict[str, Any] | None = None,
    model: str | None = None,
    trace_callback: Any = None,
    trace_name: str | None = None,
    trace_tags: list[str] | None = None,
    trace_user_id: str | None = None,
    trace_session_id: str | None = None,
    trace_metadata: dict[str, Any] | None = None,
    trace_input: Any = None,
    only_if_no_active_trace: bool = False,
    record_exception_as_error: bool = True,
) -> Generator[DeferredLangfuseObservation, None, None]:
    """Open a fail-open Langfuse observation with an explicit activation scope and custom end timestamp.

    Uses ``client.start_observation(...)`` (Langfuse SDK v3) so callers can activate the span
    only around I/O via ``handle.activate()`` (``opentelemetry.trace.use_span(..., end_on_exit=False)``),
    continue updating metadata after I/O, and close the span on exit with ``observation.end(end_time=...)``.
    Falls back to ``client.start_as_current_observation(...)`` when a client stub lacks ``start_observation``.
    """
    client = get_langfuse_client()
    if client is None:
        yield DeferredLangfuseObservation(None, name=name)
        return

    if only_if_no_active_trace and has_active_langfuse_trace(client):
        yield DeferredLangfuseObservation(None, name=name)
        return

    start_obs_fn = getattr(client, "start_observation", None)
    start_current_fn = getattr(client, "start_as_current_observation", None)
    use_deferred = callable(start_obs_fn)
    if not use_deferred and not callable(start_current_fn):
        yield DeferredLangfuseObservation(None, name=name)
        return

    sdk_masks = False
    prepared_input: Any = input
    prepared_metadata: Any = metadata
    cm: Any | None = None
    observation: Any | None = None
    try:
        start_kwargs, sdk_masks, prepared_input, prepared_metadata = _prepare_observation_start_kwargs(
            client,
            name,
            as_type=as_type,
            input=input,
            metadata=metadata,
            model=model,
            trace_callback=trace_callback,
        )
        if use_deferred and callable(start_obs_fn):
            observation = start_obs_fn(**start_kwargs)
        elif callable(start_current_fn):
            cm = start_current_fn(**start_kwargs)
            observation = cm.__enter__()
    except Exception as exc:  # noqa: BLE001 - fail open on telemetry start errors
        # logging-guardrail: ignore[broad-except]: delegated to record_langfuse_error
        record_langfuse_error(
            "observation_start",
            exc,
            message=f"Failed to start Langfuse observation '{name}'",
        )
        cm = None
        observation = None

    handle = DeferredLangfuseObservation(
        observation,
        name=name,
        already_active=cm is not None,
    )
    level_tracker: list[bool] | None = None
    tracker_token: contextvars.Token[tuple[tuple[int, list[bool]], ...]] | None = None
    exc_info: tuple[Any, Any, Any] = (None, None, None)
    try:
        _apply_observation_trace_updates(
            observation,
            name=name,
            sdk_masks=sdk_masks,
            input=input,
            metadata=metadata,
            prepared_input=prepared_input,
            prepared_metadata=prepared_metadata,
            trace_name=trace_name,
            trace_tags=trace_tags,
            trace_user_id=trace_user_id,
            trace_session_id=trace_session_id,
            trace_metadata=trace_metadata,
            trace_input=trace_input,
        )

        if observation is not None:
            level_tracker = [False]
            active_trackers = _active_obs_level_trackers_var.get()
            tracker_token = _active_obs_level_trackers_var.set((*active_trackers, (id(observation), level_tracker)))

        yield handle
    except BaseException as exc:
        exc_info = (type(exc), exc, exc.__traceback__)
        if (
            isinstance(exc, Exception)
            and record_exception_as_error
            and observation is not None
            and not (level_tracker is not None and level_tracker[0])
        ):
            update_langfuse_observation(
                observation,
                level="ERROR",
                status_message=type(exc).__name__,
            )
        raise
    finally:
        if tracker_token is not None:
            _active_obs_level_trackers_var.reset(tracker_token)
        if cm is not None:
            try:
                cm.__exit__(*exc_info)
            except Exception as exc:  # noqa: BLE001 - fail open on telemetry exit errors
                # logging-guardrail: ignore[broad-except]: delegated to record_langfuse_error
                record_langfuse_error(
                    "observation_exit",
                    exc,
                    message=f"Failed to close Langfuse observation '{name}'",
                )
        elif observation is not None:
            end_fn = getattr(observation, "end", None)
            if callable(end_fn):
                try:
                    if handle.end_time_ns is not None:
                        end_fn(end_time=handle.end_time_ns)
                    else:
                        end_fn()
                except Exception as exc:  # noqa: BLE001 - fail open on telemetry exit errors
                    # logging-guardrail: ignore[broad-except]: delegated to record_langfuse_error
                    record_langfuse_error(
                        "observation_exit",
                        exc,
                        message=f"Failed to close Langfuse observation '{name}'",
                    )


def run_with_otel_context[R](fn: Callable[..., R], *args: Any, **kwargs: Any) -> Callable[[], R]:
    """Capture the current OpenTelemetry context and return a callable that restores it in a worker thread."""
    try:
        from opentelemetry import context as otel_context

        captured = otel_context.get_current()
    except Exception as exc:  # noqa: BLE001 - fail open when OpenTelemetry context is unavailable
        # logging-guardrail: ignore[broad-except]: delegated to record_langfuse_error
        record_langfuse_error(
            "otel_context_capture",
            exc,
            message="Failed to capture OpenTelemetry context",
        )
        captured = None

    def _wrapped() -> R:
        if captured is None:
            return fn(*args, **kwargs)
        token: Any | None = None
        try:
            from opentelemetry import context as otel_context

            token = otel_context.attach(captured)
        except Exception as exc:  # noqa: BLE001 - fail open on context attach errors
            # logging-guardrail: ignore[broad-except]: delegated to record_langfuse_error
            record_langfuse_error(
                "otel_context_attach",
                exc,
                message="Failed to attach OpenTelemetry context in worker thread",
            )
            token = None
        try:
            return fn(*args, **kwargs)
        finally:
            if token is not None:
                try:
                    from opentelemetry import context as otel_context

                    otel_context.detach(token)
                except Exception as exc:  # noqa: BLE001 - fail open on context detach errors
                    # logging-guardrail: ignore[broad-except]: delegated to record_langfuse_error
                    record_langfuse_error(
                        "otel_context_detach",
                        exc,
                        message="Failed to detach OpenTelemetry context in worker thread",
                    )

    return _wrapped
