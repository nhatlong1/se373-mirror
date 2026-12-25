"""Tests for the per-workspace SQLite WAL trace index (observability.trace_index)."""

from __future__ import annotations

import ast
import json
import logging
import sqlite3
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from observability import storage, trace_index
from observability.storage import save_run_trace
from services import trace_explorer


def _full_scan_list_runs(monkeypatch: pytest.MonkeyPatch, workspace_id: str, **kwargs: Any) -> dict[str, Any]:
    orig_load = trace_explorer.load_records
    monkeypatch.setattr(trace_explorer, "load_records", lambda ws: orig_load(ws))
    return trace_explorer.list_runs(workspace_id, **kwargs)


def _full_scan_run_detail(monkeypatch: pytest.MonkeyPatch, workspace_id: str, run_id: str) -> dict[str, Any] | None:
    orig_load = trace_explorer.load_records
    monkeypatch.setattr(trace_explorer, "load_records", lambda ws: orig_load(ws))
    return trace_explorer.run_detail(workspace_id, run_id)


def _full_scan_dashboard(
    monkeypatch: pytest.MonkeyPatch,
    workspace_id: str,
    days: int,
    *,
    ticket_counts: dict[str, Any] | None = None,
) -> dict[str, Any]:
    orig_load = trace_explorer.load_records
    monkeypatch.setattr(trace_explorer, "load_records", lambda ws: orig_load(ws))
    return trace_explorer.dashboard(workspace_id, days, ticket_counts=ticket_counts)


def _sample_multiline_records(ws: str) -> list[dict[str, Any]]:
    now = datetime.now(UTC)
    t1 = (now - timedelta(hours=5)).isoformat()
    t2 = (now - timedelta(hours=4)).isoformat()
    t3 = (now - timedelta(hours=4)).isoformat()  # intentional timestamp tie with t2
    old = (now - timedelta(days=40)).isoformat()

    return [
        # Run 1: multi-line (uc03 + workflow + review_decision + channel_send)
        {
            "run_id": "run-multi-1",
            "workspace_id": ws,
            "conversation_id": "fb:page:user-1",
            "timestamp": t1,
            "status": "success",
            "total_latency_ms": 210,
            "input_message": "Kiểm tra đơn 50%_off ĐẶC BIỆT",
            "tool_calls": [
                {"tool_name": "get_order", "status": "success", "output": {"status": "api_unavailable", "attempts": 2}},
                {"tool_name": "create_ticket", "status": "success", "output": {"status": "ok"}},
            ],
            "token_usage": {
                "prompt_tokens": 500,
                "completion_tokens": 80,
                "total_tokens": 580,
                "estimated_cost_usd": 0.0004,
            },
        },
        {
            "run_id": "run-multi-1",
            "node": "workflow",
            "workspace_id": ws,
            "conversation_id": "fb:page:user-1",
            "timestamp": (now - timedelta(hours=5) + timedelta(seconds=1)).isoformat(),
            "handler": "uc03",
            "status": "pending_review",
            "total_latency_ms": 345.5,
            "input_message": "Kiểm tra đơn 50%_off ĐẶC BIỆT",
            "final_response": "Đang chờ nhân viên duyệt",
            "intent": {"primary_intent": "order_status"},
            "nodes": [{"node": "classify", "status": "success", "latency_ms": 25}],
            "routing": [{"after": "classify", "route": "uc03", "reason": "order"}],
            "uc08_review": {
                "final_verdict": "approve",
                "final_reply": "Bản đã chỉnh sửa",
                "rounds": [{"draft": "Bản nháp ban đầu"}],
            },
            "review": {"status": "pending", "reason": "Cần xác nhận", "review_id": "rv-1"},
            "memory": {"history_turns": 3},
            "token_usage": {
                "prompt_tokens": 600,
                "completion_tokens": 100,
                "total_tokens": 700,
                "estimated_cost_usd": 0.0006,
                "llm_calls": 2,
            },
        },
        {
            "run_id": "run-multi-1",
            "node": "review_decision",
            "workspace_id": ws,
            "conversation_id": "fb:page:user-1",
            "timestamp": (now - timedelta(hours=4, minutes=50)).isoformat(),
            "review": {"status": "approved", "reason": "OK", "review_id": "rv-1"},
            "final_response": "Đơn hàng của bạn đang giao ạ.",
            "nodes": [{"node": "staff_approve", "status": "success", "latency_ms": 5}],
        },
        {
            "run_id": "run-multi-1",
            "node": "channel_send",
            "workspace_id": ws,
            "conversation_id": "fb:page:user-1",
            "timestamp": (now - timedelta(hours=4, minutes=49)).isoformat(),
            "tool_calls": [
                {
                    "tool_name": "send_message",
                    "arguments": {"kind": "reply"},
                    "output": {"status": "sent", "detail": "ok"},
                }
            ],
        },
        # Run 2 & Run 3: identical timestamps to verify stable tie-breaking
        {
            "run_id": "run-tie-a",
            "node": "workflow",
            "workspace_id": ws,
            "conversation_id": "conv-web-2",
            "timestamp": t2,
            "handler": "uc02",
            "status": "success",
            "total_latency_ms": 120,
            "input_message": "Chính sách đổi trả?",
            "final_response": "Đổi trả trong 24h.",
            "intent": {"primary_intent": "faq"},
            "retrieval": {"query": "đổi trả", "no_info": True, "attempts": 1},
            "token_usage": {
                "prompt_tokens": 200,
                "completion_tokens": 50,
                "total_tokens": 250,
                "estimated_cost_usd": 0.0002,
            },
        },
        {
            "run_id": "run-tie-b",
            "node": "workflow",
            "workspace_id": ws,
            "conversation_id": "conv-web-3",
            "timestamp": t3,
            "handler": "uc02",
            "status": "flagged",
            "total_latency_ms": 180,
            "input_message": "Giá hoa hồng bao nhiêu?",
            "final_response": "Giá 300k.",
            "intent": {"primary_intent": "pricing"},
            "token_usage": {
                "prompt_tokens": 150,
                "completion_tokens": 40,
                "total_tokens": 190,
                "estimated_cost_usd": 0.0001,
            },
        },
        # Run 4: outside 14-day window
        {
            "run_id": "run-old-1",
            "node": "workflow",
            "workspace_id": ws,
            "conversation_id": "conv-old",
            "timestamp": old,
            "handler": "uc01",
            "status": "degraded",
            "total_latency_ms": 95,
            "input_message": "Xin chào",
            "final_response": "Chào bạn",
            "intent": {},
            "nodes": [{"node": "classify", "status": "success", "latency_ms": 10}],
            "token_usage": {
                "prompt_tokens": 50,
                "completion_tokens": 20,
                "total_tokens": 70,
                "estimated_cost_usd": 0.00005,
            },
        },
        # Defence in depth: record claiming another workspace must be ignored
        {
            "run_id": "run-other-ws",
            "node": "workflow",
            "workspace_id": "other-workspace",
            "conversation_id": "conv-secret",
            "timestamp": t3,
            "handler": "uc02",
            "input_message": "secret",
        },
    ]


def test_sqlite_index_equivalence_with_full_jsonl_scan(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LOCAL_TRACE_DIR", str(tmp_path))
    ws = "ws-equiv"
    ws_dir = tmp_path / ws
    ws_dir.mkdir(parents=True)

    # Write pre-existing trace.jsonl fixture including a malformed line to test automatic migration.
    raw_lines = [json.dumps(r, ensure_ascii=False) for r in _sample_multiline_records(ws)]
    raw_lines.insert(2, "{not valid json")
    (ws_dir / "trace.jsonl").write_text("\n".join(raw_lines) + "\n", encoding="utf-8")

    # 1. Indexed list_runs (triggers automatic migration from trace.jsonl)
    idx_all = trace_explorer.list_runs(ws, limit=50)
    idx_conv = trace_explorer.list_runs(ws, conversation_id="fb:page:user-1", limit=50)
    idx_uc = trace_explorer.list_runs(ws, use_case="UC-04", limit=50)
    idx_q_unicode = trace_explorer.list_runs(ws, query="đặc biệt", limit=50)
    idx_q_wildcards = trace_explorer.list_runs(ws, query="50%_off", limit=50)
    idx_limit = trace_explorer.list_runs(ws, limit=2)

    # 2. Indexed run_detail
    idx_detail_multi = trace_explorer.run_detail(ws, "run-multi-1")
    idx_detail_missing = trace_explorer.run_detail(ws, "run-does-not-exist")
    idx_detail_other_ws = trace_explorer.run_detail(ws, "run-other-ws")

    # 3. Indexed dashboard
    ticket_counts = {"total": 3, "by_status": {"open": 2, "closed": 1}, "by_priority": {"high": 1, "low": 2}}
    idx_dash_14 = trace_explorer.dashboard(ws, 14, ticket_counts=ticket_counts)
    idx_dash_90 = trace_explorer.dashboard(ws, 90, ticket_counts=ticket_counts)

    # Verify WAL journal mode on the created database
    db_path = ws_dir / "trace_index.db"
    assert db_path.is_file()
    with sqlite3.connect(str(db_path)) as conn:
        mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        assert str(mode).lower() == "wal"

    # Compare every result against full JSONL scan
    assert idx_all == _full_scan_list_runs(monkeypatch, ws, limit=50)
    assert idx_conv == _full_scan_list_runs(monkeypatch, ws, conversation_id="fb:page:user-1", limit=50)
    assert idx_uc == _full_scan_list_runs(monkeypatch, ws, use_case="UC-04", limit=50)
    assert idx_q_unicode == _full_scan_list_runs(monkeypatch, ws, query="đặc biệt", limit=50)
    assert idx_q_wildcards == _full_scan_list_runs(monkeypatch, ws, query="50%_off", limit=50)
    assert idx_limit == _full_scan_list_runs(monkeypatch, ws, limit=2)
    assert idx_detail_multi == _full_scan_run_detail(monkeypatch, ws, "run-multi-1")
    assert idx_detail_missing is None
    assert idx_detail_other_ws is None
    assert idx_dash_14 == _full_scan_dashboard(monkeypatch, ws, 14, ticket_counts=ticket_counts)
    assert idx_dash_90 == _full_scan_dashboard(monkeypatch, ws, 90, ticket_counts=ticket_counts)


def test_sqlite_index_equivalence_on_historical_repo_traces(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LOCAL_TRACE_DIR", raising=False)
    for ws in ("moc-mien-florist", "iron-viet-fitness"):
        idx_list = trace_explorer.list_runs(ws, limit=50)
        idx_dash = trace_explorer.dashboard(ws, 3650, [])
        first_run_id = idx_list["runs"][0]["run_id"]
        idx_detail = trace_explorer.run_detail(ws, first_run_id)

        with monkeypatch.context() as mp:
            assert idx_list == _full_scan_list_runs(mp, ws, limit=50)
            assert idx_dash == _full_scan_dashboard(mp, ws, 3650)
            assert idx_detail == _full_scan_run_detail(mp, ws, first_run_id)


def test_incremental_catchup_and_in_place_overwrite(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LOCAL_TRACE_DIR", str(tmp_path))
    ws = "ws-catchup"
    ws_dir = tmp_path / ws
    ws_dir.mkdir(parents=True)
    trace_file = ws_dir / "trace.jsonl"
    now = datetime.now(UTC).isoformat()

    rec1 = {
        "run_id": "run-1",
        "node": "workflow",
        "workspace_id": ws,
        "conversation_id": "c1",
        "timestamp": now,
        "handler": "uc02",
        "input_message": "First message",
        "final_response": "First reply",
    }
    trace_file.write_text(json.dumps(rec1, ensure_ascii=False) + "\n", encoding="utf-8")
    assert trace_explorer.list_runs(ws)["total"] == 1

    # External append outside save_run_trace
    rec2 = {
        "run_id": "run-2",
        "node": "workflow",
        "workspace_id": ws,
        "conversation_id": "c2",
        "timestamp": now,
        "handler": "uc03",
        "input_message": "Second message",
        "final_response": "Second reply",
    }
    with trace_file.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec2, ensure_ascii=False) + "\n")
    res = trace_explorer.list_runs(ws)
    assert res["total"] == 2
    assert {r["run_id"] for r in res["runs"]} == {"run-1", "run-2"}

    # In-place overwrite with completely different content (even if larger)
    rec3 = {
        "run_id": "run-replaced",
        "node": "workflow",
        "workspace_id": ws,
        "conversation_id": "c3",
        "timestamp": now,
        "handler": "uc02",
        "input_message": "Replaced trace file content " + ("x" * 500),
        "final_response": "Replaced reply",
    }
    trace_file.write_text(json.dumps(rec3, ensure_ascii=False) + "\n", encoding="utf-8")
    res_replaced = trace_explorer.list_runs(ws)
    assert res_replaced["total"] == 1
    assert res_replaced["runs"][0]["run_id"] == "run-replaced"

    # Deleting trace.jsonl clears stale results
    trace_file.unlink()
    assert trace_explorer.list_runs(ws) == {"workspace_id": ws, "total": 0, "runs": []}
    assert trace_explorer.run_detail(ws, "run-replaced") is None


def test_save_run_trace_survives_sqlite_failure_and_next_read_catches_up(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setenv("LOCAL_TRACE_DIR", str(tmp_path))
    ws = "ws-fault"
    now = datetime.now(UTC).isoformat()

    def _boom(**kwargs: Any) -> None:
        raise sqlite3.OperationalError("simulated disk error")

    monkeypatch.setattr(storage, "index_appended_record", _boom)

    with caplog.at_level(logging.ERROR, logger="observability.storage"):
        saved_path = save_run_trace(
            ws,
            {
                "run_id": "run-after-sql-error",
                "node": "workflow",
                "workspace_id": ws,
                "conversation_id": "c-fault",
                "timestamp": now,
                "handler": "uc02",
                "input_message": "Still saved to jsonl",
                "final_response": "Yes",
            },
        )

    assert Path(saved_path).is_file()
    assert "Failed to update SQLite trace index" in caplog.text

    # Next read catches up from trace.jsonl automatically
    listed = trace_explorer.list_runs(ws)
    assert listed["total"] == 1
    assert listed["runs"][0]["run_id"] == "run-after-sql-error"
    detail = trace_explorer.run_detail(ws, "run-after-sql-error")
    assert detail is not None
    assert detail["input_message"] == "Still saved to jsonl"


def test_concurrent_save_run_trace_and_portal_reads_have_no_busy_errors(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LOCAL_TRACE_DIR", str(tmp_path))
    ws = "ws-concurrent"
    now = datetime.now(UTC)

    writers = 4
    writes_per_writer = 15
    readers = 4
    stop_readers = threading.Event()
    errors: list[BaseException] = []
    err_lock = threading.Lock()

    def _record_error(exc: BaseException) -> None:
        with err_lock:
            errors.append(exc)

    def _writer(worker_id: int) -> None:
        try:
            for i in range(writes_per_writer):
                run_id = f"run-w{worker_id}-{i:03d}"
                save_run_trace(
                    ws,
                    {
                        "run_id": run_id,
                        "node": "workflow",
                        "workspace_id": ws,
                        "conversation_id": f"conv-{worker_id}",
                        "timestamp": (now + timedelta(milliseconds=worker_id * 100 + i)).isoformat(),
                        "handler": "uc03",
                        "status": "success",
                        "total_latency_ms": 100 + i,
                        "input_message": f"Concurrent write {run_id}",
                        "final_response": "OK",
                        "intent": {"primary_intent": "order_status"},
                        "token_usage": {
                            "prompt_tokens": 100,
                            "completion_tokens": 20,
                            "total_tokens": 120,
                            "estimated_cost_usd": 0.0001,
                        },
                    },
                )
        except BaseException as exc:  # noqa: BLE001
            _record_error(exc)

    def _reader() -> None:
        try:
            while not stop_readers.is_set():
                listed = trace_explorer.list_runs(ws, limit=20)
                if listed["runs"]:
                    trace_explorer.run_detail(ws, listed["runs"][0]["run_id"])
                trace_explorer.dashboard(ws, 14, [])
        except BaseException as exc:  # noqa: BLE001
            _record_error(exc)

    reader_threads = [threading.Thread(target=_reader, daemon=True) for _ in range(readers)]
    writer_threads = [threading.Thread(target=_writer, args=(w,)) for w in range(writers)]

    for t in reader_threads:
        t.start()
    for t in writer_threads:
        t.start()
    for t in writer_threads:
        t.join(timeout=30)
    stop_readers.set()
    for t in reader_threads:
        t.join(timeout=10)

    assert errors == []

    expected_total = writers * writes_per_writer
    final_list = trace_explorer.list_runs(ws, limit=expected_total + 10)
    assert final_list["total"] == expected_total
    assert len(final_list["runs"]) == expected_total

    # Verify no duplicate records were indexed in trace_records
    db_path = tmp_path / ws / "trace_index.db"
    with sqlite3.connect(str(db_path)) as conn:
        rec_count = conn.execute("SELECT COUNT(*) FROM trace_records").fetchone()[0]
    assert rec_count == expected_total


def test_trace_index_module_uses_no_regular_expressions() -> None:
    src = Path(trace_index.__file__).read_text(encoding="utf-8")
    tree = ast.parse(src)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            assert all(alias.name != "re" for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            assert node.module != "re"


def test_schema_version_bump_rebuilds_stale_sqlite_index_from_jsonl(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LOCAL_TRACE_DIR", str(tmp_path))
    ws = "ws-schema-rebuild"
    ws_dir = tmp_path / ws
    ws_dir.mkdir(parents=True)
    now = datetime.now(UTC).isoformat()

    records = [
        {
            "run_id": "run-rebuild-1",
            "node": "callback",
            "phase": "turn",
            "workspace_id": ws,
            "conversation_id": "messenger-user-1",
            "timestamp": now,
            "status": "success",
            "tool_calls": [],
        },
        {
            "run_id": "run-rebuild-1",
            "node": "workflow",
            "workspace_id": ws,
            "conversation_id": "messenger-user-1",
            "timestamp": now,
            "handler": "uc02",
            "status": "success",
            "intent": {"primary_intent": "faq"},
            "final_response": "Dạ shop mở cửa ạ.",
        },
        {
            "run_id": "run-rebuild-1",
            "node": "channel_send",
            "workspace_id": ws,
            "conversation_id": "messenger-user-1",
            "timestamp": now,
            "status": "success",
            "tool_calls": [{"tool_name": "send_message", "output": {"status": "sent"}, "status": "success"}],
        },
    ]
    trace_file = ws_dir / "trace.jsonl"
    trace_file.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n",
        encoding="utf-8",
    )

    # First build index normally, then simulate a stale v1 DB with old UC-03/tool_failed cache.
    assert trace_explorer.list_runs(ws)["total"] == 1
    db_path = ws_dir / "trace_index.db"
    with sqlite3.connect(str(db_path)) as conn:
        conn.execute("UPDATE index_meta SET value = '1' WHERE key = 'schema_version'")
        conn.execute(
            "UPDATE trace_runs SET use_cases_json = ?, flags_json = ? WHERE run_id = ?",
            (json.dumps(["UC-01", "UC-02", "UC-03"]), json.dumps(["tool_failed"]), "run-rebuild-1"),
        )
        conn.commit()
    trace_index._initialized_dbs.clear()

    rebuilt_runs = trace_explorer.list_runs(ws)
    assert rebuilt_runs["total"] == 1
    run = rebuilt_runs["runs"][0]
    assert run["use_cases"] == ["UC-01", "UC-02"]
    assert "tool_failed" not in run["flags"]

    with sqlite3.connect(str(db_path)) as conn:
        version_row = conn.execute("SELECT value FROM index_meta WHERE key = 'schema_version'").fetchone()
    assert version_row is not None and version_row[0] == trace_index.SCHEMA_VERSION
