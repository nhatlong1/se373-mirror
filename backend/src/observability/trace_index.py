"""Per-workspace SQLite WAL canonical local trace store and analytics index.

Stores all local traces in ``<workspace_dir>/trace_index.db`` using SQLite WAL mode,
``BEGIN IMMEDIATE`` retry transactions, and ``auto_vacuum = INCREMENTAL``.
Automatically imports legacy ``trace.jsonl`` records once on first workspace open so
upgrades preserve historical traces without manual migration scripts.

STRICT CONSTRAINT: No regular expressions are used in this module.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import sqlite3
import threading
import time
from collections import Counter, OrderedDict, defaultdict
from collections.abc import Callable, Generator, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, TypeGuard

from core.config import ConfigError, load_agent_config
from observability.status import TraceStatus

logger = logging.getLogger(__name__)

TRACE_FILE = "trace.jsonl"
INDEX_FILE = "trace_index.db"
SCHEMA_VERSION = "6"
BUSY_TIMEOUT_MS = 5000
HEAD_HASH_BYTES = 256
_WRITE_RETRIES = 12
_DEFAULT_RETENTION_DAYS = 30
_DEFAULT_MAX_RUNS = 10_000
_EXPORT_FETCH_BATCH_SIZE = 500
_ORPHAN_DELETE_BATCH_SIZE = 500
_INCREMENTAL_VACUUM_MAX_PAGES = 256
_DASHBOARD_VERSION_META_KEY = "dashboard_version"
_DASHBOARD_CACHE_MAX_ENTRIES = 128
_POOL_MAX_IDLE_PER_DB = 4
_POOL_MAX_IDLE_TOTAL = 32

_init_lock = threading.Lock()
_initialized_dbs: set[tuple[str, int]] = set()
_legacy_imported_dbs: set[tuple[str, int]] = set()


@dataclass(slots=True, eq=False)
class _PooledConn:
    db_key: str
    inode: int
    conn: sqlite3.Connection
    generation: int
    close_on_checkin: bool = False


_pool_lock = threading.Lock()
_idle_lru: OrderedDict[int, _PooledConn] = OrderedDict()
_idle_by_key: dict[tuple[str, int], list[_PooledConn]] = defaultdict(list)
_checked_out: dict[int, _PooledConn] = {}
_cache_generation = 0


@dataclass(frozen=True, slots=True)
class _DashboardCacheEntry:
    cached_since: str
    earliest_ts: str | None
    payload: dict[str, Any]


_dashboard_cache_lock = threading.Lock()
_dashboard_cache: OrderedDict[tuple[str, int, str, int, str], _DashboardCacheEntry] = OrderedDict()

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS index_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS trace_records (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    record_json TEXT NOT NULL,
    byte_offset INTEGER UNIQUE,
    timestamp TEXT,
    workspace_id TEXT
);

CREATE INDEX IF NOT EXISTS idx_trace_records_run_id_seq
    ON trace_records (run_id, seq);

CREATE TABLE IF NOT EXISTS trace_runs (
    run_id TEXT PRIMARY KEY,
    langfuse_trace_id TEXT,
    first_seq INTEGER NOT NULL,
    conversation_id TEXT NOT NULL,
    channel TEXT NOT NULL,
    delivery TEXT,
    timestamp TEXT NOT NULL,
    handler TEXT NOT NULL,
    use_cases_json TEXT NOT NULL,
    intent TEXT,
    status TEXT NOT NULL,
    latency_ms NUMERIC,
    total_tokens INTEGER NOT NULL,
    estimated_cost_usd REAL NOT NULL,
    tool_calls_count INTEGER NOT NULL,
    uc08_verdict TEXT,
    staff_review TEXT,
    flags_json TEXT NOT NULL,
    input_preview TEXT NOT NULL,
    reply_preview TEXT NOT NULL,
    api_unavailable_tool_calls INTEGER NOT NULL DEFAULT 0,
    search_text TEXT NOT NULL,
    summary_state_json TEXT
);

CREATE INDEX IF NOT EXISTS idx_trace_runs_ts
    ON trace_runs (timestamp DESC, first_seq ASC);

CREATE INDEX IF NOT EXISTS idx_trace_runs_conv_ts
    ON trace_runs (conversation_id, timestamp DESC, first_seq ASC);

CREATE INDEX IF NOT EXISTS idx_trace_runs_dashboard
    ON trace_runs (
        timestamp,
        conversation_id,
        status,
        handler,
        intent,
        channel,
        uc08_verdict,
        staff_review,
        latency_ms,
        total_tokens,
        estimated_cost_usd,
        api_unavailable_tool_calls,
        use_cases_json,
        flags_json
    );
"""

_UPSERT_RUN_SQL = """
INSERT OR REPLACE INTO trace_runs (
    run_id,
    langfuse_trace_id,
    first_seq,
    conversation_id,
    channel,
    delivery,
    timestamp,
    handler,
    use_cases_json,
    intent,
    status,
    latency_ms,
    total_tokens,
    estimated_cost_usd,
    tool_calls_count,
    uc08_verdict,
    staff_review,
    flags_json,
    input_preview,
    reply_preview,
    api_unavailable_tool_calls,
    search_text,
    summary_state_json
) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
"""


def _index_path(ws_dir: Path) -> Path:
    return ws_dir / INDEX_FILE


def _trace_path(ws_dir: Path) -> Path:
    return ws_dir / TRACE_FILE


def _connect(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(
        str(db_path),
        timeout=BUSY_TIMEOUT_MS / 1000.0,
        isolation_level=None,
        check_same_thread=False,
    )
    conn.row_factory = sqlite3.Row
    conn.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT_MS}")
    return conn


def _stat_inode(path: Path) -> int:
    try:
        return path.stat().st_ino
    except OSError:
        return 0


def _close_quietly(conn: sqlite3.Connection) -> None:
    try:
        if conn.in_transaction:
            conn.rollback()
    except sqlite3.Error:
        logger.debug("Ignoring sqlite3 error while rolling back cached trace connection", exc_info=True)
    try:
        conn.close()
    except sqlite3.Error:
        logger.debug("Ignoring sqlite3 error while closing cached trace connection", exc_info=True)


def _pool_counts() -> tuple[int, int]:
    """Return ``(idle_count, checked_out_count)`` for the SQLite connection pool."""
    with _pool_lock:
        return len(_idle_lru), len(_checked_out)


def _checkout_connection(db_path: Path) -> _PooledConn:
    """Check out an exclusive pooled SQLite connection keyed by ``(db_path, inode)``."""
    db_key = str(db_path)
    current_ino = _stat_inode(db_path)
    stale_entries: list[_PooledConn] = []
    stale_inos: list[int] = []
    reused: _PooledConn | None = None

    with _pool_lock:
        # Evict any idle handles for this path whose on-disk inode has changed.
        stale_keys = [key for key in _idle_by_key if key[0] == db_key and key[1] != current_ino]
        for key in stale_keys:
            entries = _idle_by_key.pop(key, ())
            stale_inos.append(key[1])
            for item in entries:
                _idle_lru.pop(id(item.conn), None)
                stale_entries.append(item)

        if current_ino != 0:
            bucket = _idle_by_key.get((db_key, current_ino))
            if bucket:
                reused = bucket.pop()
                if not bucket:
                    _idle_by_key.pop((db_key, current_ino), None)
                _idle_lru.pop(id(reused.conn), None)
                _checked_out[id(reused.conn)] = reused
        checkout_gen = _cache_generation

    if stale_inos:
        with _init_lock:
            for old_ino in stale_inos:
                _initialized_dbs.discard((db_key, old_ino))
                _legacy_imported_dbs.discard((db_key, old_ino))
    for item in stale_entries:
        _close_quietly(item.conn)

    if reused is not None:
        return reused

    conn = _connect(db_path)
    actual_ino = _stat_inode(db_path)
    if current_ino == 0 and actual_ino:
        # File was newly created by _connect; clear any stale cache entry in case the OS recycled the inode.
        with _init_lock:
            _initialized_dbs.discard((db_key, actual_ino))
            _legacy_imported_dbs.discard((db_key, actual_ino))

    with _pool_lock:
        entry = _PooledConn(
            db_key=db_key,
            inode=actual_ino,
            conn=conn,
            generation=checkout_gen,
            close_on_checkin=(_cache_generation != checkout_gen),
        )
        _checked_out[id(conn)] = entry
    return entry


def _checkin_connection(entry: _PooledConn, *, discard: bool = False) -> None:
    """Return a checked-out connection to the bounded idle pool or close it on the owning thread."""
    conn = entry.conn
    if not discard:
        try:
            if conn.in_transaction:
                conn.rollback()
        except sqlite3.Error:
            logger.debug("Discarding pooled trace connection after rollback failure", exc_info=True)
            discard = True

    if not discard:
        current_ino = _stat_inode(Path(entry.db_key))
        if current_ino == 0 or current_ino != entry.inode:
            discard = True

    to_close: list[sqlite3.Connection] = []
    with _pool_lock:
        _checked_out.pop(id(conn), None)
        max_per_db = max(0, int(_POOL_MAX_IDLE_PER_DB))
        max_total = max(0, int(_POOL_MAX_IDLE_TOTAL))
        should_close = (
            discard
            or entry.close_on_checkin
            or entry.generation != _cache_generation
            or max_per_db == 0
            or max_total == 0
        )
        if should_close:
            to_close.append(conn)
        else:
            key = (entry.db_key, entry.inode)
            bucket = _idle_by_key[key]
            bucket.append(entry)
            _idle_lru[id(conn)] = entry
            _idle_lru.move_to_end(id(conn))

            while len(bucket) > max_per_db:
                evicted = bucket.pop(0)
                _idle_lru.pop(id(evicted.conn), None)
                to_close.append(evicted.conn)

            while len(_idle_lru) > max_total:
                _, oldest = _idle_lru.popitem(last=False)
                oldest_key = (oldest.db_key, oldest.inode)
                oldest_bucket = _idle_by_key.get(oldest_key)
                if oldest_bucket is not None:
                    try:
                        oldest_bucket.remove(oldest)
                    except ValueError:
                        # logging-guardrail: ignore[silent-except]: entry already evicted from per-db bucket
                        pass
                    if not oldest_bucket:
                        _idle_by_key.pop(oldest_key, None)
                to_close.append(oldest.conn)

    for stale_conn in to_close:
        _close_quietly(stale_conn)


@contextmanager
def _cached_connection(db_path: Path) -> Generator[tuple[sqlite3.Connection, int], None, None]:
    """Check out a pooled ``(conn, inode)`` and return or discard it cleanly in ``finally``."""
    entry = _checkout_connection(db_path)
    discard = False
    try:
        yield entry.conn, entry.inode
    except sqlite3.Error:
        discard = True
        raise
    finally:
        _checkin_connection(entry, discard=discard)


def close_cached_connections() -> int:
    """Close all idle pooled trace SQLite connections and defer-close active handles on check-in.

    Safe to call during ``ManagedTraceWriter.shutdown`` (including after flush timeouts)
    and pytest teardown. Never closes a connection currently checked out by another thread.
    Returns the number of idle connections closed immediately.
    """
    global _cache_generation
    with _pool_lock:
        _cache_generation += 1
        idle_entries = list(_idle_lru.values())
        _idle_lru.clear()
        _idle_by_key.clear()
        for active in _checked_out.values():
            active.close_on_checkin = True
    with _init_lock:
        _legacy_imported_dbs.clear()
    for entry in idle_entries:
        _close_quietly(entry.conn)
    return len(idle_entries)


@contextmanager
def _read_snapshot(conn: sqlite3.Connection) -> Generator[None, None, None]:
    """Run multiple ``SELECT`` queries in a single consistent WAL deferred read transaction."""
    if getattr(conn, "in_transaction", False):
        yield
        return
    tx_cur = conn.cursor()
    tx_cur.execute("BEGIN")
    try:
        yield
    finally:
        try:
            if getattr(conn, "in_transaction", True):
                tx_cur.execute("ROLLBACK")
        except sqlite3.Error:
            logger.debug("Ignoring sqlite3 error while ending read snapshot transaction", exc_info=True)
        finally:
            close_cur = getattr(tx_cur, "close", None)
            if callable(close_cur):
                try:
                    close_cur()
                except sqlite3.Error:
                    logger.debug("Ignoring sqlite3 error while closing read snapshot cursor", exc_info=True)


def _is_busy_error(exc: sqlite3.OperationalError) -> bool:
    msg = str(exc).lower()
    return "locked" in msg or "busy" in msg


def _run_write_tx(conn: sqlite3.Connection, work: Callable[[], Any]) -> Any:
    last_err: sqlite3.OperationalError | None = None
    for attempt in range(_WRITE_RETRIES):
        try:
            conn.execute("BEGIN IMMEDIATE")
            try:
                result = work()
                conn.execute("COMMIT")
                return result
            except BaseException:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise
        except sqlite3.OperationalError as exc:
            if not _is_busy_error(exc) or attempt == _WRITE_RETRIES - 1:
                raise
            last_err = exc
            time.sleep(0.01 * (attempt + 1))
    if last_err is not None:  # pragma: no cover - defensive
        raise last_err
    return None


def _set_pragmas_with_retry(conn: sqlite3.Connection, *, enable_incremental_vacuum: bool = True) -> None:
    """Configure WAL mode, synchronous level, and incremental auto-vacuum outside transactions."""
    for attempt in range(_WRITE_RETRIES):
        try:
            if enable_incremental_vacuum:
                page_count_row = conn.execute("PRAGMA page_count").fetchone()
                page_count = int(page_count_row[0]) if page_count_row is not None else 0
                if page_count == 0:
                    conn.execute("PRAGMA auto_vacuum = INCREMENTAL")
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA synchronous = NORMAL")
            return
        except sqlite3.OperationalError as exc:
            if not _is_busy_error(exc) or attempt == _WRITE_RETRIES - 1:
                raise
            time.sleep(0.01 * (attempt + 1))


def _ensure_nullable_byte_offset(conn: sqlite3.Connection) -> bool:
    """Migrate legacy v1/v2 ``trace_records`` where ``byte_offset`` had ``NOT NULL``."""
    cols = conn.execute("PRAGMA table_info(trace_records)").fetchall()
    needs_migration = any(col["name"] == "byte_offset" and int(col["notnull"]) == 1 for col in cols)
    if not needs_migration:
        return False
    conn.execute(
        """
        CREATE TABLE trace_records_v3 (
            seq INTEGER PRIMARY KEY AUTOINCREMENT,
            run_id TEXT NOT NULL,
            record_json TEXT NOT NULL,
            byte_offset INTEGER UNIQUE
        )
        """
    )
    conn.execute(
        """
        INSERT INTO trace_records_v3 (seq, run_id, record_json, byte_offset)
        SELECT seq, run_id, record_json, byte_offset FROM trace_records
        """
    )
    conn.execute("DROP TABLE trace_records")
    conn.execute("ALTER TABLE trace_records_v3 RENAME TO trace_records")
    conn.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_trace_records_run_id_seq
            ON trace_records (run_id, seq)
        """
    )
    return True


def _rebuild_all_run_summaries(conn: sqlite3.Connection) -> None:
    """Rebuild ``trace_runs`` from all canonical rows currently stored in ``trace_records``."""
    conn.execute("DELETE FROM trace_runs")
    rows = conn.execute("SELECT seq, run_id, record_json FROM trace_records ORDER BY seq ASC").fetchall()
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    first_seq_by_run: dict[str, int] = {}
    for row in rows:
        run_id = str(row["run_id"])
        if not run_id:
            continue
        try:
            rec = json.loads(row["record_json"])
        except json.JSONDecodeError:
            continue
        if not isinstance(rec, dict):
            continue
        grouped[run_id].append(rec)
        if run_id not in first_seq_by_run:
            first_seq_by_run[run_id] = int(row["seq"])
    if grouped:
        run_rows = [_run_row_params(run_id, first_seq_by_run[run_id], recs) for run_id, recs in grouped.items()]
        conn.executemany(_UPSERT_RUN_SQL, run_rows)


def _extract_record_metadata(rec: dict[str, Any]) -> tuple[str, str | None]:
    """Extract indexed ``(timestamp, workspace_id)`` metadata from a trace record dict."""
    ts = str(rec.get("timestamp") or "")
    if "workspace_id" not in rec:
        ws_val: str | None = None
    elif rec["workspace_id"] is None:
        ws_val = ""
    else:
        ws_val = str(rec["workspace_id"])
    return ts, ws_val


def _backfill_record_metadata(conn: sqlite3.Connection) -> None:
    """Backfill ``timestamp`` and ``workspace_id`` columns in bounded batches from ``record_json``."""
    last_seq = -1
    while True:
        batch = conn.execute(
            """
            SELECT seq, record_json
            FROM trace_records
            WHERE seq > ? AND timestamp IS NULL
            ORDER BY seq ASC
            LIMIT ?
            """,
            (last_seq, _EXPORT_FETCH_BATCH_SIZE),
        ).fetchall()
        if not batch:
            break
        updates: list[tuple[str, str | None, int]] = []
        for row in batch:
            seq = int(row["seq"])
            last_seq = seq
            try:
                rec = json.loads(row["record_json"])
            except (json.JSONDecodeError, TypeError):
                updates.append(("", "", seq))
                continue
            if not isinstance(rec, dict):
                updates.append(("", "", seq))
                continue
            ts, ws_val = _extract_record_metadata(rec)
            updates.append((ts, ws_val, seq))
        if updates:
            conn.executemany(
                "UPDATE trace_records SET timestamp = ?, workspace_id = ? WHERE seq = ?",
                updates,
            )


def _ensure_record_metadata_columns(conn: sqlite3.Connection, *, force_backfill: bool = False) -> bool:
    """Idempotently add v4 ``timestamp``/``workspace_id`` columns, backfill rows, and create index."""
    cols = {str(col["name"]) for col in conn.execute("PRAGMA table_info(trace_records)").fetchall()}
    added = False
    if "timestamp" not in cols:
        conn.execute("ALTER TABLE trace_records ADD COLUMN timestamp TEXT")
        added = True
    if "workspace_id" not in cols:
        conn.execute("ALTER TABLE trace_records ADD COLUMN workspace_id TEXT")
        added = True
    if added or force_backfill:
        _backfill_record_metadata(conn)
    conn.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_trace_records_ts_seq
            ON trace_records (timestamp, seq)
        """
    )
    return added


def _ensure_run_summary_columns(conn: sqlite3.Connection) -> bool:
    """Idempotently add v5 ``langfuse_trace_id`` and v6 ``summary_state_json`` columns to ``trace_runs``."""
    cols = {str(col["name"]) for col in conn.execute("PRAGMA table_info(trace_runs)").fetchall()}
    added = False
    if "langfuse_trace_id" not in cols:
        conn.execute("ALTER TABLE trace_runs ADD COLUMN langfuse_trace_id TEXT")
        added = True
    if "summary_state_json" not in cols:
        conn.execute("ALTER TABLE trace_runs ADD COLUMN summary_state_json TEXT")
        added = True
    return added


def _init_schema(conn: sqlite3.Connection) -> None:
    # Enable incremental auto-vacuum (on new DBs) and WAL mode outside an explicit transaction.
    _set_pragmas_with_retry(conn, enable_incremental_vacuum=True)

    def _create() -> None:
        for stmt in _SCHEMA_SQL.strip().split(";"):
            sql = stmt.strip()
            if sql:
                conn.execute(sql)
        row = conn.execute("SELECT value FROM index_meta WHERE key = 'schema_version'").fetchone()
        migrated_table = _ensure_nullable_byte_offset(conn)
        schema_upgraded = row is not None and row["value"] != SCHEMA_VERSION
        _ensure_record_metadata_columns(conn, force_backfill=migrated_table or schema_upgraded)
        added_summary_columns = _ensure_run_summary_columns(conn)
        if schema_upgraded or migrated_table or added_summary_columns:
            # Preserve canonical SQLite records across schema upgrades and rebuild derived summaries.
            _rebuild_all_run_summaries(conn)
        conn.execute(
            "INSERT OR REPLACE INTO index_meta (key, value) VALUES ('schema_version', ?)",
            (SCHEMA_VERSION,),
        )
        _bump_dashboard_version(conn)

    _run_write_tx(conn, _create)


def _ensure_initialized(db_path: Path, conn: sqlite3.Connection, *, ino: int | None = None) -> int:
    resolved_ino = _stat_inode(db_path) if ino is None else ino
    key = (str(db_path), resolved_ino)
    if resolved_ino and key in _initialized_dbs:
        return resolved_ino

    with _init_lock:
        if resolved_ino and key in _initialized_dbs:
            return resolved_ino
        needs_init = True
        if resolved_ino:
            try:
                row = conn.execute("SELECT value FROM index_meta WHERE key = 'schema_version'").fetchone()
                if row is not None and row["value"] == SCHEMA_VERSION:
                    needs_init = False
            except sqlite3.OperationalError:
                needs_init = True
        if needs_init:
            _init_schema(conn)
        final_ino = _stat_inode(db_path)
        if final_ino:
            _initialized_dbs.add((str(db_path), final_ino))
        return final_ino


def _read_meta(conn: sqlite3.Connection) -> dict[str, str]:
    rows = conn.execute("SELECT key, value FROM index_meta").fetchall()
    return {str(row["key"]): str(row["value"]) for row in rows}


def _write_meta(conn: sqlite3.Connection, values: dict[str, str]) -> None:
    conn.executemany(
        "INSERT OR REPLACE INTO index_meta (key, value) VALUES (?, ?)",
        list(values.items()),
    )


def _bump_dashboard_version(conn: sqlite3.Connection) -> None:
    """Atomically increment the monotonic dashboard write version inside an active write tx."""
    conn.execute(
        """
        INSERT INTO index_meta (key, value) VALUES (?, '1')
        ON CONFLICT(key) DO UPDATE SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT)
        """,
        (_DASHBOARD_VERSION_META_KEY,),
    )


def _clone_dashboard_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """Return a defensive copy of a dashboard aggregate payload so callers cannot mutate cached entries."""
    return {
        "totals": dict(payload["totals"]),
        "by_status": dict(payload["by_status"]),
        "by_flag": dict(payload["by_flag"]),
        "by_handler": dict(payload["by_handler"]),
        "by_use_case": dict(payload["by_use_case"]),
        "by_intent": dict(payload["by_intent"]),
        "by_channel": dict(payload["by_channel"]),
        "uc08_verdicts": dict(payload["uc08_verdicts"]),
        "staff_reviews": dict(payload["staff_reviews"]),
        "series": [dict(item) for item in payload["series"]],
    }


def clear_dashboard_cache() -> None:
    """Clear the in-memory dashboard aggregate cache."""
    with _dashboard_cache_lock:
        _dashboard_cache.clear()


def _head_sha256(trace_file: Path, length: int) -> str:
    if length <= 0:
        return ""
    with trace_file.open("rb") as fh:
        data = fh.read(length)
    return hashlib.sha256(data).hexdigest()


def _valid_record(rec: Any, workspace_id: str) -> TypeGuard[dict[str, Any]]:
    return isinstance(rec, dict) and bool(rec.get("run_id")) and rec.get("workspace_id", workspace_id) == workspace_id


def _new_run_summary_state(run_id: str, first_seq: int) -> dict[str, Any]:
    """Create an empty compact incremental summary state for a single ``run_id``."""
    return {
        "v": 1,
        "rid": run_id,
        "fseq": first_seq,
        "n": 0,
        "cid": "",
        "lf": "",
        "ts": None,
        "deliv": None,
        "wf": None,
        "rd": None,
        "cb": None,
        "uc03": None,
        "tc": 0,
        "api_u": 0,
        "tkt_t": False,
        "tkt_b": False,
        "cmp": False,
        "t_err": False,
        "t_fail": False,
        "t_ret": False,
        "r_err": False,
        "r_flg": False,
        "r_deg": False,
        "r_pnd": False,
        "ws_u": False,
        "llm_e": False,
        "mg_r": False,
        "tk_wf": None,
        "tk_cb": None,
        "tk_rv_b": None,
        "tk_rv_s": None,
        "tk_rs_b": None,
        "tk_rs_s": None,
        "emb_t": 0,
        "emb_c": 0.0,
    }


def _preview_if_truthy(value: Any, preview_fn: Callable[[Any], str]) -> str | None:
    if not value:
        return None
    return preview_fn(value)


def _fold_record_into_state(state: dict[str, Any], rec: dict[str, Any]) -> None:
    """Fold a single trace record into compact per-run summary state in O(1) time.

    Preserves exact output parity with ``services.trace_explorer.summarize``,
    ``_by_kind``, ``_merge_callback_records``, ``_tokens``, ``flags``, ``_status``,
    ``_tool_calls``, and ``_tool_result_status``.
    """
    from services.trace_explorer import (
        OK_TOOL_STATUSES,
        TICKET_TOOLS,
        _kind,
        _preview,
        _tool_result_status,
        is_valid_langfuse_trace_id,
    )

    if state["n"] == 0:
        state["cid"] = str(rec.get("conversation_id") or "")
    state["n"] += 1

    if not is_valid_langfuse_trace_id(state["lf"]):
        state["lf"] = None
        raw_lf = rec.get("langfuse_trace_id")
        if isinstance(raw_lf, str):
            candidate_lf = raw_lf.strip()
            if is_valid_langfuse_trace_id(candidate_lf):
                state["lf"] = candidate_lf

    ts = str(rec.get("timestamp") or "")
    if state["ts"] is None or ts < state["ts"]:
        state["ts"] = ts

    kind = _kind(rec)

    # All-records monotone flags and counters
    if rec.get("ticket_branch"):
        state["tkt_b"] = True
    if rec.get("compaction"):
        state["cmp"] = True

    rec_status = rec.get("status")
    if rec_status == TraceStatus.ERROR.value or rec.get("error"):
        state["r_err"] = True
    if rec_status == TraceStatus.FLAGGED.value:
        state["r_flg"] = True
    if rec_status == TraceStatus.DEGRADED.value:
        state["r_deg"] = True
    if rec_status == TraceStatus.PENDING_REVIEW.value:
        state["r_pnd"] = True
    if rec.get("workspace_unavailable"):
        state["ws_u"] = True

    retrieval_val = rec.get("retrieval")
    if (isinstance(retrieval_val, dict) and retrieval_val.get("reason") in ("llm_error", "agent_error")) or bool(
        rec.get("llm_errors")
    ):
        state["llm_e"] = True

    mg_val = rec.get("money_guard")
    if isinstance(mg_val, dict) and bool(mg_val.get("reply_replaced")):
        state["mg_r"] = True

    # Tool calls and channel_send deliveries
    for call in rec.get("tool_calls") or []:
        if not isinstance(call, dict):
            continue
        state["tc"] += 1
        if call.get("tool_name") in TICKET_TOOLS:
            state["tkt_t"] = True
        call_status = call.get("status")
        res_status = _tool_result_status(call)
        if call_status == "error":
            state["t_err"] = True
            state["t_fail"] = True
        elif (res_status or "ok") not in OK_TOOL_STATUSES:
            state["t_fail"] = True
        if res_status == "api_unavailable":
            state["api_u"] += 1
        output = call.get("output")
        if isinstance(output, dict):
            attempts = output.get("attempts")
            if isinstance(attempts, int) and attempts > 1:
                state["t_ret"] = True
            if kind == "channel_send":
                state["deliv"] = output.get("status")

    # Embedding calls totals
    for emb_call in rec.get("embedding_calls") or []:
        if not isinstance(emb_call, dict):
            continue
        p = int(emb_call.get("prompt_tokens") or 0)
        t = int(emb_call.get("total_tokens") or p)
        state["emb_t"] += t
        state["emb_c"] += float(emb_call.get("estimated_cost_usd") or 0.0)

    # Token usage buckets
    usage = rec.get("token_usage")
    if isinstance(usage, dict):
        t = int(usage.get("total_tokens") or 0)
        usd = round(float(usage.get("estimated_cost_usd") or 0.0), 6)
        emb_t = int(usage.get("embedding_tokens") or 0)
        emb_usd = float(usage.get("embedding_cost_usd") or 0.0)
        entry = [t, usd, emb_t, emb_usd]
        phase = rec.get("phase")
        if kind == "workflow":
            cur_best = state["tk_wf"]
            if cur_best is None or t > cur_best[0]:
                state["tk_wf"] = entry
        elif kind == "review_decision":
            cur_best = state["tk_rv_b"]
            if cur_best is None or t > cur_best[0]:
                state["tk_rv_b"] = entry
            cur_sum = state["tk_rv_s"]
            if cur_sum is None:
                state["tk_rv_s"] = list(entry)
            else:
                cur_sum[0] += t
                cur_sum[1] += usd
                cur_sum[2] += emb_t
                cur_sum[3] += emb_usd
        elif kind == "callback" and phase == "review_resume":
            cur_best = state["tk_rs_b"]
            if cur_best is None or t > cur_best[0]:
                state["tk_rs_b"] = entry
            cur_sum = state["tk_rs_s"]
            if cur_sum is None:
                state["tk_rs_s"] = list(entry)
            else:
                cur_sum[0] += t
                cur_sum[1] += usd
                cur_sum[2] += emb_t
                cur_sum[3] += emb_usd
        else:
            cur_best = state["tk_cb"]
            if cur_best is None or t > cur_best[0]:
                state["tk_cb"] = entry

    # Kind-specific views matching _by_kind / _merge_callback_records
    if kind == "workflow":
        reviewer = rec.get("uc08_review") or {}
        uc08_blocked = False
        uc08_revised = False
        if reviewer:
            rounds = reviewer.get("rounds") or []
            first_draft = (rounds[0] or {}).get("draft") if rounds else None
            if reviewer.get("final_verdict") not in (None, "approve"):
                uc08_blocked = True
            elif first_draft is not None and reviewer.get("final_reply") != first_draft:
                uc08_revised = True
        ret = rec.get("retrieval") or {}
        rev = rec.get("review")
        state["wf"] = {
            "h": rec.get("handler") or "",
            "ik": "intent" in rec,
            "cl": any(isinstance(n, dict) and n.get("node") == "classify" for n in rec.get("nodes") or []),
            "pi": (rec.get("intent") or {}).get("primary_intent"),
            "hr": bool(rec.get("retrieval")),
            "ni": bool(ret.get("no_info")),
            "rr": (ret.get("attempts") or 0) > 1,
            "ht": bool((rec.get("memory") or {}).get("history_turns")),
            "hu": bool(rec.get("uc08_review")),
            "uv": reviewer.get("final_verdict") or rec.get("review_verdict"),
            "ub": uc08_blocked,
            "ur": uc08_revised,
            "rs": (rev or {}).get("status"),
            "lat": rec.get("total_latency_ms"),
            "in": _preview_if_truthy(rec.get("input_message"), _preview),
            "rp": _preview_if_truthy(rec.get("final_response"), _preview),
        }
    elif kind == "review_decision":
        rev = rec.get("review")
        state["rd"] = {
            "h": rec.get("handler", ""),
            "hr": bool(rev),
            "rs": (rev or {}).get("status"),
            "rp": _preview_if_truthy(rec.get("final_response"), _preview),
        }
    elif kind == "uc03":
        state["uc03"] = {
            "ik": "intent_classification" in rec,
            "pi": (rec.get("intent_classification") or {}).get("primary_intent"),
            "lat": rec.get("total_latency_ms"),
            "in": _preview_if_truthy(rec.get("input_message"), _preview),
        }
    elif kind == "callback":
        cb = state["cb"]
        if cb is None:
            list_sig = False
            nonlist_sig = False
            for f in ("tool_calls", "ticket_branch", "confirmations"):
                v = rec.get(f)
                if isinstance(v, list):
                    if v:
                        list_sig = True
                elif v:
                    nonlist_sig = True
            ic_val = rec.get("intent_classification")
            mg = rec.get("money_guard")
            fp = rec.get("fast_path")
            lat = rec.get("total_latency_ms")
            in_msg = rec.get("input_message")
            state["cb"] = {
                "n0": rec.get("node") is None,
                "ls": list_sig,
                "nls": nonlist_sig,
                "mgs": mg is not None,
                "mgt": bool(mg),
                "fps": fp is not None,
                "fpt": bool(fp),
                "ik": "intent_classification" in rec,
                "ics": ic_val is not None,
                "pi": (ic_val or {}).get("primary_intent") if isinstance(ic_val, dict) else None,
                "lats": lat is not None,
                "lat": lat,
                "ins": in_msg is not None,
                "in": _preview_if_truthy(in_msg, _preview),
            }
        else:
            # Subsequent callback merge follows _merge_callback_records semantics:
            # list fields concatenate (turning non-list into []), preserve fields keep first non-None.
            cb["nls"] = False
            for f in ("tool_calls", "ticket_branch", "confirmations"):
                v = rec.get(f)
                if isinstance(v, list) and v:
                    cb["ls"] = True
            if not cb["mgs"] and rec.get("money_guard") is not None:
                cb["mgs"] = True
                cb["mgt"] = bool(rec["money_guard"])
            if not cb["fps"] and rec.get("fast_path") is not None:
                cb["fps"] = True
                cb["fpt"] = bool(rec["fast_path"])
            if rec.get("intent_classification") is not None:
                cb["ik"] = True
                if not cb["ics"]:
                    cb["ics"] = True
                    ic_val = rec["intent_classification"]
                    cb["pi"] = ic_val.get("primary_intent") if isinstance(ic_val, dict) else None
            if not cb["lats"] and rec.get("total_latency_ms") is not None:
                cb["lats"] = True
                cb["lat"] = rec["total_latency_ms"]
            if not cb["ins"] and rec.get("input_message") is not None:
                cb["ins"] = True
                cb["in"] = _preview_if_truthy(rec["input_message"], _preview)


def _state_to_run_row_params(state: dict[str, Any]) -> tuple[Any, ...]:
    """Derive ``trace_runs`` row parameters directly from compact incremental state."""
    from observability.tracer import run_id_to_langfuse_trace_id
    from schemas.ticket import conversation_channel
    from services.trace_explorer import is_valid_langfuse_trace_id

    run_id = str(state["rid"])
    first_seq = int(state["fseq"])
    wf = state["wf"]
    rd = state["rd"]
    cb_raw = state["cb"]
    uc03_raw = state["uc03"]
    cb = cb_raw if cb_raw is not None else uc03_raw

    has_wf = wf is not None
    if has_wf:
        standalone_uc03 = False
    elif uc03_raw is not None:
        standalone_uc03 = True
    elif cb_raw is not None:
        standalone_uc03 = bool(cb_raw["n0"] or cb_raw["ls"] or cb_raw["nls"] or cb_raw["mgt"] or cb_raw["fpt"])
    else:
        standalone_uc03 = False

    wf_handler = wf["h"] if wf is not None else ""
    uc_handler = wf_handler or ("uc03" if standalone_uc03 else "")
    handler = wf_handler or ("uc03" if standalone_uc03 else (rd["h"] if rd is not None else ""))

    # use_cases
    found_uc: list[str] = []
    if wf is not None and (wf["pi"] or wf["cl"]):
        found_uc.append("UC-01")
    if uc_handler == "uc02" or (wf is not None and wf["hr"]):
        found_uc.append("UC-02")
    if uc_handler == "uc03" or standalone_uc03:
        found_uc.append("UC-03")
    if state["tkt_t"] or state["tkt_b"]:
        found_uc.append("UC-04")
    if (wf is not None and wf["ht"]) or state["cmp"]:
        found_uc.append("UC-06")
    if wf is not None and wf["hu"]:
        found_uc.append("UC-08")

    # review
    uc08_verdict = wf["uv"] if wf is not None else None
    if rd is not None and rd["hr"]:
        staff_status = rd["rs"]
    elif wf is not None:
        staff_status = wf["rs"]
    else:
        staff_status = None

    # missing_intent
    if has_wf:
        missing_intent = (not bool(wf["pi"])) if (wf["ik"] or wf["cl"]) else False
    elif cb is not None and cb["ik"]:
        missing_intent = not bool(cb["pi"])
    else:
        missing_intent = False

    # flags (exact order matching trace_explorer.flags)
    out_flags: list[str] = []
    if staff_status:
        out_flags.append("staff_review")
    if wf is not None:
        if wf["ub"]:
            out_flags.append("uc08_blocked")
        elif wf["ur"]:
            out_flags.append("uc08_revised")
        if wf["ni"]:
            out_flags.append("no_info")
    if state["t_fail"]:
        out_flags.append("tool_failed")
    if state["t_ret"] or (wf is not None and wf["rr"]):
        out_flags.append("retried")
    if state["r_flg"]:
        out_flags.append("flagged")
    if state["llm_e"]:
        out_flags.append("llm_error")
    if missing_intent:
        out_flags.append("missing_intent")
    if state["api_u"] > 0:
        out_flags.append("api_unavailable")
    if state["mg_r"]:
        out_flags.append("money_guard")

    # status (exact priority ladder matching trace_explorer._status)
    if state["r_err"] or state["llm_e"] or state["t_err"] or state["api_u"] > 0:
        status = TraceStatus.ERROR.value
    elif state["r_flg"]:
        status = TraceStatus.FLAGGED.value
    elif state["r_deg"] or missing_intent or state["mg_r"] or state["ws_u"]:
        status = TraceStatus.DEGRADED.value
    elif staff_status == "pending" or state["r_pnd"]:
        status = TraceStatus.PENDING_REVIEW.value
    else:
        status = TraceStatus.SUCCESS.value

    # tokens (exact 4-bucket deduplication + embedding delta matching trace_explorer._tokens)
    selected: list[list[Any]] = []
    tk_wf = state["tk_wf"]
    tk_cb = state["tk_cb"]
    if tk_wf is not None and tk_cb is not None:
        selected.append(tk_wf if tk_wf[0] >= tk_cb[0] else tk_cb)
    else:
        if tk_wf is not None:
            selected.append(tk_wf)
        if tk_cb is not None:
            selected.append(tk_cb)

    tk_rv_b = state["tk_rv_b"]
    tk_rs_b = state["tk_rs_b"]
    if tk_rv_b is not None and tk_rs_b is not None:
        selected.append(tk_rv_b if tk_rv_b[0] >= tk_rs_b[0] else tk_rs_b)
    else:
        if state["tk_rv_s"] is not None:
            selected.append(state["tk_rv_s"])
        if state["tk_rs_s"] is not None:
            selected.append(state["tk_rs_s"])

    total_tokens = sum(int(e[0]) for e in selected)
    cost = sum(float(e[1]) for e in selected)
    selected_emb_tokens = sum(int(e[2]) for e in selected)
    selected_emb_cost = sum(float(e[3]) for e in selected)
    emb_total = int(state["emb_t"])
    emb_cost = float(state["emb_c"])
    if emb_total > selected_emb_tokens:
        total_tokens += emb_total - selected_emb_tokens
        cost += max(0.0, emb_cost - selected_emb_cost)
    estimated_cost_usd = round(cost, 6)

    # intent, latency, previews, langfuse_trace_id, search_text
    intent = (wf["pi"] if wf is not None else None) or (cb["pi"] if (not has_wf and cb is not None) else None)
    latency_ms = (wf["lat"] if wf is not None else None) or (cb["lat"] if cb is not None else None)
    input_preview = (wf["in"] if wf is not None else None) or (cb["in"] if cb is not None else None) or ""
    reply_preview = (rd["rp"] if rd is not None else None) or (wf["rp"] if wf is not None else None) or ""

    conversation_id = str(state["cid"] or "")
    channel = str(conversation_channel(conversation_id))
    raw_lf = state["lf"]
    langfuse_trace_id = (
        raw_lf.strip()
        if isinstance(raw_lf, str) and is_valid_langfuse_trace_id(raw_lf)
        else run_id_to_langfuse_trace_id(run_id)
    )
    timestamp = str(state["ts"] if state["ts"] is not None else "")
    api_unavailable = int(state["api_u"])
    search_text = "\x00".join(
        (
            run_id.lower(),
            langfuse_trace_id.lower(),
            conversation_id.lower(),
            input_preview.lower(),
            (str(intent) if intent else "").lower(),
        )
    )
    summary_state_json = json.dumps(state, ensure_ascii=False, separators=(",", ":"))
    return (
        run_id,
        langfuse_trace_id,
        first_seq,
        conversation_id,
        channel,
        state["deliv"],
        timestamp,
        handler,
        json.dumps(found_uc, ensure_ascii=False),
        intent,
        status,
        latency_ms,
        total_tokens,
        estimated_cost_usd,
        int(state["tc"]),
        uc08_verdict,
        staff_status,
        json.dumps(out_flags, ensure_ascii=False),
        input_preview,
        reply_preview,
        api_unavailable,
        search_text,
        summary_state_json,
    )


def _build_run_summary_state(run_id: str, first_seq: int, records: list[dict[str, Any]]) -> dict[str, Any]:
    state = _new_run_summary_state(run_id, first_seq)
    for rec in records:
        _fold_record_into_state(state, rec)
    return state


def _run_row_params(run_id: str, first_seq: int, records: list[dict[str, Any]]) -> tuple[Any, ...]:
    from services.trace_explorer import _tool_calls, _tool_result_status, summarize

    summary = summarize(run_id, records)
    api_unavailable = sum(1 for call in _tool_calls(records) if _tool_result_status(call) == "api_unavailable")
    langfuse_trace_id = str(summary.get("langfuse_trace_id") or "")
    search_text = "\x00".join(
        (
            summary["run_id"].lower(),
            langfuse_trace_id.lower(),
            summary["conversation_id"].lower(),
            (summary["input_preview"] or "").lower(),
            (summary["intent"] or "").lower(),
        )
    )
    state = _build_run_summary_state(run_id, first_seq, records)
    summary_state_json = json.dumps(state, ensure_ascii=False, separators=(",", ":"))
    return (
        summary["run_id"],
        langfuse_trace_id,
        first_seq,
        summary["conversation_id"],
        summary["channel"],
        summary["delivery"],
        summary["timestamp"],
        summary["handler"],
        json.dumps(summary["use_cases"], ensure_ascii=False),
        summary["intent"],
        summary["status"],
        summary["latency_ms"],
        int(summary["total_tokens"]),
        float(summary["estimated_cost_usd"]),
        int(summary["tool_calls_count"]),
        summary["uc08_verdict"],
        summary["staff_review"],
        json.dumps(summary["flags"], ensure_ascii=False),
        summary["input_preview"],
        summary["reply_preview"],
        api_unavailable,
        search_text,
        summary_state_json,
    )


def _rebuild_run_summary(conn: sqlite3.Connection, run_id: str) -> None:
    rows = conn.execute(
        "SELECT seq, record_json FROM trace_records WHERE run_id = ? ORDER BY seq ASC",
        (run_id,),
    ).fetchall()
    if not rows:
        conn.execute("DELETE FROM trace_runs WHERE run_id = ?", (run_id,))
        return
    records = [json.loads(row["record_json"]) for row in rows]
    first_seq = int(rows[0]["seq"])
    conn.execute(_UPSERT_RUN_SQL, _run_row_params(run_id, first_seq, records))


def _update_run_summary_incremental(
    conn: sqlite3.Connection,
    run_id: str,
    seq: int,
    record: dict[str, Any],
) -> None:
    """Fold ``record`` into ``trace_runs`` in O(1), falling back to full rebuild when state is absent."""
    row = conn.execute(
        "SELECT summary_state_json FROM trace_runs WHERE run_id = ?",
        (run_id,),
    ).fetchone()
    if row is None:
        state = _new_run_summary_state(run_id, seq)
        _fold_record_into_state(state, record)
        conn.execute(_UPSERT_RUN_SQL, _state_to_run_row_params(state))
        return

    raw_state = row["summary_state_json"]
    if not isinstance(raw_state, str) or not raw_state:
        _rebuild_run_summary(conn, run_id)
        return
    try:
        state = json.loads(raw_state)
    except json.JSONDecodeError:
        _rebuild_run_summary(conn, run_id)
        return
    if not isinstance(state, dict) or state.get("v") != 1:
        _rebuild_run_summary(conn, run_id)
        return

    _fold_record_into_state(state, record)
    conn.execute(_UPSERT_RUN_SQL, _state_to_run_row_params(state))


def _import_legacy_jsonl_in_tx(
    conn: sqlite3.Connection,
    workspace_id: str,
    trace_file: Path,
    stat: os.stat_result,
) -> int:
    """Import legacy ``trace.jsonl`` records once into the canonical SQLite store.

    Returns the number of imported records. Idempotent via ``byte_offset`` uniqueness
    and ``legacy_jsonl_imported`` metadata flag.
    """
    meta = _read_meta(conn)
    if meta.get("legacy_jsonl_imported") == "1":
        return 0

    synced_offset = int(meta.get("jsonl_offset", "0"))
    synced_inode = int(meta.get("jsonl_inode", "0"))
    if synced_offset > 0 and (stat.st_size < synced_offset or (synced_inode and stat.st_ino != synced_inode)):
        synced_offset = 0

    imported = 0
    new_offset = synced_offset
    if stat.st_size > synced_offset:
        record_rows: list[tuple[str, str, int, str, str | None]] = []
        affected_runs: list[str] = []
        affected_seen: set[str] = set()

        with trace_file.open("rb") as fh:
            fh.seek(synced_offset)
            while True:
                line_offset = fh.tell()
                raw_line = fh.readline()
                if not raw_line:
                    break
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    logger.warning(
                        "Skipping malformed JSONL trace record at offset %s for workspace=%s",
                        line_offset,
                        workspace_id,
                    )
                    continue
                if not _valid_record(rec, workspace_id):
                    continue
                run_id = str(rec["run_id"])
                ts, ws_val = _extract_record_metadata(rec)
                record_rows.append((run_id, line, line_offset, ts, ws_val))
                if run_id not in affected_seen:
                    affected_seen.add(run_id)
                    affected_runs.append(run_id)
            new_offset = fh.tell()

        if record_rows:
            conn.executemany(
                """
                INSERT OR IGNORE INTO trace_records (run_id, record_json, byte_offset, timestamp, workspace_id)
                VALUES (?, ?, ?, ?, ?)
                """,
                record_rows,
            )
            imported = len(record_rows)
            for run_id in affected_runs:
                _rebuild_run_summary(conn, run_id)

    new_head_len = min(HEAD_HASH_BYTES, new_offset)
    new_head_sha = _head_sha256(trace_file, new_head_len) if new_head_len > 0 else ""

    _write_meta(
        conn,
        {
            "schema_version": SCHEMA_VERSION,
            "legacy_jsonl_imported": "1",
            "jsonl_offset": str(new_offset),
            "jsonl_mtime_ns": str(stat.st_mtime_ns),
            "jsonl_inode": str(stat.st_ino),
            "jsonl_head_len": str(new_head_len),
            "jsonl_head_sha256": new_head_sha,
        },
    )
    _bump_dashboard_version(conn)
    return imported


def _ensure_legacy_imported(
    conn: sqlite3.Connection,
    workspace_id: str,
    trace_file: Path,
    *,
    db_path: Path | None = None,
    ino: int = 0,
) -> None:
    """Automatically migrate legacy ``trace.jsonl`` into SQLite on first workspace open."""
    cache_key = (str(db_path), ino) if db_path is not None and ino else None
    if cache_key is not None and cache_key in _legacy_imported_dbs:
        return
    if not trace_file.is_file():
        return
    meta = _read_meta(conn)
    if meta.get("legacy_jsonl_imported") == "1":
        if cache_key is not None:
            with _init_lock:
                _legacy_imported_dbs.add(cache_key)
        return

    def _migrate() -> int:
        try:
            fresh_stat = trace_file.stat()
        except OSError:
            return 0
        return _import_legacy_jsonl_in_tx(conn, workspace_id, trace_file, fresh_stat)

    imported = _run_write_tx(conn, _migrate)
    if cache_key is not None:
        with _init_lock:
            _legacy_imported_dbs.add(cache_key)
    if imported:
        logger.info(
            "Imported %d legacy JSONL trace record(s) into SQLite for workspace_id=%s",
            imported,
            workspace_id,
        )


def append_trace_record(
    workspace_id: str,
    ws_dir: Path,
    record: dict[str, Any],
) -> Path:
    """Append a single PII-masked trace record directly into the canonical SQLite WAL store.

    Automatically imports any legacy ``trace.jsonl`` records on first open so historical
    traces are preserved seamlessly without manual migration.
    """
    ws_dir.mkdir(parents=True, exist_ok=True)
    db_path = _index_path(ws_dir)
    trace_file = _trace_path(ws_dir)
    json_line = json.dumps(record, ensure_ascii=False)
    run_id = str(record.get("run_id") or "")
    ts, ws_val = _extract_record_metadata(record)

    with _cached_connection(db_path) as (conn, ino):
        final_ino = _ensure_initialized(db_path, conn, ino=ino)
        _ensure_legacy_imported(conn, workspace_id, trace_file, db_path=db_path, ino=final_ino)

        def _insert() -> None:
            cur = conn.execute(
                """
                INSERT INTO trace_records (run_id, record_json, byte_offset, timestamp, workspace_id)
                VALUES (?, ?, NULL, ?, ?)
                """,
                (run_id, json_line, ts, ws_val),
            )
            if run_id and _valid_record(record, workspace_id):
                seq = int(cur.lastrowid or 0)
                _update_run_summary_incremental(conn, run_id, seq, record)
            _bump_dashboard_version(conn)

        _run_write_tx(conn, _insert)

    return db_path


def _open_for_read(workspace_id: str, ws_dir: Path) -> sqlite3.Connection | None:
    """Open a dedicated workspace SQLite connection for streaming reads, importing legacy JSONL if present."""
    trace_file = _trace_path(ws_dir)
    db_path = _index_path(ws_dir)
    if not db_path.is_file() and not trace_file.is_file():
        return None
    conn = _connect(db_path)
    try:
        final_ino = _ensure_initialized(db_path, conn)
        _ensure_legacy_imported(conn, workspace_id, trace_file, db_path=db_path, ino=final_ino)
        return conn
    except BaseException:
        conn.close()
        raise


@contextmanager
def _cached_read_connection(workspace_id: str, ws_dir: Path) -> Generator[sqlite3.Connection | None, None, None]:
    """Yield a thread-local reused SQLite connection for read queries (or ``None`` if no store exists)."""
    trace_file = _trace_path(ws_dir)
    db_path = _index_path(ws_dir)
    if not db_path.is_file() and not trace_file.is_file():
        yield None
        return
    with _cached_connection(db_path) as (conn, ino):
        final_ino = _ensure_initialized(db_path, conn, ino=ino)
        _ensure_legacy_imported(conn, workspace_id, trace_file, db_path=db_path, ino=final_ino)
        yield conn


def _open_synced(workspace_id: str, ws_dir: Path) -> sqlite3.Connection | None:
    """Backward-compatible alias for ``_open_for_read``."""
    return _open_for_read(workspace_id, ws_dir)


def _resolve_retention_policy(
    workspace_id: str,
    *,
    max_age_days: int | None = None,
    max_runs: int | None = None,
) -> tuple[int, int]:
    """Resolve effective (max_age_days, max_runs) from explicit args or workspace config."""
    if max_age_days is not None and max_runs is not None:
        return max(1, int(max_age_days)), max(1, int(max_runs))
    cfg_days = _DEFAULT_RETENTION_DAYS
    cfg_max_runs = _DEFAULT_MAX_RUNS
    try:
        cfg = load_agent_config(workspace_id)
        cfg_days = cfg.trace_retention_days
        cfg_max_runs = cfg.trace_max_runs
    except (ConfigError, ValueError):
        try:
            cfg = load_agent_config()
            cfg_days = cfg.trace_retention_days
            cfg_max_runs = cfg.trace_max_runs
        except (ConfigError, ValueError):
            # logging-guardrail: ignore[silent-except]: falls back to default trace retention bounds
            pass
    eff_days = max(1, int(max_age_days if max_age_days is not None else cfg_days))
    eff_max_runs = max(1, int(max_runs if max_runs is not None else cfg_max_runs))
    return eff_days, eff_max_runs


def _reclaim_freed_pages(
    conn: sqlite3.Connection,
    *,
    max_vacuum_pages: int = _INCREMENTAL_VACUUM_MAX_PAGES,
) -> tuple[int, int]:
    """Reclaim freed SQLite pages using bounded incremental vacuum and non-blocking passive WAL checkpoint."""
    before_row = conn.execute("PRAGMA freelist_count").fetchone()
    freelist_before = int(before_row[0]) if before_row is not None else 0

    av_row = conn.execute("PRAGMA auto_vacuum").fetchone()
    auto_vacuum_mode = int(av_row[0]) if av_row is not None else 0
    vacuum_pages = max(1, int(max_vacuum_pages))

    for attempt in range(_WRITE_RETRIES):
        try:
            if auto_vacuum_mode != 2:
                # Existing DB created before auto_vacuum=INCREMENTAL: switch mode and compact once.
                conn.execute("PRAGMA auto_vacuum = INCREMENTAL")
                conn.execute("VACUUM")
            elif freelist_before > 0:
                conn.execute(f"PRAGMA incremental_vacuum({vacuum_pages})")
            conn.execute("PRAGMA wal_checkpoint(PASSIVE)")
            break
        except sqlite3.OperationalError as exc:
            if not _is_busy_error(exc) or attempt == _WRITE_RETRIES - 1:
                raise
            time.sleep(0.01 * (attempt + 1))

    after_row = conn.execute("PRAGMA freelist_count").fetchone()
    freelist_after = int(after_row[0]) if after_row is not None else 0
    return freelist_before, freelist_after


def _delete_orphaned_records_bounded(
    conn: sqlite3.Connection,
    *,
    batch_size: int = _ORPHAN_DELETE_BATCH_SIZE,
) -> int:
    """Delete orphaned ``trace_records`` in bounded indexed ``NOT EXISTS`` batches."""
    limit = max(1, int(batch_size))
    total_deleted = 0
    while True:

        def _delete_batch() -> int:
            cur = conn.execute(
                """
                DELETE FROM trace_records
                WHERE seq IN (
                    SELECT tr.seq
                    FROM trace_records AS tr
                    WHERE tr.run_id != ''
                      AND NOT EXISTS (
                          SELECT 1 FROM trace_runs AS r WHERE r.run_id = tr.run_id
                      )
                    LIMIT ?
                )
                """,
                (limit,),
            )
            return max(0, cur.rowcount)

        deleted = int(_run_write_tx(conn, _delete_batch))
        total_deleted += deleted
        if deleted < limit:
            break
    return total_deleted


def prune_workspace_traces(
    workspace_id: str,
    ws_dir: Path,
    *,
    max_age_days: int | None = None,
    max_runs: int | None = None,
    reclaim_space: bool = True,
    cleanup_orphans: bool = False,
) -> dict[str, int]:
    """Enforce per-workspace trace retention by age and max run count and reclaim freed pages."""
    db_path = _index_path(ws_dir)
    if not db_path.is_file():
        return {
            "deleted_runs": 0,
            "deleted_records": 0,
            "freelist_pages_before": 0,
            "freelist_pages_after": 0,
        }

    eff_days, eff_max_runs = _resolve_retention_policy(
        workspace_id,
        max_age_days=max_age_days,
        max_runs=max_runs,
    )
    now = datetime.now(UTC)
    cutoff_iso = (now - timedelta(days=eff_days)).isoformat()

    with _cached_connection(db_path) as (conn, ino):
        _ensure_initialized(db_path, conn, ino=ino)

        def _find_expired_ids() -> set[str]:
            expired: set[str] = set()
            # 1. Runs older than the configured retention age window (range scan on idx_trace_runs_ts)
            for row in conn.execute(
                "SELECT run_id FROM trace_runs WHERE timestamp > '' AND timestamp < ?",
                (cutoff_iso,),
            ).fetchall():
                expired.add(str(row["run_id"]))

            # 2. Oldest runs exceeding the configured max_runs cap (skip sort when under cap)
            total_row = conn.execute("SELECT COUNT(*) FROM trace_runs").fetchone()
            total_runs = int(total_row[0]) if total_row is not None else 0
            if total_runs - len(expired) > eff_max_runs:
                remaining_rows = conn.execute(
                    """
                    SELECT run_id FROM trace_runs
                    WHERE timestamp = '' OR timestamp >= ?
                    ORDER BY timestamp DESC, first_seq DESC
                    LIMIT -1 OFFSET ?
                    """,
                    (cutoff_iso, eff_max_runs),
                ).fetchall()
                for row in remaining_rows:
                    expired.add(str(row["run_id"]))
            return expired

        expired_ids = _find_expired_ids()
        if not expired_ids and not cleanup_orphans:
            return {
                "deleted_runs": 0,
                "deleted_records": 0,
                "freelist_pages_before": 0,
                "freelist_pages_after": 0,
            }

        deleted_runs = 0
        deleted_records = 0

        if expired_ids:

            def _delete_expired() -> tuple[int, int]:
                tx_expired = _find_expired_ids()
                tx_deleted_runs = 0
                tx_deleted_records = 0
                if tx_expired:
                    expired_list = list(tx_expired)
                    chunk_size = 500
                    for idx in range(0, len(expired_list), chunk_size):
                        chunk = expired_list[idx : idx + chunk_size]
                        placeholders = ",".join("?" for _ in chunk)
                        cur_rec = conn.execute(
                            f"DELETE FROM trace_records WHERE run_id IN ({placeholders})",
                            chunk,
                        )
                        tx_deleted_records += max(0, cur_rec.rowcount)
                        cur_run = conn.execute(
                            f"DELETE FROM trace_runs WHERE run_id IN ({placeholders})",
                            chunk,
                        )
                        tx_deleted_runs += max(0, cur_run.rowcount)
                _write_meta(conn, {"last_prune_at": now.isoformat()})
                _bump_dashboard_version(conn)
                return tx_deleted_runs, tx_deleted_records

            deleted_runs, deleted_records = _run_write_tx(conn, _delete_expired)

        if cleanup_orphans:
            deleted_records += _delete_orphaned_records_bounded(conn)
            if not expired_ids:
                _run_write_tx(conn, lambda: _write_meta(conn, {"last_prune_at": now.isoformat()}))

        freelist_before = 0
        freelist_after = 0
        if reclaim_space and (deleted_runs > 0 or deleted_records > 0):
            freelist_before, freelist_after = _reclaim_freed_pages(conn)

    return {
        "deleted_runs": deleted_runs,
        "deleted_records": deleted_records,
        "freelist_pages_before": freelist_before,
        "freelist_pages_after": freelist_after,
    }


def _build_workspace_records_query(
    workspace_id: str,
    *,
    since: str | None = None,
    until: str | None = None,
    limit: int = 0,
) -> tuple[str, list[Any]]:
    """Build an indexed SQL query for workspace trace records in chronological ``seq ASC`` order."""
    where_clauses = ["(workspace_id IS NULL OR workspace_id = ?)"]
    params: list[Any] = [workspace_id]
    if since is not None:
        where_clauses.append("timestamp >= ?")
        params.append(since)
    if until is not None:
        where_clauses.append("timestamp <= ?")
        params.append(until)
    where_sql = " AND ".join(where_clauses)

    if limit > 0:
        sql = (
            "SELECT record_json FROM ("
            f" SELECT seq, record_json FROM trace_records WHERE {where_sql} ORDER BY seq DESC LIMIT ?"
            ") ORDER BY seq ASC"
        )
        params.append(int(limit))
        return sql, params

    sql = f"SELECT record_json FROM trace_records WHERE {where_sql} ORDER BY seq ASC"
    return sql, params


def query_workspace_records(
    workspace_id: str,
    ws_dir: Path,
    *,
    limit: int = 0,
    since: str | None = None,
    until: str | None = None,
) -> list[dict[str, Any]]:
    """Read canonical trace records for a workspace from SQLite in chronological order."""
    with _cached_read_connection(workspace_id, ws_dir) as conn:
        if conn is None:
            return []
        sql, params = _build_workspace_records_query(
            workspace_id,
            since=since,
            until=until,
            limit=limit,
        )
        rows = conn.execute(sql, params).fetchall()

        records: list[dict[str, Any]] = []
        for row in rows:
            try:
                rec = json.loads(row["record_json"])
            except json.JSONDecodeError:
                continue
            if not isinstance(rec, dict):
                continue
            # Defence in depth: never return records belonging to another workspace
            if rec.get("workspace_id", workspace_id) != workspace_id:
                continue
            records.append(rec)
        return records


def iter_workspace_records_jsonl(
    workspace_id: str,
    ws_dir: Path,
    *,
    since: str | None = None,
    until: str | None = None,
    limit: int = 0,
    batch_size: int = _EXPORT_FETCH_BATCH_SIZE,
) -> Iterator[str]:
    """Stream canonical workspace trace records as newline-terminated JSONL lines."""
    conn = _open_for_read(workspace_id, ws_dir)
    if conn is None:
        return

    cur: sqlite3.Cursor | None = None
    try:
        sql, params = _build_workspace_records_query(
            workspace_id,
            since=since,
            until=until,
            limit=limit,
        )
        cur = conn.cursor()
        cur.row_factory = None
        cur.execute(sql, params)
        fetch_size = max(1, int(batch_size))
        while True:
            rows = cur.fetchmany(fetch_size)
            if not rows:
                break
            for (raw_json,) in rows:
                if not isinstance(raw_json, str) or not raw_json:
                    continue
                if raw_json.endswith(("\n", "\r")):
                    raw_json = raw_json.rstrip("\r\n")
                yield f"{raw_json}\n"
    finally:
        if cur is not None:
            cur.close()
        conn.close()


def _row_to_summary(
    row: sqlite3.Row,
    *,
    langfuse_trace_id: str,
    langfuse_url: str | None = None,
) -> dict[str, Any]:
    return {
        "run_id": row["run_id"],
        "langfuse_trace_id": langfuse_trace_id,
        "langfuse_url": langfuse_url,
        "conversation_id": row["conversation_id"],
        "channel": row["channel"],
        "delivery": row["delivery"],
        "timestamp": row["timestamp"],
        "handler": row["handler"],
        "use_cases": json.loads(row["use_cases_json"]),
        "intent": row["intent"],
        "status": row["status"],
        "latency_ms": row["latency_ms"],
        "total_tokens": row["total_tokens"],
        "estimated_cost_usd": row["estimated_cost_usd"],
        "tool_calls_count": row["tool_calls_count"],
        "uc08_verdict": row["uc08_verdict"],
        "staff_review": row["staff_review"],
        "flags": json.loads(row["flags_json"]),
        "input_preview": row["input_preview"],
        "reply_preview": row["reply_preview"],
    }


def query_runs(
    workspace_id: str,
    ws_dir: Path,
    *,
    conversation_id: str | None = None,
    use_case: str | None = None,
    query: str | None = None,
    limit: int = 300,
) -> dict[str, Any]:
    """Indexed SQLite implementation of ``trace_explorer.list_runs``."""
    from observability.tracer import run_id_to_langfuse_trace_id
    from services.trace_explorer import _load_langfuse_config, build_langfuse_trace_url, is_valid_langfuse_trace_id

    with _cached_read_connection(workspace_id, ws_dir) as conn:
        if conn is None:
            return {"workspace_id": workspace_id, "total": 0, "runs": []}
        where_clauses: list[str] = []
        params: list[Any] = []
        if conversation_id:
            where_clauses.append("conversation_id = ?")
            params.append(conversation_id)
        if use_case:
            where_clauses.append("instr(use_cases_json, ?) > 0")
            params.append(json.dumps(use_case, ensure_ascii=False))
        if query and query.strip():
            q = query.strip().lower()
            if "\x00" in q:
                where_clauses.append("0 = 1")
            else:
                where_clauses.append("instr(search_text, ?) > 0")
                params.append(q)

        where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""
        safe_limit = max(0, int(limit))
        with _read_snapshot(conn):
            total_row = conn.execute(f"SELECT COUNT(*) AS cnt FROM trace_runs {where_sql}", params).fetchone()
            total = int(total_row["cnt"]) if total_row is not None else 0

            rows = conn.execute(
                f"""
                SELECT
                    run_id,
                    langfuse_trace_id,
                    conversation_id,
                    channel,
                    delivery,
                    timestamp,
                    handler,
                    use_cases_json,
                    intent,
                    status,
                    latency_ms,
                    total_tokens,
                    estimated_cost_usd,
                    tool_calls_count,
                    uc08_verdict,
                    staff_review,
                    flags_json,
                    input_preview,
                    reply_preview
                FROM trace_runs
                {where_sql}
                ORDER BY timestamp DESC, first_seq ASC
                LIMIT ?
                """,
                [*params, safe_limit],
            ).fetchall()

        lf_cfg = _load_langfuse_config(workspace_id)
        runs: list[dict[str, Any]] = []
        for row in rows:
            raw_lf = row["langfuse_trace_id"]
            lf_trace_id = (
                raw_lf.strip()
                if isinstance(raw_lf, str) and is_valid_langfuse_trace_id(raw_lf)
                else run_id_to_langfuse_trace_id(str(row["run_id"]))
            )
            lf_url = build_langfuse_trace_url(lf_trace_id, config=lf_cfg)
            runs.append(_row_to_summary(row, langfuse_trace_id=lf_trace_id, langfuse_url=lf_url))

        return {
            "workspace_id": workspace_id,
            "total": total,
            "runs": runs,
        }


def query_run_records(workspace_id: str, ws_dir: Path, run_id: str) -> list[dict[str, Any]] | None:
    """Direct indexed lookup of all PII-masked records for a single ``run_id``."""
    with _cached_read_connection(workspace_id, ws_dir) as conn:
        if conn is None:
            return None
        rows = conn.execute(
            """
            SELECT record_json
            FROM trace_records
            WHERE run_id = ? AND (workspace_id IS NULL OR workspace_id = ?)
            ORDER BY seq ASC
            """,
            (run_id, workspace_id),
        ).fetchall()
        if not rows:
            return None
        records: list[dict[str, Any]] = []
        for row in rows:
            try:
                rec = json.loads(row["record_json"])
            except json.JSONDecodeError:
                continue
            if not isinstance(rec, dict):
                continue
            if rec.get("workspace_id", workspace_id) != workspace_id:
                continue
            records.append(rec)
        return records or None


def query_dashboard_aggregates(
    workspace_id: str,
    ws_dir: Path,
    *,
    days: int,
    since: str,
) -> dict[str, Any]:
    """Indexed SQLite aggregates for ``trace_explorer.dashboard``."""
    now_utc = datetime.now(UTC)
    utc_date = now_utc.date().isoformat()
    start = (now_utc - timedelta(days=days - 1)).date()
    with _cached_read_connection(workspace_id, ws_dir) as conn:
        if conn is None:
            return {
                "totals": {
                    "runs": 0,
                    "conversations": 0,
                    "avg_latency_ms": None,
                    "p95_latency_ms": None,
                    "total_tokens": 0,
                    "avg_tokens_per_run": None,
                    "estimated_cost_usd": 0.0,
                    "errors": 0,
                    "flagged": 0,
                    "degraded": 0,
                    "pending_reviews": 0,
                    "api_unavailable_tool_calls": 0,
                },
                "by_status": {},
                "by_flag": {},
                "by_handler": {},
                "by_use_case": {},
                "by_intent": {},
                "by_channel": {},
                "uc08_verdicts": {},
                "staff_reviews": {},
                "series": [
                    {
                        "date": (start + timedelta(days=i)).isoformat(),
                        "runs": 0,
                        "conversations": 0,
                        "cost_usd": 0.0,
                    }
                    for i in range(days)
                ],
            }

        cur = conn.cursor()
        cur.row_factory = None
        db_path = _index_path(ws_dir)
        try:
            db_ino = db_path.stat().st_ino
        except OSError:
            db_ino = 0

        ver_row = cur.execute(
            "SELECT value FROM index_meta WHERE key = ?",
            (_DASHBOARD_VERSION_META_KEY,),
        ).fetchone()
        dashboard_version = str(ver_row[0]) if ver_row is not None else "0"

        cache_key: tuple[str, int, str, int, str] | None = (
            (str(db_path), db_ino, dashboard_version, int(days), utc_date) if db_ino else None
        )
        if cache_key is not None:
            with _dashboard_cache_lock:
                entry = _dashboard_cache.get(cache_key)
                if entry is not None:
                    if since >= entry.cached_since and (entry.earliest_ts is None or since <= entry.earliest_ts):
                        _dashboard_cache.move_to_end(cache_key)
                        return _clone_dashboard_payload(entry.payload)
                    _dashboard_cache.pop(cache_key, None)

        with _read_snapshot(conn):
            snap_ver_row = cur.execute(
                "SELECT value FROM index_meta WHERE key = ?",
                (_DASHBOARD_VERSION_META_KEY,),
            ).fetchone()
            snapshot_version = str(snap_ver_row[0]) if snap_ver_row is not None else "0"
            snapshot_cache_key: tuple[str, int, str, int, str] | None = (
                (str(db_path), db_ino, snapshot_version, int(days), utc_date) if db_ino else None
            )
            if snapshot_cache_key is not None and snapshot_cache_key != cache_key:
                with _dashboard_cache_lock:
                    snap_entry = _dashboard_cache.get(snapshot_cache_key)
                    if snap_entry is not None:
                        if since >= snap_entry.cached_since and (
                            snap_entry.earliest_ts is None or since <= snap_entry.earliest_ts
                        ):
                            _dashboard_cache.move_to_end(snapshot_cache_key)
                            return _clone_dashboard_payload(snap_entry.payload)
                        _dashboard_cache.pop(snapshot_cache_key, None)

            totals_row = cur.execute(
                """
                SELECT
                    COUNT(*),
                    COUNT(DISTINCT conversation_id),
                    COALESCE(SUM(total_tokens), 0),
                    COALESCE(SUM(estimated_cost_usd), 0.0),
                    COALESCE(SUM(api_unavailable_tool_calls), 0),
                    COALESCE(
                        SUM(
                            CASE
                                WHEN typeof(latency_ms) IN ('integer', 'real') THEN CAST(latency_ms AS REAL)
                                ELSE 0.0
                            END
                        ),
                        0.0
                    ),
                    COALESCE(SUM(CASE WHEN typeof(latency_ms) IN ('integer', 'real') THEN 1 ELSE 0 END), 0),
                    MIN(timestamp)
                FROM trace_runs
                WHERE timestamp >= ?
                """,
                (since,),
            ).fetchone()

            runs = int(totals_row[0])
            conversations = int(totals_row[1])
            total_tokens = int(totals_row[2])
            cost = float(totals_row[3])
            api_unavailable = int(totals_row[4])
            lat_cnt = int(totals_row[6])
            lat_sum = float(totals_row[5]) if lat_cnt > 0 else 0.0
            earliest_ts = str(totals_row[7]) if totals_row[7] is not None else None

            avg_latency_ms = round(lat_sum / lat_cnt) if lat_cnt > 0 else None
            p95_latency_ms: int | None = None
            if lat_cnt > 0:
                p95_offset = max(0, math.ceil(0.95 * lat_cnt) - 1)
                p95_row = cur.execute(
                    """
                    SELECT CAST(latency_ms AS REAL) AS lat
                    FROM trace_runs
                    WHERE timestamp >= ? AND typeof(latency_ms) IN ('integer', 'real')
                    ORDER BY lat ASC
                    LIMIT 1 OFFSET ?
                    """,
                    (since, p95_offset),
                ).fetchone()
                if p95_row is not None:
                    p95_latency_ms = round(float(p95_row[0]))

            by_status = {
                str(r[0]): int(r[1])
                for r in cur.execute(
                    "SELECT status, COUNT(*) FROM trace_runs WHERE timestamp >= ? GROUP BY status",
                    (since,),
                ).fetchall()
            }

            by_flag: Counter[str] = Counter()
            for flags_json, cnt in cur.execute(
                """
                SELECT flags_json, COUNT(*)
                FROM trace_runs
                WHERE timestamp >= ? AND flags_json != '[]'
                GROUP BY flags_json
                """,
                (since,),
            ).fetchall():
                for fl in json.loads(flags_json):
                    by_flag[fl] += int(cnt)

            by_handler = {
                str(r[0]): int(r[1])
                for r in cur.execute(
                    """
                    SELECT CASE WHEN handler IS NULL OR handler = '' THEN 'khác' ELSE handler END AS h,
                           COUNT(*)
                    FROM trace_runs
                    WHERE timestamp >= ?
                    GROUP BY h
                    """,
                    (since,),
                ).fetchall()
            }

            by_use_case: Counter[str] = Counter()
            for use_cases_json, cnt in cur.execute(
                """
                SELECT use_cases_json, COUNT(*)
                FROM trace_runs
                WHERE timestamp >= ? AND use_cases_json != '[]'
                GROUP BY use_cases_json
                """,
                (since,),
            ).fetchall():
                for uc in json.loads(use_cases_json):
                    by_use_case[uc] += int(cnt)

            by_intent = {
                str(r[0]): int(r[1])
                for r in cur.execute(
                    """
                    SELECT intent, COUNT(*) AS cnt
                    FROM trace_runs
                    WHERE timestamp >= ? AND intent IS NOT NULL AND intent != ''
                    GROUP BY intent
                    ORDER BY cnt DESC
                    LIMIT 8
                    """,
                    (since,),
                ).fetchall()
            }
            by_channel = {
                str(r[0]): int(r[1])
                for r in cur.execute(
                    "SELECT channel, COUNT(*) FROM trace_runs WHERE timestamp >= ? GROUP BY channel",
                    (since,),
                ).fetchall()
            }
            uc08_verdicts = {
                str(r[0]): int(r[1])
                for r in cur.execute(
                    """
                    SELECT uc08_verdict, COUNT(*)
                    FROM trace_runs
                    WHERE timestamp >= ? AND uc08_verdict IS NOT NULL AND uc08_verdict != ''
                    GROUP BY uc08_verdict
                    """,
                    (since,),
                ).fetchall()
            }
            staff_reviews = {
                str(r[0]): int(r[1])
                for r in cur.execute(
                    """
                    SELECT staff_review, COUNT(*)
                    FROM trace_runs
                    WHERE timestamp >= ? AND staff_review IS NOT NULL AND staff_review != ''
                    GROUP BY staff_review
                    """,
                    (since,),
                ).fetchall()
            }

            daily_map: dict[str, tuple[int, int, float]] = {}
            for day, day_runs, day_convs, day_cost in cur.execute(
                """
                SELECT substr(timestamp, 1, 10) AS day,
                       COUNT(*),
                       COUNT(DISTINCT conversation_id),
                       COALESCE(SUM(estimated_cost_usd), 0.0)
                FROM trace_runs
                WHERE timestamp >= ?
                GROUP BY day
                """,
                (since,),
            ).fetchall():
                daily_map[str(day)] = (int(day_runs), int(day_convs), float(day_cost))

        series = []
        for i in range(days):
            day = (start + timedelta(days=i)).isoformat()
            entry = daily_map.get(day)
            series.append(
                {
                    "date": day,
                    "runs": entry[0] if entry else 0,
                    "conversations": entry[1] if entry else 0,
                    "cost_usd": round(entry[2], 6) if entry else 0.0,
                }
            )

        result = {
            "totals": {
                "runs": runs,
                "conversations": conversations,
                "avg_latency_ms": avg_latency_ms,
                "p95_latency_ms": p95_latency_ms,
                "total_tokens": total_tokens,
                "avg_tokens_per_run": round(total_tokens / runs) if runs else None,
                "estimated_cost_usd": round(cost, 6),
                "errors": by_status.get(TraceStatus.ERROR.value, 0),
                "flagged": by_status.get(TraceStatus.FLAGGED.value, 0),
                "degraded": by_status.get(TraceStatus.DEGRADED.value, 0),
                "pending_reviews": by_status.get(TraceStatus.PENDING_REVIEW.value, 0),
                "api_unavailable_tool_calls": api_unavailable,
            },
            "by_status": by_status,
            "by_flag": dict(by_flag),
            "by_handler": by_handler,
            "by_use_case": dict(by_use_case),
            "by_intent": by_intent,
            "by_channel": by_channel,
            "uc08_verdicts": uc08_verdicts,
            "staff_reviews": staff_reviews,
            "series": series,
        }

        if snapshot_cache_key is not None:
            with _dashboard_cache_lock:
                _dashboard_cache[snapshot_cache_key] = _DashboardCacheEntry(
                    cached_since=since,
                    earliest_ts=earliest_ts,
                    payload=_clone_dashboard_payload(result),
                )
                _dashboard_cache.move_to_end(snapshot_cache_key)
                while len(_dashboard_cache) > _DASHBOARD_CACHE_MAX_ENTRIES:
                    _dashboard_cache.popitem(last=False)

        return result
