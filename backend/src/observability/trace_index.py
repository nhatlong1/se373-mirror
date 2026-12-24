"""Per-workspace SQLite WAL index for fast, bounded-memory trace analytics.

Maintains ``<workspace_dir>/trace_index.db`` alongside the canonical append-only
``trace.jsonl`` audit log. Updated incrementally on ``save_run_trace`` and lazily
caught up from ``trace.jsonl`` on reads so existing files and external appends
migrate automatically without manual scripts.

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
from collections import Counter, defaultdict
from collections.abc import Callable
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, TypeGuard

from observability.status import TraceStatus

logger = logging.getLogger(__name__)

TRACE_FILE = "trace.jsonl"
INDEX_FILE = "trace_index.db"
SCHEMA_VERSION = "1"
BUSY_TIMEOUT_MS = 5000
HEAD_HASH_BYTES = 256
_WRITE_RETRIES = 8

_init_lock = threading.Lock()
_initialized_dbs: set[tuple[str, int]] = set()

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS index_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS trace_records (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    record_json TEXT NOT NULL,
    byte_offset INTEGER NOT NULL UNIQUE
);

CREATE INDEX IF NOT EXISTS idx_trace_records_run_id_seq
    ON trace_records (run_id, seq);

CREATE TABLE IF NOT EXISTS trace_runs (
    run_id TEXT PRIMARY KEY,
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
) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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


def _init_schema(conn: sqlite3.Connection) -> None:
    # Enable WAL mode outside an explicit transaction.
    for attempt in range(_WRITE_RETRIES):
        try:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA synchronous = NORMAL")
            break
        except sqlite3.OperationalError as exc:
            if not _is_busy_error(exc) or attempt == _WRITE_RETRIES - 1:
                raise
            time.sleep(0.01 * (attempt + 1))

    def _create() -> None:
        for stmt in _SCHEMA_SQL.strip().split(";"):
            sql = stmt.strip()
            if sql:
                conn.execute(sql)
        row = conn.execute("SELECT value FROM index_meta WHERE key = 'schema_version'").fetchone()
        if row is not None and row["value"] != SCHEMA_VERSION:
            conn.execute("DELETE FROM trace_records")
            conn.execute("DELETE FROM trace_runs")
            conn.execute("DELETE FROM index_meta")
        conn.execute(
            "INSERT OR REPLACE INTO index_meta (key, value) VALUES ('schema_version', ?)",
            (SCHEMA_VERSION,),
        )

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
    search_text = "\x00".join(
        (
            summary["run_id"].lower(),
            summary["conversation_id"].lower(),
            (summary["input_preview"] or "").lower(),
            (summary["intent"] or "").lower(),
        )
    )
    return (
        summary["run_id"],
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


def _catch_up_in_tx(
    conn: sqlite3.Connection,
    workspace_id: str,
    trace_file: Path,
    stat: os.stat_result,
) -> None:
    meta = _read_meta(conn)
    synced_offset = int(meta.get("jsonl_offset", "0"))
    synced_inode = int(meta.get("jsonl_inode", "0"))
    synced_head_len = int(meta.get("jsonl_head_len", "0"))
    synced_head_sha = meta.get("jsonl_head_sha256", "")

    needs_rebuild = False
    if synced_offset > 0:
        if stat.st_size < synced_offset or (synced_inode and stat.st_ino != synced_inode):
            needs_rebuild = True
        elif synced_head_len > 0 and _head_sha256(trace_file, synced_head_len) != synced_head_sha:
            needs_rebuild = True

    if needs_rebuild:
        conn.execute("DELETE FROM trace_records")
        conn.execute("DELETE FROM trace_runs")
        synced_offset = 0

    new_offset = synced_offset
    if stat.st_size > synced_offset:
        bulk_build = synced_offset == 0
        record_rows: list[tuple[str, str, int]] = []
        affected_runs: list[str] = []
        affected_seen: set[str] = set()
        grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
        first_seq_by_run: dict[str, int] = {}

        with trace_file.open("rb") as fh:
            fh.seek(synced_offset)
            seq_counter = 0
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
                    continue
                if not _valid_record(rec, workspace_id):
                    continue
                run_id = str(rec["run_id"])
                seq_counter += 1
                record_rows.append((run_id, line, line_offset))
                if bulk_build:
                    grouped[run_id].append(rec)
                    if run_id not in first_seq_by_run:
                        first_seq_by_run[run_id] = seq_counter
                elif run_id not in affected_seen:
                    affected_seen.add(run_id)
                    affected_runs.append(run_id)
            new_offset = fh.tell()

        if record_rows:
            conn.executemany(
                "INSERT OR IGNORE INTO trace_records (run_id, record_json, byte_offset) VALUES (?, ?, ?)",
                record_rows,
            )

        if bulk_build:
            if grouped:
                run_rows = [_run_row_params(run_id, first_seq_by_run[run_id], recs) for run_id, recs in grouped.items()]
                conn.executemany(_UPSERT_RUN_SQL, run_rows)
        else:
            for run_id in affected_runs:
                _rebuild_run_summary(conn, run_id)

    new_head_len = min(HEAD_HASH_BYTES, new_offset)
    if new_head_len > 0:
        if not needs_rebuild and synced_head_len == new_head_len and synced_head_sha:
            new_head_sha = synced_head_sha
        else:
            new_head_sha = _head_sha256(trace_file, new_head_len)
    else:
        new_head_sha = ""

    _write_meta(
        conn,
        {
            "schema_version": SCHEMA_VERSION,
            "jsonl_offset": str(new_offset),
            "jsonl_mtime_ns": str(stat.st_mtime_ns),
            "jsonl_inode": str(stat.st_ino),
            "jsonl_head_len": str(new_head_len),
            "jsonl_head_sha256": new_head_sha,
        },
    )


def index_appended_record(
    workspace_id: str,
    ws_dir: Path,
    json_line: str,
    start_offset: int,
    end_offset: int,
) -> None:
    """Incrementally index a single line just appended to ``trace.jsonl``."""
    trace_file = _trace_path(ws_dir)
    if not trace_file.is_file():
        return
    db_path = _index_path(ws_dir)
    with closing(_connect(db_path)) as conn:
        _ensure_initialized(db_path, conn)

        def _work() -> None:
            stat = trace_file.stat()
            meta = _read_meta(conn)
            synced_offset = int(meta.get("jsonl_offset", "0"))
            synced_inode = int(meta.get("jsonl_inode", "0"))

            if end_offset <= synced_offset and (not synced_inode or synced_inode == stat.st_ino):
                if stat.st_size >= synced_offset:
                    return

            if start_offset == synced_offset and (synced_offset == 0 or synced_inode == stat.st_ino):
                try:
                    rec = json.loads(json_line)
                except json.JSONDecodeError:
                    rec = None
                if _valid_record(rec, workspace_id):
                    run_id = str(rec["run_id"])
                    conn.execute(
                        "INSERT OR IGNORE INTO trace_records (run_id, record_json, byte_offset) VALUES (?, ?, ?)",
                        (run_id, json_line, start_offset),
                    )
                    _rebuild_run_summary(conn, run_id)

                synced_head_len = int(meta.get("jsonl_head_len", "0"))
                new_head_len = min(HEAD_HASH_BYTES, end_offset)
                if new_head_len == synced_head_len and meta.get("jsonl_head_sha256"):
                    new_head_sha = meta["jsonl_head_sha256"]
                else:
                    new_head_sha = _head_sha256(trace_file, new_head_len)

                _write_meta(
                    conn,
                    {
                        "schema_version": SCHEMA_VERSION,
                        "jsonl_offset": str(end_offset),
                        "jsonl_mtime_ns": str(stat.st_mtime_ns),
                        "jsonl_inode": str(stat.st_ino),
                        "jsonl_head_len": str(new_head_len),
                        "jsonl_head_sha256": new_head_sha,
                    },
                )
            else:
                _catch_up_in_tx(conn, workspace_id, trace_file, stat)

        _run_write_tx(conn, _work)


def _sync_for_read(conn: sqlite3.Connection, workspace_id: str, trace_file: Path) -> bool:
    """Ensure SQLite index is caught up with ``trace.jsonl``. Returns False if file is absent."""
    try:
        stat = trace_file.stat()
    except OSError:
        meta = _read_meta(conn)
        if int(meta.get("jsonl_offset", "0")) > 0:

            def _clear() -> None:
                conn.execute("DELETE FROM trace_records")
                conn.execute("DELETE FROM trace_runs")
                _write_meta(
                    conn,
                    {
                        "schema_version": SCHEMA_VERSION,
                        "jsonl_offset": "0",
                        "jsonl_mtime_ns": "0",
                        "jsonl_inode": "0",
                        "jsonl_head_len": "0",
                        "jsonl_head_sha256": "",
                    },
                )

            _run_write_tx(conn, _clear)
        return False

    meta = _read_meta(conn)
    synced_offset = int(meta.get("jsonl_offset", "0"))
    synced_mtime_ns = int(meta.get("jsonl_mtime_ns", "0"))
    synced_inode = int(meta.get("jsonl_inode", "0"))

    if stat.st_size == synced_offset and stat.st_mtime_ns == synced_mtime_ns and stat.st_ino == synced_inode:
        return True

    def _catch_up() -> None:
        fresh_stat = trace_file.stat()
        _catch_up_in_tx(conn, workspace_id, trace_file, fresh_stat)

    _run_write_tx(conn, _catch_up)
    return True


def _open_synced(workspace_id: str, ws_dir: Path) -> sqlite3.Connection | None:
    """Open and lazily sync the workspace index. Returns None if no trace file exists yet."""
    trace_file = _trace_path(ws_dir)
    db_path = _index_path(ws_dir)
    if not trace_file.is_file() and not db_path.is_file():
        return None
    conn = _connect(db_path)
    try:
        _ensure_initialized(db_path, conn)
        if not _sync_for_read(conn, workspace_id, trace_file):
            conn.close()
            return None
        return conn
    except BaseException:
        conn.close()
        raise


def _row_to_summary(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "run_id": row["run_id"],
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

        return {
            "workspace_id": workspace_id,
            "total": total,
            "runs": [_row_to_summary(row) for row in rows],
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
    start = (datetime.now(UTC) - timedelta(days=days - 1)).date()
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
        totals_row = cur.execute(
            """
            SELECT
                COUNT(*),
                COUNT(DISTINCT conversation_id),
                COALESCE(SUM(total_tokens), 0),
                COALESCE(SUM(estimated_cost_usd), 0.0),
                COALESCE(SUM(api_unavailable_tool_calls), 0),
                SUM(CASE WHEN typeof(latency_ms) IN ('integer', 'real') THEN CAST(latency_ms AS REAL) ELSE 0.0 END),
                SUM(CASE WHEN typeof(latency_ms) IN ('integer', 'real') THEN 1 ELSE 0 END)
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

        return {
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
