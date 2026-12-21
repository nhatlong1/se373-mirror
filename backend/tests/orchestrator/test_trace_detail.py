"""Portal > Tiến trình: the trace shows each step the agent took (per-node input/output, branch decisions,
staff-review trigger, RAG query and scores, tool retries / latency) and flags runs worth a look."""

from __future__ import annotations

from orch_fakes import FakeUC03, build, complaint, intent
from test_workflow_trace import RagKB

from agents.orchestrator import FaqAnswerer
from agents.orchestrator.trace_steps import step_summary
from observability.tracer import HelpdeskTraceCallbackHandler
from services import trace_explorer
from tools.api_client import ApiResponse
from tools.result import ToolResult


def _node(trace: dict, name: str) -> dict:
    return next(n for n in trace["nodes"] if n["node"] == name)


# ---------------------------------------------------------------- từng bước: input / output
def test_each_node_has_an_input_output_summary():
    orch, _, _ = build(intent(["order_status"], {"order_id": "MM10131", "phone": "0393826437"}))
    orch.handle("Đơn MM10131 sđt 0393826437 tới đâu rồi", "d1")
    (t,) = orch.traces
    classify = _node(t, "classify")["summary"]
    assert classify["input"]["message"].startswith("Đơn MM10131")
    assert classify["output"]["primary_intent"] == "order_status"
    assert classify["output"]["route"] == "lookup"
    uc03 = _node(t, "uc03")["summary"]["output"]
    assert uc03["tool_calls"] == 1 and uc03["draft"] == "Dạ đơn MM10131 đang giao ạ."
    assert _node(t, "check_review")["summary"]["output"] == {"needs_staff_review": False}
    assert _node(t, "deliver")["summary"]["output"]["reply"] == "Dạ đơn MM10131 đang giao ạ."


def test_routing_explains_each_branch():
    orch, _, _ = build(intent(["order_status"], {"order_id": "MM10131", "phone": "0393826437"}))
    orch.handle("Đơn MM10131 sđt 0393826437 tới đâu rồi", "d2")
    (t,) = orch.traces
    assert [(r["after"], r["route"]) for r in t["routing"]] == [("classify", "uc03"), ("check_review", "deliver")]
    assert "order_status" in t["routing"][0]["reason"] and "tra cứu hệ thống" in t["routing"][0]["reason"]


def test_staff_review_trigger_is_explained():
    orch, _, _ = build(complaint(), uc03=FakeUC03(reply="Dạ em đã ghi nhận ạ."))
    orch.handle("Hoa bị dập hết, sđt 0393826437", "d3")
    t = orch.traces[-1]
    check = _node(t, "check_review")["summary"]["output"]
    assert check["needs_staff_review"] is True and check["reason"]
    last = t["routing"][-1]
    assert last["after"] == "check_review" and last["route"] == "open_review"
    assert last["reason"].startswith("Cần nhân viên duyệt: ")
    assert _node(t, "open_review")["summary"]["output"]["review_id"]


def test_uc02_trace_has_query_and_node_summary():
    class QueryKB(RagKB):
        def answer(self, question, history):
            return {**super().answer(question, history), "query": "cửa hàng chính ở đâu"}

    orch, _, _ = build(intent(["faq"]), faq=FaqAnswerer(factory=QueryKB))
    orch.handle("Cửa hàng chính ở đâu?", "d4")
    (t,) = orch.traces
    assert t["retrieval"]["query"] == "cửa hàng chính ở đâu"
    out = _node(t, "uc02")["summary"]["output"]
    assert out["query"] == "cửa hàng chính ở đâu" and out["chunks"] == 1 and out["citations"] == 1
    assert out["no_info"] is False


def test_step_summary_never_breaks_on_empty_state():
    for node in ("load_context", "classify", "uc02", "uc03", "uc08_review", "check_review", "deliver", "x"):
        assert isinstance(step_summary(node, {}, None), dict)


def test_uc08_summary_shows_verdict_and_revision():
    review = {
        "final_verdict": "approve",
        "final_reply": "Dạ bản đã sửa ạ.",
        "rounds_used": 1,
        "rounds": [{"draft": "bản nháp", "review": {"findings": [{"rule": "brand_voice"}]}}],
    }
    s = step_summary(
        "uc08_review", {"draft": "bản nháp"}, {"draft": "Dạ bản đã sửa ạ.", "details": {"uc08_review": review}}
    )
    assert s["input"] == {"draft": "bản nháp"}
    assert s["output"]["verdict"] == "approve" and s["output"]["findings"] == 1 and s["output"]["revised"] is True


# ---------------------------------------------------------------- tool: retry + latency
class _Api:
    def __init__(self, resp):
        self.resp = resp

    def post(self, path, body, *, idempotent):
        return self.resp


def test_tool_result_shows_attempts_only_when_retried():
    from business_api.contract import Endpoint, GetOrderIn
    from tools.service import ToolService

    svc = ToolService.__new__(ToolService)  # only the API-call bookkeeping is exercised here
    args = GetOrderIn(order_code="MM10131", phone="0393826437")
    for attempts, expected in ((3, 3), (1, None)):
        svc.workspace = type("W", (), {"api": _Api(ApiResponse(ok=True, data={}, attempts=attempts))})()
        svc._api_attempts = 0
        svc._call(Endpoint.GET_ORDER, args)
        assert svc._with_attempts(ToolResult(status="ok", message="m")).attempts == expected
    assert "attempts" not in ToolResult(status="ok", message="m").dump()  # the LLM sees no new field normally


def test_confirmed_write_records_real_latency():
    tracer = HelpdeskTraceCallbackHandler(workspace_id="ws", conversation_id="c", run_id="r")
    tracer.record_tool_call("create_booking", {"slot_id": "s"}, {"status": "done"}, 123.456)
    assert tracer.tool_calls[0]["latency_ms"] == 123.46


# ---------------------------------------------------------------- trace_explorer: cờ cảnh báo + routing
def _records(**wf):
    return [{"run_id": "r1", "node": "workflow", "conversation_id": "c", "timestamp": "2026-12-20T00:00:00", **wf}]


def test_flags_highlight_runs_worth_a_look():
    assert trace_explorer.flags(_records()) == []
    recs = _records(
        review={"status": "pending", "reason": "Khách đang rất bức xúc"},
        uc08_review={"final_verdict": "approve", "final_reply": "B", "rounds": [{"draft": "A"}]},
        retrieval={"no_info": True, "attempts": 2},
        tool_calls=[{"tool_name": "get_order", "status": "success", "output": {"status": "not_found", "attempts": 2}}],
    )
    assert trace_explorer.flags(recs) == ["staff_review", "uc08_revised", "no_info", "tool_failed", "retried"]
    blocked = _records(uc08_review={"final_verdict": "block", "final_reply": "x", "rounds": [{"draft": "y"}]})
    assert trace_explorer.flags(blocked) == ["uc08_blocked"]


def test_run_detail_returns_routing_and_flags(tmp_path, monkeypatch):
    monkeypatch.setattr(
        trace_explorer,
        "load_records",
        lambda ws: _records(routing=[{"after": "classify", "route": "uc02", "reason": "hỏi đáp"}]),
    )
    detail = trace_explorer.run_detail("ws", "r1")
    assert detail["routing"] == [{"after": "classify", "route": "uc02", "reason": "hỏi đáp"}]
    assert detail["summary"]["flags"] == []
