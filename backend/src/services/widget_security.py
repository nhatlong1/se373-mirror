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
import os
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime

from core.config import (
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

logger = logging.getLogger(__name__)

WIDGET_SESSION_TOKEN_VERSION = 1
WIDGET_SESSION_TOKEN_TYPE = "widget_session"
WIDGET_SESSION_ID_PREFIX = "wsess-"
WIDGET_SESSION_TTL_ENV = "WIDGET_SESSION_TTL_SECONDS"
_PUBLIC_KEY_HASH_HEX_LEN = 32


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

    # Remove path if present
    if "/" in d:
        d = d.split("/", 1)[0]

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


def get_workspace_security_config(workspace_id: str) -> WorkspaceSecurityConfig | None:
    """Retrieve workspace security configuration from `<workspace>/widget.json`."""
    clean_ws = workspace_id.strip()
    if not clean_ws:
        return None
    try:
        path = workspace_file(clean_ws, WIDGET_FILE)
    except ConfigError:
        return None
    if not path.is_file():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    public_key = str(data.get("public_key") or "").strip()
    # No key = widget not activated yet: the owner gets one on the portal (S8)
    if not public_key:
        return None
    return WorkspaceSecurityConfig(
        workspace_id=str(data.get("workspace_id") or clean_ws),
        public_key=public_key,
        allowed_domains=[str(d) for d in data.get("allowed_domains", [])],
    )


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
        logger.warning(
            "Widget access rejected: workspace not found or widget inactive (workspace_id=%s)",
            workspace_id,
        )
        raise ForbiddenError(detail=f"Workspace '{workspace_id}' không tồn tại hoặc chưa được kích hoạt widget.")

    # 1. Verify public key (constant-time comparison)
    if not public_key or not hmac.compare_digest(public_key.strip(), config.public_key):
        logger.warning(
            "Widget access rejected: invalid public key (workspace_id=%s)",
            workspace_id,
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
        logger.warning(
            "Widget access rejected: missing embed domain (workspace_id=%s)",
            workspace_id,
        )
        raise ForbiddenError(
            detail=(
                f"Thiếu tên miền nhúng (domain) hợp lệ cho workspace '{workspace_id}' "
                "theo quy định an toàn BizCare §6 & de_tai_03 §1.5."
            )
        )

    for candidate in domains_to_verify:
        if not is_domain_allowed(candidate, config.allowed_domains):
            logger.warning(
                "Widget access rejected: disallowed embed domain (workspace_id=%s, domain=%s)",
                workspace_id,
                candidate,
            )
            raise ForbiddenError(
                detail=(
                    f"Tên miền '{candidate}' không nằm trong danh sách được phép nhúng (domain allowlist) "
                    f"của workspace '{workspace_id}' theo quy định an toàn BizCare §6 & de_tai_03 §1.5."
                )
            )

    return config


def _widget_session_ttl_seconds() -> int:
    raw = (os.getenv(WIDGET_SESSION_TTL_ENV) or "").strip()
    if raw:
        try:
            parsed = int(raw)
            if parsed > 0:
                return parsed
        except ValueError:
            pass
    return DEFAULT_WIDGET_SESSION_TTL_SECONDS


def _get_widget_signing_key() -> bytes:
    """Return the HMAC-SHA256 signing secret for widget session tokens.

    Reads `WIDGET_SESSION_SECRET` when configured; otherwise lazily creates a local
    0o600 key file inside the checkpoint directory so dev/test runs work out of the box.
    """
    env_secret = (os.getenv(WIDGET_SESSION_SECRET_ENV) or "").strip()
    if env_secret:
        return env_secret.encode("utf-8")

    base = get_checkpoint_base_dir()
    base.mkdir(parents=True, exist_ok=True)
    path = base / WIDGET_SESSION_KEY_FILE
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "wb") as file:
            file.write(secrets.token_hex(32).encode("ascii"))
        logger.warning(
            "%s is unset; generated local widget signing key file at %s",
            WIDGET_SESSION_SECRET_ENV,
            path,
        )
    except FileExistsError:
        logger.warning(
            "%s is unset; using existing local widget signing key file at %s",
            WIDGET_SESSION_SECRET_ENV,
            path,
        )
    return path.read_bytes().strip()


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
) -> WidgetSessionClaims:
    """Verify a signed widget session token and check workspace active public-key state.

    Raises:
        UnauthorizedError: On missing, malformed, tampered, expired, or key-revoked tokens.
    """
    raw = (token or "").strip()
    if not raw or "." not in raw:
        raise UnauthorizedError(detail="Thiếu hoặc sai định dạng widget session token.")

    parts = raw.split(".")
    if len(parts) != 2 or not parts[0] or not parts[1]:
        raise UnauthorizedError(detail="Widget session token không hợp lệ.")

    encoded_payload, provided_sig = parts
    expected_sig = _sign_payload(encoded_payload, _get_widget_signing_key())
    if not hmac.compare_digest(provided_sig, expected_sig):
        raise UnauthorizedError(detail="Chữ ký widget session token không hợp lệ.")

    try:
        payload = json.loads(_b64url_decode(encoded_payload).decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise UnauthorizedError(detail="Nội dung widget session token bị hỏng.") from exc

    if not isinstance(payload, dict):
        raise UnauthorizedError(detail="Nội dung widget session token không hợp lệ.")

    if payload.get("v") != WIDGET_SESSION_TOKEN_VERSION or payload.get("typ") != WIDGET_SESSION_TOKEN_TYPE:
        raise UnauthorizedError(detail="Loại widget session token không được hỗ trợ.")

    workspace_id = str(payload.get("ws") or "").strip()
    session_id = str(payload.get("sid") or "").strip()
    pkh = str(payload.get("pkh") or "").strip()
    raw_iat = payload.get("iat")
    raw_exp = payload.get("exp")

    if not workspace_id or not session_id or not pkh or not isinstance(raw_iat, int) or not isinstance(raw_exp, int):
        raise UnauthorizedError(detail="Thiếu thông tin bắt buộc trong widget session token.")

    if conversation_channel(session_id) != Channel.WIDGET:
        raise UnauthorizedError(detail="session_id trong token không hợp lệ cho kênh widget.")

    current_ts = int(datetime.now(UTC).timestamp()) if now_ts is None else int(now_ts)
    grace = max(0, int(allow_expired_within_seconds))
    if current_ts >= raw_exp + grace:
        raise UnauthorizedError(detail="Phiên widget đã hết hạn. Vui lòng khởi tạo lại phiên.")

    config = get_workspace_security_config(workspace_id)
    if config is None:
        raise UnauthorizedError(detail="Workspace không tồn tại hoặc widget đã bị tắt.")

    active_pkh = public_key_fingerprint(config.public_key)
    if not hmac.compare_digest(pkh, active_pkh):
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
) -> str | None:
    """Return the verified session_id from a prior widget token if it belongs to this workspace and key."""
    if not previous_token or not previous_token.strip():
        return None
    try:
        claims = verify_widget_session_token(
            previous_token,
            allow_expired_within_seconds=DEFAULT_WIDGET_SESSION_REFRESH_GRACE_SECONDS,
        )
    except UnauthorizedError:
        return None
    if claims.workspace_id != workspace_id:
        return None
    return claims.session_id
