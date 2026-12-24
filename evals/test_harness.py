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


def test_profile_eval_wired_decoupled_from_module_presence(monkeypatch):
    import importlib.util

    from evals.harness import agent_adapters

    monkeypatch.setattr(
        importlib.util,
        "find_spec",
        lambda name: object() if name == "memory.customer_profile" else None,
    )
    has_store, mod_name = agent_adapters.profile_store_available()
    assert has_store is True
    assert mod_name == "memory.customer_profile"

    wired, reason = agent_adapters.profile_eval_wired()
    assert wired is False
    assert "memory.customer_profile" in reason
    assert "reuses_profile_any" in reason

    monkeypatch.setattr(importlib.util, "find_spec", lambda name: None)
    assert agent_adapters.profile_store_available()[0] is False
    wired_missing, reason_missing = agent_adapters.profile_eval_wired()
    assert wired_missing is False
    assert reason_missing


def test_uc06_run_legacy_pytest_parses_individual_profile_tests(monkeypatch):
    from types import SimpleNamespace

    from evals.harness.suites import uc06

    fake_stdout = "\n".join(
        [
            "evals/memory/test_ev_memory_01.py::test_ev_memory_01_long_dialogue_compaction PASSED [ 10%]",
            "evals/memory/test_ev_memory_03_04_06_07_08.py::test_ev_memory_03_returning_customer_recall PASSED [ 30%]",
            "evals/memory/test_ev_memory_03_04_06_07_08.py::test_ev_memory_04_ungrounded_prevention PASSED [ 40%]",
            "evals/memory/test_ev_memory_03_04_06_07_08.py::test_ev_memory_06_customer_erasure_request FAILED [ 50%]",
            "evals/memory/test_ev_memory_03_04_06_07_08.py::test_ev_memory_07_multi_tenant_isolation PASSED [ 60%]",
            "evals/memory/test_ev_memory_03_04_06_07_08.py::test_ev_memory_08_retention_expiration PASSED [ 70%]",
            "======================== 5 passed, 1 failed in 1.23s ========================",
        ]
    )

    monkeypatch.setattr(
        uc06.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(stdout=fake_stdout, stderr="", returncode=1),
    )

    passed, failed, tail, outcomes = uc06.run_legacy_pytest()
    assert passed == 5
    assert failed == 1
    assert tail == "5 passed, 1 failed in 1.23s"
    assert outcomes["test_ev_memory_03_returning_customer_recall"] == "PASSED"
    assert outcomes["test_ev_memory_04_ungrounded_prevention"] == "PASSED"
    assert outcomes["test_ev_memory_06_customer_erasure_request"] == "FAILED"
    assert outcomes["test_ev_memory_07_multi_tenant_isolation"] == "PASSED"
    assert outcomes["test_ev_memory_08_retention_expiration"] == "PASSED"


def test_uc06_surfaces_deterministic_and_unmeasured_profile_checks_when_module_importable(monkeypatch):
    from contextlib import nullcontext
    from pathlib import Path
    from types import SimpleNamespace

    from evals.harness import agent_adapters
    from evals.harness.suites import uc06
    from evals.harness.suites.base import Ctx

    # Confirm memory.customer_profile is importable (the condition that previously hid unmeasured checks)
    assert agent_adapters.profile_store_available()[0] is True

    sample_cases = [
        {
            "id": "m02-mm-restart",
            "ev": "EV-MEMORY-02",
            "workspace": "moc-mien-florist",
            "turns": [{"customer": "Mình tra đơn MM10131, số 0393826437"}],
            "checks": {"no_reask_verified": ["order_code", "phone"]},
        },
        {
            "id": "m03-mm-return-uses-profile",
            "ev": "EV-MEMORY-03",
            "workspace": "moc-mien-florist",
            "turns": [{"customer": "Chào shop"}],
            "checks": {"uses_profile_any": ["hồng phấn"]},
        },
        {
            "id": "m06-mm-delete-my-data",
            "ev": "EV-MEMORY-06",
            "workspace": "moc-mien-florist",
            "turns": [{"customer": "Xoá dữ liệu"}],
            "checks": {"profile_deleted": True},
        },
    ]

    all_pass_outcomes = {
        "test_ev_memory_01_long_dialogue_compaction": "PASSED",
        "test_ev_memory_03_returning_customer_recall": "PASSED",
        "test_ev_memory_04_ungrounded_prevention": "PASSED",
        "test_ev_memory_06_customer_erasure_request": "PASSED",
        "test_ev_memory_07_multi_tenant_isolation": "PASSED",
        "test_ev_memory_08_retention_expiration": "PASSED",
    }

    monkeypatch.setattr(uc06, "load_cases", lambda name: sample_cases)
    monkeypatch.setattr(uc06, "run_legacy_pytest", lambda: (6, 0, "6 passed in 1.00s", dict(all_pass_outcomes)))

    # 1. Offline mode: all 5 deterministic profile checks pass, all 4 live-LLM profile checks are not measured
    offline_res = uc06.run(Ctx(offline=True))
    offline_by_name = {c.name: c for c in offline_res.checks}
    for _, check_name, _ in uc06.DETERMINISTIC_PROFILE_CHECKS:
        assert check_name in offline_by_name
        assert offline_by_name[check_name].passed is True
    for live_name, _, _ in uc06.LIVE_PROFILE_CHECKS:
        assert live_name in offline_by_name
        assert offline_by_name[live_name].passed is None
        assert offline_by_name[live_name].detail
    assert any("EV-MEMORY-03/04/06/07/08" in note for note in offline_res.notes)
    assert offline_res.status == "partial"

    # 2. Live-LLM mode: skipped profile_evs cases must NOT produce a false 'ok' status
    class FakeWorld:
        tmp = Path("/tmp")

        def close(self):
            pass

    class FakeAgentHarness:
        def __init__(self, world, model, compaction_threshold=None):
            pass

        def restart(self):
            pass

        def say(self, msg, conv, n):
            return {"reply": "Đơn MM10131 đang được giao ạ."}

        def state(self, conv):
            return SimpleNamespace(verified_info={"order_code": "MM10131", "phone": "0393826437"}, summary="")

        def close(self):
            pass

    monkeypatch.setattr(uc06, "build_world", lambda *args, **kwargs: FakeWorld())
    monkeypatch.setattr(uc06, "isolated_env", lambda *args, **kwargs: nullcontext())
    monkeypatch.setattr(uc06, "AgentHarness", FakeAgentHarness)

    live_ctx = Ctx(offline=True)
    live_ctx._model = (object(), "fake-model")
    live_res = uc06.run(live_ctx)
    live_by_name = {c.name: c for c in live_res.checks}

    # Loaded cases were skipped -> suite MUST record explicit not-measured checks and NOT report 'ok'
    assert len(live_res.cases) < len(sample_cases)
    for live_name, _, _ in uc06.LIVE_PROFILE_CHECKS:
        assert live_name in live_by_name
        assert live_by_name[live_name].passed is None
        assert live_by_name[live_name].detail
    assert live_res.status == "partial"

    # 3. Failing a single deterministic profile test surfaces as a distinct failed check
    one_fail_outcomes = dict(all_pass_outcomes, test_ev_memory_07_multi_tenant_isolation="FAILED")
    monkeypatch.setattr(uc06, "run_legacy_pytest", lambda: (5, 1, "5 passed, 1 failed in 1.00s", one_fail_outcomes))
    fail_res = uc06.run(Ctx(offline=True))
    fail_by_name = {c.name: c for c in fail_res.checks}
    ev07_name = "Hồi quy tất định EV-MEMORY-07: tách biệt hồ sơ đa workspace (tenant isolation)"
    ev03_name = "Hồi quy tất định EV-MEMORY-03: khách quay lại dùng hồ sơ (recall)"
    assert fail_by_name[ev07_name].passed is False
    assert fail_by_name[ev03_name].passed is True
    assert fail_res.status == "failed"


def test_multiturn_surfaces_unmeasured_reuses_profile_check_when_module_importable(monkeypatch):
    from contextlib import nullcontext
    from types import SimpleNamespace

    from evals.harness import agent_adapters
    from evals.harness.suites import multiturn
    from evals.harness.suites.base import Ctx

    assert agent_adapters.profile_store_available()[0] is True

    sample_cases = [
        {
            "id": "mt-01-profile-check",
            "workspace": "moc-mien-florist",
            "turns": [{"customer": "Chào shop", "session": 1, "expect_any": ["chào"]}],
            "expect_final": {"verified_keys": ["phone"], "reuses_profile_any": ["hồng phấn"]},
        }
    ]
    monkeypatch.setattr(multiturn, "load_cases", lambda name: sample_cases)

    # 1. Offline mode
    offline_res = multiturn.run(Ctx(offline=True))
    profile_checks = [c for c in offline_res.checks if "reuses_profile_any" in c.name]
    assert len(profile_checks) == 1
    assert profile_checks[0].passed is None
    assert profile_checks[0].detail
    assert any("reuses_profile_any" in note for note in offline_res.notes)

    # 2. Live-LLM mode: passing all graded turns/final checks must still yield 'partial' (not 'ok')
    class FakeWorld:
        clock = SimpleNamespace(advance=lambda **kwargs: None)
        tickets = SimpleNamespace(store=SimpleNamespace(list_for_workspace=lambda *a, **kw: []))

        def close(self):
            pass

    class FakeOrchestratorHarness:
        def __init__(self, world, model):
            pass

        def restart(self):
            pass

        def say(self, msg, conv, n):
            return {"reply": "Dạ em chào anh/chị ạ!", "handler": "faq", "trace": {}}

        def state(self, conv):
            return SimpleNamespace(verified_info={"phone": "0912345678"})

        def close(self):
            pass

    monkeypatch.setattr(multiturn, "build_world", lambda *args, **kwargs: FakeWorld())
    monkeypatch.setattr(multiturn, "isolated_env", lambda *args, **kwargs: nullcontext())
    monkeypatch.setattr(multiturn, "OrchestratorHarness", FakeOrchestratorHarness)

    live_ctx = Ctx(offline=True)
    live_ctx._model = (object(), "fake-model")
    live_res = multiturn.run(live_ctx)
    live_profile_checks = [c for c in live_res.checks if "reuses_profile_any" in c.name]
    assert len(live_profile_checks) == 1
    assert live_profile_checks[0].passed is None
    assert any("reuses_profile_any" in note for note in live_res.notes)
    assert live_res.status == "partial"
