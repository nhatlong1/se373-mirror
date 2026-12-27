"""Managed background trace writer for local trace persistence.

Replaces ad-hoc module-level thread pools so local trace persistence (from both
``BizCareOrchestrator`` and ``HelpdeskTraceCallbackHandler``) runs off request threads
and drains cleanly with a bounded timeout during FastAPI ``lifespan`` teardown.
"""

from __future__ import annotations

import logging
import os
import sys
import threading
import time
from collections.abc import Callable, Generator
from concurrent.futures import Future, ThreadPoolExecutor, wait
from contextlib import contextmanager
from typing import Any

from core.logging import with_current_context

logger = logging.getLogger(__name__)

DEFAULT_SHUTDOWN_TIMEOUT_SECONDS = 5.0
_TRUE_ENV_VALUES = frozenset({"1", "true", "yes", "on"})


def _default_sync_mode_from_env() -> bool:
    return os.getenv("TRACE_WRITER_SYNC", "").strip().lower() in _TRUE_ENV_VALUES


class ManagedTraceWriter:
    """Thread-safe background executor for trace persistence with bounded flush/shutdown."""

    def __init__(self, max_workers: int = 2, thread_name_prefix: str = "bizcare-trace") -> None:
        self._max_workers = max_workers
        self._thread_name_prefix = thread_name_prefix
        self._lock = threading.Lock()
        self._executor: ThreadPoolExecutor | None = None
        self._pending: set[Future[Any]] = set()
        self._sync_mode: bool = _default_sync_mode_from_env()

    @property
    def sync_mode(self) -> bool:
        return self._sync_mode

    def set_sync_mode(self, enabled: bool) -> None:
        self._sync_mode = bool(enabled)

    def _get_or_create_executor(self) -> ThreadPoolExecutor:
        if self._executor is None:
            self._executor = ThreadPoolExecutor(
                max_workers=self._max_workers,
                thread_name_prefix=self._thread_name_prefix,
            )
        return self._executor

    def submit(
        self,
        fn: Callable[..., Any],
        *args: Any,
        sync: bool = False,
        **kwargs: Any,
    ) -> bool:
        """Enqueue a trace persistence task on the managed background pool.

        When ``sync`` or ``sync_mode`` is enabled, executes ``fn`` inline and returns True.
        Returns False if the task could not be queued (e.g. interpreter shutting down),
        signaling callers to fall back to inline execution if desired.
        """
        if sync or self._sync_mode:
            fn(*args, **kwargs)
            return True

        if sys.is_finalizing():
            return False

        def _run_safely() -> None:
            try:
                fn(*args, **kwargs)
            except Exception as exc:  # trace persistence must never crash workers
                logger.warning("Background trace write failed: %s", exc, exc_info=True)

        wrapped_task = with_current_context(_run_safely)
        with self._lock:
            try:
                executor = self._get_or_create_executor()
                future = executor.submit(wrapped_task)
            except RuntimeError:
                return False
            self._pending.add(future)

        def _discard(done_future: Future[Any]) -> None:
            with self._lock:
                self._pending.discard(done_future)

        future.add_done_callback(_discard)
        return True

    def flush(self, timeout: float = DEFAULT_SHUTDOWN_TIMEOUT_SECONDS) -> bool:
        """Wait up to ``timeout`` seconds for all currently queued trace writes to complete.

        Does not shut down the executor; intended for unit tests and explicit checkpoints.
        Returns True if all pending tasks finished within the timeout.
        """
        deadline = time.monotonic() + max(0.0, timeout)
        while True:
            with self._lock:
                pending = list(self._pending)
            if not pending:
                return True
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            _, not_done = wait(pending, timeout=remaining)
            if not_done:
                return False

    def shutdown(self, timeout: float = DEFAULT_SHUTDOWN_TIMEOUT_SECONDS) -> bool:
        """Drain pending trace writes up to ``timeout`` seconds and release the worker pool.

        Never blocks indefinitely: if a worker is stalled past ``timeout``, the executor is
        detached with ``wait=False`` so container termination remains bounded.
        """
        drained = self.flush(timeout=timeout)
        with self._lock:
            executor = self._executor
            self._executor = None
            if not drained:
                self._pending.clear()
        if executor is not None:
            # All completed tasks were already awaited by flush(); wait=False ensures a stalled
            # worker cannot hang process exit beyond the bounded timeout.
            executor.shutdown(wait=False, cancel_futures=not drained)
        from observability.trace_index import close_cached_connections

        close_cached_connections()
        if not drained:
            logger.warning("Trace writer shutdown timed out after %.2fs with pending writes", timeout)
        return drained


_default_writer = ManagedTraceWriter()


def get_trace_writer() -> ManagedTraceWriter:
    """Return the process-wide managed background trace writer."""
    return _default_writer


def submit_trace_task(
    fn: Callable[..., Any],
    *args: Any,
    sync: bool = False,
    **kwargs: Any,
) -> bool:
    """Submit a persistence task to the process-wide managed trace writer."""
    return _default_writer.submit(fn, *args, sync=sync, **kwargs)


def flush_trace_writer(timeout: float = DEFAULT_SHUTDOWN_TIMEOUT_SECONDS) -> bool:
    """Wait up to ``timeout`` seconds for queued local trace writes to complete."""
    return _default_writer.flush(timeout=timeout)


def shutdown_trace_writer(timeout: float = DEFAULT_SHUTDOWN_TIMEOUT_SECONDS) -> bool:
    """Drain queued local trace writes and shut down the managed worker pool."""
    return _default_writer.shutdown(timeout=timeout)


def set_trace_writer_sync_mode(enabled: bool) -> None:
    """Enable or disable synchronous execution mode on the managed trace writer."""
    _default_writer.set_sync_mode(enabled)


@contextmanager
def sync_trace_writes() -> Generator[None, None, None]:
    """Context manager forcing synchronous trace persistence for deterministic unit tests."""
    previous = _default_writer.sync_mode
    _default_writer.set_sync_mode(True)
    try:
        yield
    finally:
        _default_writer.set_sync_mode(previous)
