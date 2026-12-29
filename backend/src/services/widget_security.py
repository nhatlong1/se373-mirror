"""Widget Security Service: workspace public keys, domain allowlist, and signed widget session tokens.

Enforces de_tai_03 §1.5 and BizCare §6 without regular expressions.

STRICT CONSTRAINT: No regular expressions are used in this module.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import math
import os
import secrets
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from core.config import (
    DEFAULT_WIDGET_SECURITY_CACHE_TTL_SECONDS,
    DEFAULT_WIDGET_SESSION_REFRESH_GRACE_SECONDS,
    DEFAULT_WIDGET_SESSION_TTL_SECONDS,
    WIDGET_FILE,
    WIDGET_SESSION_KEY_FILE,
    WIDGET_SESSION_SECRET_ENV,
    ConfigError,
    workspace_file,
)
from core.exceptions import BadRequestError, ForbiddenError, UnauthorizedError
from memory.config import get_checkpoint_base_dir
from schemas.ticket import Channel, conversation_channel
from tools.workspace import register_workspace_invalidation_hook

logger = logging.getLogger(__name__)

WIDGET_SESSION_TOKEN_VERSION = 1
WIDGET_SESSION_TOKEN_TYPE = "widget_session"
WIDGET_SESSION_ID_PREFIX = "wsess-"
WIDGET_SESSION_TTL_ENV = "WIDGET_SESSION_TTL_SECONDS"
WIDGET_SECURITY_CACHE_TTL_ENV = "WIDGET_SECURITY_CACHE_TTL_SECONDS"
_PUBLIC_KEY_HASH_HEX_LEN = 32
_MAX_CONFIG_CACHE_ENTRIES = 1024

_DEFAULT_GET_CHECKPOINT_BASE_DIR = get_checkpoint_base_dir

_ENV_CACHE_TTL_BYTES = WIDGET_SECURITY_CACHE_TTL_ENV.encode("ascii")
_ENV_SESSION_TTL_BYTES = WIDGET_SESSION_TTL_ENV.encode("ascii")
_ENV_WORKSPACE_CONFIG_DIR_STR = "WORKSPACE_CONFIG_DIR"
_ENV_WORKSPACE_CONFIG_DIR_BYTES = b"WORKSPACE_CONFIG_DIR"
_ENV_SESSION_SECRET_BYTES = WIDGET_SESSION_SECRET_ENV.encode("ascii")
_ENV_CHECKPOINT_DIR_STR = "CHECKPOINT_DIR"
_ENV_CHECKPOINT_DIR_BYTES = b"CHECKPOINT_DIR"

_ENVIRON_DATA: dict[Any, Any] | None = getattr(os.environ, "_data", None)
_ENVIRON_KEY_IS_BYTES: bool = (
    isinstance(_ENVIRON_DATA, dict)
    and callable(getattr(os.environ, "encodekey", None))
    and isinstance(os.environ.encodekey("A"), bytes)
)

_cache_lock = threading.Lock()
_signing_key_lock = threading.Lock()
_cache_generation = 0
_workspace_config_cache: dict[str, tuple[float, str | bytes | None, WorkspaceSecurityConfig | None]] = {}
_signing_key_cache: dict[tuple[str, str | bytes | None], tuple[float, bytes]] = {}
_warned_signing_key_paths: set[str] = set()
_last_ttl_raw: str | bytes | None = None
_last_ttl_value: float = DEFAULT_WIDGET_SECURITY_CACHE_TTL_SECONDS
_last_session_ttl_raw: str | bytes | None = None
_last_session_ttl_value: int = DEFAULT_WIDGET_SESSION_TTL_SECONDS
_last_env_secret_raw: str | bytes | None = None
_last_env_secret_bytes: bytes = b""


@dataclass(frozen=True)
class WorkspaceSecurityConfig:
    workspace_id: str
    public_key: str
    allowed_domains: list[str]


@dataclass(frozen=True)
class WidgetSessionClaims:
    """Verified claims extracted from a signed widget session token."""

    workspace_id: str
    session_id: str
    public_key_hash: str
    issued_at: int
    expires_at: int


@dataclass(frozen=True)
class IssuedWidgetSession:
    """Newly issued widget session identifier, signed token, and expiration timestamp."""

    session_id: str
    token: str
    expires_at: str


def clean_domain(raw_domain: str | None) -> str:
    """Normalize a domain string by stripping scheme, port and paths without regex."""
    if not raw_domain:
        return ""
    d = raw_domain.strip().lower()
    if "://" in d:
        scheme, rest = d.split("://", 1)
        if scheme in ("http", "https"):
            d = rest

    # Remove path, query, or fragment if present
    for sep in ("/", "?", "#"):
        if sep in d:
            d = d.split(sep, 1)[0]

    # Remove port if present
    if ":" in d:
        d = d.split(":", 1)[0]

    return d.strip()


def is_domain_allowed(host_domain: str, allowed_domains: list[str]) -> bool:
    """Check if host domain matches or is a subdomain of any allowed domain without regex."""
    clean_host = clean_domain(host_domain)
    if not clean_host:
        return False

    for allowed in allowed_domains:
        clean_allowed = clean_domain(allowed)
        if clean_host == clean_allowed:
            return True
        if clean_host.endswith("." + clean_allowed):
            return True
    return False


def _env_raw(str_key: str, bytes_key: bytes) -> str | bytes | None:
    if _ENVIRON_KEY_IS_BYTES and _ENVIRON_DATA is not None:
        return _ENVIRON_DATA.get(bytes_key)
    return os.getenv(str_key)


def _log_widget_security_event(
    event: str,
    reason_code: str,
    *,
    workspace_id: str | None = None,
    session_id: str | None = None,
    detail: str | None = None,
    **metadata: Any,
) -> None:
    """Emit a structured security audit warning without raw tokens, signatures, keys, or query strings."""
    extra: dict[str, Any] = {
        "security_event": event,
        "reason_code": reason_code,
    }
    if workspace_id:
        extra["workspace_id"] = workspace_id
    if session_id:
        extra["session_id"] = session_id
    for key, value in metadata.items():
        if value is not None:
            extra[key] = value
    if detail:
        logger.warning(
            "Widget security audit event=%s reason_code=%s (workspace_id=%s): %s",
            event,
            reason_code,
            workspace_id or "-",
            detail,
            extra=extra,
        )
    else:
        logger.warning(
            "Widget security audit event=%s reason_code=%s (workspace_id=%s)",
            event,
            reason_code,
            workspace_id or "-",
            extra=extra,
        )


def _widget_security_cache_ttl_seconds() -> float:
    global _last_ttl_raw, _last_ttl_value
    raw = _env_raw(WIDGET_SECURITY_CACHE_TTL_ENV, _ENV_CACHE_TTL_BYTES)
    if raw is None:
        return DEFAULT_WIDGET_SECURITY_CACHE_TTL_SECONDS
    if raw == _last_ttl_raw:
        return _last_ttl_value
    text = raw.decode("utf-8", errors="ignore").strip() if isinstance(raw, bytes) else raw.strip()
    value = DEFAULT_WIDGET_SECURITY_CACHE_TTL_SECONDS
    if text:
        try:
            parsed = float(text)
            if math.isfinite(parsed) and parsed >= 0.0:
                value = parsed
            else:
                _log_widget_security_event(
                    "widget_config_invalid",
                    "invalid_cache_ttl_config",
                    env_var=WIDGET_SECURITY_CACHE_TTL_ENV,
                    fallback_seconds=DEFAULT_WIDGET_SECURITY_CACHE_TTL_SECONDS,
                )
        except ValueError:
            _log_widget_security_event(
                "widget_config_invalid",
                "invalid_cache_ttl_config",
                env_var=WIDGET_SECURITY_CACHE_TTL_ENV,
                fallback_seconds=DEFAULT_WIDGET_SECURITY_CACHE_TTL_SECONDS,
            )
    _last_ttl_raw = raw
    _last_ttl_value = value
    return value


def invalidate_widget_security_cache(workspace_id: str) -> None:
    """Evict cached widget security configuration for a single workspace."""
    global _cache_generation
    clean_ws = workspace_id.strip()
    with _cache_lock:
        _cache_generation += 1
        if clean_ws:
            _workspace_config_cache.pop(clean_ws, None)


def clear_widget_security_caches() -> None:
    """Clear all cached widget security configs, local signing keys, and warning state."""
    global _cache_generation, _last_ttl_raw, _last_ttl_value, _last_session_ttl_raw, _last_session_ttl_value
    with _cache_lock:
        _cache_generation += 1
        _workspace_config_cache.clear()
        _signing_key_cache.clear()
        _warned_signing_key_paths.clear()
        _last_ttl_raw = None
        _last_ttl_value = DEFAULT_WIDGET_SECURITY_CACHE_TTL_SECONDS
        _last_session_ttl_raw = None
        _last_session_ttl_value = DEFAULT_WIDGET_SESSION_TTL_SECONDS


register_workspace_invalidation_hook(invalidate_widget_security_cache)


def _load_workspace_security_config_from_disk(clean_ws: str) -> tuple[bool, WorkspaceSecurityConfig | None]:
    """Read `<workspace>/widget.json` from disk. Returns `(cacheable, config)`."""
    try:
        path = workspace_file(clean_ws, WIDGET_FILE)
    except ConfigError:
        return False, None
    if not path.is_file():
        return True, None
    data = json.loads(path.read_text(encoding="utf-8"))
    public_key = str(data.get("public_key") or "").strip()
    # No key = widget not activated yet: the owner gets one on the portal (S8)
    if not public_key:
        return True, None
    return True, WorkspaceSecurityConfig(
        workspace_id=str(data.get("workspace_id") or clean_ws),
        public_key=public_key,
        allowed_domains=[str(d) for d in data.get("allowed_domains", [])],
    )


def get_workspace_security_config(workspace_id: str) -> WorkspaceSecurityConfig | None:
    """Retrieve workspace security configuration from `<workspace>/widget.json` with a short TTL cache."""
    clean_ws = workspace_id.strip()
    if not clean_ws:
        return None

    ttl = _widget_security_cache_ttl_seconds()
    config_dir_env = _env_raw(_ENV_WORKSPACE_CONFIG_DIR_STR, _ENV_WORKSPACE_CONFIG_DIR_BYTES)
    if ttl > 0.0:
        entry = _workspace_config_cache.get(clean_ws)
        if entry is not None:
            expires_at, cached_env_dir, cached_cfg = entry
            if cached_env_dir == config_dir_env and time.monotonic() < expires_at:
                return cached_cfg
        with _cache_lock:
            gen = _cache_generation
    else:
        gen = -1

    cacheable, config = _load_workspace_security_config_from_disk(clean_ws)

    if ttl > 0.0 and cacheable:
        expires_at = time.monotonic() + ttl
        with _cache_lock:
            if _cache_generation == gen:
                if (
                    len(_workspace_config_cache) >= _MAX_CONFIG_CACHE_ENTRIES
                    and clean_ws not in _workspace_config_cache
                ):
                    now = time.monotonic()
                    expired_keys = [k for k, (exp, _, _) in _workspace_config_cache.items() if now >= exp]
                    for k in expired_keys:
                        _workspace_config_cache.pop(k, None)
                if len(_workspace_config_cache) < _MAX_CONFIG_CACHE_ENTRIES or clean_ws in _workspace_config_cache:
                    _workspace_config_cache[clean_ws] = (expires_at, config_dir_env, config)

    return config


def _extract_header_domain(origin_header: str | None, referer_header: str | None) -> str:
    """Extract normalized domain from Origin or Referer header when present and non-null."""
    if origin_header:
        raw_origin = origin_header.strip()
        if raw_origin and raw_origin.lower() != "null":
            cleaned = clean_domain(raw_origin)
            if cleaned:
                return cleaned
    if referer_header:
        raw_referer = referer_header.strip()
        if raw_referer and raw_referer.lower() != "null":
            cleaned = clean_domain(raw_referer)
            if cleaned:
                return cleaned
    return ""


def verify_widget_access(
    workspace_id: str,
    public_key: str | None,
    host_domain: str | None,
    *,
    origin_header: str | None = None,
    referer_header: str | None = None,
) -> WorkspaceSecurityConfig:
    """Enforce workspace public key matching and domain allowlist (BizCare §6, de_tai_03 §1.5).

    When `origin_header` or `referer_header` is present, it is verified against the workspace
    allowlist instead of trusting only the caller-supplied `host_domain` query parameter.

    Raises:
        UnauthorizedError: When public key is missing or invalid.
        ForbiddenError: When domain is not in the workspace allowlist.
    """
    config = get_workspace_security_config(workspace_id)
    if config is None:
        _log_widget_security_event(
            "widget_access_rejected",
            "access_workspace_inactive",
            workspace_id=workspace_id,
            detail="workspace not found or widget inactive",
        )
        raise ForbiddenError(detail=f"Workspace '{workspace_id}' không tồn tại hoặc chưa được kích hoạt widget.")

    # 1. Verify public key (constant-time comparison)
    if not public_key or not hmac.compare_digest(public_key.strip(), config.public_key):
        _log_widget_security_event(
            "widget_access_rejected",
            "access_invalid_public_key",
            workspace_id=workspace_id,
            public_key_present=bool(public_key and public_key.strip()),
            detail="invalid public key",
        )
        raise UnauthorizedError(
            detail=(
                f"Public key không hợp lệ cho workspace '{workspace_id}'. Vui lòng kiểm tra thuộc tính data-public-key."
            )
        )

    # 2. Verify domain allowlist (Origin/Referer header takes precedence; explicit query domain also checked)
    header_domain = _extract_header_domain(origin_header, referer_header)
    query_domain = clean_domain(host_domain)

    domains_to_verify: list[str] = []
    if header_domain:
        domains_to_verify.append(header_domain)
        if query_domain and query_domain != header_domain:
            domains_to_verify.append(query_domain)
    elif query_domain:
        domains_to_verify.append(query_domain)
    else:
        _log_widget_security_event(
            "widget_access_rejected",
            "access_missing_embed_domain",
            workspace_id=workspace_id,
            detail="missing embed domain",
        )
        raise ForbiddenError(
            detail=(
                f"Thiếu tên miền nhúng (domain) hợp lệ cho workspace '{workspace_id}' "
                "theo quy định an toàn BizCare §6 & de_tai_03 §1.5."
            )
        )

    for candidate in domains_to_verify:
        if not is_domain_allowed(candidate, config.allowed_domains):
            _log_widget_security_event(
                "widget_access_rejected",
                "access_disallowed_embed_domain",
                workspace_id=workspace_id,
                domain=candidate,
                detail=f"disallowed embed domain (domain={candidate})",
            )
            raise ForbiddenError(
                detail=(
                    f"Tên miền '{candidate}' không nằm trong danh sách được phép nhúng (domain allowlist) "
                    f"của workspace '{workspace_id}' theo quy định an toàn BizCare §6 & de_tai_03 §1.5."
                )
            )

    return config


def _widget_session_ttl_seconds() -> int:
    global _last_session_ttl_raw, _last_session_ttl_value
    raw = _env_raw(WIDGET_SESSION_TTL_ENV, _ENV_SESSION_TTL_BYTES)
    if raw is None:
        return DEFAULT_WIDGET_SESSION_TTL_SECONDS
    if raw == _last_session_ttl_raw:
        return _last_session_ttl_value
    text = raw.decode("utf-8", errors="ignore").strip() if isinstance(raw, bytes) else raw.strip()
    value = DEFAULT_WIDGET_SESSION_TTL_SECONDS
    if text:
        try:
            parsed = int(text)
            if parsed > 0:
                value = parsed
            else:
                _log_widget_security_event(
                    "widget_config_invalid",
                    "invalid_session_ttl_config",
                    env_var=WIDGET_SESSION_TTL_ENV,
                    fallback_seconds=DEFAULT_WIDGET_SESSION_TTL_SECONDS,
                )
        except ValueError:
            _log_widget_security_event(
                "widget_config_invalid",
                "invalid_session_ttl_config",
                env_var=WIDGET_SESSION_TTL_ENV,
                fallback_seconds=DEFAULT_WIDGET_SESSION_TTL_SECONDS,
            )
    _last_session_ttl_raw = raw
    _last_session_ttl_value = value
    return value


def _signing_key_cache_key() -> tuple[str, str | bytes | None]:
    if get_checkpoint_base_dir is _DEFAULT_GET_CHECKPOINT_BASE_DIR:
        return ("env", _env_raw(_ENV_CHECKPOINT_DIR_STR, _ENV_CHECKPOINT_DIR_BYTES))
    return ("custom", str(get_checkpoint_base_dir() / WIDGET_SESSION_KEY_FILE))


def _load_or_create_local_signing_key() -> bytes:
    base = get_checkpoint_base_dir()
    path = base / WIDGET_SESSION_KEY_FILE
    resolved_path = str(path.resolve())
    try:
        key = path.read_bytes().strip()
        should_warn = False
        with _cache_lock:
            if resolved_path not in _warned_signing_key_paths:
                _warned_signing_key_paths.add(resolved_path)
                should_warn = True
        if should_warn:
            logger.warning(
                "%s is unset; using existing local widget signing key file at %s",
                WIDGET_SESSION_SECRET_ENV,
                path,
            )
        return key
    except FileNotFoundError:
        # logging-guardrail: ignore[silent-except]: first boot creates persisted secret file below
        pass

    base.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        generated = secrets.token_hex(32).encode("ascii")
        with os.fdopen(fd, "wb") as file:
            file.write(generated)
        with _cache_lock:
            _warned_signing_key_paths.add(resolved_path)
        logger.warning(
            "%s is unset; generated local widget signing key file at %s",
            WIDGET_SESSION_SECRET_ENV,
            path,
        )
        return generated
    except FileExistsError:
        key = path.read_bytes().strip()
        should_warn = False
        with _cache_lock:
            if resolved_path not in _warned_signing_key_paths:
                _warned_signing_key_paths.add(resolved_path)
                should_warn = True
        if should_warn:
            logger.warning(
                "%s is unset; using existing local widget signing key file at %s",
                WIDGET_SESSION_SECRET_ENV,
                path,
            )
        return key


def _get_widget_signing_key() -> bytes:
    """Return the HMAC-SHA256 signing secret for widget session tokens.

    Reads `WIDGET_SESSION_SECRET` when configured; otherwise lazily creates a local
    0o600 key file inside the checkpoint directory and caches it in memory for a short TTL.
    """
    global _last_env_secret_raw, _last_env_secret_bytes
    raw_secret = _env_raw(WIDGET_SESSION_SECRET_ENV, _ENV_SESSION_SECRET_BYTES)
    if raw_secret:
        if raw_secret == _last_env_secret_raw:
            if _last_env_secret_bytes:
                return _last_env_secret_bytes
        else:
            stripped = raw_secret.strip() if isinstance(raw_secret, bytes) else raw_secret.strip().encode("utf-8")
            _last_env_secret_raw = raw_secret
            _last_env_secret_bytes = stripped
            if stripped:
                return stripped

    ttl = _widget_security_cache_ttl_seconds()
    if ttl <= 0.0:
        return _load_or_create_local_signing_key()

    cache_key = _signing_key_cache_key()
    entry = _signing_key_cache.get(cache_key)
    if entry is not None and time.monotonic() < entry[0]:
        return entry[1]

    with _signing_key_lock:
        now = time.monotonic()
        with _cache_lock:
            entry = _signing_key_cache.get(cache_key)
            if entry is not None and now < entry[0]:
                return entry[1]
            gen = _cache_generation

        key = _load_or_create_local_signing_key()
        expires_at = time.monotonic() + ttl
        with _cache_lock:
            if _cache_generation == gen:
                _signing_key_cache[cache_key] = (expires_at, key)
        return key


def public_key_fingerprint(public_key: str) -> str:
    """Return a short SHA-256 hex fingerprint of the workspace public key."""
    return hashlib.sha256(public_key.strip().encode("utf-8")).hexdigest()[:_PUBLIC_KEY_HASH_HEX_LEN]


def generate_widget_session_id() -> str:
    """Generate a high-entropy, URL-safe widget session ID that never collides with Messenger IDs."""
    return f"{WIDGET_SESSION_ID_PREFIX}{secrets.token_urlsafe(18)}"


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(data: str) -> bytes:
    padding = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode((data + padding).encode("ascii"))


def _sign_payload(encoded_payload: str, key: bytes) -> str:
    mac = hmac.new(key, encoded_payload.encode("ascii"), hashlib.sha256).digest()
    return _b64url_encode(mac)


def issue_widget_session_token(
    workspace_id: str,
    public_key: str,
    *,
    session_id: str | None = None,
    ttl_seconds: int | None = None,
    now_ts: int | None = None,
) -> IssuedWidgetSession:
    """Issue a signed, expiring HMAC-SHA256 widget session token bound to workspace, session, and key state."""
    clean_ws = workspace_id.strip()
    if not clean_ws:
        raise BadRequestError(detail="workspace_id không được để trống.")

    resolved_sid = (session_id or "").strip() or generate_widget_session_id()
    if conversation_channel(resolved_sid) != Channel.WIDGET:
        raise BadRequestError(
            detail="session_id này thuộc kênh Messenger, widget không được dùng.",
            invalid_params=[{"name": "session_id", "reason": "Reserved for the Messenger channel"}],
        )

    issued_at = int(datetime.now(UTC).timestamp()) if now_ts is None else int(now_ts)
    ttl = _widget_session_ttl_seconds() if ttl_seconds is None else int(ttl_seconds)
    expires_at = issued_at + max(1, ttl)

    payload = {
        "v": WIDGET_SESSION_TOKEN_VERSION,
        "typ": WIDGET_SESSION_TOKEN_TYPE,
        "ws": clean_ws,
        "sid": resolved_sid,
        "pkh": public_key_fingerprint(public_key),
        "iat": issued_at,
        "exp": expires_at,
    }
    encoded_payload = _b64url_encode(
        json.dumps(payload, separators=(",", ":"), sort_keys=True, ensure_ascii=True).encode("utf-8")
    )
    signature = _sign_payload(encoded_payload, _get_widget_signing_key())
    return IssuedWidgetSession(
        session_id=resolved_sid,
        token=f"{encoded_payload}.{signature}",
        expires_at=datetime.fromtimestamp(expires_at, tz=UTC).isoformat(),
    )


def verify_widget_session_token(
    token: str | None,
    *,
    allow_expired_within_seconds: int = 0,
    now_ts: int | None = None,
    workspace_config: WorkspaceSecurityConfig | None = None,
) -> WidgetSessionClaims:
    """Verify a signed widget session token and check workspace active public-key state.

    Raises:
        UnauthorizedError: On missing, malformed, tampered, expired, or key-revoked tokens.
    """
    hint_ws = workspace_config.workspace_id if workspace_config is not None else None
    raw = (token or "").strip()
    if not raw or "." not in raw:
        _log_widget_security_event(
            "widget_token_rejected",
            "token_missing_or_malformed",
            workspace_id=hint_ws,
            token_present=bool(raw),
        )
        raise UnauthorizedError(detail="Thiếu hoặc sai định dạng widget session token.")

    parts = raw.split(".")
    if len(parts) != 2 or not parts[0] or not parts[1]:
        _log_widget_security_event(
            "widget_token_rejected",
            "token_invalid_structure",
            workspace_id=hint_ws,
            part_count=len(parts),
        )
        raise UnauthorizedError(detail="Widget session token không hợp lệ.")

    encoded_payload, provided_sig = parts
    expected_sig = _sign_payload(encoded_payload, _get_widget_signing_key())
    if not hmac.compare_digest(provided_sig, expected_sig):
        _log_widget_security_event(
            "widget_token_rejected",
            "token_invalid_signature",
            workspace_id=hint_ws,
        )
        raise UnauthorizedError(detail="Chữ ký widget session token không hợp lệ.")

    try:
        payload = json.loads(_b64url_decode(encoded_payload).decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        _log_widget_security_event(
            "widget_token_rejected",
            "token_corrupted_payload",
            workspace_id=hint_ws,
            error_type=type(exc).__name__,
        )
        raise UnauthorizedError(detail="Nội dung widget session token bị hỏng.") from exc

    if not isinstance(payload, dict):
        _log_widget_security_event(
            "widget_token_rejected",
            "token_invalid_payload_type",
            workspace_id=hint_ws,
            payload_type=type(payload).__name__,
        )
        raise UnauthorizedError(detail="Nội dung widget session token không hợp lệ.")

    if payload.get("v") != WIDGET_SESSION_TOKEN_VERSION or payload.get("typ") != WIDGET_SESSION_TOKEN_TYPE:
        _log_widget_security_event(
            "widget_token_rejected",
            "token_unsupported_version_or_type",
            workspace_id=str(payload.get("ws") or "").strip() or hint_ws,
            token_version=payload.get("v"),
            token_type=payload.get("typ"),
        )
        raise UnauthorizedError(detail="Loại widget session token không được hỗ trợ.")

    workspace_id = str(payload.get("ws") or "").strip()
    session_id = str(payload.get("sid") or "").strip()
    pkh = str(payload.get("pkh") or "").strip()
    raw_iat = payload.get("iat")
    raw_exp = payload.get("exp")

    if not workspace_id or not session_id or not pkh or not isinstance(raw_iat, int) or not isinstance(raw_exp, int):
        _log_widget_security_event(
            "widget_token_rejected",
            "token_missing_required_claims",
            workspace_id=workspace_id or hint_ws,
            has_workspace_id=bool(workspace_id),
            has_session_id=bool(session_id),
            has_pkh=bool(pkh),
        )
        raise UnauthorizedError(detail="Thiếu thông tin bắt buộc trong widget session token.")

    if conversation_channel(session_id) != Channel.WIDGET:
        _log_widget_security_event(
            "widget_token_rejected",
            "token_invalid_session_channel",
            workspace_id=workspace_id,
            session_id=session_id,
        )
        raise UnauthorizedError(detail="session_id trong token không hợp lệ cho kênh widget.")

    current_ts = int(datetime.now(UTC).timestamp()) if now_ts is None else int(now_ts)
    grace = max(0, int(allow_expired_within_seconds))
    if current_ts >= raw_exp + grace:
        _log_widget_security_event(
            "widget_token_rejected",
            "token_expired",
            workspace_id=workspace_id,
            session_id=session_id,
            expired_by_seconds=current_ts - raw_exp,
            grace_seconds=grace,
        )
        raise UnauthorizedError(detail="Phiên widget đã hết hạn. Vui lòng khởi tạo lại phiên.")

    if workspace_config is not None and workspace_config.workspace_id == workspace_id:
        config: WorkspaceSecurityConfig | None = workspace_config
    else:
        config = get_workspace_security_config(workspace_id)
    if config is None:
        _log_widget_security_event(
            "widget_token_rejected",
            "token_workspace_inactive",
            workspace_id=workspace_id,
            session_id=session_id,
        )
        raise UnauthorizedError(detail="Workspace không tồn tại hoặc widget đã bị tắt.")

    active_pkh = public_key_fingerprint(config.public_key)
    if not hmac.compare_digest(pkh, active_pkh):
        _log_widget_security_event(
            "widget_token_rejected",
            "token_public_key_revoked",
            workspace_id=workspace_id,
            session_id=session_id,
        )
        raise UnauthorizedError(detail="Public key của workspace đã thay đổi. Vui lòng tải lại widget.")

    return WidgetSessionClaims(
        workspace_id=config.workspace_id,
        session_id=session_id,
        public_key_hash=pkh,
        issued_at=raw_iat,
        expires_at=raw_exp,
    )


def resolve_refreshable_session_id(
    previous_token: str | None,
    workspace_id: str,
    *,
    workspace_config: WorkspaceSecurityConfig | None = None,
) -> str | None:
    """Return the verified session_id from a prior widget token if it belongs to this workspace and key."""
    if not previous_token or not previous_token.strip():
        return None
    try:
        claims = verify_widget_session_token(
            previous_token,
            allow_expired_within_seconds=DEFAULT_WIDGET_SESSION_REFRESH_GRACE_SECONDS,
            workspace_config=workspace_config,
        )
    except UnauthorizedError:
        _log_widget_security_event(
            "widget_refresh_dropped",
            "refresh_token_invalid",
            workspace_id=workspace_id,
        )
        return None
    if claims.workspace_id != workspace_id:
        _log_widget_security_event(
            "widget_refresh_dropped",
            "refresh_cross_workspace_replay",
            workspace_id=workspace_id,
            session_id=claims.session_id,
            token_workspace_id=claims.workspace_id,
        )
        return None
    return claims.session_id
