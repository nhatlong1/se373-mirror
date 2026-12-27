"""Main workflow trace (brief §4.4: one trace per message).

Records handling branch, UC-01 result, RAG sources, review status.
"""

from __future__ import annotations

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage
from orch_fakes import WS, FakeClassifier, FakeUC03, build, complaint, intent

from agents.orchestrator import FaqAnswerer, ReviewStatus
from agents.orchestrator.graph import BizCareOrchestrator


class RagKB:
    def __init__(self, workspace_id, kb_namespace, llm):
        pass

    def answer(self, question, history):
        return {
            "reply": "Dạ cửa hàng chính ở 86 Trần Văn Hoài ạ.",
            "citations": [
                {
                    "doc_id": "01-gioi-thieu-moc-mien.md",
                    "title": "Giới thiệu Mộc Miên Florist",
                    "section": "Giới thiệu Mộc Miên Florist > Chi nhánh",
                    "quote": "86 Trần Văn Hoài",
                }
            ],
            "retrieved": [
                {
                    "doc_id": "01-gioi-thieu-moc-mien.md",
                    "section": "Giới thiệu Mộc Miên Florist > Chi nhánh",
                    "chunk_index": 2,
                    "score": 0.03,
                    "dense_score": 0.8012,
                    "sparse_score": 10.5,
                    "text": "...",
                },
            ],
            "no_info": False,
            "reason": None,
            "attempts": 1,
            "flagged": [],
        }


def test_every_turn_writes_one_workflow_trace_with_uc01_result():
    orch, _, _ = build(intent(["order_status"], {"order_id": "MM10131", "phone": "0393826437"}))
    res = orch.handle("Đơn MM10131 sđt 0393826437 tới đâu rồi", "s1")
    (t,) = orch.traces
    assert t["node"] == "workflow" and t["run_id"] == res.run_id and t["workspace_id"] == WS
    assert t["conversation_id"] == "s1" and t["handler"] == "uc03" and t["tool_calls_count"] == 1
    assert t["intent"]["primary_intent"] == "order_status" and t["intent"]["route"] == "lookup"
    assert t["intent"]["entities"]["order_id"] == "MM10131"
    assert t["final_response"] == res.reply and t["review"]["status"] is None
    assert isinstance(t["total_latency_ms"], int)


def test_uc02_trace_has_retrieved_documents_and_citations():
    orch, _, _ = build(intent(["faq"]), faq=FaqAnswerer(factory=RagKB))
    orch.handle("Cửa hàng chính ở đâu?", "s2")
    (t,) = orch.traces
    assert t["handler"] == "uc02"
    r = t["retrieval"]
    assert r["no_info"] is False and r["documents"][0] == {
        "doc_id": "01-gioi-thieu-moc-mien.md",
        "version": None,  # this fake chunk has no version; real chunks carry ChunkMetadata.version
        "title": "Giới thiệu Mộc Miên Florist",
        "section": "Giới thiệu Mộc Miên Florist > Chi nhánh",
        "score": 0.801,
        # #trace-detail: dense cosine and chunk position are shown in Portal > Tiến trình
        "dense_score": 0.801,
        "sparse_score": 10.5,
        "chunk_index": 2,
    }
    assert r["citations"][0]["section"] == "Chi nhánh"  # bỏ tên tài liệu bị lặp ở đầu mục
    # P3-T11: the trace lists the skill each node followed (policy-answer for UC-02)
    assert {"skill": "policy-answer", "node": "uc02"} in t["skills"]


def test_uc02_trace_forwards_agentic_retrieval_fields_and_legacy_omission():
    class AgenticRagKB(RagKB):
        def answer(self, question, history):
            out = super().answer(question, history)
            out.update(
                {
                    "query": "địa chỉ cửa hàng chính",
                    "queries": ["chi nhánh", "địa chỉ cửa hàng chính"],
                    "retrieval_rounds": 2,
                    "reads": [
                        {
                            "doc_id": "01-gioi-thieu-moc-mien.md",
                            "start_chunk": 0,
                            "limit": 1,
                            "returned": 1,
                            "total_chunks": 3,
                            "remaining_quota": 9,
                        }
                    ],
                    "read_chunks_used": 1,
                    "list_documents_calls": 1,
                }
            )
            return out

    orch, _, _ = build(intent(["faq"]), faq=FaqAnswerer(factory=AgenticRagKB))
    orch.handle("Cửa hàng chính ở đâu?", "s2-agentic")
    (t,) = orch.traces
    r = t["retrieval"]
    assert r["queries"] == ["chi nhánh", "địa chỉ cửa hàng chính"]
    assert r["retrieval_rounds"] == 2
    assert r["read_chunks_used"] == 1
    assert r["list_documents_calls"] == 1
    assert r["reads"] == [
        {
            "doc_id": "01-gioi-thieu-moc-mien.md",
            "start_chunk": 0,
            "limit": 1,
            "returned": 1,
            "total_chunks": 3,
            "remaining_quota": 9,
        }
    ]
    uc02_node = next(n for n in t["nodes"] if n["node"] == "uc02")
    assert uc02_node["summary"]["output"]["retrieval_rounds"] == 2
    assert uc02_node["summary"]["output"]["read_chunks_used"] == 1

    # Legacy traces without agentic retrieval keys omit them via _present().
    from agents.orchestrator.graph import workflow_trace

    legacy = workflow_trace(
        WS,
        "s2-legacy",
        "run-legacy",
        "Cửa hàng chính ở đâu?",
        {
            "handler": "uc02",
            "intent": {"primary_intent": "faq"},
            "details": {"rag": {"query": "cửa hàng", "no_info": False, "retrieved": []}},
        },
        paused=False,
        reply="ok",
        latency_ms=10,
    )
    for key in (
        "queries",
        "retrieval_rounds",
        "reads",
        "read_chunks_used",
        "list_documents_calls",
    ):
        assert key not in legacy["retrieval"]


def test_trace_lists_nodes_skills_tokens_and_memory():
    """de_tai_03 §4.4: each node, each skill call, token + cost, and (UC-06) the loaded history."""
    orch, _, _ = build(intent(["order_status"], {"order_id": "MM10131", "phone": "0393826437"}))
    orch.handle("Đơn MM10131 sđt 0393826437 tới đâu rồi", "s5")
    orch.handle("Còn đơn kia thì sao?", "s5")
    first, second = orch.traces
    names = [n["node"] for n in first["nodes"]]
    assert names[:2] == ["load_context", "classify"] and "uc03" in names
    assert names[-1] == "deliver"
    assert all(n["status"] == "success" and n["latency_ms"] >= 0 for n in first["nodes"])
    assert {"skill": "intent-extraction", "node": "classify"} in first["skills"]
    assert {"skill": "order-lookup", "node": "uc03"} in first["skills"]
    assert set(first["token_usage"]) >= {
        "total_tokens",
        "estimated_cost_usd",
        "llm_calls",
    }
    assert first["memory"] == {"history_turns": 0}
    assert second["memory"]["history_turns"] >= 1


def _fake_llm(n_calls: int) -> GenericFakeChatModel:
    usage = {"input_tokens": 100, "output_tokens": 20, "total_tokens": 120}
    return GenericFakeChatModel(
        messages=iter(
            [
                AIMessage(content="ok", usage_metadata=usage, response_metadata={"model_name": "gpt-4o-mini"})
                for _ in range(n_calls)
            ]
        )
    )


class LLMClassifier(FakeClassifier):
    """Calls an LLM like the real classifier does (no explicit callbacks), then returns the scripted intent."""

    def __init__(self, *outs):
        super().__init__(*outs)
        self.llm = _fake_llm(5)

    def classify(self, message, profile, **kw):
        self.llm.invoke(message)
        return super().classify(message, profile, **kw)


class UC03WithOwnTracer(FakeUC03):
    """UC-03 passes its own tracer explicitly: its LLM calls belong to the UC-03 trace line, not the workflow."""

    def __init__(self):
        super().__init__()
        self.llm = _fake_llm(5)
        self.own_calls = 0

    def run(self, message, session_id, run_id=None, intent_hint=None, **kw):
        outer = self

        class Own(BaseCallbackHandler):
            def on_llm_end(self, *a, **k):
                outer.own_calls += 1

        self.llm.invoke(message, config={"callbacks": [Own()]})
        return super().run(message, session_id, run_id, intent_hint, **kw)


def test_workflow_token_usage_counts_nested_llm_calls_once():
    clf = LLMClassifier(intent(["order_status"], {"order_id": "MM10131"}))
    uc03 = UC03WithOwnTracer()
    orch, _, _ = build(uc03=uc03)
    orch.uc01.classifier = clf
    orch.handle("Đơn MM10131 tới đâu rồi", "s7")
    (t,) = orch.traces
    # classify's call is counted here; the UC-03 call went only to UC-03's own tracer (no double count)
    assert t["token_usage"]["llm_calls"] == 1 and t["token_usage"]["total_tokens"] == 120
    assert t["token_usage"]["estimated_cost_usd"] > 0
    assert uc03.own_calls == 1


def test_paused_turn_records_await_review_as_paused():
    orch, _, _ = build(complaint(), uc03=FakeUC03(reply="Dạ em đã ghi nhận ạ."))
    res = orch.handle("Hoa bị dập hết, sđt 0393826437", "s6")
    t = orch.traces[-1]
    assert {"node": "await_review", "status": "paused"}.items() <= next(
        n for n in t["nodes"] if n["node"] == "await_review"
    ).items()
    orch.decide(res.review_id, "approve")
    d = orch.traces[-1]
    assert [n["node"] for n in d["nodes"]][-1] == "deliver"
    assert orch._node_log == {} and orch._inputs == {}


def test_pending_review_and_staff_decision_are_traced():
    orch, _, _ = build(complaint(), uc03=FakeUC03(reply="Dạ em đã ghi nhận ạ."))
    res = orch.handle("Hoa bị dập hết, sđt 0393826437", "s3")
    t = orch.traces[-1]
    assert t["review"]["status"] == ReviewStatus.PENDING.value and t["review"]["review_id"] == res.review_id
    orch.decide(res.review_id, "edit", reply="Dạ shop xin lỗi, nhân viên sẽ gọi lại ạ.")
    d = orch.traces[-1]
    assert d["node"] == "review_decision" and d["run_id"] == res.run_id
    assert d["review"] == {
        "review_id": res.review_id,
        "status": "edit",
        "reason": t["review"]["reason"],
    }
    assert d["final_response"].startswith("Dạ shop xin lỗi")


def test_trace_writer_failure_does_not_break_the_turn():
    def broken(ws, record):
        raise OSError("disk full")

    orch, _, _ = build(intent(["faq"]))
    orch._trace_writer = broken
    assert orch.handle("Shop mở cửa mấy giờ?", "s4").reply


def test_default_writer_is_used_when_none_given(monkeypatch):
    seen = []
    monkeypatch.setattr("agents.orchestrator.graph.default_trace_writer", lambda ws, r: seen.append(r))
    orch = BizCareOrchestrator(WS, faq=FaqAnswerer(factory=None))
    orch._trace_writer(WS, {"run_id": "r"})
    assert seen == [{"run_id": "r"}]


def test_handle_writes_error_workflow_trace_when_graph_invoke_raises():
    import pytest

    orch, _, _ = build(intent(["faq"]))

    def _boom(*args, **kwargs):
        raise RuntimeError("Graph crashed for customer 0901234567")

    orch.graph.invoke = _boom  # type: ignore[method-assign]

    with pytest.raises(RuntimeError, match="Graph crashed"):
        orch.handle("Shop mở cửa mấy giờ?", "s-err", run_id="run-invoke-err")

    assert len(orch.traces) == 1
    err_trace = orch.traces[0]
    assert err_trace["node"] == "workflow"
    assert err_trace["run_id"] == "run-invoke-err"
    assert err_trace["status"] == "error"
    assert err_trace["error"] is not None
    assert "0901234567" not in err_trace["error"]
    assert err_trace["token_usage"]["total_tokens"] == 0


def test_decide_records_token_usage_and_final_response_for_all_outcomes():
    from agents.orchestrator.graph import REJECTED_REPLY

    # 1. approve -> final_response is the original draft
    orch, _, _ = build(complaint(), complaint(), complaint(), complaint(), uc03=FakeUC03(reply="Dạ em đã ghi nhận ạ."))
    res_approve = orch.handle("Hoa bị dập hết, sđt 0393826437", "s-rev-approve")
    orch.decide(res_approve.review_id, "approve")
    d_approve = orch.traces[-1]
    assert d_approve["node"] == "review_decision"
    assert d_approve["final_response"] == "Dạ em đã ghi nhận ạ."
    assert set(d_approve["token_usage"]) >= {
        "prompt_tokens",
        "completion_tokens",
        "total_tokens",
        "estimated_cost_usd",
    }

    # 2. edit -> final_response is staff's edited reply
    res_edit = orch.handle("Hoa bị dập hết, sđt 0393826437", "s-rev-edit")
    orch.decide(res_edit.review_id, "edit", reply="Dạ shop xin lỗi và gửi bù ngay ạ.")
    d_edit = orch.traces[-1]
    assert d_edit["final_response"] == "Dạ shop xin lỗi và gửi bù ngay ạ."
    assert isinstance(d_edit["token_usage"], dict)

    # 3. reject (without custom reply) -> final_response falls back to REJECTED_REPLY
    res_reject = orch.handle("Hoa bị dập hết, sđt 0393826437", "s-rev-reject")
    orch.decide(res_reject.review_id, "reject")
    d_reject = orch.traces[-1]
    assert d_reject["final_response"] == REJECTED_REPLY
    assert isinstance(d_reject["token_usage"], dict)

    # 4. reject (with custom reply) -> final_response uses staff's reply
    res_reject_custom = orch.handle("Hoa bị dập hết, sđt 0393826437", "s-rev-reject-custom")
    orch.decide(res_reject_custom.review_id, "reject", reply="Nhân viên sẽ liên hệ trực tiếp ạ.")
    d_reject_custom = orch.traces[-1]
    assert d_reject_custom["final_response"] == "Nhân viên sẽ liên hệ trực tiếp ạ."


def test_orchestrator_persists_uc01_trace_including_retries_and_failures():
    from agents.uc01_intent_extraction.classifier import ClassificationFailure

    # 1. Classification retry succeeds on 2nd attempt -> uc01_trace has classify_error + classify + route
    orch, _, _ = build(
        ClassificationFailure("bad json for 0901234567", raw="{bad"),
        intent(["faq"]),
    )
    orch.handle("Shop mở cửa mấy giờ? 0901234567", "s-uc01-retry")
    (t,) = orch.traces
    assert "uc01_trace" in t
    nodes = [ev["node"] for ev in t["uc01_trace"]]
    assert "classify_error" in nodes
    assert "classify" in nodes
    assert "route" in nodes
    assert "0901234567" not in str(t["uc01_trace"])

    # 2. Classification exhausted -> uc01_trace captures classification_failed and ticket event
    orch_fail, _, _ = build(
        ClassificationFailure("err1"),
        ClassificationFailure("err2"),
        ClassificationFailure("err3"),
    )
    orch_fail.handle("Không rõ yêu cầu", "s-uc01-fail")
    (t_fail,) = orch_fail.traces
    fail_nodes = [ev["node"] for ev in t_fail["uc01_trace"]]
    assert "classify_error" in fail_nodes
    assert "classification_failed" in fail_nodes
    assert "ticket" in fail_nodes


def test_workflow_trace_derives_degraded_status_on_rejected_compaction():
    from agents.orchestrator.graph import workflow_trace
    from observability.status import TraceStatus

    degraded = workflow_trace(
        WS,
        "s-compact-rejected",
        "run-compact-rejected",
        "Kiểm tra đơn MM10131",
        {
            "handler": "uc03",
            "intent": {"primary_intent": "order_status"},
            "details": {
                "compaction": {
                    "compacted": False,
                    "rejected": "Thiếu mục bắt buộc",
                    "messages_before": 10,
                    "latency_ms": 12.5,
                }
            },
        },
        paused=False,
        reply="Đơn hàng đang giao ạ.",
        latency_ms=42,
    )
    assert degraded["status"] == TraceStatus.DEGRADED.value
    assert degraded["compaction"]["rejected"] == "Thiếu mục bắt buộc"
    assert degraded["compaction"]["latency_ms"] == 12.5

    succeeded = workflow_trace(
        WS,
        "s-compact-ok",
        "run-compact-ok",
        "Kiểm tra đơn MM10131",
        {
            "handler": "uc03",
            "intent": {"primary_intent": "order_status"},
            "details": {
                "compaction": {
                    "compacted": True,
                    "messages_before": 10,
                    "messages_after": 7,
                    "latency_ms": 8.4,
                }
            },
        },
        paused=False,
        reply="Đơn hàng đang giao ạ.",
        latency_ms=30,
    )
    assert succeeded["status"] == TraceStatus.SUCCESS.value

    flagged = workflow_trace(
        WS,
        "s-compact-flagged",
        "run-compact-flagged",
        "Kiểm tra đơn MM10131",
        {
            "handler": "uc03",
            "intent": {"primary_intent": "order_status"},
            "details": {
                "ungrounded_facts": ["fake_price"],
                "compaction": {
                    "compacted": False,
                    "rejected": "Thiếu mục bắt buộc",
                    "latency_ms": 11.0,
                },
            },
        },
        paused=False,
        reply="Đơn hàng đang giao ạ.",
        latency_ms=30,
    )
    assert flagged["status"] == TraceStatus.FLAGGED.value


def test_decide_writes_status_error_and_latency_on_success_and_exception():
    import pytest

    from observability.status import TraceStatus

    orch, _, _ = build(complaint(), complaint(), uc03=FakeUC03(reply="Dạ em đã ghi nhận ạ."))
    res_ok = orch.handle("Hoa bị dập hết, sđt 0393826437", "s-rev-metrics-ok")
    orch.decide(res_ok.review_id, "approve")
    d_ok = orch.traces[-1]
    assert d_ok["node"] == "review_decision"
    assert d_ok["status"] == TraceStatus.SUCCESS.value
    assert d_ok["error"] is None
    assert isinstance(d_ok["total_latency_ms"], int)
    assert d_ok["total_latency_ms"] >= 0

    res_err = orch.handle("Hoa bị dập hết, sđt 0393826437", "s-rev-metrics-err", run_id="run-rev-err")

    def _boom(*args, **kwargs):
        raise RuntimeError("Resume failed for customer 0901234567")

    orch.graph.invoke = _boom  # type: ignore[method-assign]
    with pytest.raises(RuntimeError, match="Resume failed"):
        orch.decide(res_err.review_id, "approve")

    d_err = orch.traces[-1]
    assert d_err["node"] == "review_decision"
    assert d_err["run_id"] == "run-rev-err"
    assert d_err["status"] == TraceStatus.ERROR.value
    assert d_err["error"] is not None
    assert "0901234567" not in d_err["error"]
    assert isinstance(d_err["total_latency_ms"], int)
    assert d_err["total_latency_ms"] >= 0
    assert d_err["review"]["review_id"] == res_err.review_id
    assert d_err["review"]["status"] == "approve"


def test_uc02_agent_error_is_classified_as_error_in_workflow_trace_and_trace_explorer():
    from observability.status import TraceStatus
    from services import trace_explorer

    class CrashingKB:
        def __init__(self, workspace_id, kb_namespace, llm):
            pass

        def answer(self, question, history):
            raise ValueError("vector store exploded")

    orch, _, _ = build(intent(["faq"]), faq=FaqAnswerer(factory=CrashingKB))
    res = orch.handle("Shop mở cửa mấy giờ?", "s-uc02-crash", run_id="run-uc02-crash")
    (t,) = orch.traces
    assert t["handler"] == "uc02"
    assert t["status"] == TraceStatus.ERROR.value
    assert t["error"] is not None
    assert "agent_error" in t["error"]
    assert "ValueError" in t["error"]
    assert t["retrieval"]["reason"] == "agent_error"
    assert t["retrieval"]["error"] == "ValueError"

    summary = trace_explorer.summarize(res.run_id, [t])
    assert summary["status"] == TraceStatus.ERROR.value
    assert "llm_error" in summary["flags"]

    # Even if an older record lacked top-level status/error, trace_explorer still classifies agent_error as error.
    raw_record = {
        "run_id": "run-legacy-agent-err",
        "node": "workflow",
        "workspace_id": WS,
        "conversation_id": "s-legacy",
        "timestamp": "2099-01-01T00:00:00+00:00",
        "handler": "uc02",
        "retrieval": {"no_info": True, "reason": "agent_error", "error": "ValueError"},
    }
    legacy_summary = trace_explorer.summarize("run-legacy-agent-err", [raw_record])
    assert legacy_summary["status"] == TraceStatus.ERROR.value
    assert "llm_error" in legacy_summary["flags"]
