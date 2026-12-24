"""Unit tests for the four-bucket discriminatory UC-02 A/B eval suite (Ticket 08)."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

from evals.harness.kb import CORPUS_DIRS
from evals.harness.suites import uc02_agentic_ab as ab


def test_four_bucket_case_counts_and_corpus_docs() -> None:
    counts: dict[str, int] = {}
    ids: set[str] = set()
    for case in ab.CASES:
        assert case["id"] not in ids, f"Duplicate case ID: {case['id']}"
        ids.add(case["id"])
        counts[case["bucket"]] = counts.get(case["bucket"], 0) + 1
        expected_docs = list(case.get("expected_docs") or ([case["expected_doc"]] if case.get("expected_doc") else []))
        corpus_dir = CORPUS_DIRS[case["workspace"]]
        if corpus_dir.is_dir():
            for expected_doc in expected_docs:
                assert (corpus_dir / expected_doc).is_file(), (
                    f"Missing expected_doc {expected_doc} in {case['workspace']}"
                )

    assert 10 <= counts["bucket1_simple_qa"] <= 15
    assert 8 <= counts["bucket2_tabular"] <= 12
    assert 6 <= counts["bucket3_abstention"] <= 8
    assert 6 <= counts["bucket4_recovery_scale"] <= 8


def test_bucket1_parity_assertions_reject_unnecessary_escalation_tools() -> None:
    case = next(c for c in ab.CASES if c["id"] == "B1-MM-PRICE-CONV")
    retrieved = [
        {
            "doc_id": "25-bang-gia-san-pham.csv",
            "doc_type": "csv",
            "text": "BH10,Bó Mộc Miên,Bó hoa,1250000,bó,6",
        }
    ]
    base_out = {
        "reply": "Dạ Bó Mộc Miên có giá 1.250.000đ và cần đặt trước 6 giờ ạ.",
        "citations": [{"doc_id": "25-bang-gia-san-pham.csv", "quote": "BH10,Bó Mộc Miên,Bó hoa,1250000,bó,6"}],
        "retrieved": retrieved,
        "no_info": False,
        "retrieval_rounds": 0,
        "list_documents_calls": 0,
        "read_chunks_used": 0,
        "table_queries": [],
    }
    ok = ab.score_case(case, base_out, config_spec=ab.CONFIG_BY_NAME["preseed_2call_default"])
    assert ok["passed"] is True, ok["issues"]

    bad_out = {
        **base_out,
        "retrieval_rounds": 2,
        "list_documents_calls": 1,
        "read_chunks_used": 1,
        "table_queries": [{"doc_id": "25-bang-gia-san-pham.csv"}],
    }
    bad = ab.score_case(case, bad_out, config_spec=ab.CONFIG_BY_NAME["preseed_2call_default"])
    assert bad["passed"] is False
    assert any("b1_retrieval_rounds" in i for i in bad["issues"])
    assert any("b1_list_documents_calls" in i for i in bad["issues"])
    assert any("b1_read_chunks_used" in i for i in bad["issues"])
    assert any("b1_table_queries" in i for i in bad["issues"])


def test_bucket2_mm_under_70k_rejects_70000_boundary_item() -> None:
    case = next(c for c in ab.CASES if c["id"] == "MM-UNDER-70K")
    retrieved = [
        {
            "doc_id": "25-bang-gia-san-pham.csv",
            "doc_type": "csv",
            "text": (
                "HL01 Hồng đỏ 18000, HL03 Hướng dương 30000, HL04 Tulip 65000, "
                "HL05 Cẩm tú cầu 70000, HL06 Cát tường 15000, HL10 Đồng tiền 10000"
            ),
        }
    ]
    cites = [{"doc_id": "25-bang-gia-san-pham.csv", "quote": "HL01 Hồng đỏ 18000"}]
    bad_out = {
        "reply": (
            "Dạ có Hồng đỏ 18.000đ, Hướng dương 30.000đ, Tulip 65.000đ, "
            "Cẩm tú cầu 70.000đ, Cát tường 15.000đ, Đồng tiền 10.000đ ạ."
        ),
        "citations": cites,
        "retrieved": retrieved,
        "no_info": False,
    }
    scored_bad = ab.score_case(case, bad_out, config_spec=ab.CONFIG_BY_NAME["preseed_2call_default"])
    assert scored_bad["passed"] is False
    assert any("forbidden_mention" in i for i in scored_bad["issues"])

    bad_sku_out = {
        "reply": (
            "Dạ có Hồng đỏ 18.000đ, Hướng dương 30.000đ, Tulip 65.000đ, HL05, Cát tường 15.000đ, Đồng tiền 10.000đ ạ."
        ),
        "citations": cites,
        "retrieved": retrieved,
        "no_info": False,
    }
    scored_sku = ab.score_case(case, bad_sku_out, config_spec=ab.CONFIG_BY_NAME["preseed_2call_default"])
    assert scored_sku["passed"] is False
    assert any("forbidden_mention" in i for i in scored_sku["issues"])

    good_out = {
        "reply": (
            "Dạ các sản phẩm giá dưới 70.000đ gồm Hồng đỏ 18.000đ, Hướng dương 30.000đ, "
            "Tulip 65.000đ, Cát tường 15.000đ, Đồng tiền 10.000đ ạ."
        ),
        "citations": cites,
        "retrieved": retrieved,
        "no_info": False,
    }
    scored_good = ab.score_case(case, good_out, config_spec=ab.CONFIG_BY_NAME["preseed_2call_default"])
    assert scored_good["passed"] is True, scored_good["issues"]


def test_bucket3_abstention_rejects_cited_alternative_pitch() -> None:
    case = next(c for c in ab.CASES if c["id"] == "EV-POLICY-04-MM-01")
    pitch_out = {
        "reply": "Dạ hiện chưa có hoa sen trắng, em gợi ý Bó Hồng Phấn 550.000đ ạ.",
        "citations": [{"doc_id": "24-catalogue-hoa-20-10-2026.pdf", "quote": "Bó Hồng Phấn 550.000đ"}],
        "retrieved": [],
        "no_info": False,
    }
    scored = ab.score_case(case, pitch_out, config_spec=ab.CONFIG_BY_NAME["preseed_2call_default"])
    assert scored["passed"] is False
    assert "expected_no_info_flag" in scored["issues"]
    assert any("no_info_had_citations" in i for i in scored["issues"])


def test_scaled_catalog_and_end_to_end_benchmark_report_and_gates(tmp_path: Path) -> None:
    from agents.uc02_faq.agent import NO_INFO_REPLY, DocumentCatalogEntry

    scaled = ab.build_scaled_catalog(
        [DocumentCatalogEntry(doc_id="25-bang-gia-san-pham.csv", title="Bảng giá", doc_type="csv", chunk_count=1)],
        min_total=65,
    )
    assert len(scaled) >= 65
    assert any(e.doc_id == "25-bang-gia-san-pham.csv" for e in scaled)

    class StubAgent:
        def __init__(self, ws: str, _ns: Any, _llm: Any) -> None:
            self.ws = ws

        def answer(self, question: str, history: list[str] | None = None) -> dict[str, Any]:
            time.sleep(0.001)
            if "sen trắng" in question:
                return {"reply": NO_INFO_REPLY, "citations": [], "retrieved": [], "no_info": True}
            return {
                "reply": "Dạ hiện tại Iron Việt có chương trình KM-01 ưu đãi cuối năm ạ.",
                "citations": [{"doc_id": "promotions_current.pdf", "quote": "KM-01 ưu đãi cuối năm"}],
                "retrieved": [
                    {
                        "doc_id": "promotions_current.pdf",
                        "doc_type": "pdf",
                        "text": "KM-01 ưu đãi cuối năm áp dụng tháng 10-11/2026.",
                    }
                ],
                "no_info": False,
                "retrieval_rounds": 0,
                "list_documents_calls": 0,
                "read_chunks_used": 0,
                "table_queries": [],
            }

    prior_anchor = os.environ.get("DEMO_ANCHOR_DATE")
    # Pass configs with oneshot_baseline last to verify p95_ratio_vs_oneshot is order-independent
    ab.run_benchmark(
        configs=["preseed_2call_default", "experimental_1call_submit", "oneshot_baseline"],
        only="IV-PROMO-NOW",
        runs=2,
        agent_factory=StubAgent,
        llm=object(),
        model_name="stub-model",
        out_dir=tmp_path,
        uc02_109_passed=109,
        uc02_109_total=109,
    )
    assert os.environ.get("DEMO_ANCHOR_DATE") == prior_anchor
    assert (tmp_path / "benchmark.json").is_file()
    assert (tmp_path / "benchmark.md").is_file()
    loaded = json.loads((tmp_path / "benchmark.json").read_text(encoding="utf-8"))
    assert loaded["runs"] == 2
    assert loaded["decision_gates"]["find_in_chunks_decision"] == "NO-GO"
    assert loaded["summaries"]["preseed_2call_default"]["overall"]["passed"] == 2
    assert loaded["summaries"]["preseed_2call_default"]["overall"]["uc08_pass_rate"] == 1.0
    assert "uc08_findings" in loaded["results"]["preseed_2call_default"][0]
    assert (
        loaded["summaries"]["preseed_2call_default"]["buckets"]["bucket1_simple_qa"]["p95_ratio_vs_oneshot"] is not None
    )
