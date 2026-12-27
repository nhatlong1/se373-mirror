"""Shared asyncio compatibility helpers for agent tool loops and sync/async bridges."""

from __future__ import annotations

import asyncio
import contextvars
import inspect
import logging
from collections.abc import Awaitable, Callable, Coroutine
from concurrent.futures import ThreadPoolExecutor
from typing import Any

logger = logging.getLogger(__name__)


def run_coro_sync[T](coro: Coroutine[Any, Any, T]) -> T:
    """Execute a coroutine synchronously without nested event-loop crashes.

    When called outside an active event loop, runs directly via ``asyncio.run``.
    When called from inside an already-running event loop (e.g. async tests or
    nested sync bridges), runs ``asyncio.run`` on a dedicated single-worker
    thread while preserving the caller's ``contextvars`` snapshot.
    """
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)

    logger.debug("Running coroutine synchronously from active event loop via worker thread")
    ctx = contextvars.copy_context()

    def _runner() -> T:
        return ctx.run(asyncio.run, coro)

    with ThreadPoolExecutor(max_workers=1, thread_name_prefix="bizcare-sync-bridge") as executor:
        return executor.submit(_runner).result()


async def ainvoke_runnable(runnable: Any, *args: Any, **kwargs: Any) -> Any:
    """Invoke a LangChain runnable or tool asynchronously, falling back to a thread for sync fakes.

    Uses ``inspect.iscoroutinefunction`` rather than ``hasattr`` so ``MagicMock``
    instances in unit tests (whose auto-generated ``.ainvoke`` is not a coroutine
    function) cleanly fall back to ``asyncio.to_thread(runnable.invoke, ...)``.
    """
    ainvoke = getattr(runnable, "ainvoke", None)
    if inspect.iscoroutinefunction(ainvoke):
        return await ainvoke(*args, **kwargs)
    return await asyncio.to_thread(runnable.invoke, *args, **kwargs)


async def acall_maybe_async[T](
    async_fn: Callable[..., Awaitable[T]] | None,
    sync_fn: Callable[..., T],
    *args: Any,
    **kwargs: Any,
) -> T:
    """Await ``async_fn`` when it is a real coroutine function, else offload ``sync_fn`` to a thread."""
    if async_fn is not None and inspect.iscoroutinefunction(async_fn):
        return await async_fn(*args, **kwargs)
    return await asyncio.to_thread(sync_fn, *args, **kwargs)
