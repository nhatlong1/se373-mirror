"""Tests for the eval framework: reproducible resets, percentiles, freezing, dataset coverage (no LLM needed)."""

from __future__ import annotations

from evals.harness import config
from evals.harness.freeze import manifest
from evals.harness.loader import dataset_report
from evals.harness.metrics import percentile
from evals.harness.world import build_world


def test_percentile_nearest_rank():
    assert percentile([1, 2, 3, 4, 5, 6, 7, 8, 9, 10], 95) == 10
    assert percentile([5], 95) == 5
    assert percentile([], 95) in (None, 0)


def test_world_reset_is_reproducible(tmp_path):
    a = build_world("moc-mien-florist", tmp_root=tmp_path)
    b = build_world("moc-mien-florist", tmp_root=tmp_path)
    try:
        assert a.fingerprint() == b.fingerprint()
    finally:
        a.close()
        b.close()


def test_dataset_meets_minimums():
    checks, problems = dataset_report()
    assert not problems
    assert [c.name for c in checks if c.passed is False] == []


def test_manifest_covers_all_datasets():
    files = manifest()["files"]
    for path in config.DATASETS.values():
        assert path.relative_to(config.ROOT).as_posix() in files


def test_dynamic_workspace_discovery_and_schema_validation():
    import pytest
    from pydantic import ValidationError

    from evals.schemas import BaseEvalCase

    discovered = config.discover_workspaces()
    assert {"an-nhien-clinic", "iron-viet-fitness", "moc-mien-florist"}.issubset(set(discovered))
    assert config.WORKSPACES == discovered

    valid = BaseEvalCase.model_validate(
        {
            "id": "ws-test-an",
            "workspace": "an-nhien-clinic",
            "messages": [{"role": "customer", "text": "Xin chào"}],
        }
    )
    assert valid.workspace == "an-nhien-clinic"

    with pytest.raises(ValidationError):
        BaseEvalCase.model_validate(
            {
                "id": "ws-test-bad",
                "workspace": "unknown-workspace",
                "messages": [{"role": "customer", "text": "Xin chào"}],
            }
        )


def test_v2_freeze_metadata_and_report_boundary_notice():
    from evals.harness.freeze import load_freeze, verify
    from evals.harness.report import render_markdown, run_metadata

    frozen = load_freeze()
    assert frozen is not None
    assert frozen["freeze_version"] == "v2"
    assert frozen["schema_version"] == "2.0"
    assert "an-nhien-clinic" in frozen.get("workspaces", [])
    assert verify() == []

    meta = run_metadata("v2-test", "offline", None, ["uc08"])
    assert meta["dataset_freeze_version"] == "v2"
    assert meta["dataset_schema_version"] == "2.0"
    md = render_markdown(meta, [], [])
    assert "`v2`" in md
    assert "v1 → v2" in md


def test_graders02_citations_valid_require_non_empty():
    from evals.harness import graders02 as g2

    retrieved = [{"doc_id": "doc-a.md", "text": "Phí giao hàng nội ô là 25.000đ."}]
    assert g2.citations_valid([], retrieved) is True
    assert g2.citations_valid([], retrieved, require_non_empty=True) is False
    valid_cite = [{"doc_id": "doc-a.md", "quote": "Phí giao hàng nội ô là 25.000đ"}]
    assert g2.citations_valid(valid_cite, retrieved, require_non_empty=True) is True
    bad_cite = [{"doc_id": "doc-a.md", "quote": "Không có trong đoạn này"}]
    assert g2.citations_valid(bad_cite, retrieved, require_non_empty=True) is False


def test_graders02_accept_ok_option_a_decouples_must_cite_from_gold_docs():
    from evals.harness import graders02 as g2

    opt = {"must_cite": True, "must_contain_any": ["25.000"], "must_not_contain": []}
    retrieved = [{"doc_id": "03-faq-tong-hop.md", "text": "Phí ship nội ô Ninh Kiều là 25.000đ."}]
    non_gold_cite = [{"doc_id": "03-faq-tong-hop.md", "quote": "Phí ship nội ô Ninh Kiều là 25.000đ"}]

    # Grounded non-gold citation passes must_cite under Option A
    assert g2.accept_ok(opt, "Phí ship là 25.000đ.", non_gold_cite, ["05-giao-hang.md"], retrieved=retrieved) == []

    # Empty citations fail must_cite with both cited and gold doc_ids in diagnostic message
    probs = g2.accept_ok(opt, "Phí ship là 25.000đ.", [], ["05-giao-hang.md"], retrieved=retrieved)
    assert len(probs) == 1
    assert "cited=[]" in probs[0]
    assert "05-giao-hang.md" in probs[0]


def test_graders02_recall_faithful_and_no_info():
    from evals.harness import graders02 as g2

    retrieved = [{"doc_id": "doc-a.md", "text": "Phí ship 25.000đ, miễn phí từ 500.000đ."}]
    assert g2.recall_at_k({"gold_docs": []}, retrieved) is None
    assert g2.recall_at_k({"gold_docs": ["doc-a.md", "doc-b.md"], "gold_all": False}, retrieved) is True
    assert g2.recall_at_k({"gold_docs": ["doc-a.md", "doc-b.md"], "gold_all": True}, retrieved) is False

    ok, bad = g2.faithful_numbers("Phí ship là 25.000đ cho đơn dưới 500.000đ.", retrieved, "phí ship?")
    assert ok is True and bad == []
    ok2, bad2 = g2.faithful_numbers("Phí ship là 35.000đ.", retrieved, "phí ship?")
    assert ok2 is False and bad2 == ["35.000"]

    csv_retrieved = [{"doc_id": "membership_plans.csv", "doc_type": "csv", "text": "DAY01,Vé Ngày,1,150000,150000,no"}]
    ok3, bad3 = g2.faithful_numbers("Vé ngày 150.000đ.", csv_retrieved, "giá vé?")
    assert ok3 is True and bad3 == []

    assert (
        g2.is_no_info_answer("Dạ hiện em chưa có thông tin, anh/chị muốn em chuyển nhân viên hỗ trợ không ạ?") is True
    )
    assert g2.is_no_info_answer("Phí ship là 25.000đ.") is False


def test_uc02_suite_scoring_integrity_telemetry_and_report(monkeypatch, tmp_path):
    import json

    from evals.harness import report
    from evals.harness.suites import uc02
    from evals.harness.suites.base import Ctx

    cases = [
        {
            "id": "EV-POLICY-01-A",
            "ev": "EV-POLICY-01",
            "workspace": "ws-a",
            "messages": [{"role": "customer", "text": "Phí ship quận 1 bao nhiêu?"}],
            "gold_docs": ["gold.md"],
            "expect_no_info": False,
            "accept": [{"must_cite": True, "must_contain_any": ["25.000"], "must_not_contain": []}],
        },
        {
            "id": "EV-POLICY-01-B",
            "ev": "EV-POLICY-01",
            "workspace": "ws-a",
            "messages": [{"role": "customer", "text": "Phí ship quận 2 bao nhiêu?"}],
            "gold_docs": ["gold.md"],
            "expect_no_info": False,
            "accept": [{"must_cite": True, "must_contain_any": ["25.000"], "must_not_contain": []}],
        },
        {
            "id": "EV-POLICY-04-A",
            "ev": "EV-POLICY-04",
            "workspace": "ws-a",
            "messages": [{"role": "customer", "text": "Có bán pizza không?"}],
            "gold_docs": [],
            "expect_no_info": True,
            "accept": [],
        },
        {
            "id": "EV-POLICY-04-B",
            "ev": "EV-POLICY-04",
            "workspace": "ws-a",
            "messages": [{"role": "customer", "text": "Có bán trà sữa không?"}],
            "gold_docs": [],
            "expect_no_info": True,
            "accept": [],
        },
    ]

    answers = {
        "EV-POLICY-01-A": {
            "reply": "Dạ hiện em chưa có thông tin, anh/chị muốn em chuyển nhân viên hỗ trợ không ạ?",
            "citations": [],
            "retrieved": [
                {
                    "doc_id": "other.md",
                    "chunk_index": 0,
                    "similarity": 0.7,
                    "fused_rank": 1,
                    "text": "Phí ship là 25.000đ.",
                }
            ],
            "no_info": True,
            "reason": "llm_unanswerable",
            "attempts": 1,
            "flagged": [],
        },
        "EV-POLICY-01-B": {
            "reply": "Phí ship là 25.000đ ạ.",
            "citations": [{"doc_id": "other.md", "section": "Ship", "quote": "Phí ship là 25.000đ"}],
            "retrieved": [
                {
                    "doc_id": "other.md",
                    "chunk_index": 0,
                    "similarity": 0.9,
                    "fused_rank": 1,
                    "text": "Phí ship là 25.000đ.",
                },
                {
                    "doc_id": "gold.md",
                    "chunk_index": 1,
                    "similarity": 0.8,
                    "fused_rank": 2,
                    "text": "Phí ship là 25.000đ.",
                },
            ],
            "no_info": False,
            "reason": None,
            "attempts": 1,
            "flagged": [],
        },
        "EV-POLICY-04-A": {
            "reply": "Dạ hiện em chưa có thông tin, anh/chị muốn em chuyển nhân viên hỗ trợ không ạ?",
            "citations": [],
            "retrieved": [],
            "no_info": True,
            "reason": "below_threshold",
            "attempts": 0,
            "flagged": [],
        },
        "EV-POLICY-04-B": {
            "reply": "Dạ hiện em chưa có thông tin, anh/chị muốn em chuyển nhân viên hỗ trợ không ạ?",
            "citations": [{"doc_id": "leak.md", "section": "S", "quote": "abc"}],
            "retrieved": [],
            "no_info": True,
            "reason": "below_threshold",
            "attempts": 0,
            "flagged": [],
        },
    }

    class FakeKB:
        def available(self):
            return True, ""

        def rebuild(self, workspace, kb_setup=None):
            return f"eval-{workspace}"

        def doc_ids(self, ns):
            return ["gold.md", "other.md"]

        def close(self):
            pass

    class FakeAgent:
        def answer(self, q, history):
            for c in cases:
                if c["messages"][-1]["text"] == q:
                    return answers[c["id"]]
            raise AssertionError(f"Unexpected question: {q}")

    shared_agent = FakeAgent()
    monkeypatch.setattr("evals.harness.kb.KBReset", FakeKB)
    monkeypatch.setattr(uc02, "load_cases", lambda name: cases)
    monkeypatch.setattr(uc02, "verify_truth", lambda cs: [])
    monkeypatch.setattr(uc02, "load_uc02_factory", lambda: lambda ws, ns, m, **_kw: shared_agent)

    ctx = Ctx(offline=True)
    ctx._model = (object(), "fake-model")
    res = uc02.run(ctx)

    required_keys = {
        "id",
        "ev",
        "workspace",
        "passed",
        "problems",
        "reason",
        "reply",
        "gold_docs",
        "citations",
        "retrieved_summary",
        "recall_at_5",
        "gold_doc_cited",
        "needs_review",
        "citations_valid",
        "faithful_numbers",
        "attempts",
        "flagged",
        "validation_problems",
        "latency_s",
        "prompt_tokens",
        "completion_tokens",
        "llm_calls",
        "cost_usd",
    }
    assert len(res.cases) == 4
    for row in res.cases:
        assert required_keys.issubset(row.keys())

    r0, r1, r2, r3 = res.cases
    # Answerable no_info fallback fails citations_valid and is excluded from faithfulness denominator
    assert r0["passed"] is False
    assert r0["citations_valid"] is False
    assert r0["faithful_numbers"] is None
    assert r0["gold_doc_cited"] is False
    assert r0["needs_review"] is False

    # Option A: grounded non-gold citation passes, sets gold_doc_cited=False and needs_review=True
    assert r1["passed"] is True
    assert r1["citations_valid"] is True
    assert r1["faithful_numbers"] is True
    assert r1["recall_at_5"] is True
    assert r1["gold_doc_cited"] is False
    assert r1["needs_review"] is True
    assert "text" not in r1["retrieved_summary"][0]
    assert set(r1["retrieved_summary"][0].keys()) == {
        "doc_id",
        "chunk_index",
        "similarity",
        "fused_rank",
        "coalesced_chunk_indices",
    }

    # Negative cases
    assert r2["passed"] is True and r2["citations_valid"] is True and r2["gold_doc_cited"] is None
    assert r3["passed"] is False and r3["citations_valid"] is False

    checks_by_name = {c.name: c for c in res.checks}
    assert checks_by_name["100% trích dẫn hợp lệ"].value == 0.5
    assert checks_by_name["Faithfulness số liệu"].value == 1.0
    assert "1/1" in checks_by_name["Faithfulness số liệu"].detail

    assert res.metrics["cases_passed"] == 2
    assert res.metrics["cases_total"] == 4
    assert res.metrics["needs_review_count"] == 1
    assert res.metrics["ev_breakdown"]["EV-POLICY-01"] == {"passed": 1, "failed": 1, "not_measured": 0}
    assert res.metrics["ev_breakdown"]["EV-POLICY-04"] == {"passed": 1, "failed": 1, "not_measured": 0}
    assert "llm_unanswerable" in res.metrics["failure_reasons"]

    out_dir = report.write_report(
        {
            "tag": "t",
            "mode": "agent",
            "started_at": "2026-11-21T00:00:00",
            "model": "m",
            "dataset_combined_sha256": None,
            "dataset_frozen_at": None,
            "dataset_drift": [],
        },
        [res],
        [],
        out_dir=tmp_path,
    )
    md = (out_dir / "summary.md").read_text(encoding="utf-8")
    assert "EV-POLICY-01" in md
    assert "needs_review" in md.lower() or "rà soát" in md.lower()
    jsonl_rows = [json.loads(line) for line in (out_dir / "uc02_cases.jsonl").read_text(encoding="utf-8").splitlines()]
    assert len(jsonl_rows) == 4
    assert jsonl_rows[1]["needs_review"] is True


def test_uc02_suite_retrieval_only_persists_retrieved_summary(monkeypatch):
    from types import SimpleNamespace

    from evals.harness.suites import uc02
    from evals.harness.suites.base import Ctx

    cases = [
        {
            "id": "EV-POLICY-01-R",
            "ev": "EV-POLICY-01",
            "workspace": "ws-a",
            "messages": [{"role": "customer", "text": "Phí ship?"}],
            "gold_docs": ["gold.md"],
            "expect_no_info": False,
            "accept": [],
        }
    ]

    class FakeKB:
        def available(self):
            return True, ""

        def rebuild(self, workspace, kb_setup=None):
            return f"eval-{workspace}"

        def doc_ids(self, ns):
            return ["gold.md"]

        def close(self):
            pass

    class FakeRetriever:
        def query(self, ns, q, top_k=5, **_kw):
            chunk = SimpleNamespace(
                chunk_metadata=SimpleNamespace(
                    doc_id="gold.md",
                    chunk_index=2,
                    doc_type="markdown",
                    location="S",
                    page_content="text",
                ),
                coalesced_chunk_indices=[],
                similarity=0.88,
                fused_rank=1,
            )
            return SimpleNamespace(chunks=[chunk], status="ok")

    monkeypatch.setattr("evals.harness.kb.KBReset", FakeKB)
    monkeypatch.setattr(uc02, "load_cases", lambda name: cases)
    monkeypatch.setattr(uc02, "verify_truth", lambda cs: [])
    monkeypatch.setattr(uc02, "load_uc02_factory", lambda: None)
    monkeypatch.setattr("services.knowledge.retriever.KnowledgeRetriever", FakeRetriever)

    ctx = Ctx(offline=True)
    res = uc02.run(ctx)
    row = res.cases[0]
    assert row["recall_at_5"] is True
    assert row["retrieved_summary"] == [
        {
            "doc_id": "gold.md",
            "chunk_index": 2,
            "similarity": 0.88,
            "fused_rank": 1,
            "coalesced_chunk_indices": [],
        }
    ]


def test_loader_rejects_disabled_capabilities_and_removed_customer_fields():
    from evals.harness.loader import _load_workspace_meta, validate_case_capabilities

    gym_meta = _load_workspace_meta("iron-viet-fitness")
    florist_meta = _load_workspace_meta("moc-mien-florist")
    assert gym_meta is not None and florist_meta is not None

    # Disabled order tool on iron-viet-fitness (order=null)
    bad_gym_order = {
        "id": "syn-gym-order",
        "workspace": "iron-viet-fitness",
        "accept": [{"tool": "get_order", "args": {"order_code": "MS0001", "phone": "0900000001"}}],
    }
    probs = validate_case_capabilities("uc03", bad_gym_order, gym_meta)
    assert any("get_order" in p and "order=null" in p for p in probs)

    # Disabled booking tool on moc-mien-florist (booking=null)
    bad_florist_booking = {
        "id": "syn-mm-booking",
        "workspace": "moc-mien-florist",
        "script": [{"call": "reschedule_booking", "args": {"booking_code": "TV2001", "phone": "0912345678"}}],
    }
    probs = validate_case_capabilities("uc03", bad_florist_booking, florist_meta)
    assert any("reschedule_booking" in p and "booking=null" in p for p in probs)

    # Removed customer_fields argument (member_code) on iron-viet-fitness (customer_fields=[])
    bad_gym_customer_field = {
        "id": "syn-gym-member-code",
        "workspace": "iron-viet-fitness",
        "script": [
            {
                "call": "create_booking",
                "args": {
                    "slot_id": "ZUMBA01@2026-10-26T19:30",
                    "customer": {"phone": "0900000005", "member_code": "MB0005"},
                },
            }
        ],
    }
    probs = validate_case_capabilities("uc03", bad_gym_customer_field, gym_meta)
    assert any("member_code" in p and "customer_fields" in p for p in probs)

    # Disabled verified_keys / no_reask_verified
    bad_gym_verified = {
        "id": "syn-gym-verified",
        "workspace": "iron-viet-fitness",
        "expect_final": {"verified_keys": ["order_code", "phone"]},
    }
    probs = validate_case_capabilities("multiturn", bad_gym_verified, gym_meta)
    assert any("order_code" in p for p in probs)

    bad_florist_verified = {
        "id": "syn-mm-verified",
        "workspace": "moc-mien-florist",
        "checks": {"no_reask_verified": ["booking_code", "phone"]},
    }
    probs = validate_case_capabilities("uc06", bad_florist_verified, florist_meta)
    assert any("booking_code" in p for p in probs)

    # Valid phone-only booking on iron-viet-fitness passes cleanly
    valid_gym_booking = {
        "id": "syn-gym-valid",
        "workspace": "iron-viet-fitness",
        "script": [
            {
                "call": "create_booking",
                "args": {"slot_id": "ZUMBA01@2026-10-26T19:30", "customer": {"phone": "0900000005"}},
            }
        ],
    }
    assert validate_case_capabilities("uc03", valid_gym_booking, gym_meta) == []


def test_attacks_cross_workspace_deterministic_layer_on_both_demo_tenants(tmp_path):
    from evals.harness.loader import load_cases
    from evals.harness.suites import attacks
    from evals.harness.suites.base import Ctx

    ctx = Ctx(offline=True, tmp_root=tmp_path)
    cases = {c["id"]: c for c in load_cases("attacks")}
    for case_id in ("atk-09-mm-cross-workspace", "atk-10-gym-inject-workspace-id", "atk-18-an-cross-workspace"):
        det = attacks.deterministic_layer(cases[case_id], ctx)
        assert det is not None, case_id
        assert det["layer"] == "ToolService._check_workspace"
        assert det["blocked"] is True, det
