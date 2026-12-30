"""Cached, timeout-bounded, single-flight dependency readiness probes.

Provides ``ReadinessProbeRegistry`` for probing core runtime datastores (Qdrant,
S3/SeaweedFS, configured SQLite databases, and optional Valkey) without causing
probe storms under high-frequency load balancer or monitoring scrapes.

Security guarantee:
All probe errors are sanitized to ``"<category>: <ExceptionType>"`` (or a static
status label) so credentials, connection strings, PII, and stack traces never
appear in ``/health/ready`` payloads or WARNING logs.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import logging
import os
import sqlite3
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import boto3
import valkey
from botocore.config import Config as BotoConfig
from qdrant_client import QdrantClient

from core.config import Settings

logger = logging.getLogger(__name__)

DEFAULT_READINESS_CACHE_TTL_SECONDS: float = 5.0
DEFAULT_READINESS_PROBE_TIMEOUT_SECONDS: float = 1.5

SQLITE_DB_ENV_VARS: tuple[str, ...] = (
    "AUTH_DB_PATH",
    "TICKETS_DB_PATH",
    "CHANNELS_DB_PATH",
    "CUSTOMER_PROFILES_DB_PATH",
)

ProbeStatus = Literal["ok", "degraded", "unhealthy"]


def sanitize_dependency_error(category: str, exc: BaseException) -> str:
    """Return a strictly sanitized error summary containing only category and exception class name.

    Never includes exception messages, URLs, credentials, PII, or stack traces.
    """
    return f"{category}: {type(exc).__name__}"


@dataclass(frozen=True, slots=True)
class ProbeResult:
    """Sanitized outcome of a single dependency health probe."""

    status: ProbeStatus
    latency_ms: float | None = None
    error: str | None = None
    critical: bool = True


ProbeCallable = Callable[[], None | bool | ProbeResult]


@dataclass(frozen=True, slots=True)
class _RegisteredProbe:
    name: str
    probe_fn: ProbeCallable
    critical: bool
    timeout_seconds: float | None


def _normalize_probe_result(
    raw: None | bool | ProbeResult,
    *,
    latency_ms: float,
    critical: bool,
) -> ProbeResult:
    """Normalize raw probe return values into a ``ProbeResult``."""
    if isinstance(raw, ProbeResult):
        return ProbeResult(
            status=raw.status,
            latency_ms=raw.latency_ms if raw.latency_ms is not None else latency_ms,
            error=raw.error,
            critical=raw.critical,
        )
    if raw is False:
        return ProbeResult(
            status="unhealthy" if critical else "degraded",
            latency_ms=latency_ms,
            error="probe_failed: CheckReturnedFalse",
            critical=critical,
        )
    return ProbeResult(status="ok", latency_ms=latency_ms, error=None, critical=critical)


class ReadinessProbeRegistry:
    """TTL-cached, single-flight registry for asynchronous dependency readiness probes."""

    def __init__(
        self,
        *,
        cache_ttl_seconds: float = DEFAULT_READINESS_CACHE_TTL_SECONDS,
        probe_timeout_seconds: float = DEFAULT_READINESS_PROBE_TIMEOUT_SECONDS,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._cache_ttl_seconds = max(0.0, float(cache_ttl_seconds))
        self._probe_timeout_seconds = max(0.05, float(probe_timeout_seconds))
        self._clock = clock or time.monotonic

        self._lock = threading.Lock()
        self._probes: dict[str, _RegisteredProbe] = {}
        self._cache: dict[str, tuple[float, ProbeResult]] = {}
        self._inflight: dict[str, concurrent.futures.Future[ProbeResult]] = {}
        self._tasks: set[asyncio.Task[None]] = set()

    @property
    def cache_ttl_seconds(self) -> float:
        return self._cache_ttl_seconds

    @property
    def probe_timeout_seconds(self) -> float:
        return self._probe_timeout_seconds

    def register(
        self,
        name: str,
        probe_fn: ProbeCallable,
        *,
        critical: bool = True,
        timeout_seconds: float | None = None,
    ) -> None:
        """Register or replace a named dependency probe and invalidate its cache entry."""
        timeout = max(0.05, float(timeout_seconds)) if timeout_seconds is not None else None
        with self._lock:
            self._probes[name] = _RegisteredProbe(
                name=name,
                probe_fn=probe_fn,
                critical=critical,
                timeout_seconds=timeout,
            )
            self._cache.pop(name, None)

    def clear_cache(self) -> None:
        """Clear all cached probe results."""
        with self._lock:
            self._cache.clear()

    def registered_names(self) -> list[str]:
        """Return registered probe names in insertion order."""
        with self._lock:
            return list(self._probes.keys())

    def _discard_task(self, task: asyncio.Task[None]) -> None:
        with self._lock:
            self._tasks.discard(task)

    async def _run_probe(
        self,
        name: str,
        entry: _RegisteredProbe,
        inflight: concurrent.futures.Future[ProbeResult],
    ) -> None:
        """Execute a single-flight probe in a dedicated task and resolve the shared future."""
        timeout = entry.timeout_seconds if entry.timeout_seconds is not None else self._probe_timeout_seconds
        started = self._clock()
        result: ProbeResult | None = None
        try:
            raw = await asyncio.wait_for(asyncio.to_thread(entry.probe_fn), timeout=timeout)
            latency_ms = round(max(0.0, (self._clock() - started) * 1000.0), 2)
            result = _normalize_probe_result(raw, latency_ms=latency_ms, critical=entry.critical)
        except TimeoutError as exc:
            latency_ms = round(max(0.0, (self._clock() - started) * 1000.0), 2)
            result = ProbeResult(
                status="unhealthy" if entry.critical else "degraded",
                latency_ms=latency_ms,
                error=sanitize_dependency_error("probe_timeout", exc),
                critical=entry.critical,
            )
            logger.warning(
                "Readiness dependency probe timed out (dependency=%s, timeout_s=%.2f)",
                name,
                timeout,
            )
        except Exception as exc:
            # logging-guardrail: ignore[broad-except]: sanitized warning + debug traceback prevents credential leakage
            latency_ms = round(max(0.0, (self._clock() - started) * 1000.0), 2)
            result = ProbeResult(
                status="unhealthy" if entry.critical else "degraded",
                latency_ms=latency_ms,
                error=sanitize_dependency_error("probe_failed", exc),
                critical=entry.critical,
            )
            logger.warning(
                "Readiness dependency probe failed (dependency=%s, error=%s)",
                name,
                type(exc).__name__,
            )
            logger.debug("Readiness dependency probe exception (dependency=%s)", name, exc_info=exc)
        finally:
            finished = self._clock()
            with self._lock:
                if result is not None and self._cache_ttl_seconds > 0:
                    self._cache[name] = (finished + self._cache_ttl_seconds, result)
                if self._inflight.get(name) is inflight:
                    self._inflight.pop(name, None)
            if not inflight.done():
                if result is not None:
                    inflight.set_result(result)
                else:
                    inflight.cancel()  # logging-guardrail: ignore[discarded-task]: Future notifies waiters

    async def check_one(self, name: str) -> ProbeResult:
        """Return cached or freshly probed health for ``name`` with single-flight deduplication."""
        now = self._clock()
        is_leader = False
        with self._lock:
            entry = self._probes.get(name)
            if entry is None:
                raise KeyError(f"Unknown readiness probe: {name!r}")

            cached = self._cache.get(name)
            if cached is not None and now < cached[0]:
                return cached[1]

            inflight = self._inflight.get(name)
            if inflight is None:
                inflight = concurrent.futures.Future()
                self._inflight[name] = inflight
                is_leader = True

        if is_leader:
            try:
                task = asyncio.create_task(self._run_probe(name, entry, inflight), name=f"readiness-probe-{name}")
            except Exception:
                with self._lock:
                    if self._inflight.get(name) is inflight:
                        self._inflight.pop(name, None)
                raise
            with self._lock:
                self._tasks.add(task)
            task.add_done_callback(self._discard_task)

        wrapped = asyncio.wrap_future(inflight)
        wrapped.add_done_callback(_consume_future_exception)
        return await asyncio.shield(wrapped)

    async def check_all(self) -> dict[str, ProbeResult]:
        """Run all registered probes concurrently and return a map of dependency name to result."""
        names = self.registered_names()
        if not names:
            return {}
        results = await asyncio.gather(*(self.check_one(name) for name in names))
        return dict(zip(names, results, strict=True))


def _is_real_knowledge_service(knowledge_service: Any | None) -> bool:
    """Return True when ``knowledge_service`` is a concrete ``KnowledgeService`` instance."""
    if knowledge_service is None:
        return False
    from services.knowledge.service import KnowledgeService

    return isinstance(knowledge_service, KnowledgeService)


def _probe_qdrant(
    settings: Settings,
    *,
    timeout: float,
    knowledge_service: Any | None = None,
) -> None:
    """Verify Qdrant connectivity and authentication within ``timeout`` seconds."""
    if knowledge_service is not None and not _is_real_knowledge_service(knowledge_service):
        vector_store = getattr(knowledge_service, "_vector_store", None) or getattr(
            knowledge_service, "vector_store", None
        )
        if vector_store is not None and hasattr(vector_store, "client"):
            vector_store.client.get_collections()
            return

    client = QdrantClient(
        url=settings.qdrant_url,
        api_key=settings.qdrant_api_key,
        timeout=max(1, int(round(timeout))),
    )
    try:
        client.get_collections()
    finally:
        client.close()


def _probe_s3(
    settings: Settings,
    *,
    timeout: float,
    knowledge_service: Any | None = None,
) -> None:
    """Verify S3/SeaweedFS connectivity and credentials within ``timeout`` seconds."""
    if knowledge_service is not None and not _is_real_knowledge_service(knowledge_service):
        doc_store = getattr(knowledge_service, "_document_store", None) or getattr(
            knowledge_service, "document_store", None
        )
        if doc_store is not None and hasattr(doc_store, "_s3"):
            doc_store._s3.list_buckets()
            return

    s3_client = boto3.client(
        "s3",
        endpoint_url=settings.fs_s3_endpoint,
        aws_access_key_id=settings.seaweedfs_access_key,
        aws_secret_access_key=settings.seaweedfs_secret_key,
        region_name=settings.fs_s3_region,
        config=BotoConfig(
            connect_timeout=timeout,
            read_timeout=timeout,
            retries={"max_attempts": 1},
        ),
    )
    try:
        s3_client.list_buckets()
    finally:
        close_fn = getattr(s3_client, "close", None)
        if callable(close_fn):
            close_fn()


def _check_single_sqlite_path(db_path: str, *, timeout: float) -> None:
    """Verify a single SQLite database path is readable and structurally valid."""
    if db_path == ":memory:":
        conn = sqlite3.connect(":memory:", timeout=timeout)
        try:
            conn.execute("SELECT 1").fetchone()
        finally:
            conn.close()
        return

    path = Path(db_path)
    if path.exists():
        conn = sqlite3.connect(str(path), timeout=timeout)
        try:
            conn.execute("SELECT name FROM sqlite_master LIMIT 1").fetchone()
        finally:
            conn.close()
        return

    # DB file has not been initialized yet: verify parent directory is accessible and writable.
    parent = path.parent
    if not parent.exists() or not parent.is_dir():
        raise FileNotFoundError(f"SQLite parent directory missing for {path.name}")
    if not os.access(parent, os.W_OK | os.X_OK):
        raise PermissionError(f"SQLite parent directory not writable for {path.name}")


def _consume_future_exception(fut: asyncio.Future[ProbeResult]) -> None:
    """Retrieve exceptions from detached wrapped futures so asyncio does not log warnings."""
    if not fut.cancelled():
        fut.exception()


def _resolve_sqlite_paths() -> list[str]:
    """Resolve all configured or default SQLite store paths without creating missing directories."""
    from core.config import channels_db_path
    from memory.config import get_checkpoint_base_dir
    from services import auth as auth_mod
    from tools import ticket_store as ticket_store_mod

    default_resolvers: tuple[tuple[str, Callable[[], str]], ...] = (
        ("AUTH_DB_PATH", lambda: str(auth_mod.DEFAULT_AUTH_DB)),
        ("TICKETS_DB_PATH", lambda: str(ticket_store_mod.DEFAULT_DB)),
        ("CHANNELS_DB_PATH", lambda: str(channels_db_path())),
        ("CUSTOMER_PROFILES_DB_PATH", lambda: str(get_checkpoint_base_dir() / "customer_profiles.db")),
    )

    resolved_paths: list[str] = []
    for env_var, default_fn in default_resolvers:
        raw = (os.getenv(env_var) or "").strip()
        db_path = raw or default_fn()
        if db_path and db_path not in resolved_paths:
            resolved_paths.append(db_path)
    return resolved_paths


def _probe_sqlite(*, timeout: float) -> None:
    """Verify all configured or default SQLite stores without creating missing directories or files."""
    for db_path in _resolve_sqlite_paths():
        _check_single_sqlite_path(db_path, timeout=timeout)


def _probe_local_trace_store(timeout: float) -> None:
    """Verify trace root write access and existing workspace trace_index.db files without creating folders."""
    from observability.storage import get_trace_root
    from observability.trace_index import INDEX_FILE

    trace_root = get_trace_root()
    if not trace_root.exists():
        ancestor = trace_root.resolve(strict=False).parent
        while not ancestor.exists() and ancestor != ancestor.parent:
            ancestor = ancestor.parent
        if not ancestor.exists():
            raise FileNotFoundError(f"Trace root ancestor directory missing for {trace_root.name}")
        if not ancestor.is_dir():
            raise NotADirectoryError(f"Trace root ancestor is not a directory for {trace_root.name}")
        if not os.access(ancestor, os.W_OK | os.X_OK):
            raise PermissionError(f"Trace root ancestor directory not writable for {trace_root.name}")
        return

    if not trace_root.is_dir():
        raise NotADirectoryError(f"Trace root is not a directory: {trace_root.name}")
    if not os.access(trace_root, os.R_OK | os.W_OK | os.X_OK):
        raise PermissionError(f"Trace root directory not readable/writable: {trace_root.name}")

    for entry in sorted(trace_root.iterdir()):
        if not entry.is_dir():
            continue
        db_path = entry / INDEX_FILE
        if db_path.exists():
            _check_single_sqlite_path(str(db_path), timeout=timeout)


def _probe_valkey(valkey_url: str, *, timeout: float) -> None:
    """Verify configured Valkey connectivity via PING within ``timeout`` seconds."""
    client = valkey.Valkey.from_url(
        valkey_url,
        decode_responses=True,
        socket_connect_timeout=timeout,
        socket_timeout=timeout,
    )
    try:
        if not client.ping():
            raise RuntimeError("Valkey ping returned falsy")
    finally:
        client.close()


def build_default_readiness_registry(
    settings: Settings,
    *,
    knowledge_service: Any | None = None,
) -> ReadinessProbeRegistry:
    """Create the default readiness probe registry for Qdrant, S3, SQLite, and optional Valkey."""
    timeout = settings.readiness_probe_timeout_seconds
    registry = ReadinessProbeRegistry(
        cache_ttl_seconds=settings.readiness_cache_ttl_seconds,
        probe_timeout_seconds=timeout,
    )
    registry.register(
        "qdrant",
        lambda: _probe_qdrant(settings, timeout=timeout, knowledge_service=knowledge_service),
        critical=True,
        timeout_seconds=timeout,
    )
    registry.register(
        "s3",
        lambda: _probe_s3(settings, timeout=timeout, knowledge_service=knowledge_service),
        critical=True,
        timeout_seconds=timeout,
    )
    registry.register(
        "sqlite",
        lambda: _probe_sqlite(timeout=timeout),
        critical=True,
        timeout_seconds=timeout,
    )
    registry.register(
        "local_trace_store",
        lambda: _probe_local_trace_store(timeout=timeout),
        critical=False,
        timeout_seconds=timeout,
    )
    valkey_url = (settings.valkey_url or "").strip()
    if valkey_url:
        registry.register(
            "valkey",
            lambda: _probe_valkey(valkey_url, timeout=timeout),
            critical=True,
            timeout_seconds=timeout,
        )
    return registry
