"""Authentication and workspace service implementing user management, sessions, and RBAC.

- SQLite-backed with thread-safety and in-memory test support.
- PBKDF2-HMAC-SHA256 password hashing.
- Enforces multi-tenant workspace isolation and role boundaries (BizCare §5.1, §6).
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import secrets
import sqlite3
import threading
import unicodedata
from collections.abc import Generator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal

from core.config import get_settings
from core.exceptions import BadRequestError, ForbiddenError, NotFoundError, UnauthorizedError
from schemas.auth import (
    SessionInfo,
    StaffMember,
    User,
    UserRole,
    WorkspaceCreateRequest,
    WorkspaceInfo,
    validate_workspace_slug,
)
from services.auth_cache import AuthSessionCache

logger = logging.getLogger(__name__)

DEFAULT_AUTH_DB = Path(__file__).resolve().parents[3] / "data" / "auth.db"
AUTH_FIXTURES_PATH = Path(__file__).resolve().with_name("auth_fixtures.json")
AUTH_DB_PATH = (os.getenv("AUTH_DB_PATH") or "").strip() or str(DEFAULT_AUTH_DB)
APP_ENV = (os.getenv("APP_ENV") or "development").strip().lower()
_DEV_SEED_ALLOWED_ENVS = frozenset({"development", "dev", "test", "testing", "local"})


def _parse_bool_env(raw: str | None) -> bool | None:
    """Parse an optional boolean environment variable value, failing closed on invalid input."""
    if raw is None or not raw.strip():
        return None
    normalized = raw.strip().lower()
    if normalized in ("1", "true", "yes", "on"):
        return True
    return False


_RAW_ENABLE_DEV_AUTH_FIXTURES = _parse_bool_env(os.getenv("ENABLE_DEV_AUTH_FIXTURES"))
ENABLE_DEV_AUTH_FIXTURES: bool = (
    False
    if APP_ENV not in _DEV_SEED_ALLOWED_ENVS
    else (True if _RAW_ENABLE_DEV_AUTH_FIXTURES is None else _RAW_ENABLE_DEV_AUTH_FIXTURES)
)


def _is_dev_seed_env() -> bool:
    """Return True only when the active application environment explicitly permits dev seeding."""
    if APP_ENV not in _DEV_SEED_ALLOWED_ENVS:
        return False
    try:
        return get_settings().app_env.strip().lower() in _DEV_SEED_ALLOWED_ENVS
    except Exception:
        logger.debug("Failed to read settings in _is_dev_seed_env; failing closed", exc_info=True)
        return False


AUTH_SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    user_id TEXT PRIMARY KEY,
    username TEXT UNIQUE NOT NULL,
    email TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    salt TEXT NOT NULL,
    role TEXT NOT NULL,
    full_name TEXT NOT NULL,
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS workspaces (
    workspace_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    owner_id TEXT NOT NULL,
    greeting TEXT,
    hotline TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS user_workspaces (
    user_id TEXT NOT NULL,
    workspace_id TEXT NOT NULL,
    role TEXT NOT NULL,
    PRIMARY KEY (user_id, workspace_id),
    FOREIGN KEY (user_id) REFERENCES users(user_id),
    FOREIGN KEY (workspace_id) REFERENCES workspaces(workspace_id)
);

CREATE TABLE IF NOT EXISTS sessions (
    token TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY (user_id) REFERENCES users(user_id)
);

CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);
CREATE INDEX IF NOT EXISTS idx_sessions_expires_at ON sessions(expires_at);
CREATE INDEX IF NOT EXISTS idx_user_ws_user ON user_workspaces(user_id);
CREATE INDEX IF NOT EXISTS idx_user_ws_workspace ON user_workspaces(workspace_id);
"""


def hash_password(password: str, salt: str) -> str:
    """Hash password using PBKDF2-HMAC-SHA256 without regex."""
    return hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt.encode("utf-8"),
        iterations=100_000,
    ).hex()


def slugify_workspace_name(name: str) -> str:
    """Derive an S3-compatible lowercase workspace slug from a display name without regex."""
    replaced = name.replace("đ", "d").replace("Đ", "D")
    decomposed = unicodedata.normalize("NFD", replaced)
    folded = "".join(c for c in decomposed if unicodedata.category(c) != "Mn").lower()

    parts: list[str] = []
    current: list[str] = []
    for ch in folded:
        if ("a" <= ch <= "z") or ("0" <= ch <= "9"):
            current.append(ch)
        else:
            if current:
                parts.append("".join(current))
                current = []
    if current:
        parts.append("".join(current))

    slug = "-".join(parts)[:54].strip("-")
    if len(slug) < 3:
        suffix = secrets.token_hex(3)
        slug = f"ws-{slug}-{suffix}".strip("-") if slug else f"ws-{suffix}"
    return slug


def _session_id_for_token(token: str) -> str:
    """Derive a short, non-reversible public identifier for a session token."""
    return hashlib.sha256(token.encode()).hexdigest()[:12]


class AuthService:
    """Authentication, authorization, and workspace membership service."""

    def __init__(
        self,
        db_path: str | Path | None = None,
        seed_fixtures: bool | None = None,
        session_cache: AuthSessionCache | None = None,
    ) -> None:
        """Initialize AuthService with SQLite storage and optional Valkey session cache."""
        if db_path is None:
            db_path = AUTH_DB_PATH
        self.db_path = str(db_path)
        self._seed_fixtures = seed_fixtures
        self._lock = threading.Lock()
        self._read_conns_lock = threading.Lock()
        self._read_local = threading.local()
        self._read_connections: set[sqlite3.Connection] = set()
        self._memory_conn: sqlite3.Connection | None = self._open_connection() if self.db_path == ":memory:" else None
        self._session_cache = session_cache if session_cache is not None else self._build_default_session_cache()
        self._ensure_db()

    @staticmethod
    def _build_default_session_cache() -> AuthSessionCache:
        """Build an AuthSessionCache from application settings, degrading cleanly when unconfigured."""
        try:
            settings = get_settings()
            return AuthSessionCache.from_url(
                settings.valkey_url,
                cache_ttl_seconds=settings.auth_session_cache_ttl_seconds,
                socket_timeout_seconds=settings.valkey_socket_timeout_seconds,
            )
        except Exception:
            logger.warning(
                "Failed to initialize default AuthSessionCache; falling back to disabled session cache",
                exc_info=True,
            )
            return AuthSessionCache(client=None)

    def _should_seed_fixtures(self) -> bool:
        """Return True only when non-production dev fixture seeding is enabled."""
        if not _is_dev_seed_env():
            return False
        if self._seed_fixtures is not None:
            return self._seed_fixtures
        return ENABLE_DEV_AUTH_FIXTURES

    def _open_connection(
        self,
        *,
        isolation_level: Literal["DEFERRED", "EXCLUSIVE", "IMMEDIATE"] | None = "DEFERRED",
    ) -> sqlite3.Connection:
        """Open a SQLite connection configured with row factory and busy timeout."""
        conn = sqlite3.connect(
            self.db_path,
            timeout=5.0,
            check_same_thread=False,
            isolation_level=isolation_level,
        )
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=5000")
        return conn

    def _get_connection(self) -> sqlite3.Connection:
        """Establish SQLite database connection."""
        if self._memory_conn is not None:
            return self._memory_conn
        return self._open_connection()

    def _get_thread_read_connection(self) -> sqlite3.Connection:
        """Return a persistent per-thread SQLite read connection for file-backed WAL databases."""
        local = self._read_local
        conn: sqlite3.Connection | None = getattr(local, "conn", None)
        if conn is not None:
            return conn

        conn = self._open_connection(isolation_level=None)
        with self._read_conns_lock:
            self._read_connections.add(conn)
            self._read_local.conn = conn
        return conn

    def _discard_thread_read_connection(self, conn: sqlite3.Connection) -> None:
        """Roll back, untrack, and close a broken thread-local read connection."""
        with self._read_conns_lock:
            if getattr(self._read_local, "conn", None) is conn:
                self._read_local.conn = None
            self._read_connections.discard(conn)
        try:
            if conn.in_transaction:
                conn.rollback()
        except sqlite3.Error:
            logger.debug("Ignoring sqlite3 error while rolling back discarded read connection", exc_info=True)
        try:
            conn.close()
        except sqlite3.Error:
            logger.debug("Ignoring sqlite3 error while closing discarded read connection", exc_info=True)

    @contextmanager
    def _connect(self) -> Generator[sqlite3.Connection]:
        """Yield a SQLite connection within a transaction and close file-backed connections on exit."""
        if self._memory_conn is not None:
            with self._memory_conn as conn:
                yield conn
            return

        conn = self._open_connection()
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    @contextmanager
    def _read_connection(self) -> Generator[sqlite3.Connection]:
        """Yield a read connection: thread-local reused for WAL file DBs, serialized for :memory: DBs."""
        if self._memory_conn is not None:
            with self._lock, self._connect() as conn:
                yield conn
            return

        conn = self._get_thread_read_connection()
        try:
            yield conn
        except (sqlite3.OperationalError, sqlite3.DatabaseError):
            self._discard_thread_read_connection(conn)
            raise
        finally:
            if getattr(self._read_local, "conn", None) is conn:
                try:
                    if conn.in_transaction:
                        conn.rollback()
                except sqlite3.Error:
                    self._discard_thread_read_connection(conn)

    def close(self) -> None:
        """Close all cached thread-local read connections and any shared in-memory connection."""
        with self._read_conns_lock:
            read_conns = list(self._read_connections)
            self._read_connections.clear()
            self._read_local = threading.local()

        for conn in read_conns:
            try:
                if conn.in_transaction:
                    conn.rollback()
            except sqlite3.Error:
                logger.debug("Ignoring sqlite3 error while rolling back auth read connection", exc_info=True)
            try:
                conn.close()
            except sqlite3.Error:
                logger.debug("Ignoring sqlite3 error while closing auth read connection", exc_info=True)

        with self._lock:
            if self._memory_conn is not None:
                try:
                    self._memory_conn.close()
                except sqlite3.Error:
                    logger.debug("Ignoring sqlite3 error while closing in-memory auth connection", exc_info=True)
                self._memory_conn = None

    def _ensure_db(self) -> None:
        """Initialize database schema and conditionally seed default dev fixtures."""
        if self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)

        with self._lock:
            with self._connect() as conn:
                if self.db_path != ":memory:":
                    conn.execute("PRAGMA journal_mode=WAL")
                conn.executescript(AUTH_SCHEMA)
                cols = {row[1] for row in conn.execute("PRAGMA table_info(users)").fetchall()}
                if "is_active" not in cols:
                    conn.execute("ALTER TABLE users ADD COLUMN is_active INTEGER NOT NULL DEFAULT 1")
                if self._should_seed_fixtures():
                    self._seed_default_fixtures(conn)
                conn.commit()

    def _seed_default_fixtures(self, conn: sqlite3.Connection) -> None:
        """Seed preconfigured workspace fixtures from auth_fixtures.json if absent."""
        if not AUTH_FIXTURES_PATH.is_file():
            return
        fixtures = json.loads(AUTH_FIXTURES_PATH.read_text(encoding="utf-8"))
        cursor = conn.cursor()
        now_iso = datetime.now(UTC).isoformat()

        # Seed pre-configured business owners, staff, and customers
        for u in fixtures.get("users", []):
            user_id = u["user_id"]
            uname = u["username"]
            email = u["email"]
            salt = u["salt"]
            name = u["full_name"]
            role = u["role"]
            cursor.execute("SELECT user_id FROM users WHERE username = ?", (uname,))
            if not cursor.fetchone():
                pw_hash = hash_password("password123", salt)
                cursor.execute(
                    """
                    INSERT INTO users (user_id, username, email, password_hash, salt, role, full_name, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (user_id, uname, email, pw_hash, salt, role, name, now_iso),
                )

        # Seed default workspaces
        for ws in fixtures.get("workspaces", []):
            ws_id = ws["workspace_id"]
            ws_name = ws["name"]
            owner_id = ws["owner_id"]
            greeting = ws["greeting"]
            hotline = ws["hotline"]
            cursor.execute("SELECT workspace_id FROM workspaces WHERE workspace_id = ?", (ws_id,))
            if not cursor.fetchone():
                cursor.execute(
                    """
                    INSERT INTO workspaces (workspace_id, name, owner_id, greeting, hotline, created_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (ws_id, ws_name, owner_id, greeting, hotline, now_iso),
                )
                # Ensure owner has workspace binding
                cursor.execute(
                    """
                    INSERT OR IGNORE INTO user_workspaces (user_id, workspace_id, role)
                    VALUES (?, ?, ?)
                    """,
                    (owner_id, ws_id, UserRole.OWNER.value),
                )

        # Ensure configured staff/member bindings are applied
        for binding in fixtures.get("user_workspaces", []):
            cursor.execute(
                """
                INSERT OR IGNORE INTO user_workspaces (user_id, workspace_id, role)
                VALUES (?, ?, ?)
                """,
                (binding["user_id"], binding["workspace_id"], binding["role"]),
            )

    def register_user(
        self,
        username: str,
        email: str,
        password: str,
        role: UserRole = UserRole.OWNER,
        full_name: str = "",
    ) -> User:
        """Register a new user account with role assignment."""
        cleaned_username = username.strip().lower()
        cleaned_email = email.strip().lower()
        user_id = f"usr_{secrets.token_hex(8)}"
        salt = secrets.token_hex(16)
        pw_hash = hash_password(password, salt)
        now_iso = datetime.now(UTC).isoformat()

        with self._lock:
            with self._connect() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT username, email FROM users WHERE username = ? OR email = ?",
                    (cleaned_username, cleaned_email),
                )
                existing = cursor.fetchone()
                if existing:
                    if existing["username"] == cleaned_username:
                        raise BadRequestError(detail=f"Tên đăng nhập '{cleaned_username}' đã tồn tại.")
                    raise BadRequestError(detail=f"Email '{cleaned_email}' đã được đăng ký.")

                cursor.execute(
                    """
                    INSERT INTO users (user_id, username, email, password_hash, salt, role, full_name, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        user_id,
                        cleaned_username,
                        cleaned_email,
                        pw_hash,
                        salt,
                        role.value,
                        full_name,
                        now_iso,
                    ),
                )
                conn.commit()

        logger.info(
            "Registered user %s (user_id=%s, role=%s)",
            cleaned_username,
            user_id,
            role.value,
        )
        return User(
            user_id=user_id,
            username=cleaned_username,
            email=cleaned_email,
            role=role,
            full_name=full_name,
            created_at=now_iso,
        )

    def register_user_with_workspace(
        self,
        username: str,
        email: str,
        password: str,
        role: UserRole = UserRole.OWNER,
        full_name: str = "",
        initial_workspace_id: str | None = None,
        initial_workspace_name: str | None = None,
    ) -> tuple[str, User, list[WorkspaceInfo], WorkspaceInfo | None]:
        """Atomically register user, optional initial owner workspace, and initial session."""
        cleaned_username = username.strip().lower()
        cleaned_email = email.strip().lower()
        raw_ws_id_input = (initial_workspace_id or "").strip()
        raw_ws_name_input = (initial_workspace_name or "").strip()
        wants_workspace = role == UserRole.OWNER and bool(raw_ws_name_input or raw_ws_id_input)

        ws_id = ""
        ws_name = ""
        if wants_workspace:
            ws_name = raw_ws_name_input or raw_ws_id_input
            candidate_ws_id = raw_ws_id_input or slugify_workspace_name(ws_name)
            try:
                ws_id = validate_workspace_slug(candidate_ws_id, "Workspace ID")
            except ValueError as exc:
                raise BadRequestError(detail=str(exc)) from exc

        now = datetime.now(UTC)
        now_iso = now.isoformat()
        expires_at = (now + timedelta(days=7)).isoformat()
        user_id = f"usr_{secrets.token_hex(8)}"
        salt = secrets.token_hex(16)
        pw_hash = hash_password(password, salt)
        token = secrets.token_hex(32)
        created_workspace: WorkspaceInfo | None = None

        with self._lock:
            with self._connect() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT username, email FROM users WHERE username = ? OR email = ?",
                    (cleaned_username, cleaned_email),
                )
                existing = cursor.fetchone()
                if existing:
                    if existing["username"] == cleaned_username:
                        raise BadRequestError(detail=f"Tên đăng nhập '{cleaned_username}' đã tồn tại.")
                    raise BadRequestError(detail=f"Email '{cleaned_email}' đã được đăng ký.")

                if wants_workspace:
                    cursor.execute(
                        "SELECT workspace_id FROM workspaces WHERE workspace_id = ?",
                        (ws_id,),
                    )
                    if cursor.fetchone():
                        raise BadRequestError(detail=f"Workspace '{ws_id}' đã tồn tại trong hệ thống.")

                cursor.execute(
                    """
                    INSERT INTO users (user_id, username, email, password_hash, salt, role, full_name, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        user_id,
                        cleaned_username,
                        cleaned_email,
                        pw_hash,
                        salt,
                        role.value,
                        full_name,
                        now_iso,
                    ),
                )

                if wants_workspace:
                    cursor.execute(
                        """
                        INSERT INTO workspaces (workspace_id, name, owner_id, greeting, hotline, created_at)
                        VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        (ws_id, ws_name, user_id, None, None, now_iso),
                    )
                    cursor.execute(
                        """
                        INSERT INTO user_workspaces (user_id, workspace_id, role)
                        VALUES (?, ?, ?)
                        """,
                        (user_id, ws_id, UserRole.OWNER.value),
                    )
                    created_workspace = WorkspaceInfo(
                        workspace_id=ws_id,
                        name=ws_name,
                        owner_id=user_id,
                        greeting=None,
                        hotline=None,
                        created_at=now_iso,
                    )

                cursor.execute(
                    """
                    INSERT INTO sessions (token, user_id, expires_at, created_at)
                    VALUES (?, ?, ?, ?)
                    """,
                    (token, user_id, expires_at, now_iso),
                )
                conn.commit()

        user = User(
            user_id=user_id,
            username=cleaned_username,
            email=cleaned_email,
            role=role,
            full_name=full_name,
            created_at=now_iso,
        )
        workspaces = [created_workspace] if created_workspace is not None else []
        logger.info(
            "Registered user %s (user_id=%s, role=%s, workspace=%s)",
            cleaned_username,
            user_id,
            role.value,
            ws_id or "none",
        )
        return token, user, workspaces, created_workspace

    def authenticate(
        self,
        username_or_email: str,
        password: str,
    ) -> tuple[str, User, list[WorkspaceInfo]]:
        """Authenticate user credentials and generate active session token."""
        identifier = username_or_email.strip().lower()

        with self._read_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT user_id, username, email, password_hash, salt, role, full_name, is_active, created_at
                FROM users
                WHERE username = ? OR email = ?
                """,
                (identifier, identifier),
            )
            row = cursor.fetchone()

        if not row:
            logger.warning(
                "Authentication failed: account not found (identifier_type=%s)",
                "email" if "@" in identifier else "username",
            )
            raise UnauthorizedError(detail="Tên đăng nhập hoặc mật khẩu không chính xác.")

        expected_hash = row["password_hash"]
        actual_hash = hash_password(password, row["salt"])
        if not secrets.compare_digest(expected_hash, actual_hash):
            logger.warning(
                "Authentication failed: invalid credentials (user_id=%s)",
                row["user_id"],
            )
            raise UnauthorizedError(detail="Tên đăng nhập hoặc mật khẩu không chính xác.")

        if not bool(row["is_active"]):
            logger.warning(
                "Authentication denied: inactive account (user_id=%s, role=%s)",
                row["user_id"],
                row["role"],
            )
            raise ForbiddenError(detail="Tài khoản đã bị khóa. Vui lòng liên hệ chủ doanh nghiệp.")

        token = secrets.token_hex(32)
        now = datetime.now(UTC)
        expires_at = (now + timedelta(days=7)).isoformat()
        now_iso = now.isoformat()

        with self._lock:
            with self._connect() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """
                    SELECT password_hash, is_active, full_name
                    FROM users
                    WHERE user_id = ?
                    """,
                    (row["user_id"],),
                )
                current = cursor.fetchone()
                if not current or not secrets.compare_digest(current["password_hash"], expected_hash):
                    logger.warning(
                        "Authentication failed: credentials changed during login (user_id=%s)",
                        row["user_id"],
                    )
                    raise UnauthorizedError(detail="Tên đăng nhập hoặc mật khẩu không chính xác.")
                if not bool(current["is_active"]):
                    logger.warning(
                        "Authentication denied: account deactivated during login (user_id=%s, role=%s)",
                        row["user_id"],
                        row["role"],
                    )
                    raise ForbiddenError(detail="Tài khoản đã bị khóa. Vui lòng liên hệ chủ doanh nghiệp.")

                cursor.execute(
                    """
                    INSERT INTO sessions (token, user_id, expires_at, created_at)
                    VALUES (?, ?, ?, ?)
                    """,
                    (token, row["user_id"], expires_at, now_iso),
                )

                user = User(
                    user_id=row["user_id"],
                    username=row["username"],
                    email=row["email"],
                    role=UserRole(row["role"]),
                    full_name=current["full_name"],
                    created_at=row["created_at"],
                )

                workspaces = self._load_user_workspaces(cursor, user.user_id)
                conn.commit()

        return token, user, workspaces

    def get_user_by_token(self, token: str) -> User | None:
        """Validate bearer token and resolve user context."""
        cleaned_token = token.strip()
        if not cleaned_token:
            return None

        cached_user = self._session_cache.get_session(cleaned_token)
        if cached_user is not None:
            return cached_user

        with self._read_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT s.expires_at, u.user_id, u.username, u.email, u.role, u.full_name, u.is_active, u.created_at
                FROM sessions s
                JOIN users u ON s.user_id = u.user_id
                WHERE s.token = ?
                """,
                (cleaned_token,),
            )
            row = cursor.fetchone()

        if not row:
            return None
        if not bool(row["is_active"]):
            return None

        expires_at = datetime.fromisoformat(row["expires_at"])
        if datetime.now(UTC) > expires_at:
            with self._lock:
                with self._connect() as conn:
                    conn.execute("DELETE FROM sessions WHERE token = ?", (cleaned_token,))
                    conn.commit()
            self._session_cache.evict_token(cleaned_token, user_id=row["user_id"])
            return None

        user = User(
            user_id=row["user_id"],
            username=row["username"],
            email=row["email"],
            role=UserRole(row["role"]),
            full_name=row["full_name"],
            created_at=row["created_at"],
        )
        self._session_cache.set_session(cleaned_token, user, expires_at)
        return user

    def _purge_expired_sessions_with_tokens(
        self,
        cursor: sqlite3.Cursor,
        now: datetime,
    ) -> list[tuple[str, str]]:
        """Delete expired sessions and return the removed (token, user_id) pairs."""
        now_iso = now.isoformat()
        # Expiry is compared as text: UTC ISO-8601 strings sort lexicographically by instant.
        cursor.execute(
            "DELETE FROM sessions WHERE expires_at < ? RETURNING token, user_id",
            (now_iso,),
        )
        return [(str(r["token"]), str(r["user_id"])) for r in cursor.fetchall()]

    def _purge_expired_sessions(self, cursor: sqlite3.Cursor, now: datetime) -> int:
        """Delete sessions whose expiry has elapsed and return the number removed.

        Args:
            cursor: Active SQLite cursor bound to the sessions connection.
            now: Current UTC timestamp used as the expiry cut-off.

        Returns:
            Count of deleted session rows.
        """
        expired = self._purge_expired_sessions_with_tokens(cursor, now)
        if expired:
            self._session_cache.evict_tokens(expired)
        return len(expired)

    def revoke_session(self, token: str) -> bool:
        """Delete a single session token, returning whether a session was revoked.

        Args:
            token: Raw bearer session token to revoke.

        Returns:
            True when a session row was deleted, False otherwise. Idempotent.
        """
        cleaned_token = token.strip()
        if not cleaned_token:
            return False

        user_id: str | None = None
        with self._lock:
            with self._connect() as conn:
                cursor = conn.cursor()
                cursor.execute("SELECT user_id FROM sessions WHERE token = ?", (cleaned_token,))
                row = cursor.fetchone()
                if row is not None:
                    user_id = str(row["user_id"])
                cursor.execute("DELETE FROM sessions WHERE token = ?", (cleaned_token,))
                revoked = cursor.rowcount > 0
                conn.commit()

        self._session_cache.evict_token(cleaned_token, user_id=user_id)
        return revoked

    def revoke_all_sessions(self, user_id: str, keep_token: str | None = None) -> int:
        """Delete all sessions for a user, optionally sparing the calling session.

        Args:
            user_id: Owner of the sessions to revoke.
            keep_token: Optional raw token to preserve when the caller wants to stay logged in.

        Returns:
            Count of deleted session rows.
        """
        with self._lock:
            with self._connect() as conn:
                cursor = conn.cursor()
                if keep_token is not None:
                    cursor.execute(
                        "DELETE FROM sessions WHERE user_id = ? AND token != ?",
                        (user_id, keep_token),
                    )
                else:
                    cursor.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
                revoked = cursor.rowcount
                conn.commit()

        self._session_cache.evict_user(user_id, keep_token=keep_token)
        return revoked

    def list_sessions(self, user_id: str, current_token: str | None = None) -> list[SessionInfo]:
        """List active sessions for a user, marking the caller's session.

        Args:
            user_id: Owner of the sessions to list.
            current_token: Optional raw token of the calling session.

        Returns:
            Session summaries ordered newest first. Raw tokens are never returned.
        """
        with self._lock:
            with self._connect() as conn:
                cursor = conn.cursor()
                expired_sessions = self._purge_expired_sessions_with_tokens(cursor, datetime.now(UTC))
                cursor.execute(
                    """
                    SELECT token, created_at, expires_at
                    FROM sessions
                    WHERE user_id = ?
                    ORDER BY created_at DESC
                    """,
                    (user_id,),
                )
                sessions = [
                    SessionInfo(
                        session_id=_session_id_for_token(row["token"]),
                        created_at=row["created_at"],
                        expires_at=row["expires_at"],
                        is_current=(row["token"] == current_token),
                    )
                    for row in cursor.fetchall()
                ]
                conn.commit()

        if expired_sessions:
            self._session_cache.evict_tokens(expired_sessions)
        return sessions

    def _load_user_workspaces(self, cursor: sqlite3.Cursor, user_id: str) -> list[WorkspaceInfo]:
        """Fetch workspaces accessible to a user from database cursor."""
        cursor.execute(
            """
            SELECT w.workspace_id, w.name, w.owner_id, w.greeting, w.hotline, w.created_at
            FROM workspaces w
            JOIN user_workspaces uw ON w.workspace_id = uw.workspace_id
            WHERE uw.user_id = ?
            ORDER BY w.created_at ASC
            """,
            (user_id,),
        )
        workspaces: list[WorkspaceInfo] = []
        for r in cursor.fetchall():
            workspaces.append(
                WorkspaceInfo(
                    workspace_id=r["workspace_id"],
                    name=r["name"],
                    owner_id=r["owner_id"],
                    greeting=r["greeting"],
                    hotline=r["hotline"],
                    created_at=r["created_at"],
                )
            )
        return workspaces

    def list_user_workspaces(self, user_id: str) -> list[WorkspaceInfo]:
        """Retrieve all workspaces accessible to user."""
        with self._read_connection() as conn:
            return self._load_user_workspaces(conn.cursor(), user_id)

    def create_workspace(
        self,
        user: User,
        payload: WorkspaceCreateRequest,
    ) -> WorkspaceInfo:
        """Create a new workspace record owned by the authenticated business owner."""
        if user.role != UserRole.OWNER:
            raise ForbiddenError(
                detail=(
                    "Quyền truy cập bị từ chối: Chỉ tài khoản Chủ doanh nghiệp (owner) mới có quyền tạo workspace mới."
                )
            )

        ws_id = payload.workspace_id.strip().lower()
        ws_name = payload.name.strip()
        now_iso = datetime.now(UTC).isoformat()

        with self._lock:
            with self._connect() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT workspace_id FROM workspaces WHERE workspace_id = ?",
                    (ws_id,),
                )
                if cursor.fetchone():
                    raise BadRequestError(detail=f"Workspace '{ws_id}' đã tồn tại trong hệ thống.")

                cursor.execute(
                    """
                    INSERT INTO workspaces (workspace_id, name, owner_id, greeting, hotline, created_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        ws_id,
                        ws_name,
                        user.user_id,
                        payload.greeting,
                        payload.hotline,
                        now_iso,
                    ),
                )
                cursor.execute(
                    """
                    INSERT INTO user_workspaces (user_id, workspace_id, role)
                    VALUES (?, ?, ?)
                    """,
                    (user.user_id, ws_id, UserRole.OWNER.value),
                )
                conn.commit()

        logger.info("User %s created workspace %s (%s)", user.username, ws_id, ws_name)
        return WorkspaceInfo(
            workspace_id=ws_id,
            name=ws_name,
            owner_id=user.user_id,
            greeting=payload.greeting,
            hotline=payload.hotline,
            created_at=now_iso,
        )

    def check_workspace_access(self, user: User, workspace_id: str) -> bool:
        """Check if user has authorization to access the specified workspace."""
        with self._read_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT 1 FROM user_workspaces WHERE user_id = ? AND workspace_id = ?",
                (user.user_id, workspace_id.strip()),
            )
            return cursor.fetchone() is not None

    def workspace_role(self, user: User, workspace_id: str) -> str | None:
        """The user's role inside this workspace (owner / staff), or None when not bound to it."""
        with self._read_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT role FROM user_workspaces WHERE user_id = ? AND workspace_id = ?",
                (user.user_id, workspace_id.strip()),
            )
            row = cursor.fetchone()
            return str(row["role"]) if row is not None else None

    def list_workspace_staff(self, workspace_id: str) -> list[StaffMember]:
        """List all staff accounts bound to a single workspace."""
        ws_id = workspace_id.strip().lower()
        with self._read_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT u.user_id, u.username, u.email, u.full_name, u.role, u.is_active, u.created_at
                FROM users u
                JOIN user_workspaces uw ON u.user_id = uw.user_id
                WHERE uw.workspace_id = ? AND u.role = ?
                ORDER BY u.created_at DESC, u.username ASC
                """,
                (ws_id, UserRole.STAFF.value),
            )
            rows = cursor.fetchall()
        return [
            StaffMember(
                user_id=r["user_id"],
                username=r["username"],
                email=r["email"],
                full_name=r["full_name"],
                role=UserRole(r["role"]),
                is_active=bool(r["is_active"]),
                workspace_id=ws_id,
                created_at=r["created_at"],
            )
            for r in rows
        ]

    def create_workspace_staff(
        self,
        workspace_id: str,
        *,
        username: str,
        email: str,
        password: str,
        full_name: str = "",
    ) -> StaffMember:
        """Create a new staff account directly assigned to the owner's workspace."""
        ws_id = workspace_id.strip().lower()
        uname = username.strip().lower()
        em = email.strip().lower()
        display_name = full_name.strip() or username.strip()
        user_id = f"usr_staff_{secrets.token_hex(6)}"
        salt = secrets.token_hex(16)
        pw_hash = hash_password(password, salt)
        now_iso = datetime.now(UTC).isoformat()

        with self._lock:
            with self._connect() as conn:
                cursor = conn.cursor()
                cursor.execute("SELECT 1 FROM workspaces WHERE workspace_id = ?", (ws_id,))
                if cursor.fetchone() is None:
                    raise NotFoundError(detail=f"Workspace '{ws_id}' không tồn tại.")

                cursor.execute(
                    "SELECT user_id FROM users WHERE username = ? OR email = ?",
                    (uname, em),
                )
                if cursor.fetchone():
                    raise BadRequestError(detail="Tên đăng nhập hoặc email đã được sử dụng trên hệ thống.")

                cursor.execute(
                    """
                    INSERT INTO users (
                        user_id, username, email, password_hash, salt, role, full_name, is_active, created_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?)
                    """,
                    (user_id, uname, em, pw_hash, salt, UserRole.STAFF.value, display_name, now_iso),
                )
                cursor.execute(
                    """
                    INSERT INTO user_workspaces (user_id, workspace_id, role)
                    VALUES (?, ?, ?)
                    """,
                    (user_id, ws_id, UserRole.STAFF.value),
                )
                conn.commit()

        logger.info("Created staff '%s' (%s) in workspace '%s'", uname, user_id, ws_id)
        return StaffMember(
            user_id=user_id,
            username=uname,
            email=em,
            full_name=display_name,
            role=UserRole.STAFF,
            is_active=True,
            workspace_id=ws_id,
            created_at=now_iso,
        )

    def update_workspace_staff(
        self,
        workspace_id: str,
        user_id: str,
        *,
        is_active: bool | None = None,
        password: str | None = None,
        full_name: str | None = None,
    ) -> StaffMember:
        """Lock/unlock, rename, or reset temporary password of a staff member in this workspace."""
        ws_id = workspace_id.strip().lower()
        target_id = user_id.strip()

        new_salt: str | None = None
        new_hash: str | None = None
        if password is not None:
            new_salt = secrets.token_hex(16)
            new_hash = hash_password(password, new_salt)

        revoke_sessions = False
        with self._lock:
            with self._connect() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """
                    SELECT u.user_id, u.username, u.email, u.full_name, u.role, u.is_active, u.created_at
                    FROM users u
                    JOIN user_workspaces uw ON u.user_id = uw.user_id
                    WHERE u.user_id = ? AND uw.workspace_id = ? AND u.role = ?
                    """,
                    (target_id, ws_id, UserRole.STAFF.value),
                )
                row = cursor.fetchone()
                if row is None:
                    raise NotFoundError(detail=f"Không tìm thấy nhân viên '{target_id}' trong workspace '{ws_id}'.")

                next_active = bool(row["is_active"]) if is_active is None else bool(is_active)
                next_name = row["full_name"] if full_name is None else (full_name.strip() or row["username"])

                if new_hash is not None and new_salt is not None:
                    cursor.execute(
                        "UPDATE users SET password_hash = ?, salt = ? WHERE user_id = ?",
                        (new_hash, new_salt, target_id),
                    )
                    revoke_sessions = True

                if is_active is not None or full_name is not None:
                    cursor.execute(
                        "UPDATE users SET is_active = ?, full_name = ? WHERE user_id = ?",
                        (1 if next_active else 0, next_name, target_id),
                    )
                    if not next_active:
                        revoke_sessions = True

                if revoke_sessions:
                    cursor.execute("DELETE FROM sessions WHERE user_id = ?", (target_id,))

                conn.commit()
                updated_member = StaffMember(
                    user_id=row["user_id"],
                    username=row["username"],
                    email=row["email"],
                    full_name=next_name,
                    role=UserRole(row["role"]),
                    is_active=next_active,
                    workspace_id=ws_id,
                    created_at=row["created_at"],
                )

        if revoke_sessions or full_name is not None:
            self._session_cache.evict_user(target_id)

        return updated_member

    def remove_workspace_staff(self, workspace_id: str, user_id: str) -> None:
        """Remove a staff member from the owner's workspace and revoke their active sessions."""
        ws_id = workspace_id.strip().lower()
        target_id = user_id.strip()

        with self._lock:
            with self._connect() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """
                    SELECT u.user_id
                    FROM users u
                    JOIN user_workspaces uw ON u.user_id = uw.user_id
                    WHERE u.user_id = ? AND uw.workspace_id = ? AND u.role = ?
                    """,
                    (target_id, ws_id, UserRole.STAFF.value),
                )
                if cursor.fetchone() is None:
                    raise NotFoundError(detail=f"Không tìm thấy nhân viên '{target_id}' trong workspace '{ws_id}'.")

                cursor.execute(
                    "DELETE FROM user_workspaces WHERE user_id = ? AND workspace_id = ?",
                    (target_id, ws_id),
                )
                cursor.execute("DELETE FROM sessions WHERE user_id = ?", (target_id,))
                cursor.execute(
                    "SELECT COUNT(*) FROM user_workspaces WHERE user_id = ?",
                    (target_id,),
                )
                remaining = int(cursor.fetchone()[0])
                if remaining == 0:
                    cursor.execute("UPDATE users SET is_active = 0 WHERE user_id = ?", (target_id,))
                conn.commit()

        self._session_cache.evict_user(target_id)
        logger.info("Removed staff '%s' from workspace '%s'", target_id, ws_id)

    def delete_workspace(self, workspace_id: str) -> None:
        """Remove a workspace and its user bindings from SQLite."""
        ws_id = workspace_id.strip().lower()
        with self._lock:
            with self._connect() as conn:
                cursor = conn.cursor()
                cursor.execute("SELECT user_id FROM user_workspaces WHERE workspace_id = ?", (ws_id,))
                affected_user_ids = [str(r["user_id"]) for r in cursor.fetchall()]
                cursor.execute("DELETE FROM user_workspaces WHERE workspace_id = ?", (ws_id,))
                cursor.execute("DELETE FROM workspaces WHERE workspace_id = ?", (ws_id,))
                conn.commit()

        for uid in affected_user_ids:
            self._session_cache.evict_user(uid)

    def delete_workspace_for_owner(self, user: User, workspace_id: str) -> str:
        """Verify owner ownership and delete the workspace + its staff bindings from SQLite."""
        if user.role != UserRole.OWNER:
            raise ForbiddenError(
                detail="Quyền truy cập bị từ chối: Chỉ tài khoản Chủ doanh nghiệp (owner) mới có quyền xóa workspace."
            )
        ws_id = workspace_id.strip().lower()
        with self._lock:
            with self._connect() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT owner_id FROM workspaces WHERE workspace_id = ?",
                    (ws_id,),
                )
                row = cursor.fetchone()
                if row is None:
                    raise NotFoundError(detail=f"Workspace '{ws_id}' không tồn tại.")
                if row["owner_id"] != user.user_id:
                    raise ForbiddenError(
                        detail="Quyền truy cập bị từ chối: Bạn chỉ có thể xóa doanh nghiệp do chính mình sở hữu."
                    )
                cursor.execute("SELECT user_id FROM user_workspaces WHERE workspace_id = ?", (ws_id,))
                affected_user_ids = [str(r["user_id"]) for r in cursor.fetchall()]
                cursor.execute("DELETE FROM user_workspaces WHERE workspace_id = ?", (ws_id,))
                cursor.execute("DELETE FROM workspaces WHERE workspace_id = ?", (ws_id,))
                conn.commit()

        for uid in affected_user_ids:
            self._session_cache.evict_user(uid)
        return ws_id

    def rollback_registration(self, user_id: str, workspace_id: str | None = None) -> None:
        """Remove user, sessions, and optional workspace records after provisioning failure."""
        with self._lock:
            with self._connect() as conn:
                cursor = conn.cursor()
                cursor.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
                cursor.execute("DELETE FROM user_workspaces WHERE user_id = ?", (user_id,))
                if workspace_id:
                    ws_id = workspace_id.strip().lower()
                    cursor.execute(
                        "DELETE FROM user_workspaces WHERE workspace_id = ?",
                        (ws_id,),
                    )
                    cursor.execute("DELETE FROM workspaces WHERE workspace_id = ?", (ws_id,))
                cursor.execute("DELETE FROM users WHERE user_id = ?", (user_id,))
                conn.commit()

        self._session_cache.evict_user(user_id)


# Module-level singleton instance
_auth_service_instance: AuthService | None = None


def get_auth_service() -> AuthService:
    """Retrieve shared AuthService instance."""
    global _auth_service_instance
    if _auth_service_instance is None:
        _auth_service_instance = AuthService()
    return _auth_service_instance


def close_auth_service() -> None:
    """Close and clear the shared AuthService instance if initialized."""
    global _auth_service_instance
    instance = _auth_service_instance
    _auth_service_instance = None
    if instance is not None:
        instance.close()
