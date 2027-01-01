"""Fanpage connection of a workspace (P3-T11 S9) and the contract the Messenger backend (P3-T12) reads.

Storage: SQLite file under data/ (CHANNELS_DB_PATH, gitignored). The page access token is sealed with
security.sealed (Fernet, key PENDING_ACTION_KEY) before it touches the disk and no API ever returns it. Only
`page_token()` opens it, for backend code that calls Meta: the connection check here, the Send API in P3-T12.
Requests to Meta carry the token in the Authorization header, never in the URL, so it cannot end up in
access logs (httpx logs URLs).

Platform-level Meta App settings stay in .env (one Meta App in development mode, owned by the team,
de_tai_03 §1.5.2): MESSENGER_APP_SECRET verifies the signature of webhook POSTs, MESSENGER_VERIFY_TOKEN answers
Meta's webhook handshake (GET hub.challenge). When that handshake succeeds the webhook endpoint calls
`record_webhook_verified()`, which is what S9 shows as "webhook đã xác minh".

The same file keeps the Messenger traffic of P3-T12 (services/messenger.py): message ids already taken
(duplicates and replays are dropped) and one row per send attempt (sent / blocked / failed + reason, never the
text or the token), so S9 shows what really happened on the channel.

STRICT CONSTRAINT: No regular expressions are used in this module.
"""

from __future__ import annotations

import json
import logging
import secrets
import sqlite3
import threading
import time
from collections.abc import Callable, Generator, Iterable
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from core.config import (
    channels_db_path,
    get_settings,
    graph_api_settings,
    public_base_url,
)
from core.exceptions import BadRequestError, NotFoundError
from core.logging import build_correlation_headers, workspace_id_var
from observability.langfuse_client import langfuse_observation, update_langfuse_observation
from schemas.portal_config import (
    ConnectionCheck,
    FanpageCheckResult,
    FanpageUpdate,
    FanpageView,
    MessengerSendView,
)
from security.sealed import SealBroken, seal, unseal

logger = logging.getLogger(__name__)

WEBHOOK_PATH = "/api/webhook/messenger"
WEBHOOK_VERIFIED_KEY = "messenger_webhook_verified_at"
# Challenge prefix of the portal's own reachability test, so it is not mistaken for Meta's verification.
SELF_TEST_CHALLENGE_PREFIX = "bizcare-selftest-"
SUBSCRIBED_FIELDS = "messages,messaging_postbacks"

SCHEMA = """
CREATE TABLE IF NOT EXISTS fanpage_connections (
    workspace_id TEXT PRIMARY KEY,
    page_id TEXT NOT NULL UNIQUE,
    page_name TEXT,
    sealed_token TEXT,
    token_updated_at TEXT,
    last_check_at TEXT,
    last_check_ok INTEGER,
    last_checks TEXT,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS platform_events (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
-- P3-T12: Messenger messages already taken (Meta re-delivers an event until it gets 200; a replay is dropped).
CREATE TABLE IF NOT EXISTS messenger_events (
    mid TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    page_id TEXT NOT NULL,
    received_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_messenger_events_ws ON messenger_events (workspace_id, received_at);
-- P3-T12: every attempt to send to Messenger (sent / blocked / failed + reason). Never the text or the token.
CREATE TABLE IF NOT EXISTS messenger_outbound (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    workspace_id TEXT NOT NULL,
    recipient TEXT NOT NULL,
    kind TEXT NOT NULL,
    status TEXT NOT NULL,
    reason TEXT,
    detail TEXT,
    run_id TEXT,
    ref TEXT,
    chars INTEGER NOT NULL,
    message_ids TEXT,
    at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_messenger_outbound_ws ON messenger_outbound (workspace_id, at);
"""
RECENT_SENDS = 8


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


_OUTBOUND_COLUMNS = (
    "workspace_id",
    "recipient",
    "kind",
    "status",
    "reason",
    "detail",
    "run_id",
    "ref",
    "chars",
    "message_ids",
    "at",
)
_OUTBOUND_INSERT_SQL = (
    f"INSERT INTO messenger_outbound ({', '.join(_OUTBOUND_COLUMNS)}) "
    f"VALUES ({', '.join('?' for _ in _OUTBOUND_COLUMNS)})"
)


class FanpageStore:
    def __init__(self, db_path: str | Path) -> None:
        self.db_path = str(db_path)
        self._lock = threading.Lock()
        self._closed = False
        if self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = self._open_conn()
        with self._lock:
            self._conn.executescript(SCHEMA)

    def _open_conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute("PRAGMA synchronous=NORMAL")
        return conn

    def close(self) -> None:
        with self._lock:
            if not self._closed:
                self._closed = True
                self._conn.close()

    def _run(self, work: Callable[[sqlite3.Connection], Any], *, write: bool = True) -> Any:
        with self._lock:
            if self._closed:
                self._conn = self._open_conn()
                self._closed = False
            try:
                out = work(self._conn)
                if write:
                    self._conn.commit()
                return out
            except BaseException:
                if write and self._conn.in_transaction:
                    self._conn.rollback()
                raise

    def get(self, workspace_id: str) -> sqlite3.Row | None:
        return self._run(
            lambda db: db.execute(
                "SELECT * FROM fanpage_connections WHERE workspace_id = ?",
                (workspace_id,),
            ).fetchone(),
            write=False,
        )

    def get_credentials(self, workspace_id: str) -> tuple[str | None, str | None]:
        """Return (page_id, sealed_token) in a single SQLite read."""
        row = self._run(
            lambda db: db.execute(
                "SELECT page_id, sealed_token FROM fanpage_connections WHERE workspace_id = ?",
                (workspace_id,),
            ).fetchone(),
            write=False,
        )
        if row is None:
            return None, None
        return str(row["page_id"]), (str(row["sealed_token"]) if row["sealed_token"] else None)

    def owner_of_page(self, page_id: str) -> str | None:
        row = self._run(
            lambda db: db.execute(
                "SELECT workspace_id FROM fanpage_connections WHERE page_id = ?",
                (page_id,),
            ).fetchone(),
            write=False,
        )
        return str(row["workspace_id"]) if row else None

    def owners_of_pages(self, page_ids: Iterable[str]) -> dict[str, str]:
        """Resolve multiple page_ids to workspace_ids in a single query."""
        unique = [pid for pid in dict.fromkeys(p.strip() for p in page_ids) if pid]
        if not unique:
            return {}
        placeholders = ", ".join("?" for _ in unique)
        rows = self._run(
            lambda db: db.execute(
                f"SELECT page_id, workspace_id FROM fanpage_connections WHERE page_id IN ({placeholders})",
                tuple(unique),
            ).fetchall(),
            write=False,
        )
        return {str(r["page_id"]): str(r["workspace_id"]) for r in rows}

    def upsert(
        self,
        workspace_id: str,
        page_id: str,
        page_name: str | None,
        sealed_token: str | None,
    ) -> None:
        now = _now()

        def work(db: sqlite3.Connection) -> None:
            existing = db.execute(
                "SELECT sealed_token, token_updated_at FROM fanpage_connections WHERE workspace_id = ?",
                (workspace_id,),
            ).fetchone()
            token = sealed_token if sealed_token is not None else (existing["sealed_token"] if existing else None)
            token_at = now if sealed_token is not None else (existing["token_updated_at"] if existing else None)
            db.execute(
                """
                INSERT INTO fanpage_connections (workspace_id, page_id, page_name, sealed_token,
                    token_updated_at, last_check_at, last_check_ok, last_checks, updated_at)
                VALUES (?, ?, ?, ?, ?, NULL, NULL, NULL, ?)
                ON CONFLICT(workspace_id) DO UPDATE SET
                    page_id = excluded.page_id, page_name = excluded.page_name,
                    sealed_token = excluded.sealed_token, token_updated_at = excluded.token_updated_at,
                    last_check_at = NULL, last_check_ok = NULL, last_checks = NULL,
                    updated_at = excluded.updated_at
                """,
                (workspace_id, page_id, page_name, token, token_at, now),
            )

        self._run(work)

    def delete(self, workspace_id: str) -> None:
        self._run(
            lambda db: db.execute(
                "DELETE FROM fanpage_connections WHERE workspace_id = ?",
                (workspace_id,),
            )
        )

    def save_check(
        self,
        workspace_id: str,
        ok: bool,
        checks: list[ConnectionCheck],
        page_name: str | None,
    ) -> str:
        at = _now()
        payload = json.dumps([c.model_dump() for c in checks], ensure_ascii=False)
        self._run(
            lambda db: db.execute(
                """
                UPDATE fanpage_connections
                SET last_check_at = ?, last_check_ok = ?, last_checks = ?,
                    page_name = COALESCE(page_name, ?)
                WHERE workspace_id = ?
                """,
                (at, int(ok), payload, page_name, workspace_id),
            )
        )
        return at

    def set_event(self, key: str, value: str) -> None:
        self._run(
            lambda db: db.execute(
                "INSERT INTO platform_events (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )
        )

    def event(self, key: str) -> str | None:
        row = self._run(
            lambda db: db.execute("SELECT value FROM platform_events WHERE key = ?", (key,)).fetchone(),
            write=False,
        )
        return str(row["value"]) if row else None

    # ------------------------------------------------------------------ Messenger traffic (P3-T12)
    def claim_message(self, mid: str, workspace_id: str, page_id: str) -> bool:
        """True the first time a message id is seen; False for a re-delivery or a replay."""
        inserted = self._run(
            lambda db: (
                db.execute(
                    "INSERT OR IGNORE INTO messenger_events (mid, workspace_id, page_id, received_at) "
                    "VALUES (?, ?, ?, ?)",
                    (mid, workspace_id, page_id, _now()),
                ).rowcount
            )
        )
        return bool(inserted)

    def claim_messages(self, items: list[tuple[str, str, str]]) -> set[str]:
        """Claim a batch of (mid, workspace_id, page_id) in one transaction; return newly claimed mids."""
        if not items:
            return set()
        now = _now()

        def work(db: sqlite3.Connection) -> set[str]:
            claimed: set[str] = set()
            for mid, workspace_id, page_id in items:
                if not mid:
                    continue
                cur = db.execute(
                    "INSERT OR IGNORE INTO messenger_events (mid, workspace_id, page_id, received_at) "
                    "VALUES (?, ?, ?, ?)",
                    (mid, workspace_id, page_id, now),
                )
                if cur.rowcount == 1:
                    claimed.add(mid)
            return claimed

        return self._run(work)

    def last_message_at(self, workspace_id: str) -> str | None:
        row = self._run(
            lambda db: db.execute(
                "SELECT MAX(received_at) AS at FROM messenger_events WHERE workspace_id = ?",
                (workspace_id,),
            ).fetchone(),
            write=False,
        )
        return str(row["at"]) if row and row["at"] else None

    def log_send(self, row: dict[str, Any]) -> None:
        self._run(
            lambda db: db.execute(
                _OUTBOUND_INSERT_SQL,
                tuple(row.get(c) for c in _OUTBOUND_COLUMNS),
            )
        )

    def log_sends(self, rows: list[dict[str, Any]]) -> None:
        """Insert multiple outbound send records in a single SQLite transaction."""
        if not rows:
            return
        params = [tuple(row.get(c) for c in _OUTBOUND_COLUMNS) for row in rows]
        self._run(lambda db: db.executemany(_OUTBOUND_INSERT_SQL, params))

    def recent_sends(self, workspace_id: str, limit: int = RECENT_SENDS) -> list[sqlite3.Row]:
        return self._run(
            lambda db: db.execute(
                "SELECT * FROM messenger_outbound WHERE workspace_id = ? ORDER BY id DESC LIMIT ?",
                (workspace_id, limit),
            ).fetchall(),
            write=False,
        )


_stores: dict[str, FanpageStore] = {}
_stores_lock = threading.Lock()


def _store_for(path: str) -> FanpageStore:
    with _stores_lock:
        store = _stores.get(path)
        if store is None:
            store = FanpageStore(path)
            _stores[path] = store
        return store


def get_store() -> FanpageStore:
    return _store_for(str(channels_db_path()))


def close_all_stores() -> None:
    """Close all open FanpageStore SQLite connections (called during app shutdown)."""
    with _stores_lock:
        stores = list(_stores.values())
        _stores.clear()
    for store in stores:
        try:
            store.close()
        except Exception as exc:
            logger.warning("Error closing FanpageStore (%s): %s", store.db_path, exc, exc_info=True)


# ---------------------------------------------------------------------------------------------- contract (P3-T12)
def page_credentials(workspace_id: str) -> tuple[str | None, str | None]:
    """Fetch (page_id, unsealed_page_token) in a single SQLite read. Never log or serialize the token."""
    page_id, sealed = get_store().get_credentials(workspace_id)
    if page_id is None or not sealed:
        return page_id, None
    try:
        return page_id, str(unseal(sealed))
    except SealBroken:
        logger.warning("Fanpage token of workspace %s cannot be unsealed", workspace_id)
        return page_id, None


def page_token(workspace_id: str) -> str | None:
    """Unsealed page access token for backend calls to Meta. Never return it from an API or write it to a log."""
    _, token = page_credentials(workspace_id)
    return token


def workspace_for_page(page_id: str) -> str | None:
    """Which workspace a Messenger event belongs to (entry[].id of the webhook payload is the page id)."""
    return get_store().owner_of_page(page_id.strip())


def connected_page_id(workspace_id: str) -> str | None:
    """The fanpage a workspace sends from (the Send API is called on /{page_id}/messages)."""
    row = get_store().get(workspace_id)
    return str(row["page_id"]) if row else None


def record_webhook_verified() -> None:
    """Called by the webhook GET handshake. A storage error must never break Meta's verification."""
    try:
        get_store().set_event(WEBHOOK_VERIFIED_KEY, _now())
    except (OSError, sqlite3.Error) as exc:
        logger.warning("Cannot record webhook verification: %s", exc)


# ---------------------------------------------------------------------------------------------- portal (S9)
def _settings_flags() -> tuple[bool, bool]:
    settings = get_settings()
    return bool(settings.messenger_app_secret), bool(settings.messenger_verify_token)


def _send_view(row: sqlite3.Row) -> MessengerSendView:
    recipient = str(row["recipient"])
    return MessengerSendView(
        at=row["at"],
        kind=row["kind"],
        status=row["status"],
        reason=row["reason"],
        detail=row["detail"] or "",
        recipient="…" + recipient[-4:],  # the portal only needs to tell customers apart
        run_id=row["run_id"],
    )


def callback_url() -> str | None:
    base = public_base_url()
    return f"{base}{WEBHOOK_PATH}" if base else None


def get_view(workspace_id: str) -> FanpageView:
    store = get_store()
    row = store.get(workspace_id)
    app_secret, verify_token = _settings_flags()
    view = FanpageView(
        connected=row is not None,
        callback_url=callback_url(),
        callback_path=WEBHOOK_PATH,
        app_secret_configured=app_secret,
        verify_token_configured=verify_token,
        webhook_verified_at=store.event(WEBHOOK_VERIFIED_KEY),
        last_message_at=store.last_message_at(workspace_id),
        recent_sends=[_send_view(r) for r in store.recent_sends(workspace_id)],
    )
    if row is None:
        return view
    checks = [ConnectionCheck(**c) for c in json.loads(row["last_checks"] or "[]")]
    subscribed = next((c.ok for c in checks if c.key == "page_subscribed"), None)
    return view.model_copy(
        update={
            "page_id": row["page_id"],
            "page_name": row["page_name"],
            "token_saved": bool(row["sealed_token"]),
            "token_updated_at": row["token_updated_at"],
            "last_check_at": row["last_check_at"],
            "last_check_ok": None if row["last_check_ok"] is None else bool(row["last_check_ok"]),
            "last_checks": checks,
            "page_subscribed": subscribed,
        }
    )


def save(workspace_id: str, update: FanpageUpdate) -> FanpageView:
    store = get_store()
    owner = store.owner_of_page(update.page_id)
    if owner is not None and owner != workspace_id:
        raise BadRequestError(detail="Fanpage này đã được kết nối với một workspace khác.")
    current = store.get(workspace_id)
    page_changed = current is not None and current["page_id"] != update.page_id
    if update.page_access_token is None and (current is None or page_changed or not current["sealed_token"]):
        raise BadRequestError(detail="Cần nhập Page access token của fanpage (token chỉ lưu mã hoá phía server).")
    sealed = seal(update.page_access_token) if update.page_access_token else None
    store.upsert(workspace_id, update.page_id, update.page_name or None, sealed)
    logger.info(
        "Fanpage %s saved for workspace %s (token updated: %s)",
        update.page_id,
        workspace_id,
        bool(sealed),
    )
    return get_view(workspace_id)


def disconnect(workspace_id: str) -> FanpageView:
    get_store().delete(workspace_id)
    return get_view(workspace_id)


_GRAPH_POOL_LIMITS = httpx.Limits(max_connections=20, max_keepalive_connections=10)
_graph_client_lock = threading.Lock()
_shared_graph_client: httpx.Client | None = None
_shared_graph_client_key: tuple[str, str, float] | None = None


def _new_graph_client() -> httpx.Client:
    gs = graph_api_settings()
    return httpx.Client(
        base_url=f"{gs.base_url.rstrip('/')}/{gs.version}",
        timeout=gs.timeout_seconds,
        limits=_GRAPH_POOL_LIMITS,
    )


def graph_client() -> httpx.Client:
    return _new_graph_client()


_DEFAULT_GRAPH_CLIENT_FACTORY = graph_client


def get_shared_graph_client() -> httpx.Client:
    """Return a lifecycle-managed pooled httpx.Client for Meta Graph API calls."""
    global _shared_graph_client, _shared_graph_client_key
    gs = graph_api_settings()
    key = (gs.base_url.rstrip("/"), gs.version, gs.timeout_seconds)
    with _graph_client_lock:
        if _shared_graph_client is not None and not _shared_graph_client.is_closed and _shared_graph_client_key == key:
            return _shared_graph_client
        old = _shared_graph_client
        _shared_graph_client = httpx.Client(
            base_url=f"{key[0]}/{key[1]}",
            timeout=key[2],
            limits=_GRAPH_POOL_LIMITS,
        )
        _shared_graph_client_key = key
        client = _shared_graph_client
    if old is not None and not old.is_closed:
        try:
            old.close()
        except Exception as exc:
            logger.warning("Error closing replaced Graph API client: %s", exc, exc_info=True)
    return client


def close_graph_client() -> None:
    """Close the shared Meta Graph API httpx.Client (called during app shutdown)."""
    global _shared_graph_client, _shared_graph_client_key
    with _graph_client_lock:
        old = _shared_graph_client
        _shared_graph_client = None
        _shared_graph_client_key = None
    if old is not None and not old.is_closed:
        try:
            old.close()
        except Exception as exc:
            logger.warning("Error closing shared Graph API client: %s", exc, exc_info=True)


@contextmanager
def borrow_graph_client(client: httpx.Client | None = None) -> Generator[httpx.Client, None, None]:
    """Yield an httpx.Client for Meta Graph API calls.

    Reuses the lifecycle-managed pooled client by default, while honoring explicit `client`
    arguments and test monkeypatches on `fanpage.graph_client`.
    """
    if client is not None:
        yield client
        return
    if graph_client is not _DEFAULT_GRAPH_CLIENT_FACTORY:
        http = graph_client()
        try:
            yield http
        finally:
            http.close()
        return
    yield get_shared_graph_client()


def graph_error(resp: httpx.Response, token: str) -> str:
    try:
        message = str((resp.json().get("error") or {}).get("message") or "")
    except ValueError:
        message = ""
    message = (message or resp.text[:200]).replace(token, "***")
    return f"Meta trả lỗi {resp.status_code}: {message}"


def _graph_get(
    client: httpx.Client,
    path: str,
    token: str,
    params: dict[str, str] | None = None,
    *,
    workspace_id: str | None = None,
) -> httpx.Response:
    resolved_workspace_id = workspace_id or workspace_id_var.get()
    clean_path = path.split("?", 1)[0]
    started = time.perf_counter()
    obs_metadata: dict[str, Any] = {
        "http_method": "GET",
        "http_path": clean_path,
    }
    if resolved_workspace_id:
        obs_metadata["workspace_id"] = resolved_workspace_id

    with langfuse_observation(
        "meta_graph.GET",
        as_type="span",
        input={"method": "GET", "path": clean_path},
        metadata=obs_metadata,
    ) as obs:
        try:
            resp = client.get(path, params=params, headers={"Authorization": f"Bearer {token}"})
        except httpx.HTTPError as exc:
            latency_ms = round((time.perf_counter() - started) * 1000, 1)
            error_class = type(exc).__name__
            update_langfuse_observation(
                obs,
                output={
                    "ok": False,
                    "status_code": None,
                    "error_class": error_class,
                    "latency_ms": latency_ms,
                },
                metadata={
                    **obs_metadata,
                    "status_code": None,
                    "error_class": error_class,
                    "latency_ms": latency_ms,
                },
                level="ERROR",
                status_message=error_class,
            )
            logger.warning(
                "Meta Graph API GET %s failed: error_class=%s latency_ms=%.1f",
                clean_path,
                error_class,
                latency_ms,
                extra={
                    "workspace_id": resolved_workspace_id,
                    "http_method": "GET",
                    "http_path": clean_path,
                    "status_code": None,
                    "error_class": error_class,
                    "latency_ms": latency_ms,
                },
            )
            raise

        latency_ms = round((time.perf_counter() - started) * 1000, 1)
        if resp.status_code == 200:
            update_langfuse_observation(
                obs,
                output={
                    "ok": True,
                    "status_code": resp.status_code,
                    "latency_ms": latency_ms,
                },
                metadata={
                    **obs_metadata,
                    "status_code": resp.status_code,
                    "latency_ms": latency_ms,
                },
                level="DEFAULT",
            )
        else:
            error_class = "HTTPStatusError"
            update_langfuse_observation(
                obs,
                output={
                    "ok": False,
                    "status_code": resp.status_code,
                    "error_class": error_class,
                    "latency_ms": latency_ms,
                },
                metadata={
                    **obs_metadata,
                    "status_code": resp.status_code,
                    "error_class": error_class,
                    "latency_ms": latency_ms,
                },
                level="WARNING",
                status_message=f"HTTP_{resp.status_code}",
            )
            logger.warning(
                "Meta Graph API GET %s returned HTTP %d (error_class=%s, latency_ms=%.1f)",
                clean_path,
                resp.status_code,
                error_class,
                latency_ms,
                extra={
                    "workspace_id": resolved_workspace_id,
                    "http_method": "GET",
                    "http_path": clean_path,
                    "status_code": resp.status_code,
                    "error_class": error_class,
                    "latency_ms": latency_ms,
                },
            )
        return resp


def check_connection(workspace_id: str, client: httpx.Client | None = None) -> FanpageCheckResult:
    """S9 "Kiểm tra kết nối": every check must pass for the green badge."""
    store = get_store()
    row = store.get(workspace_id)
    if row is None:
        raise NotFoundError(detail="Workspace chưa kết nối fanpage nào.")
    page_id = str(row["page_id"])
    checks: list[ConnectionCheck] = []
    page_name: str | None = None

    token = page_token(workspace_id)
    checks.append(
        ConnectionCheck(
            key="token_saved",
            label="Page access token đã lưu (mã hoá phía server)",
            ok=token is not None,
            detail="" if token else "Chưa có token hoặc không giải mã được (đổi PENDING_ACTION_KEY?). Nhập lại token.",
        )
    )

    with borrow_graph_client(client) as http:
        if token:
            try:
                resp = _graph_get(http, "/me", token, {"fields": "id,name"}, workspace_id=workspace_id)
                if resp.status_code == 200:
                    data = resp.json()
                    page_name = str(data.get("name") or "") or None
                    same_page = str(data.get("id")) == page_id
                    checks.append(
                        ConnectionCheck(
                            key="page_token",
                            label="Token hợp lệ và đúng fanpage",
                            ok=same_page,
                            detail=(
                                f"Trang '{page_name}' ({page_id})"
                                if same_page
                                else f"Token thuộc đối tượng {data.get('id')} ({page_name}), "
                                f"không phải Page ID {page_id}. Hãy dùng Page access token (không phải User token)."
                            ),
                        )
                    )
                else:
                    checks.append(
                        ConnectionCheck(
                            key="page_token",
                            label="Token hợp lệ và đúng fanpage",
                            ok=False,
                            detail=graph_error(resp, token),
                        )
                    )
                resp = _graph_get(http, f"/{page_id}/subscribed_apps", token, workspace_id=workspace_id)
                if resp.status_code == 200:
                    apps = [a for a in resp.json().get("data") or [] if isinstance(a, dict)]
                    with_messages = [a for a in apps if "messages" in (a.get("subscribed_fields") or [])]
                    app_names = ", ".join(str(a.get("name") or a.get("id")) for a in with_messages)
                    checks.append(
                        ConnectionCheck(
                            key="page_subscribed",
                            label="Fanpage đã đăng ký nhận sự kiện tin nhắn",
                            ok=bool(with_messages),
                            detail=(
                                f"App: {app_names}"
                                if with_messages
                                else "Chưa đăng ký: bấm 'Đăng ký nhận tin nhắn' ở bước 2."
                            ),
                        )
                    )
                else:
                    checks.append(
                        ConnectionCheck(
                            key="page_subscribed",
                            label="Fanpage đã đăng ký nhận sự kiện tin nhắn",
                            ok=False,
                            detail=graph_error(resp, token),
                        )
                    )
            except httpx.HTTPError as exc:
                checks.append(
                    ConnectionCheck(
                        key="page_token",
                        label="Token hợp lệ và đúng fanpage",
                        ok=False,
                        detail=f"Không gọi được Meta Graph API: {type(exc).__name__}",
                    )
                )

    app_secret, _ = _settings_flags()
    checks.append(
        ConnectionCheck(
            key="app_secret",
            label="App secret đã cấu hình (xác minh chữ ký X-Hub-Signature-256)",
            ok=app_secret,
            detail="" if app_secret else "Thiếu MESSENGER_APP_SECRET trong .env của backend.",
        )
    )
    verified_at = store.event(WEBHOOK_VERIFIED_KEY)
    checks.append(
        ConnectionCheck(
            key="webhook_verified",
            label="Meta đã xác minh webhook (hub.challenge)",
            ok=verified_at is not None,
            detail=f"Lần gần nhất: {verified_at}"
            if verified_at
            else "Chưa: dán Callback URL + Verify token vào Meta App → Webhooks → Verify and save.",
        )
    )
    ok = all(c.ok for c in checks) and any(c.key == "page_token" for c in checks)
    checked_at = store.save_check(workspace_id, ok, checks, page_name)
    return FanpageCheckResult(ok=ok, checked_at=checked_at, checks=checks)


def subscribe_page(workspace_id: str, client: httpx.Client | None = None) -> FanpageCheckResult:
    """Subscribe the fanpage to the Meta App's webhook (messages, postbacks), then re-run the check."""
    row = get_store().get(workspace_id)
    token = page_token(workspace_id)
    if row is None or token is None:
        raise BadRequestError(detail="Cần lưu Page ID và token trước khi đăng ký nhận tin nhắn.")
    path = f"/{row['page_id']}/subscribed_apps"
    started = time.perf_counter()
    obs_metadata: dict[str, Any] = {
        "http_method": "POST",
        "http_path": path,
        "workspace_id": workspace_id,
    }
    with borrow_graph_client(client) as http:
        with langfuse_observation(
            "meta_graph.POST",
            as_type="span",
            input={"method": "POST", "path": path},
            metadata=obs_metadata,
        ) as obs:
            try:
                resp = http.post(
                    path,
                    params={"subscribed_fields": SUBSCRIBED_FIELDS},
                    headers={"Authorization": f"Bearer {token}"},
                )
            except httpx.HTTPError as exc:
                latency_ms = round((time.perf_counter() - started) * 1000, 1)
                error_class = type(exc).__name__
                update_langfuse_observation(
                    obs,
                    output={
                        "ok": False,
                        "status_code": None,
                        "error_class": error_class,
                        "latency_ms": latency_ms,
                    },
                    metadata={
                        **obs_metadata,
                        "status_code": None,
                        "error_class": error_class,
                        "latency_ms": latency_ms,
                    },
                    level="ERROR",
                    status_message=error_class,
                )
                logger.warning(
                    "Meta Graph API POST %s failed: error_class=%s latency_ms=%.1f",
                    path,
                    error_class,
                    latency_ms,
                    extra={
                        "workspace_id": workspace_id,
                        "http_method": "POST",
                        "http_path": path,
                        "status_code": None,
                        "error_class": error_class,
                        "latency_ms": latency_ms,
                    },
                )
                raise BadRequestError(detail=f"Không gọi được Meta Graph API: {error_class}") from exc

            latency_ms = round((time.perf_counter() - started) * 1000, 1)
            if resp.status_code != 200:
                error_class = "HTTPStatusError"
                update_langfuse_observation(
                    obs,
                    output={
                        "ok": False,
                        "status_code": resp.status_code,
                        "error_class": error_class,
                        "latency_ms": latency_ms,
                    },
                    metadata={
                        **obs_metadata,
                        "status_code": resp.status_code,
                        "error_class": error_class,
                        "latency_ms": latency_ms,
                    },
                    level="WARNING",
                    status_message=f"HTTP_{resp.status_code}",
                )
                logger.warning(
                    "Meta Graph API POST %s returned HTTP %d (error_class=%s, latency_ms=%.1f)",
                    path,
                    resp.status_code,
                    error_class,
                    latency_ms,
                    extra={
                        "workspace_id": workspace_id,
                        "http_method": "POST",
                        "http_path": path,
                        "status_code": resp.status_code,
                        "error_class": error_class,
                        "latency_ms": latency_ms,
                    },
                )
                raise BadRequestError(detail=graph_error(resp, token))

            update_langfuse_observation(
                obs,
                output={
                    "ok": True,
                    "status_code": resp.status_code,
                    "latency_ms": latency_ms,
                },
                metadata={
                    **obs_metadata,
                    "status_code": resp.status_code,
                    "latency_ms": latency_ms,
                },
                level="DEFAULT",
            )
    return check_connection(workspace_id, client=client)


def self_test_webhook(client: httpx.Client | None = None, *, workspace_id: str | None = None) -> ConnectionCheck:
    """Replay Meta's handshake against the public callback URL: proves the tunnel reaches this backend.

    Does not count as Meta's verification (the challenge carries SELF_TEST_CHALLENGE_PREFIX).
    """
    url = callback_url()
    label = "Đường dẫn webhook công khai tới được backend"
    if not url:
        return ConnectionCheck(
            key="public_callback",
            label=label,
            ok=False,
            detail="Chưa đặt PUBLIC_BASE_URL (địa chỉ https công khai, vd. tunnel cloudflared/ngrok).",
        )
    verify_token = get_settings().messenger_verify_token
    if not verify_token:
        return ConnectionCheck(
            key="public_callback",
            label=label,
            ok=False,
            detail="Thiếu MESSENGER_VERIFY_TOKEN trong .env của backend.",
        )
    challenge = SELF_TEST_CHALLENGE_PREFIX + secrets.token_hex(6)
    resolved_workspace_id = workspace_id or workspace_id_var.get()
    loopback_headers = build_correlation_headers(
        workspace_id=resolved_workspace_id,
        include_trace_headers=False,
    )
    started = time.perf_counter()
    obs_metadata: dict[str, Any] = {
        "http_method": "GET",
        "http_path": WEBHOOK_PATH,
    }
    if resolved_workspace_id:
        obs_metadata["workspace_id"] = resolved_workspace_id
    own_client = client is None
    http = client or httpx.Client(timeout=graph_api_settings().timeout_seconds)
    try:
        with langfuse_observation(
            "fanpage.webhook_self_test",
            as_type="span",
            input={"method": "GET", "path": WEBHOOK_PATH},
            metadata=obs_metadata,
        ) as obs:
            try:
                resp = http.get(
                    url,
                    params={
                        "hub.mode": "subscribe",
                        "hub.verify_token": verify_token,
                        "hub.challenge": challenge,
                    },
                    headers=loopback_headers or None,
                )
            except httpx.HTTPError as exc:
                latency_ms = round((time.perf_counter() - started) * 1000, 1)
                error_class = type(exc).__name__
                ok, detail = False, f"Không tới được {url}: {error_class}"
                update_langfuse_observation(
                    obs,
                    output={
                        "ok": False,
                        "status_code": None,
                        "error_class": error_class,
                        "latency_ms": latency_ms,
                    },
                    metadata={
                        **obs_metadata,
                        "status_code": None,
                        "error_class": error_class,
                        "latency_ms": latency_ms,
                    },
                    level="ERROR",
                    status_message=error_class,
                )
                logger.warning(
                    "Webhook self-test GET %s failed: error_class=%s latency_ms=%.1f",
                    WEBHOOK_PATH,
                    error_class,
                    latency_ms,
                    extra={
                        "workspace_id": resolved_workspace_id,
                        "http_method": "GET",
                        "http_path": WEBHOOK_PATH,
                        "status_code": None,
                        "error_class": error_class,
                        "latency_ms": latency_ms,
                    },
                )
            else:
                latency_ms = round((time.perf_counter() - started) * 1000, 1)
                ok = resp.status_code == 200 and resp.text.strip() == challenge
                detail = f"{url} trả đúng hub.challenge" if ok else f"{url} trả {resp.status_code}"
                if ok:
                    update_langfuse_observation(
                        obs,
                        output={
                            "ok": True,
                            "status_code": resp.status_code,
                            "latency_ms": latency_ms,
                        },
                        metadata={
                            **obs_metadata,
                            "status_code": resp.status_code,
                            "latency_ms": latency_ms,
                        },
                        level="DEFAULT",
                    )
                else:
                    error_class = "HTTPStatusError" if resp.status_code != 200 else "ChallengeMismatchError"
                    status_msg = f"HTTP_{resp.status_code}" if resp.status_code != 200 else "CHALLENGE_MISMATCH"
                    update_langfuse_observation(
                        obs,
                        output={
                            "ok": False,
                            "status_code": resp.status_code,
                            "error_class": error_class,
                            "latency_ms": latency_ms,
                        },
                        metadata={
                            **obs_metadata,
                            "status_code": resp.status_code,
                            "error_class": error_class,
                            "latency_ms": latency_ms,
                        },
                        level="WARNING",
                        status_message=status_msg,
                    )
                    logger.warning(
                        "Webhook self-test GET %s failed: status_code=%d error_class=%s latency_ms=%.1f",
                        WEBHOOK_PATH,
                        resp.status_code,
                        error_class,
                        latency_ms,
                        extra={
                            "workspace_id": resolved_workspace_id,
                            "http_method": "GET",
                            "http_path": WEBHOOK_PATH,
                            "status_code": resp.status_code,
                            "error_class": error_class,
                            "latency_ms": latency_ms,
                        },
                    )
    finally:
        if own_client:
            http.close()
    return ConnectionCheck(key="public_callback", label=label, ok=ok, detail=detail)
