"""Tests for the per-workspace SQLite WAL trace index (observability.trace_index)."""

from __future__ import annotations

import ast
import json
import multiprocessing
import sqlite3
import threading
from collections.abc import Generator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from observability import storage, trace_index
from observability.storage import (
    export_workspace_traces_jsonl,
    get_workspace_traces,
    prune_workspace_traces,
    save_run_trace,
)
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


def _mp_trace_writer_worker(base_dir: str, ws: str, worker_id: int, writes_per_worker: int) -> None:
    """Top-level multiprocessing worker for concurrent cross-process SQLite WAL writes."""
    import os

    os.environ["LOCAL_TRACE_DIR"] = base_dir
    now = datetime.now(UTC)
    for i in range(writes_per_worker):
        run_id = f"mp-w{worker_id}-{i:03d}"
        save_run_trace(
            ws,
            {
                "run_id": run_id,
                "node": "workflow",
                "workspace_id": ws,
                "conversation_id": f"conv-mp-{worker_id}",
                "timestamp": (now + timedelta(milliseconds=worker_id * 100 + i)).isoformat(),
                "handler": "uc02",
                "status": "success",
                "total_latency_ms": 50 + i,
                "input_message": f"MP write {run_id}",
                "final_response": "OK",
                "token_usage": {
                    "prompt_tokens": 50,
                    "completion_tokens": 10,
                    "total_tokens": 60,
                    "estimated_cost_usd": 0.0001,
                },
            },
            base_dir=base_dir,
        )


def test_legacy_jsonl_auto_migrates_once_on_first_read_and_first_write(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LOCAL_TRACE_DIR", str(tmp_path))
    now = datetime.now(UTC).isoformat()

    # 1. Auto-import on first read
    ws_read = "ws-legacy-read"
    ws_read_dir = tmp_path / ws_read
    ws_read_dir.mkdir(parents=True)
    legacy_read_rec = {
        "run_id": "run-legacy-1",
        "node": "workflow",
        "workspace_id": ws_read,
        "conversation_id": "c-read",
        "timestamp": now,
        "handler": "uc02",
        "input_message": "Legacy read msg",
        "final_response": "Legacy read reply",
    }
    (ws_read_dir / "trace.jsonl").write_text(
        json.dumps(legacy_read_rec, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    listed = trace_explorer.list_runs(ws_read)
    assert listed["total"] == 1
    assert listed["runs"][0]["run_id"] == "run-legacy-1"
    assert (ws_read_dir / "trace_index.db").is_file()

    # Subsequent writes go only to SQLite (no dual-write to trace.jsonl)
    legacy_size_before = (ws_read_dir / "trace.jsonl").stat().st_size
    saved_path = save_run_trace(
        ws_read,
        {
            "run_id": "run-new-after-read",
            "node": "workflow",
            "workspace_id": ws_read,
            "conversation_id": "c-read-2",
            "timestamp": now,
            "handler": "uc03",
            "input_message": "New msg",
            "final_response": "New reply",
        },
        base_dir=str(tmp_path),
    )
    assert Path(saved_path).name == "trace_index.db"
    assert (ws_read_dir / "trace.jsonl").stat().st_size == legacy_size_before
    assert trace_explorer.list_runs(ws_read)["total"] == 2

    # 2. Auto-import on first write (before any read)
    ws_write = "ws-legacy-write"
    ws_write_dir = tmp_path / ws_write
    ws_write_dir.mkdir(parents=True)
    legacy_write_rec = {
        "run_id": "run-legacy-before-write",
        "node": "workflow",
        "workspace_id": ws_write,
        "conversation_id": "c-write",
        "timestamp": now,
        "handler": "uc02",
        "input_message": "Legacy before write",
        "final_response": "Reply",
    }
    (ws_write_dir / "trace.jsonl").write_text(
        json.dumps(legacy_write_rec, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    save_run_trace(
        ws_write,
        {
            "run_id": "run-fresh-write",
            "node": "workflow",
            "workspace_id": ws_write,
            "conversation_id": "c-write-2",
            "timestamp": now,
            "handler": "uc02",
            "input_message": "Fresh write",
            "final_response": "Fresh reply",
        },
        base_dir=str(tmp_path),
    )
    records = get_workspace_traces(ws_write, ws_write, base_dir=str(tmp_path))
    assert {r["run_id"] for r in records} == {"run-legacy-before-write", "run-fresh-write"}
    assert not hasattr(storage, "_file_write_lock")


def test_multiprocessing_concurrent_writes_produce_zero_errors_and_no_dropped_rows(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LOCAL_TRACE_DIR", str(tmp_path))
    ws = "ws-mp-concurrent"
    workers = 4
    writes_per_worker = 15

    ctx = multiprocessing.get_context("spawn")
    procs = [
        ctx.Process(
            target=_mp_trace_writer_worker,
            args=(str(tmp_path), ws, w, writes_per_worker),
        )
        for w in range(workers)
    ]
    for p in procs:
        p.start()
    for p in procs:
        p.join(timeout=30)
        assert p.exitcode == 0

    expected = workers * writes_per_worker
    records = get_workspace_traces(ws, ws, limit=expected + 10, base_dir=str(tmp_path))
    assert len(records) == expected
    assert len({r["run_id"] for r in records}) == expected
    assert not (tmp_path / ws / "trace.jsonl").exists()


def test_retention_pruning_by_age_and_max_runs_reclaims_space(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LOCAL_TRACE_DIR", str(tmp_path))
    ws = "ws-retention"
    now = datetime.now(UTC)
    padding = "x" * 16_000

    # Write 40 old records (45 days old) and 15 recent records
    for i in range(40):
        save_run_trace(
            ws,
            {
                "run_id": f"run-old-{i:03d}",
                "node": "workflow",
                "workspace_id": ws,
                "conversation_id": f"conv-old-{i}",
                "timestamp": (now - timedelta(days=45, minutes=i)).isoformat(),
                "handler": "uc02",
                "input_message": f"Old {i} {padding}",
                "final_response": padding,
            },
            base_dir=str(tmp_path),
        )
    for i in range(15):
        save_run_trace(
            ws,
            {
                "run_id": f"run-recent-{i:03d}",
                "node": "workflow",
                "workspace_id": ws,
                "conversation_id": f"conv-recent-{i}",
                "timestamp": (now - timedelta(hours=15 - i)).isoformat(),
                "handler": "uc02",
                "input_message": f"Recent {i}",
                "final_response": "OK",
            },
            base_dir=str(tmp_path),
        )

    db_path = tmp_path / ws / "trace_index.db"
    # Force a checkpoint first so DB file size reflects all written pages
    with sqlite3.connect(str(db_path)) as conn:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    size_before = db_path.stat().st_size

    # Prune with max_age_days=30 and max_runs=10 -> deletes all 40 old + 5 oldest recent runs
    result = prune_workspace_traces(
        ws,
        ws,
        max_age_days=30,
        max_runs=10,
        base_dir=str(tmp_path),
    )
    assert result["deleted_runs"] == 45
    assert result["deleted_records"] == 45

    remaining = trace_explorer.list_runs(ws, limit=50)
    assert remaining["total"] == 10
    assert {r["run_id"] for r in remaining["runs"]} == {f"run-recent-{i:03d}" for i in range(5, 15)}

    size_after = db_path.stat().st_size
    assert size_after < size_before


def test_on_demand_jsonl_export_and_portal_endpoint_tenant_isolation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace

    from fastapi.testclient import TestClient

    from api.deps import get_tenant_context, require_portal_owner
    from main import create_app
    from schemas.common import TenantContext

    monkeypatch.setenv("LOCAL_TRACE_DIR", str(tmp_path))
    ws_a = "ws-export-a"
    ws_b = "ws-export-b"
    now = datetime.now(UTC)

    save_run_trace(
        ws_a,
        {
            "run_id": "run-a-old",
            "node": "workflow",
            "workspace_id": ws_a,
            "conversation_id": "c-a-1",
            "timestamp": (now - timedelta(days=10)).isoformat(),
            "input_message": "Old A",
        },
        base_dir=str(tmp_path),
    )
    save_run_trace(
        ws_a,
        {
            "run_id": "run-a-new",
            "node": "workflow",
            "workspace_id": ws_a,
            "conversation_id": "c-a-2",
            "timestamp": now.isoformat(),
            "input_message": "New A",
        },
        base_dir=str(tmp_path),
    )
    save_run_trace(
        ws_b,
        {
            "run_id": "run-b-secret",
            "node": "workflow",
            "workspace_id": ws_b,
            "conversation_id": "c-b-1",
            "timestamp": now.isoformat(),
            "input_message": "Secret B",
        },
        base_dir=str(tmp_path),
    )

    # Python helper: cross-workspace export forbidden
    with pytest.raises(PermissionError):
        export_workspace_traces_jsonl(ws_a, ws_b, base_dir=str(tmp_path))

    # Python helper: string and file export with date filtering
    since_ts = (now - timedelta(days=2)).isoformat()
    exported_str = export_workspace_traces_jsonl(
        ws_a,
        ws_a,
        since=since_ts,
        base_dir=str(tmp_path),
    )
    lines = [json.loads(line) for line in exported_str.splitlines() if line.strip()]
    assert len(lines) == 1
    assert lines[0]["run_id"] == "run-a-new"

    out_file = tmp_path / "audit_export.jsonl"
    written_path = export_workspace_traces_jsonl(
        ws_a,
        ws_a,
        output_path=out_file,
        since=since_ts,
        base_dir=str(tmp_path),
    )
    assert written_path == str(out_file)
    assert out_file.read_text(encoding="utf-8") == exported_str

    # Portal endpoint: GET /api/v1/portal/traces/export
    app = create_app()
    app.dependency_overrides[require_portal_owner] = lambda: SimpleNamespace(
        id="u-owner-a",
        username="owner_a",
        email="owner_a@example.com",
        role="owner",
        workspace_id=ws_a,
    )
    app.dependency_overrides[get_tenant_context] = lambda: TenantContext(workspace_id=ws_a)
    client = TestClient(app)
    resp = client.get("/api/v1/portal/traces/export")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("application/x-ndjson")
    resp_lines = [json.loads(line) for line in resp.text.splitlines() if line.strip()]
    assert {r["run_id"] for r in resp_lines} == {"run-a-old", "run-a-new"}
    assert "Secret B" not in resp.text


def test_embedding_tokens_cost_and_unpriced_model_propagate_to_run_and_dashboard_totals(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LOCAL_TRACE_DIR", str(tmp_path))
    ws = "ws-embed-totals"
    now = datetime.now(UTC).isoformat()

    # Run 1: LLM + priced embedding call (separate embedding_calls record not yet folded into token_usage)
    save_run_trace(
        ws,
        {
            "run_id": "run-emb-1",
            "node": "workflow",
            "workspace_id": ws,
            "conversation_id": "c-1",
            "timestamp": now,
            "handler": "uc02",
            "status": "success",
            "total_latency_ms": 150,
            "token_usage": {
                "prompt_tokens": 1000,
                "completion_tokens": 200,
                "total_tokens": 1200,
                "estimated_cost_usd": 0.001,
            },
            "embedding_calls": [
                {
                    "operation": "embed_query",
                    "model_name": "text-embedding-3-small",
                    "prompt_tokens": 500,
                    "total_tokens": 500,
                    "estimated_cost_usd": 0.00001,
                    "unpriced_model": False,
                }
            ],
        },
        base_dir=str(tmp_path),
    )

    # Run 2: Unpriced embedding model -> $0.00 cost + explicit unpriced indicator
    save_run_trace(
        ws,
        {
            "run_id": "run-emb-2",
            "node": "workflow",
            "workspace_id": ws,
            "conversation_id": "c-2",
            "timestamp": now,
            "handler": "uc02",
            "status": "success",
            "total_latency_ms": 100,
            "token_usage": {
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "total_tokens": 0,
                "estimated_cost_usd": 0.0,
            },
            "embedding_calls": [
                {
                    "operation": "embed_query",
                    "model_name": "mystery-embed-v9",
                    "prompt_tokens": 250,
                    "total_tokens": 250,
                    "estimated_cost_usd": 0.0,
                    "unpriced_model": True,
                }
            ],
        },
        base_dir=str(tmp_path),
    )

    detail1 = trace_explorer.run_detail(ws, "run-emb-1")
    assert detail1 is not None
    assert detail1["tokens"]["prompt_tokens"] == 1500
    assert detail1["tokens"]["completion_tokens"] == 200
    assert detail1["tokens"]["total_tokens"] == 1700
    assert detail1["tokens"]["embedding_tokens"] == 500
    assert detail1["tokens"]["embedding_cost_usd"] == pytest.approx(0.00001)
    assert detail1["tokens"]["estimated_cost_usd"] == pytest.approx(0.00101)
    assert not detail1["tokens"].get("has_unpriced_model")

    detail2 = trace_explorer.run_detail(ws, "run-emb-2")
    assert detail2 is not None
    assert detail2["tokens"]["total_tokens"] == 250
    assert detail2["tokens"]["estimated_cost_usd"] == 0.0
    assert detail2["tokens"]["has_unpriced_model"] is True
    assert "mystery-embed-v9" in detail2["tokens"]["unpriced_models"]

    dash = trace_explorer.dashboard(ws, 14, [])
    assert dash["totals"]["total_tokens"] == 1950
    assert dash["totals"]["estimated_cost_usd"] == pytest.approx(0.00101)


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
    for mod in (trace_index, trace_explorer):
        src = Path(mod.__file__).read_text(encoding="utf-8")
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


def test_v3_to_v4_schema_migration_backfills_columns_and_creates_ts_index(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LOCAL_TRACE_DIR", str(tmp_path))
    ws = "ws-v3-migrate"
    ws_dir = tmp_path / ws
    ws_dir.mkdir(parents=True)
    db_path = ws_dir / trace_index.INDEX_FILE

    t1 = "2026-01-01T10:00:00+00:00"
    t2 = "2026-01-02T10:00:00+00:00"
    t3 = "2026-01-03T10:00:00+00:00"

    v3_rows = [
        (
            "run-1",
            json.dumps({"run_id": "run-1", "workspace_id": ws, "timestamp": t1, "input_message": "m1"}),
            None,
        ),
        (
            "run-2",
            json.dumps({"run_id": "run-2", "timestamp": t2, "input_message": "m2-no-ws"}),
            None,
        ),
        (
            "run-other",
            json.dumps({"run_id": "run-other", "workspace_id": "other-ws", "timestamp": t2, "input_message": "secret"}),
            None,
        ),
        (
            "run-null-ws",
            json.dumps({"run_id": "run-null-ws", "workspace_id": None, "timestamp": t2, "input_message": "null-ws"}),
            None,
        ),
        (
            "run-no-ts",
            json.dumps({"run_id": "run-no-ts", "workspace_id": ws, "input_message": "no-ts"}),
            None,
        ),
        (
            "run-3",
            json.dumps({"run_id": "run-3", "workspace_id": ws, "timestamp": t3, "input_message": "m3"}),
            None,
        ),
        ("run-bad", "{not-valid-json", None),
    ]

    # Create a genuine v3 database without timestamp/workspace_id columns or idx_trace_records_ts_seq.
    with sqlite3.connect(str(db_path)) as conn:
        conn.execute("CREATE TABLE index_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        conn.execute("INSERT INTO index_meta (key, value) VALUES ('schema_version', '3')")
        conn.execute(
            """
            CREATE TABLE trace_records (
                seq INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id TEXT NOT NULL,
                record_json TEXT NOT NULL,
                byte_offset INTEGER UNIQUE
            )
            """
        )
        conn.execute("CREATE INDEX idx_trace_records_run_id_seq ON trace_records (run_id, seq)")
        conn.executemany(
            "INSERT INTO trace_records (run_id, record_json, byte_offset) VALUES (?, ?, ?)",
            v3_rows,
        )
        conn.commit()

    trace_index._initialized_dbs.clear()

    # Opening the v3 DB automatically upgrades it to v4.
    all_records = trace_index.query_workspace_records(ws, ws_dir)
    assert [r["run_id"] for r in all_records] == ["run-1", "run-2", "run-no-ts", "run-3"]

    with sqlite3.connect(str(db_path)) as conn:
        conn.row_factory = sqlite3.Row
        version_row = conn.execute("SELECT value FROM index_meta WHERE key = 'schema_version'").fetchone()
        assert version_row is not None and version_row["value"] == trace_index.SCHEMA_VERSION

        cols = {row["name"]: row for row in conn.execute("PRAGMA table_info(trace_records)").fetchall()}
        assert "timestamp" in cols and int(cols["timestamp"]["notnull"]) == 0
        assert "workspace_id" in cols and int(cols["workspace_id"]["notnull"]) == 0

        idx_cols = [row["name"] for row in conn.execute("PRAGMA index_info(idx_trace_records_ts_seq)").fetchall()]
        assert idx_cols == ["timestamp", "seq"]

        backfilled = {
            row["run_id"]: (row["timestamp"], row["workspace_id"])
            for row in conn.execute("SELECT run_id, timestamp, workspace_id FROM trace_records").fetchall()
        }
        assert backfilled["run-1"] == (t1, ws)
        assert backfilled["run-2"] == (t2, None)
        assert backfilled["run-other"] == (t2, "other-ws")
        assert backfilled["run-null-ws"] == (t2, "")
        assert backfilled["run-no-ts"] == ("", ws)
        assert backfilled["run-3"] == (t3, ws)
        assert backfilled["run-bad"] == ("", "")

        # Migration is idempotent when _init_schema is invoked again.
        trace_index._init_schema(conn)
        assert conn.execute("SELECT COUNT(*) FROM trace_records").fetchone()[0] == len(v3_rows)

    # Streamed JSONL export matches the same tenant-isolated, date-filtered record set.
    streamed = [json.loads(line) for line in trace_index.iter_workspace_records_jsonl(ws, ws_dir, since=t1, until=t2)]
    assert [r["run_id"] for r in streamed] == ["run-1", "run-2"]


def test_v4_to_v5_schema_migration_populates_langfuse_trace_id_and_matches_search(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from observability.middleware import run_id_to_langfuse_trace_id

    monkeypatch.setenv("LOCAL_TRACE_DIR", str(tmp_path))
    ws = "ws-v4-migrate"
    ws_dir = tmp_path / ws
    ws_dir.mkdir(parents=True)
    db_path = ws_dir / trace_index.INDEX_FILE

    now = datetime.now(UTC).isoformat()
    historical_run_id = "run-hist-v4-001"
    expected_lf_id = run_id_to_langfuse_trace_id(historical_run_id)
    historical_record = {
        "run_id": historical_run_id,
        "node": "workflow",
        "workspace_id": ws,
        "conversation_id": "conv-v4-1",
        "timestamp": now,
        "handler": "uc02",
        "status": "success",
        "input_message": "Giờ mở cửa hôm nay?",
        "final_response": "8h đến 21h ạ.",
        "intent": {"primary_intent": "faq"},
    }

    # Build a genuine v4 SQLite DB lacking the langfuse_trace_id column on trace_runs.
    with sqlite3.connect(str(db_path)) as conn:
        conn.execute("CREATE TABLE index_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        conn.execute("INSERT INTO index_meta (key, value) VALUES ('schema_version', '4')")
        conn.execute(
            """
            CREATE TABLE trace_records (
                seq INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id TEXT NOT NULL,
                record_json TEXT NOT NULL,
                byte_offset INTEGER UNIQUE,
                timestamp TEXT,
                workspace_id TEXT
            )
            """
        )
        conn.execute("CREATE INDEX idx_trace_records_run_id_seq ON trace_records (run_id, seq)")
        conn.execute("CREATE INDEX idx_trace_records_ts_seq ON trace_records (timestamp, seq)")
        conn.execute(
            """
            CREATE TABLE trace_runs (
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
            )
            """
        )
        conn.execute(
            """
            INSERT INTO trace_records (run_id, record_json, byte_offset, timestamp, workspace_id)
            VALUES (?, ?, ?, ?, ?)
            """,
            (historical_run_id, json.dumps(historical_record, ensure_ascii=False), None, now, ws),
        )
        conn.execute(
            """
            INSERT INTO trace_runs (
                run_id, first_seq, conversation_id, channel, delivery, timestamp, handler,
                use_cases_json, intent, status, latency_ms, total_tokens, estimated_cost_usd,
                tool_calls_count, uc08_verdict, staff_review, flags_json, input_preview,
                reply_preview, api_unavailable_tool_calls, search_text
            ) VALUES (?, 1, 'conv-v4-1', 'widget', NULL, ?, 'uc02', '["UC-02"]', 'faq',
                      'success', 100, 10, 0.0, 0, NULL, NULL, '[]', 'Giờ mở cửa', '8h', 0, 'run-hist-v4-001')
            """,
            (historical_run_id, now),
        )
        conn.commit()

    trace_index._initialized_dbs.clear()

    # Opening the v4 DB upgrades to v5, backfills langfuse_trace_id, and makes it searchable.
    found = trace_explorer.list_runs(ws, query=expected_lf_id)
    assert found["total"] == 1
    assert len(found["runs"]) == 1
    assert found["runs"][0]["run_id"] == historical_run_id
    assert found["runs"][0]["langfuse_trace_id"] == expected_lf_id

    # Prefix search also works case-insensitively.
    found_prefix = trace_explorer.list_runs(ws, query=expected_lf_id[:12].upper())
    assert found_prefix["total"] == 1
    assert found_prefix["runs"][0]["run_id"] == historical_run_id

    with sqlite3.connect(str(db_path)) as conn:
        conn.row_factory = sqlite3.Row
        version_row = conn.execute("SELECT value FROM index_meta WHERE key = 'schema_version'").fetchone()
        assert version_row is not None and version_row["value"] == trace_index.SCHEMA_VERSION
        run_row = conn.execute(
            "SELECT langfuse_trace_id, search_text FROM trace_runs WHERE run_id = ?",
            (historical_run_id,),
        ).fetchone()
        assert run_row is not None
        assert run_row["langfuse_trace_id"] == expected_lf_id
        assert expected_lf_id in run_row["search_text"]


def test_date_range_export_uses_timestamp_seq_index(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LOCAL_TRACE_DIR", str(tmp_path))
    ws = "ws-explain-plan"
    ws_dir = tmp_path / ws
    base = datetime(2026, 1, 1, tzinfo=UTC)

    for i in range(10):
        save_run_trace(
            ws,
            {
                "run_id": f"run-{i:02d}",
                "node": "workflow",
                "workspace_id": ws,
                "conversation_id": f"conv-{i}",
                "timestamp": (base + timedelta(hours=i)).isoformat(),
                "input_message": f"msg {i}",
            },
            base_dir=str(tmp_path),
        )

    since = (base + timedelta(hours=2)).isoformat()
    until = (base + timedelta(hours=6)).isoformat()

    with sqlite3.connect(str(ws_dir / trace_index.INDEX_FILE)) as conn:
        for limit in (0, 3):
            sql, params = trace_index._build_workspace_records_query(ws, since=since, until=until, limit=limit)
            plan_rows = conn.execute(f"EXPLAIN QUERY PLAN {sql}", params).fetchall()
            plan_text = " ".join(str(row[-1]) for row in plan_rows)
            assert "USING INDEX idx_trace_records_ts_seq" in plan_text


def test_iter_workspace_records_jsonl_streams_batches_without_json_serde_and_closes_resources(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LOCAL_TRACE_DIR", str(tmp_path))
    ws = "ws-stream-cursor"
    ws_dir = tmp_path / ws
    base = datetime(2026, 2, 1, tzinfo=UTC)

    for i in range(12):
        save_run_trace(
            ws,
            {
                "run_id": f"run-stream-{i:02d}",
                "node": "workflow",
                "workspace_id": ws,
                "conversation_id": f"conv-{i}",
                "timestamp": (base + timedelta(minutes=i)).isoformat(),
                "input_message": f"hello {i}",
            },
            base_dir=str(tmp_path),
        )

    # 1. Verify no json.loads / json.dumps calls happen while streaming valid rows.
    def _forbid_json(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("iter_workspace_records_jsonl must not call json.loads or json.dumps")

    with monkeypatch.context() as mp:
        mp.setattr(trace_index.json, "loads", _forbid_json)
        mp.setattr(trace_index.json, "dumps", _forbid_json)
        lines = list(trace_index.iter_workspace_records_jsonl(ws, ws_dir, batch_size=3))

    assert len(lines) == 12
    assert all(line.endswith("\n") for line in lines)
    assert [json.loads(line)["run_id"] for line in lines] == [f"run-stream-{i:02d}" for i in range(12)]

    # 2. Verify incremental fetchmany() streaming and cursor/connection cleanup on early disconnect.
    events: dict[str, Any] = {"fetch_calls": [], "cursor_closed": 0, "conn_closed": 0}
    real_open = trace_index._open_for_read

    class _SpyCursor:
        def __init__(self, inner: sqlite3.Cursor) -> None:
            self._inner = inner

        @property
        def row_factory(self) -> Any:
            return self._inner.row_factory

        @row_factory.setter
        def row_factory(self, value: Any) -> None:
            self._inner.row_factory = value

        def execute(self, sql: str, params: Any = ()) -> Any:
            return self._inner.execute(sql, params)

        def fetchmany(self, size: int = 1) -> list[Any]:
            rows = self._inner.fetchmany(size)
            events["fetch_calls"].append((size, len(rows)))
            return rows

        def close(self) -> None:
            events["cursor_closed"] += 1
            self._inner.close()

    class _SpyConn:
        def __init__(self, inner: sqlite3.Connection) -> None:
            self._inner = inner

        def cursor(self) -> _SpyCursor:
            return _SpyCursor(self._inner.cursor())

        def close(self) -> None:
            events["conn_closed"] += 1
            self._inner.close()

    with monkeypatch.context() as mp:
        mp.setattr(
            trace_index,
            "_open_for_read",
            lambda w, d: _SpyConn(conn) if (conn := real_open(w, d)) is not None else None,
        )
        gen = trace_index.iter_workspace_records_jsonl(ws, ws_dir, batch_size=3)
        first_line = next(gen)
        assert json.loads(first_line)["run_id"] == "run-stream-00"
        # Only the first batch of 3 rows was fetched before yielding the first line.
        assert events["fetch_calls"] == [(3, 3)]
        assert events["cursor_closed"] == 0
        assert events["conn_closed"] == 0

        # Simulate client disconnect closing the generator early.
        close_fn = getattr(gen, "close", None)
        assert callable(close_fn)
        close_fn()
        assert events["cursor_closed"] == 1
        assert events["conn_closed"] == 1


def test_export_and_query_filter_combinations_chronological_and_tenant_isolation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LOCAL_TRACE_DIR", str(tmp_path))
    ws = "ws-filter-combos"
    ws_dir = tmp_path / ws
    t1 = "2026-03-01T10:00:00+00:00"
    t2 = "2026-03-02T10:00:00+00:00"
    t3 = "2026-03-03T10:00:00+00:00"
    t4 = "2026-03-04T10:00:00+00:00"
    t5 = "2026-03-05T10:00:00+00:00"

    # Insert records including an out-of-timestamp-order row (t2 after t4) to verify seq ASC order.
    ordered_inputs = [
        ("run-1", ws, t1),
        ("run-2", ws, t3),
        ("run-other-ws", "another-workspace", t3),
        ("run-3", ws, t4),
        ("run-4-backdated", ws, t2),
        ("run-5", ws, t5),
    ]
    for run_id, rec_ws, ts in ordered_inputs:
        trace_index.append_trace_record(
            ws,
            ws_dir,
            {
                "run_id": run_id,
                "node": "workflow",
                "workspace_id": rec_ws,
                "timestamp": ts,
            },
        )

    cases: list[tuple[str | None, str | None, int, list[str]]] = [
        (None, None, 0, ["run-1", "run-2", "run-3", "run-4-backdated", "run-5"]),
        (None, None, 2, ["run-4-backdated", "run-5"]),
        (t2, None, 0, ["run-2", "run-3", "run-4-backdated", "run-5"]),
        (None, t3, 0, ["run-1", "run-2", "run-4-backdated"]),
        (t2, t4, 0, ["run-2", "run-3", "run-4-backdated"]),
        (t2, t4, 2, ["run-3", "run-4-backdated"]),
    ]

    for since, until, limit, expected_ids in cases:
        queried = trace_index.query_workspace_records(ws, ws_dir, since=since, until=until, limit=limit)
        streamed = [
            json.loads(line)
            for line in trace_index.iter_workspace_records_jsonl(ws, ws_dir, since=since, until=until, limit=limit)
        ]
        assert [r["run_id"] for r in queried] == expected_ids
        assert [r["run_id"] for r in streamed] == expected_ids
        assert streamed == queried


def _fetch_trace_run_columns(db_path: Path, run_id: str) -> dict[str, Any]:
    with sqlite3.connect(str(db_path)) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM trace_runs WHERE run_id = ?", (run_id,)).fetchone()
        assert row is not None
        result = dict(row)
        result.pop("summary_state_json", None)
        return result


def test_incremental_summary_folding_matches_rebuild_across_complex_scenarios(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LOCAL_TRACE_DIR", str(tmp_path))
    ws = "ws-incr-parity"
    ws_dir = tmp_path / ws
    now = datetime.now(UTC)

    scenarios: dict[str, list[dict[str, Any]]] = {
        # 1. Multi-callback merge (preserve-first vs list-concat) + workflow + review_decision + channel_send
        "run-full-lifecycle": [
            {
                "run_id": "run-full-lifecycle",
                "node": "callback",
                "phase": "turn",
                "workspace_id": ws,
                "conversation_id": "fb:page:u-1",
                "timestamp": (now - timedelta(seconds=30)).isoformat(),
                "input_message": "First callback input",
                "total_latency_ms": 111,
                "tool_calls": [
                    {"tool_name": "get_order", "status": "success", "output": {"status": "ok", "attempts": 2}},
                ],
                "token_usage": {
                    "prompt_tokens": 200,
                    "completion_tokens": 50,
                    "total_tokens": 250,
                    "estimated_cost_usd": 0.00025,
                },
            },
            {
                "run_id": "run-full-lifecycle",
                "node": "callback",
                "phase": "turn",
                "workspace_id": ws,
                "conversation_id": "fb:page:u-ignored",
                "timestamp": (now - timedelta(seconds=25)).isoformat(),
                "langfuse_trace_id": "lf-custom-trace-123",
                "input_message": "Second callback input should NOT override first",
                "total_latency_ms": 999,
                "tool_calls": [
                    {"tool_name": "create_ticket", "status": "success", "output": {"status": "ok"}},
                ],
                "embedding_calls": [
                    {
                        "model_name": "text-embedding-3-small",
                        "prompt_tokens": 120,
                        "total_tokens": 120,
                        "estimated_cost_usd": 0.00002,
                    }
                ],
                "token_usage": {
                    "prompt_tokens": 300,
                    "completion_tokens": 60,
                    "total_tokens": 360,
                    "estimated_cost_usd": 0.00036,
                },
            },
            {
                "run_id": "run-full-lifecycle",
                "node": "workflow",
                "workspace_id": ws,
                "conversation_id": "fb:page:u-1",
                "timestamp": (now - timedelta(seconds=40)).isoformat(),  # earlier timestamp -> min wins
                "handler": "uc03",
                "status": "pending_review",
                "total_latency_ms": 420.5,
                "input_message": "Workflow input message",
                "final_response": "Draft pending staff review",
                "intent": {"primary_intent": "order_status"},
                "nodes": [{"node": "classify", "status": "success"}],
                "uc08_review": {
                    "final_verdict": "approve",
                    "final_reply": "Revised reply",
                    "rounds": [{"draft": "Initial draft"}],
                },
                "review": {"status": "pending", "reason": "Manual check"},
                "memory": {"history_turns": 2},
                "token_usage": {
                    "prompt_tokens": 280,
                    "completion_tokens": 50,
                    "total_tokens": 330,
                    "estimated_cost_usd": 0.00033,
                },
            },
            {
                "run_id": "run-full-lifecycle",
                "node": "review_decision",
                "workspace_id": ws,
                "conversation_id": "fb:page:u-1",
                "timestamp": (now - timedelta(seconds=10)).isoformat(),
                "review": {"status": "approved", "reason": "LGTM"},
                "final_response": "Approved final answer",
                "token_usage": {
                    "prompt_tokens": 40,
                    "completion_tokens": 10,
                    "total_tokens": 50,
                    "estimated_cost_usd": 0.00005,
                },
            },
            {
                "run_id": "run-full-lifecycle",
                "node": "callback",
                "phase": "review_resume",
                "workspace_id": ws,
                "conversation_id": "fb:page:u-1",
                "timestamp": (now - timedelta(seconds=9)).isoformat(),
                "token_usage": {
                    "prompt_tokens": 80,
                    "completion_tokens": 20,
                    "total_tokens": 100,
                    "estimated_cost_usd": 0.0001,
                },
            },
            {
                "run_id": "run-full-lifecycle",
                "node": "channel_send",
                "workspace_id": ws,
                "conversation_id": "fb:page:u-1",
                "timestamp": (now - timedelta(seconds=5)).isoformat(),
                "tool_calls": [
                    {
                        "tool_name": "send_message",
                        "arguments": {"kind": "reply"},
                        "output": {"status": "blocked", "detail": "24h window"},
                    },
                    {
                        "tool_name": "send_message",
                        "arguments": {"kind": "retry"},
                        "output": {"status": "sent", "detail": "ok"},
                    },
                ],
            },
        ],
        # 2. Single-bucket review_decision multiple entries (must sum all when no callback_resume)
        "run-multi-review-tokens": [
            {
                "run_id": "run-multi-review-tokens",
                "node": "review_decision",
                "workspace_id": ws,
                "conversation_id": "web:u-2",
                "timestamp": now.isoformat(),
                "handler": "uc02",
                "review": {"status": "pending"},
                "token_usage": {"total_tokens": 40, "estimated_cost_usd": 0.00004},
            },
            {
                "run_id": "run-multi-review-tokens",
                "node": "review_decision",
                "workspace_id": ws,
                "conversation_id": "web:u-2",
                "timestamp": (now + timedelta(seconds=1)).isoformat(),
                "review": {"status": "edited"},
                "final_response": "Edited answer",
                "token_usage": {"total_tokens": 60, "estimated_cost_usd": 0.00006},
            },
        ],
        # 3. Standalone legacy node-less UC-03 callback + degraded signals (missing_intent + money_guard)
        "run-standalone-degraded": [
            {
                "run_id": "run-standalone-degraded",
                "workspace_id": ws,
                "conversation_id": "web:u-3",
                "timestamp": now.isoformat(),
                "input_message": "Can I get a refund?",
                "intent_classification": {},
                "money_guard": {"reply_replaced": True},
                "compaction": {"summary": "compacted"},
            },
        ],
        # 4. Error + api_unavailable + uc08_blocked + no_info + flagged
        "run-error-signals": [
            {
                "run_id": "run-error-signals",
                "node": "workflow",
                "workspace_id": ws,
                "conversation_id": "web:u-4",
                "timestamp": now.isoformat(),
                "handler": "uc02",
                "status": "flagged",
                "retrieval": {"no_info": True, "reason": "llm_error", "attempts": 2},
                "uc08_review": {"final_verdict": "block", "final_reply": "Safe fallback"},
                "tool_calls": [
                    {"tool_name": "get_order", "status": "error", "output": {"status": "api_unavailable"}},
                ],
            },
        ],
    }

    db_path = ws_dir / trace_index.INDEX_FILE
    for run_id, recs in scenarios.items():
        for rec in recs:
            trace_index.append_trace_record(ws, ws_dir, rec)
        incremental_row = _fetch_trace_run_columns(db_path, run_id)

        # Force full rebuild and compare every column for exact parity.
        with sqlite3.connect(str(db_path)) as conn:
            conn.row_factory = sqlite3.Row
            trace_index._rebuild_run_summary(conn, run_id)
            conn.commit()
        rebuilt_row = _fetch_trace_run_columns(db_path, run_id)
        assert incremental_row == rebuilt_row, f"Mismatch for {run_id}"

    # 5. Fallback test: NULL summary_state_json triggers _rebuild_run_summary and repopulates state.
    with sqlite3.connect(str(db_path)) as conn:
        conn.execute("UPDATE trace_runs SET summary_state_json = NULL WHERE run_id = ?", ("run-full-lifecycle",))
        conn.commit()

    followup_rec = {
        "run_id": "run-full-lifecycle",
        "node": "channel_send",
        "workspace_id": ws,
        "conversation_id": "fb:page:u-1",
        "timestamp": (now - timedelta(seconds=1)).isoformat(),
        "tool_calls": [{"tool_name": "send_message", "output": {"status": "failed"}}],
    }
    trace_index.append_trace_record(ws, ws_dir, followup_rec)
    after_fallback = _fetch_trace_run_columns(db_path, "run-full-lifecycle")
    assert after_fallback["delivery"] == "failed"
    with sqlite3.connect(str(db_path)) as conn:
        conn.row_factory = sqlite3.Row
        state_row = conn.execute(
            "SELECT summary_state_json FROM trace_runs WHERE run_id = ?",
            ("run-full-lifecycle",),
        ).fetchone()
        assert state_row is not None and isinstance(state_row["summary_state_json"], str)
        trace_index._rebuild_run_summary(conn, "run-full-lifecycle")
        conn.commit()
    assert after_fallback == _fetch_trace_run_columns(db_path, "run-full-lifecycle")


def test_append_50_events_to_single_run_uses_o1_json_loads(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LOCAL_TRACE_DIR", str(tmp_path))
    ws = "ws-o1-append"
    ws_dir = tmp_path / ws
    now = datetime.now(UTC)

    loads_calls = 0
    orig_loads = trace_index.json.loads

    def _counting_loads(*args: Any, **kwargs: Any) -> Any:
        nonlocal loads_calls
        loads_calls += 1
        return orig_loads(*args, **kwargs)

    with monkeypatch.context() as mp:
        mp.setattr(trace_index.json, "loads", _counting_loads)
        for i in range(50):
            trace_index.append_trace_record(
                ws,
                ws_dir,
                {
                    "run_id": "run-50-o1",
                    "node": "callback" if i < 49 else "workflow",
                    "phase": "turn",
                    "workspace_id": ws,
                    "conversation_id": "conv-50",
                    "timestamp": (now + timedelta(milliseconds=i)).isoformat(),
                    "handler": "uc03",
                    "status": "success",
                    "tool_calls": [{"tool_name": "get_order", "status": "success", "output": {"status": "ok"}}],
                    "token_usage": {"total_tokens": 100 + i, "estimated_cost_usd": 0.0001},
                },
            )

    # First append needs 0 json.loads; each subsequent append parses only compact state (1 json.loads).
    assert loads_calls <= 50
    assert loads_calls == 49

    db_path = ws_dir / trace_index.INDEX_FILE
    incremental_row = _fetch_trace_run_columns(db_path, "run-50-o1")
    with sqlite3.connect(str(db_path)) as conn:
        conn.row_factory = sqlite3.Row
        trace_index._rebuild_run_summary(conn, "run-50-o1")
        conn.commit()
    assert incremental_row == _fetch_trace_run_columns(db_path, "run-50-o1")


def test_noop_prune_skips_trace_records_delete_and_active_prune_uses_passive_checkpoint(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LOCAL_TRACE_DIR", str(tmp_path))
    ws = "ws-gated-prune"
    ws_dir = tmp_path / ws
    now = datetime.now(UTC)

    for i in range(10):
        trace_index.append_trace_record(
            ws,
            ws_dir,
            {
                "run_id": f"run-live-{i:02d}",
                "node": "workflow",
                "workspace_id": ws,
                "conversation_id": f"conv-{i}",
                "timestamp": (now - timedelta(minutes=i)).isoformat(),
                "handler": "uc02",
                "status": "success",
                "input_message": f"msg {i}",
                "final_response": "ok",
            },
        )

    db_path = ws_dir / trace_index.INDEX_FILE
    # Attach SQL trace callback to the pooled connection and return it to the pool for reuse.
    executed_sql: list[str] = []
    with trace_index._cached_connection(db_path) as (conn, _):
        conn.set_trace_callback(executed_sql.append)
    try:
        # 1. No-op prune: zero expired runs -> must NOT run DELETE on trace_records or BEGIN IMMEDIATE.
        noop_res = trace_index.prune_workspace_traces(ws, ws_dir, max_age_days=30, max_runs=100, reclaim_space=True)
        assert noop_res["deleted_runs"] == 0
        assert noop_res["deleted_records"] == 0
        assert not any("DELETE FROM trace_records" in sql for sql in executed_sql)
        assert not any("BEGIN IMMEDIATE" in sql for sql in executed_sql)

        # 2. Explicit orphan cleanup: insert orphaned rows and verify bounded NOT EXISTS delete (no NOT IN).
        executed_sql.clear()
        with trace_index._cached_connection(db_path) as (insert_conn, _):
            insert_conn.executemany(
                "INSERT INTO trace_records (run_id, record_json, byte_offset, timestamp, workspace_id) "
                "VALUES (?, ?, NULL, ?, ?)",
                [
                    (f"orphan-{i}", json.dumps({"run_id": f"orphan-{i}", "workspace_id": ws}), now.isoformat(), ws)
                    for i in range(5)
                ],
            )
        orphan_res = trace_index.prune_workspace_traces(
            ws,
            ws_dir,
            max_age_days=30,
            max_runs=100,
            reclaim_space=False,
            cleanup_orphans=True,
        )
        assert orphan_res["deleted_runs"] == 0
        assert orphan_res["deleted_records"] == 5
        assert any("NOT EXISTS" in sql for sql in executed_sql)
        assert not any("NOT IN" in sql for sql in executed_sql)

        # 3. Active prune with reclaim_space=True -> must use PASSIVE checkpoint & bounded incremental_vacuum.
        executed_sql.clear()
        active_res = trace_index.prune_workspace_traces(ws, ws_dir, max_age_days=30, max_runs=5, reclaim_space=True)
        assert active_res["deleted_runs"] == 5
        assert active_res["deleted_records"] == 5
        assert any("PRAGMA wal_checkpoint(PASSIVE)" in sql for sql in executed_sql)
        assert not any("wal_checkpoint(TRUNCATE)" in sql for sql in executed_sql)
        assert not any("PRAGMA incremental_vacuum" in sql and "(" not in sql for sql in executed_sql)
    finally:
        conn.set_trace_callback(None)


def test_connection_reuse_inode_invalidation_and_writer_shutdown_cleanup(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from observability.trace_writer import ManagedTraceWriter

    monkeypatch.setenv("LOCAL_TRACE_DIR", str(tmp_path))
    ws = "ws-conn-reuse"
    ws_dir = tmp_path / ws
    now = datetime.now(UTC).isoformat()

    connect_calls = 0
    orig_connect = trace_index._connect

    def _counting_connect(db_path: Path) -> sqlite3.Connection:
        nonlocal connect_calls
        connect_calls += 1
        return orig_connect(db_path)

    with monkeypatch.context() as mp:
        mp.setattr(trace_index, "_connect", _counting_connect)
        trace_index.append_trace_record(
            ws,
            ws_dir,
            {"run_id": "run-c1", "node": "workflow", "workspace_id": ws, "timestamp": now, "status": "success"},
        )
        for _ in range(15):
            recs = trace_index.query_run_records(ws, ws_dir, "run-c1")
            assert recs is not None and recs[-1]["run_id"] == "run-c1"
        assert connect_calls == 1

        # Deleting and recreating the DB file (inode change) transparently reopens a new handle.
        db_path = ws_dir / trace_index.INDEX_FILE
        db_path.unlink()
        for suffix in ("-wal", "-shm"):
            sidecar = Path(f"{db_path}{suffix}")
            if sidecar.exists():
                sidecar.unlink()
        trace_index.append_trace_record(
            ws,
            ws_dir,
            {"run_id": "run-c2", "node": "workflow", "workspace_id": ws, "timestamp": now, "status": "success"},
        )
        assert connect_calls == 2
        assert trace_index.query_run_records(ws, ws_dir, "run-c2") is not None

    # ManagedTraceWriter.shutdown closes cached thread-local connections across worker threads.
    writer = ManagedTraceWriter(max_workers=2, thread_name_prefix="test-conn-cleanup")
    writer.set_sync_mode(False)
    for i in range(4):
        writer.submit(
            trace_index.append_trace_record,
            ws,
            ws_dir,
            {"run_id": f"run-w-{i}", "node": "workflow", "workspace_id": ws, "timestamp": now, "status": "success"},
        )
    assert writer.flush(timeout=5.0) is True
    idle_before, active_before = trace_index._pool_counts()
    assert idle_before > 0
    assert active_before == 0
    assert writer.shutdown(timeout=5.0) is True
    idle_after, active_after = trace_index._pool_counts()
    assert idle_after == 0
    assert active_after == 0


def test_v5_to_v6_schema_migration_backfills_summary_state_json(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LOCAL_TRACE_DIR", str(tmp_path))
    ws = "ws-v5-migrate"
    ws_dir = tmp_path / ws
    ws_dir.mkdir(parents=True)
    db_path = ws_dir / trace_index.INDEX_FILE
    now = datetime.now(UTC).isoformat()

    rec = {
        "run_id": "run-v5-001",
        "node": "workflow",
        "workspace_id": ws,
        "conversation_id": "conv-v5",
        "timestamp": now,
        "handler": "uc02",
        "status": "success",
        "input_message": "Hello v5",
        "final_response": "Hi",
    }

    with sqlite3.connect(str(db_path)) as conn:
        conn.execute("CREATE TABLE index_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        conn.execute("INSERT INTO index_meta (key, value) VALUES ('schema_version', '5')")
        conn.execute(
            """
            CREATE TABLE trace_records (
                seq INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id TEXT NOT NULL,
                record_json TEXT NOT NULL,
                byte_offset INTEGER UNIQUE,
                timestamp TEXT,
                workspace_id TEXT
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE trace_runs (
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
            )
            """
        )
        conn.execute(
            "INSERT INTO trace_records (run_id, record_json, byte_offset, timestamp, workspace_id) "
            "VALUES (?, ?, NULL, ?, ?)",
            ("run-v5-001", json.dumps(rec), now, ws),
        )
        conn.commit()

    trace_index._initialized_dbs.clear()
    trace_index.close_cached_connections()

    listed = trace_explorer.list_runs(ws)
    assert listed["total"] == 1
    assert listed["runs"][0]["run_id"] == "run-v5-001"

    with sqlite3.connect(str(db_path)) as conn:
        conn.row_factory = sqlite3.Row
        ver = conn.execute("SELECT value FROM index_meta WHERE key = 'schema_version'").fetchone()
        assert ver is not None and ver["value"] == trace_index.SCHEMA_VERSION
        row = conn.execute("SELECT summary_state_json FROM trace_runs WHERE run_id = 'run-v5-001'").fetchone()
        assert row is not None and isinstance(row["summary_state_json"], str)
        parsed_state = json.loads(row["summary_state_json"])
        assert parsed_state["v"] == 1 and parsed_state["rid"] == "run-v5-001"


def _read_dashboard_version(db_path: Path) -> int:
    with sqlite3.connect(str(db_path)) as conn:
        row = conn.execute(
            "SELECT value FROM index_meta WHERE key = ?",
            (trace_index._DASHBOARD_VERSION_META_KEY,),
        ).fetchone()
    assert row is not None
    return int(row[0])


def test_dashboard_cache_hit_skips_aggregate_queries_and_returns_defensive_copies(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LOCAL_TRACE_DIR", str(tmp_path))
    trace_index.clear_dashboard_cache()
    ws = "ws-dash-cache-hit"
    ws_dir = tmp_path / ws
    now = datetime.now(UTC)

    trace_index.append_trace_record(
        ws,
        ws_dir,
        {
            "run_id": "run-cache-1",
            "node": "workflow",
            "workspace_id": ws,
            "conversation_id": "conv-1",
            "timestamp": (now - timedelta(hours=2)).isoformat(),
            "handler": "uc02",
            "status": "success",
            "total_latency_ms": 120,
            "intent": {"primary_intent": "faq"},
            "token_usage": {
                "prompt_tokens": 100,
                "completion_tokens": 20,
                "total_tokens": 120,
                "estimated_cost_usd": 0.0002,
            },
        },
    )

    executed_sql: list[str] = []
    real_cached_read = trace_index._cached_read_connection

    class _SpyCursor:
        def __init__(self, inner: sqlite3.Cursor) -> None:
            self._inner = inner

        @property
        def row_factory(self) -> Any:
            return self._inner.row_factory

        @row_factory.setter
        def row_factory(self, value: Any) -> None:
            self._inner.row_factory = value

        def execute(self, sql: str, params: Any = ()) -> Any:
            executed_sql.append(sql)
            return self._inner.execute(sql, params)

    class _SpyConn:
        def __init__(self, inner: sqlite3.Connection) -> None:
            self._inner = inner

        def cursor(self) -> _SpyCursor:
            return _SpyCursor(self._inner.cursor())

        def close(self) -> None:
            self._inner.close()

    @contextmanager
    def _spy_cached_read(w: str, d: Path) -> Generator[Any, None, None]:
        with real_cached_read(w, d) as conn:
            yield _SpyConn(conn) if conn is not None else None

    since = (now - timedelta(days=14)).isoformat()
    with monkeypatch.context() as mp:
        mp.setattr(trace_index, "_cached_read_connection", _spy_cached_read)
        first = trace_index.query_dashboard_aggregates(ws, ws_dir, days=14, since=since)
        first_trace_run_queries = [s for s in executed_sql if "trace_runs" in s]
        assert len(first_trace_run_queries) == 11

        executed_sql.clear()
        second = trace_index.query_dashboard_aggregates(ws, ws_dir, days=14, since=since)
        second_trace_run_queries = [s for s in executed_sql if "trace_runs" in s]
        assert second_trace_run_queries == []
        assert len(executed_sql) == 1
        assert "index_meta" in executed_sql[0]

    assert second == first

    # Mutate every mutable container in the returned payload and verify cache isolation.
    second["totals"]["runs"] = 999
    second["by_status"]["tampered"] = 1
    second["by_flag"]["tampered"] = 1
    second["by_handler"]["tampered"] = 1
    second["by_use_case"]["tampered"] = 1
    second["by_intent"]["tampered"] = 1
    second["by_channel"]["tampered"] = 1
    second["uc08_verdicts"]["tampered"] = 1
    second["staff_reviews"]["tampered"] = 1
    second["series"][0]["runs"] = 999

    third = trace_index.query_dashboard_aggregates(ws, ws_dir, days=14, since=since)
    assert third == first
    assert third["totals"]["runs"] == 1
    assert "tampered" not in third["by_status"]
    assert third["series"][0]["runs"] != 999


def test_dashboard_cache_invalidates_on_writes_inplace_updates_prune_import_and_schema_rebuild(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LOCAL_TRACE_DIR", str(tmp_path))
    trace_index.clear_dashboard_cache()
    ws = "ws-dash-invalidations"
    ws_dir = tmp_path / ws
    ws_dir.mkdir(parents=True)
    now = datetime.now(UTC)

    # 1. Legacy JSONL import bumps dashboard_version
    legacy_rec = {
        "run_id": "run-legacy",
        "node": "workflow",
        "workspace_id": ws,
        "conversation_id": "conv-legacy",
        "timestamp": (now - timedelta(hours=5)).isoformat(),
        "handler": "uc03",
        "status": "pending_review",
        "total_latency_ms": 200,
        "review": {"status": "pending", "review_id": "rv-1"},
    }
    (ws_dir / trace_index.TRACE_FILE).write_text(json.dumps(legacy_rec) + "\n", encoding="utf-8")

    since = (now - timedelta(days=14)).isoformat()
    dash_v1 = trace_index.query_dashboard_aggregates(ws, ws_dir, days=14, since=since)
    db_path = ws_dir / trace_index.INDEX_FILE
    ver_after_import = _read_dashboard_version(db_path)
    assert ver_after_import >= 2  # _init_schema + _import_legacy_jsonl_in_tx
    assert dash_v1["totals"]["runs"] == 1
    assert dash_v1["totals"]["pending_reviews"] == 1
    assert dash_v1["staff_reviews"] == {"pending": 1}

    # 2. In-place run update (staff review decision on existing run_id) invalidates cache
    trace_index.append_trace_record(
        ws,
        ws_dir,
        {
            "run_id": "run-legacy",
            "node": "review_decision",
            "workspace_id": ws,
            "conversation_id": "conv-legacy",
            "timestamp": (now - timedelta(hours=4)).isoformat(),
            "review": {"status": "approved", "review_id": "rv-1", "reason": "OK"},
            "final_response": "Đã duyệt.",
        },
    )
    ver_after_review = _read_dashboard_version(db_path)
    assert ver_after_review > ver_after_import

    dash_v2 = trace_index.query_dashboard_aggregates(ws, ws_dir, days=14, since=since)
    assert dash_v2["totals"]["runs"] == 1
    assert dash_v2["staff_reviews"] == {"approved": 1}

    # 3. New run insert invalidates cache
    trace_index.append_trace_record(
        ws,
        ws_dir,
        {
            "run_id": "run-new-2",
            "node": "workflow",
            "workspace_id": ws,
            "conversation_id": "conv-2",
            "timestamp": (now - timedelta(hours=1)).isoformat(),
            "handler": "uc02",
            "status": "error",
            "total_latency_ms": 300,
        },
    )
    ver_after_insert = _read_dashboard_version(db_path)
    assert ver_after_insert > ver_after_review

    dash_v3 = trace_index.query_dashboard_aggregates(ws, ws_dir, days=14, since=since)
    assert dash_v3["totals"]["runs"] == 2
    assert dash_v3["totals"]["errors"] == 1

    # 4. Retention prune invalidates cache
    pruned = trace_index.prune_workspace_traces(ws, ws_dir, max_age_days=30, max_runs=1)
    assert pruned["deleted_runs"] == 1
    ver_after_prune = _read_dashboard_version(db_path)
    assert ver_after_prune > ver_after_insert

    dash_v4 = trace_index.query_dashboard_aggregates(ws, ws_dir, days=14, since=since)
    assert dash_v4["totals"]["runs"] == 1
    assert dash_v4["totals"]["errors"] == 1

    # 5. Schema rebuild (_init_schema) increments dashboard_version
    with sqlite3.connect(str(db_path)) as conn:
        conn.row_factory = sqlite3.Row
        trace_index._init_schema(conn)
    ver_after_init = _read_dashboard_version(db_path)
    assert ver_after_init > ver_after_prune


def test_dashboard_cache_invalidates_on_since_boundary_utc_rollover_and_inode_change(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LOCAL_TRACE_DIR", str(tmp_path))
    trace_index.clear_dashboard_cache()
    ws = "ws-dash-window"
    ws_dir = tmp_path / ws
    base = datetime(2026, 6, 15, 12, 0, 0, tzinfo=UTC)
    t1 = (base - timedelta(hours=5)).isoformat()
    t2 = (base - timedelta(hours=1)).isoformat()

    trace_index.append_trace_record(
        ws,
        ws_dir,
        {
            "run_id": "run-early",
            "node": "workflow",
            "workspace_id": ws,
            "conversation_id": "conv-1",
            "timestamp": t1,
            "handler": "uc02",
            "status": "success",
            "total_latency_ms": 100,
        },
    )
    trace_index.append_trace_record(
        ws,
        ws_dir,
        {
            "run_id": "run-late",
            "node": "workflow",
            "workspace_id": ws,
            "conversation_id": "conv-2",
            "timestamp": t2,
            "handler": "uc03",
            "status": "success",
            "total_latency_ms": 200,
        },
    )

    class _FakeDateTime:
        current_utc = base

        @classmethod
        def now(cls, tz: Any = None) -> datetime:
            return cls.current_utc

    with monkeypatch.context() as mp:
        mp.setattr(trace_index, "datetime", _FakeDateTime)

        # Warm cache with since before t1 -> both runs included, earliest_ts == t1
        since_before_t1 = (base - timedelta(hours=6)).isoformat()
        dash_both = trace_index.query_dashboard_aggregates(ws, ws_dir, days=7, since=since_before_t1)
        assert dash_both["totals"]["runs"] == 2
        assert dash_both["series"][-1]["date"] == "2026-06-15"

        # Advancing since up to t1 (<= earliest_ts) stays a cache hit with identical totals
        dash_at_t1 = trace_index.query_dashboard_aggregates(ws, ws_dir, days=7, since=t1)
        assert dash_at_t1["totals"]["runs"] == 2

        # Advancing since past t1 (> earliest_ts) invalidates cache and drops run-early
        since_after_t1 = (base - timedelta(hours=4)).isoformat()
        dash_after_t1 = trace_index.query_dashboard_aggregates(ws, ws_dir, days=7, since=since_after_t1)
        assert dash_after_t1["totals"]["runs"] == 1
        assert dash_after_t1["by_handler"] == {"uc03": 1}

        # Moving since backward (< cached_since) invalidates cache and re-includes run-early
        dash_back = trace_index.query_dashboard_aggregates(ws, ws_dir, days=7, since=since_before_t1)
        assert dash_back["totals"]["runs"] == 2

        # UTC calendar date rollover invalidates cache and shifts series dates
        _FakeDateTime.current_utc = base + timedelta(days=1)
        dash_next_day = trace_index.query_dashboard_aggregates(ws, ws_dir, days=7, since=since_before_t1)
        assert dash_next_day["series"][-1]["date"] == "2026-06-16"

    # Replacing trace_index.db with a different inode invalidates cache even with matching dashboard_version
    db_path = ws_dir / trace_index.INDEX_FILE
    orig_ver = _read_dashboard_version(db_path)
    replacement_dir = tmp_path / "ws-replacement-src"
    trace_index.append_trace_record(
        ws,
        replacement_dir,
        {
            "run_id": "run-replaced",
            "node": "workflow",
            "workspace_id": ws,
            "conversation_id": "conv-replaced",
            "timestamp": t2,
            "handler": "uc01",
            "status": "degraded",
            "total_latency_ms": 50,
        },
    )
    replacement_db = replacement_dir / trace_index.INDEX_FILE
    with sqlite3.connect(str(replacement_db)) as conn:
        conn.execute(
            "INSERT OR REPLACE INTO index_meta (key, value) VALUES (?, ?)",
            (trace_index._DASHBOARD_VERSION_META_KEY, str(orig_ver)),
        )
        conn.commit()
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    for suffix in ("-wal", "-shm"):
        sidecar = Path(f"{db_path}{suffix}")
        if sidecar.exists():
            sidecar.unlink()
    old_ino = db_path.stat().st_ino
    replacement_db.replace(db_path)
    assert db_path.stat().st_ino != old_ino

    since_replaced = (base - timedelta(hours=6)).isoformat()
    dash_replaced = trace_index.query_dashboard_aggregates(ws, ws_dir, days=7, since=since_replaced)
    assert dash_replaced["totals"]["runs"] == 1
    assert dash_replaced["totals"]["degraded"] == 1
    assert dash_replaced["by_handler"] == {"uc01": 1}


def test_dashboard_cache_enforces_bounded_lru_size(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LOCAL_TRACE_DIR", str(tmp_path))
    trace_index.clear_dashboard_cache()
    ws = "ws-dash-lru"
    ws_dir = tmp_path / ws
    now = datetime.now(UTC)

    trace_index.append_trace_record(
        ws,
        ws_dir,
        {
            "run_id": "run-lru-1",
            "node": "workflow",
            "workspace_id": ws,
            "conversation_id": "conv-lru",
            "timestamp": now.isoformat(),
            "handler": "uc02",
            "status": "success",
            "total_latency_ms": 50,
        },
    )

    since = (now - timedelta(days=1)).isoformat()
    total_keys = trace_index._DASHBOARD_CACHE_MAX_ENTRIES + 12
    for d in range(1, total_keys + 1):
        trace_index.query_dashboard_aggregates(ws, ws_dir, days=d, since=since)

    assert len(trace_index._dashboard_cache) == trace_index._DASHBOARD_CACHE_MAX_ENTRIES
    cached_days = {key[3] for key in trace_index._dashboard_cache}
    assert 1 not in cached_days
    assert total_keys in cached_days


def test_bounded_pool_ephemeral_threads_no_fd_leak_and_lru_caps(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LOCAL_TRACE_DIR", str(tmp_path))
    trace_index.close_cached_connections()
    ws = "ws-ephemeral-pool"
    ws_dir = tmp_path / ws
    now = datetime.now(UTC).isoformat()

    trace_index.append_trace_record(
        ws,
        ws_dir,
        {"run_id": "run-eph-1", "node": "workflow", "workspace_id": ws, "timestamp": now, "status": "success"},
    )
    trace_index.close_cached_connections()

    open_lock = threading.Lock()
    open_conns: set[int] = set()
    orig_connect = trace_index._connect
    orig_close_quietly = trace_index._close_quietly

    def _tracking_connect(db_path: Path) -> sqlite3.Connection:
        conn = orig_connect(db_path)
        with open_lock:
            open_conns.add(id(conn))
        return conn

    def _tracking_close_quietly(conn: sqlite3.Connection) -> None:
        orig_close_quietly(conn)
        with open_lock:
            open_conns.discard(id(conn))

    errors: list[BaseException] = []

    def _worker() -> None:
        try:
            res = trace_index.query_runs(ws, ws_dir, limit=10)
            assert res["total"] == 1
        except BaseException as exc:  # noqa: BLE001 - capture worker thread failure
            errors.append(exc)

    with monkeypatch.context() as mp:
        mp.setattr(trace_index, "_POOL_MAX_IDLE_PER_DB", 3)
        mp.setattr(trace_index, "_POOL_MAX_IDLE_TOTAL", 6)
        mp.setattr(trace_index, "_connect", _tracking_connect)
        mp.setattr(trace_index, "_close_quietly", _tracking_close_quietly)

        threads = [threading.Thread(target=_worker) for _ in range(50)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=15.0)
            assert not t.is_alive()

        assert errors == []
        idle_cnt, active_cnt = trace_index._pool_counts()
        assert active_cnt == 0
        assert 1 <= idle_cnt <= 3
        with open_lock:
            assert len(open_conns) == idle_cnt
            assert len(open_conns) <= 3

        # Verify global LRU cap across multiple workspace databases.
        for i in range(10):
            multi_ws = f"ws-multi-{i}"
            multi_dir = tmp_path / multi_ws
            trace_index.append_trace_record(
                multi_ws,
                multi_dir,
                {
                    "run_id": f"run-m-{i}",
                    "node": "workflow",
                    "workspace_id": multi_ws,
                    "timestamp": now,
                    "status": "success",
                },
            )

        idle_cnt, active_cnt = trace_index._pool_counts()
        assert active_cnt == 0
        assert idle_cnt <= 6
        with open_lock:
            assert len(open_conns) == idle_cnt
            assert len(open_conns) <= 6


def test_writer_shutdown_timeout_closes_only_idle_and_defers_active_handle(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from observability.trace_writer import ManagedTraceWriter

    monkeypatch.setenv("LOCAL_TRACE_DIR", str(tmp_path))
    trace_index.close_cached_connections()
    ws = "ws-shutdown-safe"
    ws_dir = tmp_path / ws
    now = datetime.now(UTC).isoformat()

    # Seed DB and leave 1 idle connection in the pool.
    trace_index.append_trace_record(
        ws,
        ws_dir,
        {"run_id": "run-seed", "node": "workflow", "workspace_id": ws, "timestamp": now, "status": "success"},
    )
    db_path = ws_dir / trace_index.INDEX_FILE

    # Also open a second DB so there is definitely an idle pooled handle when the slow worker runs.
    ws_other = "ws-shutdown-idle"
    ws_other_dir = tmp_path / ws_other
    trace_index.append_trace_record(
        ws_other,
        ws_other_dir,
        {"run_id": "run-idle", "node": "workflow", "workspace_id": ws_other, "timestamp": now, "status": "success"},
    )

    entered = threading.Event()
    release = threading.Event()
    worker_done = threading.Event()
    worker_errors: list[BaseException] = []
    worker_conn_holder: list[sqlite3.Connection] = []

    def _slow_write() -> None:
        try:
            with trace_index._cached_connection(db_path) as (conn, _):
                worker_conn_holder.append(conn)
                entered.set()
                assert release.wait(timeout=10.0)
                # Must still be usable on the owning thread even after shutdown() timed out.
                row = conn.execute("SELECT COUNT(*) FROM trace_runs").fetchone()
                assert row is not None and int(row[0]) == 1
        except BaseException as exc:  # noqa: BLE001 - capture worker thread failure for main thread assertion
            worker_errors.append(exc)
        finally:
            worker_done.set()

    writer = ManagedTraceWriter(max_workers=1, thread_name_prefix="test-slow-shutdown")
    writer.set_sync_mode(False)
    assert writer.submit(_slow_write) is True
    assert entered.wait(timeout=5.0)

    # Shutdown times out while _slow_write holds its checked-out connection.
    drained = writer.shutdown(timeout=0.05)
    assert drained is False

    # Idle handles were closed immediately; the active handle remains checked out (not closed cross-thread).
    idle_during, active_during = trace_index._pool_counts()
    assert idle_during == 0
    assert active_during == 1

    # Release the slow worker; it should finish without ProgrammingError and close its handle on check-in.
    release.set()
    assert worker_done.wait(timeout=5.0)
    assert worker_errors == []

    idle_after, active_after = trace_index._pool_counts()
    assert idle_after == 0
    assert active_after == 0
    assert len(worker_conn_holder) == 1
    with pytest.raises(sqlite3.ProgrammingError):
        worker_conn_holder[0].execute("SELECT 1")


def test_concurrent_writes_with_dashboard_and_query_runs_read_snapshots(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LOCAL_TRACE_DIR", str(tmp_path))
    trace_index.clear_dashboard_cache()
    trace_index.close_cached_connections()
    ws = "ws-concurrent-snapshots"
    ws_dir = tmp_path / ws
    base_ts = datetime.now(UTC)
    since = (base_ts - timedelta(days=6)).isoformat()

    # Seed initial run so DB exists before concurrent stress starts.
    trace_index.append_trace_record(
        ws,
        ws_dir,
        {
            "run_id": "run-init",
            "node": "workflow",
            "workspace_id": ws,
            "conversation_id": "conv-init",
            "timestamp": base_ts.isoformat(),
            "handler": "uc02",
            "status": "success",
            "total_latency_ms": 100,
        },
    )

    stop_event = threading.Event()
    errors: list[BaseException] = []
    statuses = ("success", "error", "degraded")
    handlers = ("uc01", "uc02", "uc03")

    def _writer_loop() -> None:
        try:
            for i in range(60):
                trace_index.append_trace_record(
                    ws,
                    ws_dir,
                    {
                        "run_id": f"run-stress-{i:03d}",
                        "node": "workflow",
                        "workspace_id": ws,
                        "conversation_id": f"conv-{i % 10}",
                        "timestamp": (base_ts - timedelta(seconds=i)).isoformat(),
                        "handler": handlers[i % len(handlers)],
                        "status": statuses[i % len(statuses)],
                        "total_latency_ms": 50 + (i * 10),
                        "token_usage": {
                            "prompt_tokens": 10,
                            "completion_tokens": 5,
                            "total_tokens": 15,
                            "estimated_cost_usd": 0.001,
                        },
                    },
                )
        except BaseException as exc:  # noqa: BLE001 - capture worker thread failure
            errors.append(exc)
        finally:
            stop_event.set()

    def _dashboard_reader() -> None:
        try:
            iteration = 0
            while not stop_event.is_set() or iteration < 10:
                # Alternate clearing cache to stress both snapshot cache-miss and fast-path cache-hit.
                if iteration % 2 == 0:
                    trace_index.clear_dashboard_cache()
                agg = trace_index.query_dashboard_aggregates(ws, ws_dir, days=7, since=since)
                total_runs = agg["totals"]["runs"]
                assert total_runs >= 1
                assert sum(agg["by_status"].values()) == total_runs
                assert sum(agg["by_handler"].values()) == total_runs
                assert sum(agg["by_channel"].values()) == total_runs
                assert sum(day["runs"] for day in agg["series"]) == total_runs
                assert agg["totals"]["p95_latency_ms"] is not None
                iteration += 1
        except BaseException as exc:  # noqa: BLE001 - capture worker thread failure
            errors.append(exc)

    def _runs_reader() -> None:
        try:
            iteration = 0
            while not stop_event.is_set() or iteration < 10:
                res = trace_index.query_runs(ws, ws_dir, limit=200)
                assert res["total"] == len(res["runs"])
                assert res["total"] >= 1
                iteration += 1
        except BaseException as exc:  # noqa: BLE001 - capture worker thread failure
            errors.append(exc)

    writer_t = threading.Thread(target=_writer_loop)
    dash_t = threading.Thread(target=_dashboard_reader)
    runs_t = threading.Thread(target=_runs_reader)
    for t in (writer_t, dash_t, runs_t):
        t.start()
    for t in (writer_t, dash_t, runs_t):
        t.join(timeout=30.0)
        assert not t.is_alive()

    assert errors == []

    # Final dashboard query matches total 61 runs and no pooled connection retains an open transaction.
    final_agg = trace_index.query_dashboard_aggregates(ws, ws_dir, days=7, since=since)
    assert final_agg["totals"]["runs"] == 61
    assert sum(final_agg["by_status"].values()) == 61
    with trace_index._pool_lock:
        for pooled in trace_index._idle_lru.values():
            assert pooled.conn.in_transaction is False


def test_incremental_fold_null_intent_classification_matches_trace_explorer(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LOCAL_TRACE_DIR", str(tmp_path))
    ws = "ws-null-intent-parity"
    ws_dir = tmp_path / ws
    now = datetime.now(UTC).isoformat()

    # First callback has no intent_classification key; second callback has intent_classification=None.
    cb1 = {
        "run_id": "run-null-ic-1",
        "node": "callback",
        "workspace_id": ws,
        "conversation_id": "conv-ic-1",
        "timestamp": now,
        "input_message": "xin chào",
        "tool_calls": [{"name": "search_kb", "status": "ok"}],
    }
    cb2 = {
        "run_id": "run-null-ic-1",
        "node": "callback",
        "workspace_id": ws,
        "conversation_id": "conv-ic-1",
        "timestamp": now,
        "intent_classification": None,
        "total_latency_ms": 85,
    }
    trace_index.append_trace_record(ws, ws_dir, cb1)
    trace_index.append_trace_record(ws, ws_dir, cb2)

    indexed = trace_index.query_runs(ws, ws_dir)
    assert indexed["total"] == 1
    indexed_run = indexed["runs"][0]
    assert "missing_intent" not in indexed_run["flags"]

    # Compare directly against trace_explorer's in-memory summary builder for exact parity.
    explorer_summary = trace_explorer.summarize("run-null-ic-1", [cb1, cb2], workspace_id=ws)
    assert "missing_intent" not in explorer_summary["flags"]
    assert indexed_run["flags"] == explorer_summary["flags"]
    assert indexed_run["status"] == explorer_summary["status"]


def test_query_run_records_workspace_isolation_and_corrupt_json_resilience(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LOCAL_TRACE_DIR", str(tmp_path))
    ws = "ws-iso-target"
    ws_dir = tmp_path / ws
    now = datetime.now(UTC).isoformat()

    trace_index.append_trace_record(
        ws,
        ws_dir,
        {
            "run_id": "run-iso-1",
            "node": "workflow",
            "workspace_id": ws,
            "timestamp": now,
            "status": "success",
        },
    )

    db_path = ws_dir / trace_index.INDEX_FILE
    with trace_index._cached_connection(db_path) as (conn, _):
        conn.executemany(
            "INSERT INTO trace_records (run_id, record_json, byte_offset, timestamp, workspace_id) "
            "VALUES (?, ?, NULL, ?, ?)",
            [
                # Legacy NULL workspace_id column with no workspace_id in JSON -> allowed
                ("run-iso-1", json.dumps({"run_id": "run-iso-1", "node": "callback", "seq_tag": "legacy"}), now, None),
                # Explicit other workspace in SQL and JSON -> excluded
                (
                    "run-iso-1",
                    json.dumps({"run_id": "run-iso-1", "workspace_id": "ws-other", "node": "callback"}),
                    now,
                    "ws-other",
                ),
                # NULL workspace_id column but other workspace in JSON -> excluded by defence-in-depth
                (
                    "run-iso-1",
                    json.dumps({"run_id": "run-iso-1", "workspace_id": "ws-other", "node": "callback"}),
                    now,
                    None,
                ),
                # Corrupt JSON -> skipped without raising JSONDecodeError
                ("run-iso-1", "{corrupt-json", now, ws),
                # Non-dict JSON -> skipped
                ("run-iso-1", '["not", "a", "dict"]', now, ws),
                # Run with ONLY corrupt and cross-workspace rows -> returns None
                ("run-corrupt-only", "{broken", now, ws),
                (
                    "run-corrupt-only",
                    json.dumps({"run_id": "run-corrupt-only", "workspace_id": "ws-other"}),
                    now,
                    "ws-other",
                ),
            ],
        )

    records = trace_index.query_run_records(ws, ws_dir, "run-iso-1")
    assert records is not None
    assert len(records) == 2
    assert records[0]["workspace_id"] == ws
    assert records[1]["seq_tag"] == "legacy"

    assert trace_index.query_run_records(ws, ws_dir, "run-corrupt-only") is None


def test_trace_index_validates_and_recovers_corrupted_langfuse_trace_ids(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from core.config import AgentConfig
    from observability.tracer import run_id_to_langfuse_trace_id

    # Keep trace_index regex-free (no `re` import)
    src = Path(trace_index.__file__).read_text(encoding="utf-8")
    tree = ast.parse(src)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            assert all(alias.name != "re" for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            assert node.module != "re"

    monkeypatch.setenv("LOCAL_TRACE_DIR", str(tmp_path))
    cfg = AgentConfig(
        langfuse_enabled=True,
        langfuse_host="https://langfuse.example.com",
        langfuse_project_id="proj_123",
    )
    monkeypatch.setattr(trace_explorer, "_load_langfuse_config", lambda ws=None: cfg)

    ws = "ws-lf-recovery"
    ws_dir = tmp_path / ws
    now = datetime.now(UTC).isoformat()

    # 1. Unit test _fold_record_into_state & _state_to_run_row_params with invalid cached state
    state = trace_index._new_run_summary_state("run-fold-1", 1)
    state["lf"] = "a1b2[TÀI KHOẢN]0123456789abcdef0"  # simulate legacy corrupted cached state
    trace_index._fold_record_into_state(
        state,
        {
            "run_id": "run-fold-1",
            "node": "callback",
            "timestamp": now,
            "langfuse_trace_id": "a1b2[SĐT]0123456789abcdef0123456",
        },
    )
    assert state["lf"] is None
    fallback_row = trace_index._state_to_run_row_params(state)
    assert fallback_row[1] == run_id_to_langfuse_trace_id("run-fold-1")

    valid_tid = "f9704151234567890abcdef012345678"  # pragma: allowlist secret
    trace_index._fold_record_into_state(
        state,
        {
            "run_id": "run-fold-1",
            "node": "workflow",
            "timestamp": now,
            "langfuse_trace_id": f"  {valid_tid}  ",
        },
    )
    assert state["lf"] == valid_tid
    valid_row = trace_index._state_to_run_row_params(state)
    assert valid_row[1] == valid_tid

    # 2. Indexing records with corrupted langfuse_trace_id recovers deterministic ID + non-null URL
    corrupted_run_id = "run-idx-corrupt-1"
    expected_corrupt_tid = run_id_to_langfuse_trace_id(corrupted_run_id)
    trace_index.append_trace_record(
        ws,
        ws_dir,
        {
            "run_id": corrupted_run_id,
            "node": "workflow",
            "workspace_id": ws,
            "conversation_id": "conv-1",
            "timestamp": now,
            "status": "success",
            "langfuse_trace_id": "a1b2[TÀI KHOẢN]0123456789abcdef0",
        },
    )

    # 3. Pre-existing SQLite row with a corrupted langfuse_trace_id recovers on read in query_runs
    legacy_run_id = "run-idx-legacy-2"
    expected_legacy_tid = run_id_to_langfuse_trace_id(legacy_run_id)
    trace_index.append_trace_record(
        ws,
        ws_dir,
        {
            "run_id": legacy_run_id,
            "node": "workflow",
            "workspace_id": ws,
            "conversation_id": "conv-2",
            "timestamp": now,
            "status": "success",
        },
    )
    db_path = ws_dir / trace_index.INDEX_FILE
    with trace_index._cached_connection(db_path) as (conn, _):
        conn.execute(
            "UPDATE trace_runs SET langfuse_trace_id = ? WHERE run_id = ?",
            ("a1b2[TÀI KHOẢN]0123456789abcdef0", legacy_run_id),
        )

    listed = trace_index.query_runs(ws, ws_dir, limit=20)
    by_run_id = {r["run_id"]: r for r in listed["runs"]}

    assert by_run_id[corrupted_run_id]["langfuse_trace_id"] == expected_corrupt_tid
    assert by_run_id[corrupted_run_id]["langfuse_url"] == (
        f"https://langfuse.example.com/project/proj_123/traces/{expected_corrupt_tid}"
    )
    assert by_run_id[legacy_run_id]["langfuse_trace_id"] == expected_legacy_tid
    assert by_run_id[legacy_run_id]["langfuse_url"] == (
        f"https://langfuse.example.com/project/proj_123/traces/{expected_legacy_tid}"
    )
