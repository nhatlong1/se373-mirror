"""Authentication and workspace service implementing user management, sessions, and RBAC.

STRICT CONSTRAINTS:
- No regular expressions are used in this file.
- SQLite-backed with thread-safety and in-memory test support.
- PBKDF2-HMAC-SHA256 password hashing.
- Enforces multi-tenant workspace isolation and role boundaries (BizCare §5.1, §6).
"""

from __future__ import annotations

import hashlib
import logging
import os
import secrets
import sqlite3
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path

from core.exceptions import BadRequestError, ForbiddenError, UnauthorizedError
from schemas.auth import (
    User,
    UserRole,
    WorkspaceCreateRequest,
    WorkspaceInfo,
)

logger = logging.getLogger("bizcare.auth")

DEFAULT_AUTH_DB = Path(__file__).resolve().parents[3] / "data" / "auth.db"

AUTH_SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    user_id TEXT PRIMARY KEY,
    username TEXT UNIQUE NOT NULL,
    email TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    salt TEXT NOT NULL,
    role TEXT NOT NULL,
    full_name TEXT NOT NULL,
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
CREATE INDEX IF NOT EXISTS idx_user_ws_user ON user_workspaces(user_id);
"""


def hash_password(password: str, salt: str) -> str:
    """Hash password using PBKDF2-HMAC-SHA256 without regex."""
    return hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt.encode("utf-8"),
        iterations=100_000,
    ).hex()


class AuthService:
    """Authentication, authorization, and workspace provisioning service."""

    def __init__(self, db_path: str | Path | None = None) -> None:
        """Initialize AuthService with SQLite storage."""
        if db_path is None:
            db_path = os.environ.get("AUTH_DB_PATH", str(DEFAULT_AUTH_DB))
        self.db_path = str(db_path)
        self._lock = threading.Lock()
        self._ensure_db()

    def _get_connection(self) -> sqlite3.Connection:
        """Establish SQLite database connection."""
        conn = sqlite3.connect(self.db_path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def _ensure_db(self) -> None:
        """Initialize database schema and seed default multi-tenant fixtures."""
        if self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)

        with self._lock:
            with self._get_connection() as conn:
                conn.executescript(AUTH_SCHEMA)
                self._seed_default_fixtures(conn)
                conn.commit()

    def _seed_default_fixtures(self, conn: sqlite3.Connection) -> None:
        """Seed preconfigured workspace fixtures for Moc Mien and Iron Viet if absent."""
        cursor = conn.cursor()
        now_iso = datetime.now(UTC).isoformat()

        # Seed pre-configured business owners
        default_users = [
            (
                "usr_owner_mocmien",
                "owner_mocmien",
                "owner@mocmien.vn",
                "salt_mocmien_01",
                "Chủ tiệm Mộc Miên Florist",
                UserRole.OWNER.value,
                "moc-mien-florist",
            ),
            (
                "usr_owner_ironviet",
                "owner_ironviet",
                "owner@ironviet.vn",
                "salt_ironviet_01",
                "Chủ phòng Iron Việt Fitness",
                UserRole.OWNER.value,
                "iron-viet-fitness",
            ),
            (
                "usr_staff_mocmien",
                "staff_mocmien",
                "staff@mocmien.vn",
                "salt_staff_01",
                "Nhân viên CSKH Mộc Miên",
                UserRole.STAFF.value,
                "moc-mien-florist",
            ),
            (
                "usr_customer_mocmien",
                "customer_mocmien",
                "customer@gmail.com",
                "salt_customer_01",
                "Khách hàng Mộc Miên",
                UserRole.CUSTOMER.value,
                None,
            ),
        ]

        for user_id, uname, email, salt, name, role, ws_id in default_users:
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
        default_workspaces = [
            (
                "moc-mien-florist",
                "Mộc Miên Florist",
                "usr_owner_mocmien",
                "Dạ, Mộc Miên xin chào anh/chị ạ! Em là trợ lý AI của tiệm.",
                "0292 3 868 186",
            ),
            (
                "iron-viet-fitness",
                "Iron Việt Fitness",
                "usr_owner_ironviet",
                "Dạ, Iron Việt xin chào anh/chị ạ! Em là IronBot, trợ lý AI của phòng tập.",
                "1900 8686 88",
            ),
        ]

        for ws_id, ws_name, owner_id, greeting, hotline in default_workspaces:
            cursor.execute(
                "SELECT workspace_id FROM workspaces WHERE workspace_id = ?", (ws_id,)
            )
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

        # Ensure staff has binding to moc-mien-florist
        cursor.execute(
            """
            INSERT OR IGNORE INTO user_workspaces (user_id, workspace_id, role)
            VALUES (?, ?, ?)
            """,
            ("usr_staff_mocmien", "moc-mien-florist", UserRole.STAFF.value),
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

        with self._lock:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT username, email FROM users WHERE username = ? OR email = ?",
                    (cleaned_username, cleaned_email),
                )
                existing = cursor.fetchone()
                if existing:
                    if existing["username"] == cleaned_username:
                        raise BadRequestError(
                            detail=f"Tên đăng nhập '{cleaned_username}' đã tồn tại."
                        )
                    raise BadRequestError(
                        detail=f"Email '{cleaned_email}' đã được đăng ký."
                    )

                user_id = f"usr_{secrets.token_hex(8)}"
                salt = secrets.token_hex(16)
                pw_hash = hash_password(password, salt)
                now_iso = datetime.now(UTC).isoformat()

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
            "Registered user %s (role=%s, email=%s)",
            cleaned_username,
            role.value,
            cleaned_email,
        )
        return User(
            user_id=user_id,
            username=cleaned_username,
            email=cleaned_email,
            role=role,
            full_name=full_name,
            created_at=now_iso,
        )

    def authenticate(
        self,
        username_or_email: str,
        password: str,
    ) -> tuple[str, User, list[WorkspaceInfo]]:
        """Authenticate user credentials and generate active session token."""
        identifier = username_or_email.strip().lower()

        with self._lock:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """
                    SELECT user_id, username, email, password_hash, salt, role, full_name, created_at
                    FROM users
                    WHERE username = ? OR email = ?
                    """,
                    (identifier, identifier),
                )
                row = cursor.fetchone()
                if not row:
                    raise UnauthorizedError(
                        detail="Tên đăng nhập hoặc mật khẩu không chính xác."
                    )

                expected_hash = row["password_hash"]
                actual_hash = hash_password(password, row["salt"])
                if not secrets.compare_digest(expected_hash, actual_hash):
                    raise UnauthorizedError(
                        detail="Tên đăng nhập hoặc mật khẩu không chính xác."
                    )

                token = secrets.token_hex(32)
                now = datetime.now(UTC)
                expires_at = (now + timedelta(days=7)).isoformat()
                now_iso = now.isoformat()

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
                    full_name=row["full_name"],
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

        with self._lock:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """
                    SELECT s.expires_at, u.user_id, u.username, u.email, u.role, u.full_name, u.created_at
                    FROM sessions s
                    JOIN users u ON s.user_id = u.user_id
                    WHERE s.token = ?
                    """,
                    (cleaned_token,),
                )
                row = cursor.fetchone()
                if not row:
                    return None

                expires_at = datetime.fromisoformat(row["expires_at"])
                if datetime.now(UTC) > expires_at:
                    # Session expired, purge it
                    cursor.execute(
                        "DELETE FROM sessions WHERE token = ?", (cleaned_token,)
                    )
                    conn.commit()
                    return None

                return User(
                    user_id=row["user_id"],
                    username=row["username"],
                    email=row["email"],
                    role=UserRole(row["role"]),
                    full_name=row["full_name"],
                    created_at=row["created_at"],
                )

    def _load_user_workspaces(
        self, cursor: sqlite3.Cursor, user_id: str
    ) -> list[WorkspaceInfo]:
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
        with self._lock:
            with self._get_connection() as conn:
                return self._load_user_workspaces(conn.cursor(), user_id)

    def create_workspace(
        self,
        user: User,
        payload: WorkspaceCreateRequest,
    ) -> WorkspaceInfo:
        """Create a new workspace owned by the authenticated business owner."""
        if user.role != UserRole.OWNER:
            raise ForbiddenError(
                detail="Quyền truy cập bị từ chối: Chỉ tài khoản Chủ doanh nghiệp (owner) mới có quyền tạo workspace mới."
            )

        ws_id = payload.workspace_id.strip().lower()
        now_iso = datetime.now(UTC).isoformat()

        with self._lock:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT workspace_id FROM workspaces WHERE workspace_id = ?",
                    (ws_id,),
                )
                if cursor.fetchone():
                    raise BadRequestError(
                        detail=f"Workspace '{ws_id}' đã tồn tại trong hệ thống."
                    )

                cursor.execute(
                    """
                    INSERT INTO workspaces (workspace_id, name, owner_id, greeting, hotline, created_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        ws_id,
                        payload.name.strip(),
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

        logger.info(
            "User %s created workspace %s (%s)", user.username, ws_id, payload.name
        )
        return WorkspaceInfo(
            workspace_id=ws_id,
            name=payload.name.strip(),
            owner_id=user.user_id,
            greeting=payload.greeting,
            hotline=payload.hotline,
            created_at=now_iso,
        )

    def check_workspace_access(self, user: User, workspace_id: str) -> bool:
        """Check if user has authorization to access the specified workspace."""
        with self._lock:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT 1 FROM user_workspaces WHERE user_id = ? AND workspace_id = ?",
                    (user.user_id, workspace_id.strip()),
                )
                return cursor.fetchone() is not None

    def check_portal_access(self, user: User) -> bool:
        """Validate if user role is allowed to access Knowledge Portal screens."""
        return user.role == UserRole.OWNER


# Module-level singleton instance
_auth_service_instance: AuthService | None = None


def get_auth_service() -> AuthService:
    """Retrieve shared AuthService instance."""
    global _auth_service_instance
    if _auth_service_instance is None:
        _auth_service_instance = AuthService()
    return _auth_service_instance
