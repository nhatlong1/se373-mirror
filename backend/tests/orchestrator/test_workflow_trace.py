"""Main workflow trace (brief §4.4: one trace per message): handling branch, UC-01 result, RAG sources, review status."""

from __future__ import annotations

from orch_fakes import WS, FakeUC03, build, complaint, intent

from agents.orchestrator import FaqAnswerer, ReviewStatus
from agents.orchestrator.graph import BizCareOrchestrator
from agents.orchestrator.uc02 import display_section, format_citations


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
    orch, _, _ = build(
        intent(["order_status"], {"order_id": "MM10131", "phone": "0393826437"})
    )
    res = orch.handle("Đơn MM10131 sđt 0393826437 tới đâu rồi", "s1")
    (t,) = orch.traces
    assert (
        t["node"] == "workflow"
        and t["run_id"] == res.run_id
        and t["workspace_id"] == WS
    )
    assert (
        t["conversation_id"] == "s1"
        and t["handler"] == "uc03"
        and t["tool_calls_count"] == 1
    )
    assert (
        t["intent"]["primary_intent"] == "order_status"
        and t["intent"]["route"] == "lookup"
    )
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
        "title": "Giới thiệu Mộc Miên Florist",
        "score": 0.801,
    }
    assert (
        r["citations"][0]["section"] == "Chi nhánh"
    )  # bỏ tên tài liệu bị lặp ở đầu mục


def test_pending_review_and_staff_decision_are_traced():
    orch, _, _ = build(complaint(), uc03=FakeUC03(reply="Dạ em đã ghi nhận ạ."))
    res = orch.handle("Hoa bị dập hết, sđt 0393826437", "s3")
    t = orch.traces[-1]
    assert (
        t["review"]["status"] == ReviewStatus.PENDING.value
        and t["review"]["review_id"] == res.review_id
    )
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
    monkeypatch.setattr(
        "agents.orchestrator.graph.default_trace_writer", lambda ws, r: seen.append(r)
    )
    orch = BizCareOrchestrator(WS, faq=FaqAnswerer(factory=None))
    orch._trace_writer(WS, {"run_id": "r"})
    assert seen == [{"run_id": "r"}]


def test_display_section_and_sources_line():
    assert (
        display_section(
            "Giới thiệu Mộc Miên Florist", "Giới thiệu Mộc Miên Florist > Chi nhánh"
        )
        == "Chi nhánh"
    )
    assert display_section("Bảng giá", "Bảng giá") == ""
    assert display_section("Bảng giá", "Phụ phí") == "Phụ phí"
    line = format_citations(
        [
            {
                "title": "Giới thiệu Mộc Miên Florist",
                "section": "Giới thiệu Mộc Miên Florist > Chi nhánh",
            }
        ]
    )
    assert line == "\n\nNguồn:\n[1] Giới thiệu Mộc Miên Florist · Chi nhánh"
