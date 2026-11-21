"""Unit tests for UC-02 coalescing ablation CLI, env, suite wiring, and reporting."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from evals import run as eval_run
from evals.harness.report import render_markdown, run_metadata, write_report
from evals.harness.results import SuiteResult
from evals.harness.suites import uc02 as uc02_suite
from evals.harness.suites.base import Ctx
from services.knowledge.schemas import KnowledgeQueryResult, QueryStatus


def _fake_case(case_id: str = "EV-POLICY-01-TEST", ev: str = "EV-POLICY-01") -> dict:
    return {
        "id": case_id,
        "ev": ev,
        "workspace": "moc-mien-florist",
        "messages": [{"text": "Chính sách đổi trả là gì?"}],
        "gold_docs": ["policy-return"],
        "accept": [{"must_cite": ["policy-return"]}],
    }


def _patch_uc02_deps(monkeypatch: pytest.MonkeyPatch, *, cases: list[dict], factory=None, retriever_cls=None) -> None:
    monkeypatch.setattr(uc02_suite, "load_cases", lambda _name: cases)
    monkeypatch.setattr(uc02_suite, "verify_truth", lambda _cases: [])
    monkeypatch.setattr(uc02_suite, "load_uc02_factory", lambda: factory)

    class _FakeKB:
        def available(self):
            return True, ""

        def rebuild(self, workspace, kb_setup=None):
            return f"eval-test-{workspace}"

        def doc_ids(self, ns):
            return ["policy-return"]

        def close(self):
            pass

    monkeypatch.setattr("evals.harness.kb.KBReset", _FakeKB)
    if retriever_cls is not None:
        monkeypatch.setattr("services.knowledge.retriever.KnowledgeRetriever", retriever_cls)


def test_resolve_ablation_defaults_and_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("EVAL_UC02_COALESCE", raising=False)
    monkeypatch.delenv("EVAL_UC02_MAX_CHUNKS_PER_DOC", raising=False)
    assert uc02_suite.resolve_ablation_config() == (True, 3)

    monkeypatch.setenv("EVAL_UC02_COALESCE", "0")
    monkeypatch.setenv("EVAL_UC02_MAX_CHUNKS_PER_DOC", "1")
    assert uc02_suite.resolve_ablation_config() == (False, 1)

    # Explicit overrides take precedence over env vars.
    assert uc02_suite.resolve_ablation_config(coalesce=True, max_chunks_per_doc=2) == (True, 2)


@pytest.mark.parametrize("bad_val", ["0", "-1", "abc"])
def test_resolve_ablation_rejects_invalid_env_max_chunks(
    monkeypatch: pytest.MonkeyPatch, bad_val: str
) -> None:
    monkeypatch.setenv("EVAL_UC02_MAX_CHUNKS_PER_DOC", bad_val)
    with pytest.raises(ValueError, match="max_chunks_per_doc|EVAL_UC02_MAX_CHUNKS_PER_DOC"):
        uc02_suite.resolve_ablation_config()


def test_resolve_ablation_rejects_invalid_explicit_max_chunks() -> None:
    with pytest.raises(ValueError, match="max_chunks_per_doc"):
        uc02_suite.resolve_ablation_config(max_chunks_per_doc=0)


def test_uc02_agent_mode_forwards_ablation_flags(monkeypatch: pytest.MonkeyPatch) -> None:
    factory_calls: list[dict] = []

    class _FakeAgent:
        def answer(self, question: str, history: list[str]) -> dict:
            return {
                "reply": "Theo chính sách, shop hỗ trợ đổi trả trong 24 giờ.",
                "citations": [{"doc_id": "policy-return", "section": "Đổi trả", "quote": "24 giờ"}],
                "retrieved": [
                    {
                        "doc_id": "policy-return",
                        "chunk_index": 0,
                        "location": "Đổi trả",
                        "similarity": 0.9,
                        "text": "Shop hỗ trợ đổi trả trong 24 giờ.",
                    }
                ],
                "reason": None,
            }

    def _fake_factory(workspace, ns, model, *, coalesce=True, max_chunks_per_doc=3):
        factory_calls.append(
            {
                "workspace": workspace,
                "ns": ns,
                "coalesce": coalesce,
                "max_chunks_per_doc": max_chunks_per_doc,
            }
        )
        return _FakeAgent()

    _patch_uc02_deps(monkeypatch, cases=[_fake_case()], factory=_fake_factory)
    ctx = Ctx(offline=True, coalesce=False, max_chunks_per_doc=1)
    ctx._model = (SimpleNamespace(name="fake-llm"), "fake-llm")

    res = uc02_suite.run(ctx)

    assert factory_calls == [
        {
            "workspace": "moc-mien-florist",
            "ns": "eval-test-moc-mien-florist",
            "coalesce": False,
            "max_chunks_per_doc": 1,
        }
    ]
    assert res.metrics["coalesce"] is False
    assert res.metrics["max_chunks_per_doc"] == 1


def test_uc02_retrieval_only_mode_forwards_env_ablation_flags(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    query_calls: list[dict] = []

    class _FakeRetriever:
        def query(self, workspace_id, query_text, top_k=5, *, coalesce=True, max_chunks_per_doc=2):
            query_calls.append(
                {
                    "workspace_id": workspace_id,
                    "query_text": query_text,
                    "top_k": top_k,
                    "coalesce": coalesce,
                    "max_chunks_per_doc": max_chunks_per_doc,
                }
            )
            return KnowledgeQueryResult(
                workspace_id=workspace_id,
                status=QueryStatus.INSUFFICIENT_KNOWLEDGE,
                relevance_threshold=0.25,
                chunks=[],
            )

    monkeypatch.setenv("EVAL_UC02_COALESCE", "0")
    monkeypatch.setenv("EVAL_UC02_MAX_CHUNKS_PER_DOC", "1")
    _patch_uc02_deps(monkeypatch, cases=[_fake_case()], factory=None, retriever_cls=_FakeRetriever)
    ctx = Ctx(offline=True)

    res = uc02_suite.run(ctx)

    assert query_calls == [
        {
            "workspace_id": "eval-test-moc-mien-florist",
            "query_text": "Chính sách đổi trả là gì?",
            "top_k": 5,
            "coalesce": False,
            "max_chunks_per_doc": 1,
        }
    ]
    assert res.metrics["coalesce"] is False
    assert res.metrics["max_chunks_per_doc"] == 1


def test_cli_forwards_no_coalesce_and_max_chunks_per_doc(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    captured: dict = {}

    def _fake_run(ctx: Ctx) -> SuiteResult:
        captured["coalesce"] = ctx.coalesce
        captured["max_chunks_per_doc"] = ctx.max_chunks_per_doc
        r = SuiteResult("uc02", "UC-02")
        r.metrics = {
            "coalesce": False,
            "max_chunks_per_doc": 1,
        }
        return r.finalize()

    monkeypatch.setattr(eval_run, "dataset_report", lambda: ([], []))
    monkeypatch.setattr(eval_run, "verify", lambda: [])
    monkeypatch.setattr(
        eval_run.importlib,
        "import_module",
        lambda _name: SimpleNamespace(run=_fake_run),
    )

    out_dir = tmp_path / "out"
    rc = eval_run.main(
        [
            "--uc",
            "uc02",
            "--offline",
            "--no-coalesce",
            "--max-chunks-per-doc",
            "1",
            "--out",
            str(out_dir),
        ]
    )

    assert rc == 0
    assert captured == {"coalesce": False, "max_chunks_per_doc": 1}
    results_json = json.loads((out_dir / "results.json").read_text(encoding="utf-8"))
    assert results_json["suites"][0]["metrics"]["coalesce"] is False
    assert results_json["suites"][0]["metrics"]["max_chunks_per_doc"] == 1
    summary_md = (out_dir / "summary.md").read_text(encoding="utf-8")
    assert "coalesce=False" in summary_md
    assert "max_chunks_per_doc=1" in summary_md


def test_cli_rejects_invalid_max_chunks_per_doc(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(eval_run, "dataset_report", lambda: ([], []))
    with pytest.raises(ValueError, match="max_chunks_per_doc"):
        eval_run.main(["--uc", "uc02", "--offline", "--max-chunks-per-doc", "0"])


def test_report_renders_metrics_in_summary_and_results_json(tmp_path: Path) -> None:
    r = SuiteResult("uc02", "Trả lời FAQ")
    r.metrics = {"coalesce": True, "max_chunks_per_doc": 1}
    r.finalize()
    meta = run_metadata("ablation", "offline", None, ["uc02"])

    out_dir = write_report(meta, [r], [], tmp_path)
    payload = json.loads((out_dir / "results.json").read_text(encoding="utf-8"))
    assert payload["suites"][0]["metrics"] == {"coalesce": True, "max_chunks_per_doc": 1}

    md = render_markdown(meta, [r], [])
    assert "coalesce=True" in md
    assert "max_chunks_per_doc=1" in md


def test_report_inline_metrics_excludes_table_payloads() -> None:
    r = SuiteResult("uc02", "Trả lời FAQ")
    r.metrics = {
        "cases_total": 2,
        "cases_passed": 1,
        "cases_failed": 1,
        "cases_not_measured": 0,
        "case_pass_rate": 0.5,
        "needs_review_count": 0,
        "ev_breakdown": {"EV-POLICY-01": {"passed": 1, "failed": 1, "not_measured": 0}},
        "failure_reasons": {"llm_unanswerable": 1},
        "coalesce": True,
        "max_chunks_per_doc": 3,
    }
    r.finalize()
    meta = run_metadata("ablation", "offline", None, ["uc02"])

    md = render_markdown(meta, [r], [])
    config_lines = [line for line in md.splitlines() if line.startswith("- Cấu hình")]
    assert len(config_lines) == 1
    assert "coalesce=True" in config_lines[0]
    assert "max_chunks_per_doc=3" in config_lines[0]
    assert "ev_breakdown=" not in config_lines[0]
    assert "failure_reasons=" not in config_lines[0]
