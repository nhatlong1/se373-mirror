"""Tests for unified trace schema contract, read aggregation, and structured ID masking."""

from __future__ import annotations

import ast
import json
from pathlib import Path

from agents.orchestrator.graph import workflow_trace
from observability.status import TraceStatus
from observability.storage import get_workspace_traces, save_run_trace
from observability.trace_writer import sync_trace_writes
from observability.tracer import HelpdeskTraceCallbackHandler
from security.constants import REDACTED_CARD, REDACTED_CCCD, REDACTED_PHONE
from services import trace_explorer


def test_workflow_trace_emits_explicit_status_and_error_for_all_states():
    # 1. Healthy run -> success, error=None
    ok = workflow_trace(
        "ws-1",
        "s-1",
        "run-ok",
        "Đơn hàng tới đâu rồi?",
        {"handler": "uc03", "intent": {"primary_intent": "order_status"}},
        paused=False,
        reply="Đơn đang giao ạ.",
        latency_ms=120,
        nodes=[{"node": "classify", "status": "success", "latency_ms": 50}],
    )
    assert ok["status"] == TraceStatus.SUCCESS.value
    assert ok["error"] is None

    # 2. Paused for staff review -> pending_review
    pending = workflow_trace(
        "ws-1",
        "s-1",
        "run-pending",
        "Tôi muốn khiếu nại",
        {"handler": "uc03", "intent": {"primary_intent": "complaint"}, "review_id": "rv-123"},
        paused=True,
        reply="Đang chuyển nhân viên duyệt.",
        latency_ms=150,
    )
    assert pending["status"] == TraceStatus.PENDING_REVIEW.value
    assert pending["error"] is None

    # 3. Missing intent -> degraded
    degraded = workflow_trace(
        "ws-1",
        "s-1",
        "run-degraded",
        "...",
        {"handler": "uc01", "intent": {}},
        paused=False,
        reply="Mình chưa hiểu yêu cầu.",
        latency_ms=80,
        nodes=[{"node": "classify", "status": "success", "latency_ms": 40}],
    )
    assert degraded["status"] == TraceStatus.DEGRADED.value
    assert degraded["error"] is None

    # 4. Ungrounded facts -> flagged
    flagged = workflow_trace(
        "ws-1",
        "s-1",
        "run-flagged",
        "Giá bao nhiêu?",
        {
            "handler": "uc03",
            "intent": {"primary_intent": "pricing"},
            "details": {"ungrounded_facts": ["500k"]},
        },
        paused=False,
        reply="Giá 500k ạ.",
        latency_ms=200,
    )
    assert flagged["status"] == TraceStatus.FLAGGED.value
    assert flagged["error"] is None

    # 5. Retrieval llm_error -> error with explicit error message
    err = workflow_trace(
        "ws-1",
        "s-1",
        "run-err",
        "Chính sách đổi trả?",
        {
            "handler": "uc02",
            "intent": {"primary_intent": "faq"},
            "details": {"rag": {"query": "đổi trả", "no_info": True, "reason": "llm_error"}},
        },
        paused=False,
        reply="Chưa có thông tin.",
        latency_ms=300,
    )
    assert err["status"] == TraceStatus.ERROR.value
    assert err["error"] == "retrieval:llm_error"


def test_tracer_no_llm_call_records_zero_tokens_and_no_fabricated_intent(tmp_path):
    with sync_trace_writes():
        tracer = HelpdeskTraceCallbackHandler(
            workspace_id="ws-1",
            conversation_id="conv-1",
            run_id="run-zero",
            base_dir=str(tmp_path),
            async_save=False,
        )
        record = tracer._finalize_and_save(status=TraceStatus.SUCCESS.value)

    assert record["intent_classification"] is None
    assert record["token_usage"]["prompt_tokens"] == 0
    assert record["token_usage"]["completion_tokens"] == 0
    assert record["token_usage"]["total_tokens"] == 0
    assert record["token_usage"]["estimated_cost_usd"] is None
    assert record["token_usage"]["token_usage_available"] is False


def test_trace_explorer_deduplicates_paired_v1_and_v2_tokens(tmp_path, monkeypatch):
    ws = "ws-dedup"
    ws_dir = tmp_path / ws
    ws_dir.mkdir(parents=True)
    records = [
        # Paired run where workflow_v2 wraps uc03 (overlapping tokens)
        {
            "run_id": "run-paired-1",
            "workspace_id": ws,
            "conversation_id": "c1",
            "timestamp": "2099-01-01T00:00:00+00:00",
            "status": "success",
            "token_usage": {
                "prompt_tokens": 5900,
                "completion_tokens": 300,
                "total_tokens": 6200,
                "estimated_cost_usd": 0.0010,
            },
        },
        {
            "run_id": "run-paired-1",
            "node": "workflow",
            "workspace_id": ws,
            "conversation_id": "c1",
            "timestamp": "2099-01-01T00:00:01+00:00",
            "handler": "uc03",
            "intent": {"primary_intent": "order_status"},
            "token_usage": {
                "prompt_tokens": 6700,
                "completion_tokens": 500,
                "total_tokens": 7200,
                "estimated_cost_usd": 0.0013,
                "llm_calls": 2,
            },
        },
        # Paired run where workflow_v2 logged 0 tokens and uc03 logged actual tokens
        {
            "run_id": "run-paired-2",
            "workspace_id": ws,
            "conversation_id": "c2",
            "timestamp": "2099-01-01T01:00:00+00:00",
            "status": "success",
            "token_usage": {
                "prompt_tokens": 400,
                "completion_tokens": 50,
                "total_tokens": 450,
                "estimated_cost_usd": 0.0001,
            },
        },
        {
            "run_id": "run-paired-2",
            "node": "workflow",
            "workspace_id": ws,
            "conversation_id": "c2",
            "timestamp": "2099-01-01T01:00:01+00:00",
            "handler": "uc03",
            "intent": {"primary_intent": "order_status"},
            "token_usage": {
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "total_tokens": 0,
                "estimated_cost_usd": 0.0,
                "llm_calls": 0,
            },
        },
    ]
    (ws_dir / "trace.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("LOCAL_TRACE_DIR", str(tmp_path))

    s1 = trace_explorer.summarize("run-paired-1", records[:2])
    assert s1["total_tokens"] == 7200
    assert s1["estimated_cost_usd"] == 0.0013

    s2 = trace_explorer.summarize("run-paired-2", records[2:])
    assert s2["total_tokens"] == 450
    assert s2["estimated_cost_usd"] == 0.0001

    dash = trace_explorer.dashboard(ws, 90, [])
    assert dash["totals"]["total_tokens"] == 7650
    assert dash["totals"]["estimated_cost_usd"] == 0.0014


def test_trace_explorer_surfaces_all_audited_failures_on_historical_traces(monkeypatch):
    monkeypatch.delenv("LOCAL_TRACE_DIR", raising=False)
    dash_mm = trace_explorer.dashboard("moc-mien-florist", 3650, [])
    dash_iv = trace_explorer.dashboard("iron-viet-fitness", 3650, [])

    assert dash_mm["totals"]["runs"] + dash_iv["totals"]["runs"] == 201
    assert dash_mm["totals"]["errors"] > 0
    assert dash_mm["totals"]["degraded"] > 0
    assert dash_mm["totals"]["flagged"] > 0
    assert dash_mm["by_flag"]["flagged"] == 13
    assert dash_mm["by_flag"]["llm_error"] == 8
    assert dash_mm["by_flag"]["missing_intent"] == 9
    assert dash_mm["totals"]["api_unavailable_tool_calls"] == 19
    assert dash_mm["by_flag"]["money_guard"] == 5


def test_save_run_trace_preserves_structured_ids_and_masks_customer_pii(tmp_path):
    trace_data = {
        "run_id": "run-123456789012",
        "workspace_id": "moc-mien-florist",
        "conversation_id": "conv-20261220123456",
        "review": {
            "review_id": "rv-20261220123456",
            "status": "pending",
        },
        "intent": {
            "primary_intent": "order_status",
            "entities": {
                "order_id": "MM10131",
                "order_code": "MM-20261220-001",
                "booking_id": "BK-202612201234",
                "phone": "0393826437",
            },
        },
        "input_message": "Đơn MM10131 sđt 0393826437 cccd 079206001234 thẻ 9704151234567890",
        "bank_account": "9704151234567890",
    }

    save_run_trace("moc-mien-florist", trace_data, base_dir=str(tmp_path))
    traces = get_workspace_traces("moc-mien-florist", "moc-mien-florist", base_dir=str(tmp_path))
    assert len(traces) == 1
    saved = traces[0]

    # Structured IDs remain 100% intact
    assert saved["run_id"] == "run-123456789012"
    assert saved["workspace_id"] == "moc-mien-florist"
    assert saved["conversation_id"] == "conv-20261220123456"
    assert saved["review"]["review_id"] == "rv-20261220123456"
    assert saved["intent"]["entities"]["order_id"] == "MM10131"
    assert saved["intent"]["entities"]["order_code"] == "MM-20261220-001"
    assert saved["intent"]["entities"]["booking_id"] == "BK-202612201234"

    # Customer PII is still redacted
    assert saved["intent"]["entities"]["phone"] == REDACTED_PHONE
    assert saved["bank_account"] == REDACTED_CARD
    assert "0393826437" not in saved["input_message"]
    assert "079206001234" not in saved["input_message"]
    assert "9704151234567890" not in saved["input_message"]
    assert REDACTED_PHONE in saved["input_message"]
    assert REDACTED_CCCD in saved["input_message"]
    assert REDACTED_CARD in saved["input_message"]


def test_trace_explorer_module_uses_no_regular_expressions():
    src = Path(trace_explorer.__file__).read_text(encoding="utf-8")
    tree = ast.parse(src)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            assert all(alias.name != "re" for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            assert node.module != "re"
