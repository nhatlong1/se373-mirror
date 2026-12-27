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
from collections.abc import Callable, Iterator
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, TypeGuard

from core.config import ConfigError, load_agent_config
from observability.status import TraceStatus

logger = logging.getLogger(__name__)

TRACE_FILE = "trace.jsonl"
INDEX_FILE = "trace_index.db"
SCHEMA_VERSION = "5"
BUSY_TIMEOUT_MS = 5000
HEAD_HASH_BYTES = 256
_WRITE_RETRIES = 12
_DEFAULT_RETENTION_DAYS = 30
_DEFAULT_MAX_RUNS = 10_000
_EXPORT_FETCH_BATCH_SIZE = 500
_DASHBOARD_VERSION_META_KEY = "dashboard_version"
_DASHBOARD_CACHE_MAX_ENTRIES = 128

_init_lock = threading.Lock()
_initialized_dbs: set[tuple[str, int]] = set()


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
    search_text TEXT NOT NULL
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
    search_text
) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
    """Idempotently add v5 ``langfuse_trace_id`` column to ``trace_runs``."""
    cols = {str(col["name"]) for col in conn.execute("PRAGMA table_info(trace_runs)").fetchall()}
    if "langfuse_trace_id" not in cols:
        conn.execute("ALTER TABLE trace_runs ADD COLUMN langfuse_trace_id TEXT")
        return True
    return False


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


def _ensure_initialized(db_path: Path, conn: sqlite3.Connection) -> None:
    try:
        ino = db_path.stat().st_ino
    except OSError:
        ino = 0
    key = (str(db_path), ino)
    if ino and key in _initialized_dbs:
        return

    with _init_lock:
        if ino and key in _initialized_dbs:
            return
        needs_init = True
        if ino:
            try:
                row = conn.execute("SELECT value FROM index_meta WHERE key = 'schema_version'").fetchone()
                if row is not None and row["value"] == SCHEMA_VERSION:
                    needs_init = False
            except sqlite3.OperationalError:
                needs_init = True
        if needs_init:
            _init_schema(conn)
        try:
            final_ino = db_path.stat().st_ino
        except OSError:
            final_ino = 0
        if final_ino:
            _initialized_dbs.add((str(db_path), final_ino))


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


def _ensure_legacy_imported(conn: sqlite3.Connection, workspace_id: str, trace_file: Path) -> None:
    """Automatically migrate legacy ``trace.jsonl`` into SQLite on first workspace open."""
    if not trace_file.is_file():
        return
    meta = _read_meta(conn)
    if meta.get("legacy_jsonl_imported") == "1":
        return

    def _migrate() -> int:
        try:
            fresh_stat = trace_file.stat()
        except OSError:
            return 0
        return _import_legacy_jsonl_in_tx(conn, workspace_id, trace_file, fresh_stat)

    imported = _run_write_tx(conn, _migrate)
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

    with closing(_connect(db_path)) as conn:
        _ensure_initialized(db_path, conn)
        _ensure_legacy_imported(conn, workspace_id, trace_file)

        def _insert() -> None:
            conn.execute(
                """
                INSERT INTO trace_records (run_id, record_json, byte_offset, timestamp, workspace_id)
                VALUES (?, ?, NULL, ?, ?)
                """,
                (run_id, json_line, ts, ws_val),
            )
            if run_id and _valid_record(record, workspace_id):
                _rebuild_run_summary(conn, run_id)
            _bump_dashboard_version(conn)

        _run_write_tx(conn, _insert)

    return db_path


def _open_for_read(workspace_id: str, ws_dir: Path) -> sqlite3.Connection | None:
    """Open the canonical workspace SQLite store for reading, importing legacy JSONL if present."""
    trace_file = _trace_path(ws_dir)
    db_path = _index_path(ws_dir)
    if not db_path.is_file() and not trace_file.is_file():
        return None
    conn = _connect(db_path)
    try:
        _ensure_initialized(db_path, conn)
        _ensure_legacy_imported(conn, workspace_id, trace_file)
        return conn
    except BaseException:
        conn.close()
        raise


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
            pass
    eff_days = max(1, int(max_age_days if max_age_days is not None else cfg_days))
    eff_max_runs = max(1, int(max_runs if max_runs is not None else cfg_max_runs))
    return eff_days, eff_max_runs


def _reclaim_freed_pages(conn: sqlite3.Connection) -> tuple[int, int]:
    """Reclaim freed SQLite pages using incremental vacuum (upgrading auto_vacuum=NONE once if needed)."""
    before_row = conn.execute("PRAGMA freelist_count").fetchone()
    freelist_before = int(before_row[0]) if before_row is not None else 0

    av_row = conn.execute("PRAGMA auto_vacuum").fetchone()
    auto_vacuum_mode = int(av_row[0]) if av_row is not None else 0

    for attempt in range(_WRITE_RETRIES):
        try:
            if auto_vacuum_mode != 2:
                # Existing DB created before auto_vacuum=INCREMENTAL: switch mode and compact once.
                conn.execute("PRAGMA auto_vacuum = INCREMENTAL")
                conn.execute("VACUUM")
            elif freelist_before > 0:
                conn.execute("PRAGMA incremental_vacuum")
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            break
        except sqlite3.OperationalError as exc:
            if not _is_busy_error(exc) or attempt == _WRITE_RETRIES - 1:
                raise
            time.sleep(0.01 * (attempt + 1))

    after_row = conn.execute("PRAGMA freelist_count").fetchone()
    freelist_after = int(after_row[0]) if after_row is not None else 0
    return freelist_before, freelist_after


def prune_workspace_traces(
    workspace_id: str,
    ws_dir: Path,
    *,
    max_age_days: int | None = None,
    max_runs: int | None = None,
    reclaim_space: bool = True,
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

    with closing(_connect(db_path)) as conn:
        _ensure_initialized(db_path, conn)

        def _delete_expired() -> tuple[int, int]:
            expired_ids: set[str] = set()

            # 1. Runs older than the configured retention age window
            for row in conn.execute(
                "SELECT run_id FROM trace_runs WHERE timestamp != '' AND timestamp < ?",
                (cutoff_iso,),
            ).fetchall():
                expired_ids.add(str(row["run_id"]))

            # 2. Oldest runs exceeding the configured max_runs cap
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
                expired_ids.add(str(row["run_id"]))

            deleted_runs = 0
            deleted_records = 0
            if expired_ids:
                expired_list = list(expired_ids)
                chunk_size = 500
                for idx in range(0, len(expired_list), chunk_size):
                    chunk = expired_list[idx : idx + chunk_size]
                    placeholders = ",".join("?" for _ in chunk)
                    cur_rec = conn.execute(
                        f"DELETE FROM trace_records WHERE run_id IN ({placeholders})",
                        chunk,
                    )
                    deleted_records += max(0, cur_rec.rowcount)
                    cur_run = conn.execute(
                        f"DELETE FROM trace_runs WHERE run_id IN ({placeholders})",
                        chunk,
                    )
                    deleted_runs += max(0, cur_run.rowcount)

            # 3. Clean up any orphaned trace_records whose run_id no longer exists in trace_runs
            cur_orphan = conn.execute(
                """
                DELETE FROM trace_records
                WHERE run_id != ''
                  AND run_id NOT IN (SELECT run_id FROM trace_runs)
                """
            )
            deleted_records += max(0, cur_orphan.rowcount)

            _write_meta(conn, {"last_prune_at": now.isoformat()})
            _bump_dashboard_version(conn)
            return deleted_runs, deleted_records

        deleted_runs, deleted_records = _run_write_tx(conn, _delete_expired)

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
    conn = _open_for_read(workspace_id, ws_dir)
    if conn is None:
        return []

    with closing(conn):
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


def query_latest_run_record(
    workspace_id: str,
    ws_dir: Path,
    run_id: str,
) -> dict[str, Any] | None:
    """Return the most recent canonical trace record for a single ``run_id``."""
    conn = _open_for_read(workspace_id, ws_dir)
    if conn is None:
        return None
    with closing(conn):
        row = conn.execute(
            "SELECT record_json FROM trace_records WHERE run_id = ? ORDER BY seq DESC LIMIT 1",
            (run_id,),
        ).fetchone()
        if row is None:
            return None
        try:
            rec = json.loads(row["record_json"])
        except json.JSONDecodeError:
            return None
        if not isinstance(rec, dict) or rec.get("workspace_id", workspace_id) != workspace_id:
            return None
        return rec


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
    from services.trace_explorer import _load_langfuse_config, build_langfuse_trace_url

    conn = _open_synced(workspace_id, ws_dir)
    if conn is None:
        return {"workspace_id": workspace_id, "total": 0, "runs": []}

    with closing(conn):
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
        total_row = conn.execute(f"SELECT COUNT(*) AS cnt FROM trace_runs {where_sql}", params).fetchone()
        total = int(total_row["cnt"]) if total_row is not None else 0

        safe_limit = max(0, int(limit))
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
                if isinstance(raw_lf, str) and raw_lf.strip()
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
    conn = _open_synced(workspace_id, ws_dir)
    if conn is None:
        return None
    with closing(conn):
        rows = conn.execute(
            "SELECT record_json FROM trace_records WHERE run_id = ? ORDER BY seq ASC",
            (run_id,),
        ).fetchall()
        if not rows:
            return None
        return [json.loads(row["record_json"]) for row in rows]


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
    conn = _open_synced(workspace_id, ws_dir)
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

    with closing(conn):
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

        totals_row = cur.execute(
            """
            SELECT
                COUNT(*),
                COUNT(DISTINCT conversation_id),
                COALESCE(SUM(total_tokens), 0),
                COALESCE(SUM(estimated_cost_usd), 0.0),
                COALESCE(SUM(api_unavailable_tool_calls), 0),
                COALESCE(
                    SUM(CASE WHEN typeof(latency_ms) IN ('integer', 'real') THEN CAST(latency_ms AS REAL) ELSE 0.0 END),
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

        if cache_key is not None:
            with _dashboard_cache_lock:
                _dashboard_cache[cache_key] = _DashboardCacheEntry(
                    cached_since=since,
                    earliest_ts=earliest_ts,
                    payload=_clone_dashboard_payload(result),
                )
                _dashboard_cache.move_to_end(cache_key)
                while len(_dashboard_cache) > _DASHBOARD_CACHE_MAX_ENTRIES:
                    _dashboard_cache.popitem(last=False)

        return result
