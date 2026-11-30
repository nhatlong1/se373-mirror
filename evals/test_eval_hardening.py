"""Unit tests for eval harness hardening: LLM bounds, X-Session-Id, KB cleanup, metering, and eval.log wiring."""

from __future__ import annotations

import logging
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from evals.harness import llm as eval_llm


def test_make_model_openai_defaults_and_session_header(monkeypatch: pytest.MonkeyPatch):
    """make_model passes bounded timeout, max_retries, and X-Session-Id header to ChatOpenAI."""
    captured: dict = {}

    class FakeChatOpenAI:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    monkeypatch.setenv("EVAL_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    monkeypatch.delenv("EVAL_LLM_TIMEOUT_S", raising=False)
    monkeypatch.delenv("EVAL_LLM_MAX_RETRIES", raising=False)
    monkeypatch.delenv("EVAL_SESSION_ID", raising=False)
    monkeypatch.setitem(sys.modules, "langchain_openai", SimpleNamespace(ChatOpenAI=FakeChatOpenAI))

    _, name = eval_llm.make_model(session_id="eval-abc-123")
    assert name.startswith("openai:")
    assert captured["timeout"] == 120.0
    assert 1 <= captured["max_retries"] <= 3
    assert captured["default_headers"] == {"X-Session-Id": "eval-abc-123"}


def test_make_model_env_overrides_and_invalid_raise(monkeypatch: pytest.MonkeyPatch):
    """EVAL_LLM_TIMEOUT_S, EVAL_LLM_MAX_RETRIES, and EVAL_SESSION_ID override defaults; invalid values raise ValueError."""
    captured: dict = {}

    class FakeChatOpenAI:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    monkeypatch.setenv("EVAL_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    monkeypatch.setenv("EVAL_LLM_TIMEOUT_S", "45.5")
    monkeypatch.setenv("EVAL_LLM_MAX_RETRIES", "3")
    monkeypatch.setenv("EVAL_SESSION_ID", "override-sess")
    monkeypatch.setitem(sys.modules, "langchain_openai", SimpleNamespace(ChatOpenAI=FakeChatOpenAI))

    eval_llm.make_model(session_id="ignored-sess")
    assert captured["timeout"] == 45.5
    assert captured["max_retries"] == 3
    assert captured["default_headers"] == {"X-Session-Id": "override-sess"}

    for bad_timeout in ("0", "-5", "not-a-num"):
        monkeypatch.setenv("EVAL_LLM_TIMEOUT_S", bad_timeout)
        with pytest.raises(ValueError):
            eval_llm.make_model()

    monkeypatch.setenv("EVAL_LLM_TIMEOUT_S", "60")
    for bad_retries in ("0", "-1", "abc"):
        monkeypatch.setenv("EVAL_LLM_MAX_RETRIES", bad_retries)
        with pytest.raises(ValueError):
            eval_llm.make_model()


def test_uc02_default_llm_sets_bounded_timeout_and_retries(monkeypatch: pytest.MonkeyPatch):
    """UC-02 _default_llm configures explicit bounded timeout and max_retries."""
    from agents.uc02_faq import agent as uc02_agent

    captured: dict = {}

    class FakeChatOpenAI:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("LLM_TIMEOUT_SECONDS", raising=False)
    monkeypatch.delenv("LLM_MAX_RETRIES", raising=False)
    monkeypatch.setitem(sys.modules, "langchain_openai", SimpleNamespace(ChatOpenAI=FakeChatOpenAI))

    uc02_agent._default_llm()
    assert captured["timeout"] == 120.0
    assert captured["max_retries"] == 2
    assert 1 <= captured["max_retries"] <= 3


def test_kb_reset_delete_storage_logs_warning_on_exceptions(caplog: pytest.LogCaptureFixture):
    """KBReset._delete_storage logs WARNING when Qdrant or S3 cleanup raises."""
    from evals.harness.kb import KBReset

    kb = KBReset()
    mock_pipe = MagicMock()
    mock_pipe.vector_store.get_workspace_collection_name.return_value = "ws-eval-x"
    mock_pipe.vector_store._client.delete_collection.side_effect = RuntimeError("qdrant down")
    mock_pipe.document_store.get_workspace_bucket.return_value = "ws-eval-x"
    mock_pipe.document_store._s3.get_paginator.side_effect = RuntimeError("s3 down")
    kb._pipeline = mock_pipe

    with caplog.at_level(logging.WARNING, logger="evals.harness.kb"):
        caplog.clear()
        kb._delete_storage("eval-x")
        warn_msgs = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
        assert len(warn_msgs) == 2
        assert any("qdrant down" in m for m in warn_msgs)
        assert any("s3 down" in m for m in warn_msgs)


def test_meter_scoping_and_slowest_turns():
    """Meter supports reset/scoping per suite and reports latency_s_max and slowest_turns."""
    from evals.harness.metrics import Meter

    meter = Meter()
    with meter.turn("c1"):
        pass
    with meter.turn("c2"):
        pass
    s1 = meter.summary()
    assert s1["turns"] == 2
    assert s1["latency_s_max"] is not None
    assert len(s1["slowest_turns"]) == 2
    assert s1["slowest_turns"][0]["case_id"] in ("c1", "c2")

    meter.reset()
    with meter.turn("c3"):
        pass
    s2 = meter.summary()
    assert s2["turns"] == 1
    assert [t["case_id"] for t in s2["slowest_turns"]] == ["c3"]


def test_run_metadata_records_started_at_finished_at_duration_and_session_id():
    """run_metadata preserves started_at, computes finished_at and duration_s, and stores session_id."""
    from datetime import datetime, timedelta

    from evals.harness.report import run_metadata

    t0 = (datetime.now().astimezone() - timedelta(seconds=5)).isoformat(timespec="seconds")
    meta = run_metadata("t", "offline", None, ["uc02"], started_at=t0, session_id="eval-sess-9")
    assert meta["started_at"] == t0
    assert meta["finished_at"] is not None
    assert meta["duration_s"] >= 4.0
    assert meta["session_id"] == "eval-sess-9"


def test_run_cli_creates_eval_log_and_clamps_third_party_loggers(
    tmp_path, monkeypatch: pytest.MonkeyPatch
):
    """evals.run creates eval.log before completion, clamps third-party loggers, and writes session_id."""
    import json

    from evals import run as eval_run

    monkeypatch.setattr(eval_run, "dataset_report", lambda: ([], []))
    monkeypatch.setattr(eval_run, "verify", lambda: [])

    fake_mod = SimpleNamespace(
        run=lambda ctx: eval_run.SuiteResult("uc02", "UC-02").finalize()
    )
    monkeypatch.setattr(eval_run.importlib, "import_module", lambda name: fake_mod)

    rc = eval_run.main(["--uc", "uc02", "--offline", "--out", str(tmp_path)])
    assert rc == 0
    log_file = tmp_path / "eval.log"
    assert log_file.is_file()
    log_text = log_file.read_text(encoding="utf-8")
    assert "[INFO]" in log_text
    for noisy in ("httpx", "httpcore", "openai", "botocore", "urllib3", "qdrant_client"):
        assert logging.getLogger(noisy).level == logging.WARNING

    results = json.loads((tmp_path / "results.json").read_text(encoding="utf-8"))
    assert results["meta"]["session_id"]
    assert results["meta"]["started_at"]
    assert results["meta"]["finished_at"]
    assert results["meta"]["duration_s"] >= 0.0


def test_uc02_suite_preserves_completed_cases_on_mid_run_exception(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path
):
    """Mid-run exception in uc02.run preserves completed cases, prints progress, and records failing case_id."""
    from evals.harness.suites import uc02
    from evals.harness.suites.base import Ctx

    cases = [
        {
            "id": "CASE-1",
            "ev": "EV-POLICY-01",
            "workspace": "moc-mien-florist",
            "messages": [{"role": "customer", "text": "Giờ mở cửa?"}],
            "accept": [{"must_cite": True}],
            "gold_docs": ["doc1.md"],
            "expect_no_info": False,
        },
        {
            "id": "CASE-2",
            "ev": "EV-POLICY-01",
            "workspace": "moc-mien-florist",
            "messages": [{"role": "customer", "text": "Phí ship?"}],
            "accept": [{"must_cite": True}],
            "gold_docs": ["doc1.md"],
            "expect_no_info": False,
        },
    ]
    monkeypatch.setattr(uc02, "load_cases", lambda name: cases)
    monkeypatch.setattr(uc02, "verify_truth", lambda c: [])

    class FakeKB:
        def available(self):
            return True, ""

        def rebuild(self, ws, kb_setup=None):
            return f"eval-1-{ws}"

        def doc_ids(self, ns):
            return {"doc1.md"}

        def close(self):
            pass

    monkeypatch.setattr("evals.harness.kb.KBReset", FakeKB)

    class FakeAgent:
        def answer(self, q, history):
            if "Phí ship" in q:
                raise RuntimeError("mid-run boom")
            return {
                "reply": "Mở cửa 8h [1].",
                "citations": [{"doc_id": "doc1.md", "section": "s", "quote": "8h"}],
                "retrieved": [{"doc_id": "doc1.md", "chunk_index": 0, "text": "Mở cửa 8h"}],
                "reason": None,
            }

    monkeypatch.setattr(uc02, "load_uc02_factory", lambda: (lambda ws, ns, model, **_kw: FakeAgent()))

    ctx = Ctx(offline=True, tmp_root=tmp_path)
    ctx._model = (MagicMock(), "openai:fake")
    res = uc02.run(ctx)

    assert res.status == "failed"
    assert len(res.cases) == 1
    assert res.cases[0]["id"] == "CASE-1"
    assert any("CASE-2" in c.detail for c in res.checks if c.passed is False)
    out = capsys.readouterr().out
    assert "[1/2] CASE-1" in out
    assert "[kb] moc-mien-florist" in out
