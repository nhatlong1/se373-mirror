"""Thread-safe in-process L1 TTL cache with optional fail-open Valkey L2 cache for DirectoryIndex."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import valkey

from core.config import get_settings
from services.knowledge.schemas import DirectoryIndex

logger = logging.getLogger(__name__)

INDEX_KEY_PREFIX = "kb:index:"
DEFAULT_INDEX_CACHE_TTL_SECONDS = 60.0
DEFAULT_VALKEY_SOCKET_TIMEOUT_SECONDS = 0.5


def index_cache_key(workspace_id: str) -> str:
    """Return the namespaced Valkey key storing the serialized DirectoryIndex for a workspace."""
    return f"{INDEX_KEY_PREFIX}{workspace_id}"


def _decode_str(value: Any) -> str:
    """Normalize bytes or str values returned by Valkey clients to str."""
    if isinstance(value, bytes):
        return value.decode("utf-8")
    return str(value)


@dataclass(frozen=True)
class _L1IndexEntry:
    """In-process cached DirectoryIndex entry with monotonic expiration timestamp."""

    index: DirectoryIndex
    expires_at: float


class DocumentIndexCache:
    """Two-tier DirectoryIndex cache: thread-safe in-process L1 TTL + optional fail-open Valkey L2.

    In-process locks are held strictly around dictionary reads and writes, never across
    Valkey or S3 network I/O. All Valkey errors are caught and logged with stack traces
    so callers degrade cleanly to L1/S3 without failing requests.
    """

    def __init__(
        self,
        client: Any | None = None,
        *,
        ttl_seconds: float = DEFAULT_INDEX_CACHE_TTL_SECONDS,
    ) -> None:
        self._client = client
        self._ttl_seconds = max(1.0, float(ttl_seconds))
        self._l1: dict[str, _L1IndexEntry] = {}
        self._lock = threading.Lock()

    @classmethod
    def from_url(
        cls,
        url: str | None,
        *,
        ttl_seconds: float = DEFAULT_INDEX_CACHE_TTL_SECONDS,
        socket_timeout_seconds: float = DEFAULT_VALKEY_SOCKET_TIMEOUT_SECONDS,
    ) -> DocumentIndexCache:
        """Build a DocumentIndexCache from a Valkey URL, degrading to L1-only if unset or invalid."""
        cleaned_url = (url or "").strip()
        if not cleaned_url:
            return cls(client=None, ttl_seconds=ttl_seconds)

        try:
            client = valkey.Valkey.from_url(
                cleaned_url,
                decode_responses=True,
                socket_connect_timeout=socket_timeout_seconds,
                socket_timeout=socket_timeout_seconds,
            )
            return cls(client=client, ttl_seconds=ttl_seconds)
        except Exception as exc:  # noqa: BLE001 - Valkey is strictly optional and fail-open
            logger.warning(
                "Failed to initialize Valkey index cache client; falling back to in-process cache: %s",
                exc,
                exc_info=True,
            )
            return cls(client=None, ttl_seconds=ttl_seconds)

    @property
    def enabled(self) -> bool:
        """Return True when a Valkey L2 client is configured."""
        return self._client is not None

    @property
    def ttl_seconds(self) -> float:
        """Return the configured TTL in seconds for L1 and L2 entries."""
        return self._ttl_seconds

    def get(self, workspace_id: str) -> DirectoryIndex | None:
        """Fetch a cached DirectoryIndex from L1 or optional Valkey L2, or None on miss/error."""
        now = time.monotonic()
        with self._lock:
            entry = self._l1.get(workspace_id)
            if entry is not None:
                if now < entry.expires_at:
                    return entry.index.model_copy(deep=True)
                self._l1.pop(workspace_id, None)

        if self._client is None:
            return None

        key = index_cache_key(workspace_id)
        try:
            raw = self._client.get(key)
        except Exception as exc:  # noqa: BLE001 - Valkey read failure falls back to S3
            logger.warning(
                "Valkey index cache read failed (workspace_id=%s); falling back to S3: %s",
                workspace_id,
                exc,
                exc_info=True,
            )
            return None

        if raw is None:
            return None

        try:
            parsed = DirectoryIndex.model_validate_json(_decode_str(raw))
        except Exception as exc:  # noqa: BLE001 - corrupt Valkey payload falls back to S3
            logger.warning(
                "Valkey index cache payload invalid (workspace_id=%s); evicting key and falling back to S3: %s",
                workspace_id,
                exc,
                exc_info=True,
            )
            self._delete_valkey_key(workspace_id)
            return None

        stored = parsed.model_copy(deep=True)
        with self._lock:
            self._l1[workspace_id] = _L1IndexEntry(
                index=stored,
                expires_at=time.monotonic() + self._ttl_seconds,
            )
        return parsed

    def set(self, workspace_id: str, directory_index: DirectoryIndex) -> None:
        """Store a DirectoryIndex in L1 and optional Valkey L2 with bounded TTL."""
        copied = directory_index.model_copy(deep=True)
        with self._lock:
            self._l1[workspace_id] = _L1IndexEntry(
                index=copied,
                expires_at=time.monotonic() + self._ttl_seconds,
            )

        if self._client is None:
            return

        key = index_cache_key(workspace_id)
        ttl_int = max(1, int(self._ttl_seconds))
        try:
            payload = copied.model_dump_json()
            self._client.setex(key, ttl_int, payload)
        except Exception as exc:  # noqa: BLE001 - Valkey write failure never fails caller
            logger.warning(
                "Valkey index cache write failed (workspace_id=%s); continuing with L1/S3: %s",
                workspace_id,
                exc,
                exc_info=True,
            )

    def invalidate_l1(self, workspace_id: str) -> None:
        """Evict only the in-process L1 entry for a workspace."""
        with self._lock:
            self._l1.pop(workspace_id, None)

    def clear_l1(self) -> None:
        """Clear all in-process L1 entries (retaining Valkey L2 state)."""
        with self._lock:
            self._l1.clear()

    def invalidate(self, workspace_id: str) -> None:
        """Evict a workspace DirectoryIndex from both L1 and optional Valkey L2."""
        self.invalidate_l1(workspace_id)
        if self._client is not None:
            self._delete_valkey_key(workspace_id)

    def _delete_valkey_key(self, workspace_id: str) -> None:
        """Best-effort delete of the Valkey key for a workspace."""
        if self._client is None:
            return
        try:
            self._client.delete(index_cache_key(workspace_id))
        except Exception as exc:  # noqa: BLE001 - Valkey delete failure never fails mutation
            logger.warning(
                "Valkey index cache invalidation failed (workspace_id=%s): %s",
                workspace_id,
                exc,
                exc_info=True,
            )


_SHARED_INDEX_CACHE_LOCK = threading.Lock()
_SHARED_INDEX_CACHE: DocumentIndexCache | None = None
_SHARED_INDEX_CACHE_CONFIG: tuple[str | None, float] | None = None

_INVALIDATION_HOOKS_LOCK = threading.Lock()
_INVALIDATION_HOOKS: list[Callable[[str, Any | None], None]] = []


def get_shared_index_cache() -> DocumentIndexCache:
    """Return the process-wide DocumentIndexCache, rebuilding if Valkey settings changed."""
    global _SHARED_INDEX_CACHE, _SHARED_INDEX_CACHE_CONFIG

    valkey_url: str | None = None
    socket_timeout = DEFAULT_VALKEY_SOCKET_TIMEOUT_SECONDS
    try:
        settings = get_settings()
        valkey_url = settings.valkey_url
        socket_timeout = settings.valkey_socket_timeout_seconds
    except Exception as exc:  # noqa: BLE001 - settings may be incomplete in isolated unit tests
        logger.warning(
            "Unable to load settings for Valkey index cache; using in-process cache only: %s",
            exc,
            exc_info=True,
        )

    config_key = ((valkey_url or "").strip() or None, float(socket_timeout))
    with _SHARED_INDEX_CACHE_LOCK:
        if _SHARED_INDEX_CACHE is not None and _SHARED_INDEX_CACHE_CONFIG == config_key:
            return _SHARED_INDEX_CACHE

    cache = DocumentIndexCache.from_url(
        config_key[0],
        ttl_seconds=DEFAULT_INDEX_CACHE_TTL_SECONDS,
        socket_timeout_seconds=config_key[1],
    )
    with _SHARED_INDEX_CACHE_LOCK:
        if _SHARED_INDEX_CACHE is not None and _SHARED_INDEX_CACHE_CONFIG == config_key:
            return _SHARED_INDEX_CACHE
        _SHARED_INDEX_CACHE = cache
        _SHARED_INDEX_CACHE_CONFIG = config_key
        return _SHARED_INDEX_CACHE


def reset_shared_index_cache() -> None:
    """Reset the process-wide DocumentIndexCache (intended for tests)."""
    global _SHARED_INDEX_CACHE, _SHARED_INDEX_CACHE_CONFIG
    with _SHARED_INDEX_CACHE_LOCK:
        _SHARED_INDEX_CACHE = None
        _SHARED_INDEX_CACHE_CONFIG = None


def register_index_invalidation_hook(hook: Callable[[str, Any | None], None]) -> None:
    """Register a callback invoked whenever a workspace DirectoryIndex is mutated."""
    with _INVALIDATION_HOOKS_LOCK:
        if hook not in _INVALIDATION_HOOKS:
            _INVALIDATION_HOOKS.append(hook)


def notify_index_invalidated(workspace_id: str, store: Any | None = None) -> None:
    """Notify all registered invalidation hooks for a workspace index mutation."""
    with _INVALIDATION_HOOKS_LOCK:
        hooks = list(_INVALIDATION_HOOKS)
    for hook in hooks:
        try:
            hook(workspace_id, store)
        except Exception as exc:  # noqa: BLE001 - cache invalidation hook must never break writes
            logger.warning(
                "Index invalidation hook failed (workspace_id=%s): %s",
                workspace_id,
                exc,
                exc_info=True,
            )
