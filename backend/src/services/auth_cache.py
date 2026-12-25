"""Shared Valkey session cache with per-user token index and fail-open SQLite fallback."""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any

import valkey

from schemas.auth import User, UserRole

logger = logging.getLogger(__name__)

SESSION_KEY_PREFIX = "auth:session:"
USER_SESSIONS_KEY_PREFIX = "auth:user_sessions:"
DEFAULT_CACHE_TTL_SECONDS = 300
DEFAULT_SOCKET_TIMEOUT_SECONDS = 0.5


def token_cache_digest(token: str) -> str:
    """Return a non-reversible SHA-256 hex digest for keying a bearer token in Valkey."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def session_cache_key(token: str) -> str:
    """Return the Valkey key storing the serialized session payload for a bearer token."""
    return f"{SESSION_KEY_PREFIX}{token_cache_digest(token)}"


def user_sessions_index_key(user_id: str) -> str:
    """Return the Valkey SET key indexing cached token digests for a user."""
    return f"{USER_SESSIONS_KEY_PREFIX}{user_id}"


def _decode_str(value: Any) -> str:
    """Normalize bytes or str values returned by Valkey clients to str."""
    if isinstance(value, bytes):
        return value.decode("utf-8")
    return str(value)


class AuthSessionCache:
    """Valkey-backed active session cache with bounded TTL and per-user eviction index.

    All network and serialization errors are caught and logged so callers can degrade
    cleanly to SQLite without surfacing 500 errors.
    """

    def __init__(
        self,
        client: Any | None = None,
        *,
        cache_ttl_seconds: int = DEFAULT_CACHE_TTL_SECONDS,
    ) -> None:
        self._client = client
        self._cache_ttl_seconds = max(1, int(cache_ttl_seconds))

    @classmethod
    def from_url(
        cls,
        url: str | None,
        *,
        cache_ttl_seconds: int = DEFAULT_CACHE_TTL_SECONDS,
        socket_timeout_seconds: float = DEFAULT_SOCKET_TIMEOUT_SECONDS,
    ) -> AuthSessionCache:
        """Build an AuthSessionCache from a Valkey URL, returning a disabled cache if unset or invalid."""
        cleaned_url = (url or "").strip()
        if not cleaned_url:
            return cls(client=None, cache_ttl_seconds=cache_ttl_seconds)

        try:
            client = valkey.Valkey.from_url(
                cleaned_url,
                decode_responses=True,
                socket_connect_timeout=socket_timeout_seconds,
                socket_timeout=socket_timeout_seconds,
            )
            return cls(client=client, cache_ttl_seconds=cache_ttl_seconds)
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "Failed to initialize Valkey session cache client; falling back to SQLite: %s",
                exc,
                exc_info=True,
            )
            return cls(client=None, cache_ttl_seconds=cache_ttl_seconds)

    @property
    def enabled(self) -> bool:
        """Return True when a Valkey client is configured."""
        return self._client is not None

    @property
    def cache_ttl_seconds(self) -> int:
        """Return the configured maximum TTL in seconds for cached sessions."""
        return self._cache_ttl_seconds

    def get_session(self, token: str) -> User | None:
        """Fetch an active cached User for the bearer token, or None on miss/expiry/error."""
        if self._client is None:
            return None

        key = session_cache_key(token)
        try:
            raw = self._client.get(key)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Valkey session cache read failed; falling back to SQLite: %s", exc, exc_info=True)
            return None

        if raw is None:
            return None

        try:
            payload = json.loads(_decode_str(raw))
            expires_at = datetime.fromisoformat(payload["expires_at"])
            if datetime.now(UTC) > expires_at:
                self.evict_token(token, user_id=payload.get("user_id"))
                return None

            return User(
                user_id=payload["user_id"],
                username=payload["username"],
                email=payload["email"],
                role=UserRole(payload["role"]),
                full_name=payload["full_name"],
                created_at=payload["created_at"],
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "Valkey session cache payload invalid; evicting key and falling back to SQLite: %s",
                exc,
                exc_info=True,
            )
            self.evict_token(token)
            return None

    def set_session(self, token: str, user: User, expires_at: datetime) -> None:
        """Cache an active session in Valkey with TTL bounded by remaining session lifetime."""
        if self._client is None:
            return

        remaining_seconds = int((expires_at - datetime.now(UTC)).total_seconds())
        if remaining_seconds <= 0:
            return

        ttl = min(remaining_seconds, self._cache_ttl_seconds)
        if ttl <= 0:
            return

        digest = token_cache_digest(token)
        s_key = f"{SESSION_KEY_PREFIX}{digest}"
        u_key = user_sessions_index_key(user.user_id)
        payload = json.dumps(
            {
                "user_id": user.user_id,
                "username": user.username,
                "email": user.email,
                "role": user.role.value,
                "full_name": user.full_name,
                "created_at": user.created_at,
                "expires_at": expires_at.isoformat(),
            },
            separators=(",", ":"),
        )

        try:
            pipe = self._client.pipeline()
            pipe.setex(s_key, ttl, payload)
            pipe.sadd(u_key, digest)
            pipe.expire(u_key, self._cache_ttl_seconds)
            pipe.execute()
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "Valkey session cache write failed; continuing with SQLite source of truth: %s",
                exc,
                exc_info=True,
            )

    def evict_token(self, token: str, user_id: str | None = None) -> None:
        """Delete a single cached session token and remove it from the user's index set."""
        if self._client is None:
            return

        digest = token_cache_digest(token)
        s_key = f"{SESSION_KEY_PREFIX}{digest}"
        try:
            pipe = self._client.pipeline()
            pipe.delete(s_key)
            if user_id:
                pipe.srem(user_sessions_index_key(user_id), digest)
            pipe.execute()
        except Exception as exc:  # noqa: BLE001
            logger.warning("Valkey session cache token eviction failed: %s", exc, exc_info=True)

    def evict_tokens(self, tokens_with_users: Iterable[tuple[str, str | None]]) -> None:
        """Batch-evict multiple cached session tokens and update their per-user index sets."""
        if self._client is None:
            return

        items = list(tokens_with_users)
        if not items:
            return

        try:
            pipe = self._client.pipeline()
            session_keys: list[str] = []
            by_user: dict[str, list[str]] = {}
            for token, user_id in items:
                digest = token_cache_digest(token)
                session_keys.append(f"{SESSION_KEY_PREFIX}{digest}")
                if user_id:
                    by_user.setdefault(user_id, []).append(digest)

            if session_keys:
                pipe.delete(*session_keys)
            for uid, digests in by_user.items():
                pipe.srem(user_sessions_index_key(uid), *digests)
            pipe.execute()
        except Exception as exc:  # noqa: BLE001
            logger.warning("Valkey session cache batch eviction failed: %s", exc, exc_info=True)

    def evict_user(self, user_id: str, keep_token: str | None = None) -> None:
        """Evict all cached sessions for a user via the per-user index set, optionally sparing one token."""
        if self._client is None:
            return

        u_key = user_sessions_index_key(user_id)
        keep_digest = token_cache_digest(keep_token) if keep_token else None
        try:
            raw_members = self._client.smembers(u_key)
            members = [_decode_str(m) for m in (raw_members or ())]
            digests_to_evict = [m for m in members if m != keep_digest]

            pipe = self._client.pipeline()
            if digests_to_evict:
                pipe.delete(*(f"{SESSION_KEY_PREFIX}{d}" for d in digests_to_evict))
            if keep_digest is None:
                pipe.delete(u_key)
            elif digests_to_evict:
                pipe.srem(u_key, *digests_to_evict)
            pipe.execute()
        except Exception as exc:  # noqa: BLE001
            logger.warning("Valkey session cache user eviction failed (user_id=%s): %s", user_id, exc, exc_info=True)
