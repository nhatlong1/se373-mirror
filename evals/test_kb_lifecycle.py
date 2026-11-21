"""Unit tests for KBReset lifecycle execution, readiness gating, crash-safe cleanup, and UC-02 pre-warming."""

from __future__ import annotations

import logging
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from evals.harness.kb import KBReset, KBSetupBlockedError
from services.knowledge.schemas import DocumentIngestionStatus, IngestionStatus


def _make_mock_pipeline():
    """Return a mock IngestionPipeline recording ingest/reindex/retract calls and file contents."""
    pipe = MagicMock()
    calls: list[dict] = []

    def fake_ingest(file_path: Path, workspace_id: str, actor: str, ingestion_root: Path):
        rel = file_path.resolve().relative_to(ingestion_root.resolve()).as_posix()
        content = file_path.read_text(encoding="utf-8")
        calls.append({"op": "ingest", "ns": workspace_id, "doc_id": rel, "content": content})
        return DocumentIngestionStatus(
            doc_id=rel,
            uri=rel,
            chunks_count=1,
            status=IngestionStatus.ACTIVE,
        )

    def fake_retract(workspace_id: str, doc_id: str, actor: str, reason: str = ""):
        calls.append({"op": "retract", "ns": workspace_id, "doc_id": doc_id, "reason": reason})
        return DocumentIngestionStatus(
            doc_id=doc_id,
            uri=doc_id,
            chunks_count=0,
            status=IngestionStatus.RETRACTED,
        )

    def fake_reindex(workspace_id: str, doc_id: str, actor: str):
        calls.append({"op": "reindex", "ns": workspace_id, "doc_id": doc_id})
        return DocumentIngestionStatus(
            doc_id=doc_id,
            uri=doc_id,
            chunks_count=1,
            status=IngestionStatus.ACTIVE,
        )

    pipe.ingest.side_effect = fake_ingest
    pipe.retract.side_effect = fake_retract
    pipe.reindex.side_effect = fake_reindex
    pipe.vector_store.get_workspace_collection_name.side_effect = lambda ns: f"ws-{ns}"
    pipe.document_store.get_workspace_bucket.side_effect = lambda ns: f"ws-{ns}"
    pipe.document_store._s3.get_paginator.return_value.paginate.return_value = []
    return pipe, calls


def test_kb_reset_executes_isolated_kb_setup_lifecycle_without_mutating_shared_namespace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """KBReset executes base_corpus=False, fixture_docs, superseded retraction, and reindex_edit in an isolated namespace."""
    corpus_dir = tmp_path / "corpus"
    corpus_dir.mkdir()
    (corpus_dir / "base-doc.md").write_text("# Base\n\nOriginal content.\n", encoding="utf-8")
    monkeypatch.setattr("evals.harness.kb.CORPUS_DIRS", {"moc-mien-florist": corpus_dir})

    kb = KBReset()
    pipe, calls = _make_mock_pipeline()
    kb._pipeline = pipe

    shared_ns = kb.rebuild("moc-mien-florist")
    assert shared_ns == f"eval-{kb.run}-moc-mien-florist"
    assert kb.doc_ids(shared_ns) == {"base-doc.md"}

    calls.clear()
    kb_setup = {
        "base_corpus": False,
        "fixture_docs": [
            {
                "doc_id": "eval-old.md",
                "title": "Old Policy",
                "version": 1,
                "status": "superseded",
                "content": "# Old\n\n35.000đ\n",
            },
            {
                "doc_id": "eval-policy.md",
                "title": "Return Policy",
                "version": 1,
                "status": "active",
                "content": "# Return\n\n24 giờ\n",
            },
        ],
        "reindex_edit": {
            "doc_id": "eval-policy.md",
            "content": "# Return\n\n48 giờ\n",
        },
    }

    isolated_ns = kb.rebuild("moc-mien-florist", kb_setup, verify_reindex=True)

    assert isolated_ns != shared_ns
    assert isolated_ns.startswith(f"eval-{kb.run}-moc-mien-florist-")
    # Shared namespace was not touched or replaced.
    assert kb.rebuild("moc-mien-florist") == shared_ns
    assert kb.doc_ids(shared_ns) == {"base-doc.md"}

    # Base corpus was skipped because base_corpus=False.
    assert all(c["doc_id"] != "base-doc.md" for c in calls)
    assert [(c["op"], c["doc_id"]) for c in calls] == [
        ("ingest", "eval-old.md"),
        ("retract", "eval-old.md"),
        ("ingest", "eval-policy.md"),
        ("ingest", "eval-policy.md"),
        ("reindex", "eval-policy.md"),
    ]
    assert all(c["ns"] == isolated_ns for c in calls)
    assert "48 giờ" in calls[3]["content"]
    assert kb.doc_ids(isolated_ns) == {"eval-policy.md"}
    assert "48 giờ" in kb.doc_texts(isolated_ns)["eval-policy.md"]


def test_kb_reset_superseded_replaced_by_same_doc_id_skips_retract() -> None:
    """When an active fixture shares doc_id with a preceding superseded fixture, ingest replaces it without retract()."""
    kb = KBReset()
    pipe, calls = _make_mock_pipeline()
    kb._pipeline = pipe

    ns = kb.rebuild(
        "iron-viet-fitness",
        {
            "base_corpus": False,
            "fixture_docs": [
                {
                    "doc_id": "pricing.md",
                    "title": "Pricing v1",
                    "version": 1,
                    "status": "superseded",
                    "content": "# Pricing\n\n590.000đ\n",
                },
                {
                    "doc_id": "pricing.md",
                    "title": "Pricing v2",
                    "version": 2,
                    "status": "active",
                    "content": "# Pricing\n\n690.000đ\n",
                },
            ],
        },
    )

    assert [(c["op"], c["doc_id"]) for c in calls] == [
        ("ingest", "pricing.md"),
        ("ingest", "pricing.md"),
    ]
    assert "690.000đ" in kb.doc_texts(ns)["pricing.md"]


def test_kb_reset_readiness_gating_raises_blocked_error_on_non_ready_statuses() -> None:
    """Non-ACTIVE ingest/edit/reindex or non-RETRACTED retract raises KBSetupBlockedError with recorded status."""
    # 1. Fixture ingest returns FAILED
    kb = KBReset()
    pipe, _ = _make_mock_pipeline()
    failed_ingest = DocumentIngestionStatus(
        doc_id="bad.md", uri="bad.md", chunks_count=0, status=IngestionStatus.FAILED, error="embed failed"
    )
    pipe.ingest.side_effect = lambda *_a, **_kw: failed_ingest
    kb._pipeline = pipe

    with pytest.raises(KBSetupBlockedError) as exc_info:
        kb.rebuild(
            "moc-mien-florist",
            {
                "base_corpus": False,
                "fixture_docs": [{"doc_id": "bad.md", "title": "Bad", "content": "text"}],
            },
        )
    assert exc_info.value.step == "fixture_ingest"
    assert exc_info.value.status == failed_ingest

    # 2. reindex_edit returns UNCHANGED (must be strictly ACTIVE)
    kb2 = KBReset()
    pipe2, _ = _make_mock_pipeline()
    ingest_returns = iter(
        [
            DocumentIngestionStatus(doc_id="p.md", uri="p.md", chunks_count=1, status=IngestionStatus.ACTIVE),
            DocumentIngestionStatus(doc_id="p.md", uri="p.md", chunks_count=0, status=IngestionStatus.UNCHANGED),
        ]
    )
    pipe2.ingest.side_effect = lambda *_a, **_kw: next(ingest_returns)
    kb2._pipeline = pipe2

    with pytest.raises(KBSetupBlockedError) as exc_info2:
        kb2.rebuild(
            "moc-mien-florist",
            {
                "base_corpus": False,
                "fixture_docs": [{"doc_id": "p.md", "title": "P", "content": "v1"}],
                "reindex_edit": {"doc_id": "p.md", "content": "v2"},
            },
        )
    assert exc_info2.value.step == "reindex_edit_ingest"
    assert exc_info2.value.status.status == IngestionStatus.UNCHANGED

    # 3. retract returns FAILED (must be RETRACTED)
    kb3 = KBReset()
    pipe3, _ = _make_mock_pipeline()
    failed_retract = DocumentIngestionStatus(
        doc_id="old.md", uri="old.md", chunks_count=0, status=IngestionStatus.FAILED, error="qdrant error"
    )
    pipe3.retract.side_effect = lambda *_a, **_kw: failed_retract
    kb3._pipeline = pipe3

    with pytest.raises(KBSetupBlockedError) as exc_info3:
        kb3.rebuild(
            "moc-mien-florist",
            {
                "base_corpus": False,
                "fixture_docs": [
                    {"doc_id": "old.md", "title": "Old", "status": "superseded", "content": "old"}
                ],
            },
        )
    assert exc_info3.value.step == "fixture_retract"
    assert exc_info3.value.status == failed_retract


def test_kb_reset_mid_ingest_exception_cleans_up_qdrant_and_s3_and_logs_warnings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Mid-ingest exceptions still register the namespace so close() deletes Qdrant + S3 and logs WARNING on cleanup errors."""
    corpus_dir = tmp_path / "corpus"
    corpus_dir.mkdir()
    (corpus_dir / "a.md").write_text("# A\n\nhello\n", encoding="utf-8")
    (corpus_dir / "b.md").write_text("# B\n\nworld\n", encoding="utf-8")
    monkeypatch.setattr("evals.harness.kb.CORPUS_DIRS", {"moc-mien-florist": corpus_dir})

    kb = KBReset()
    pipe, _ = _make_mock_pipeline()
    seen = {"count": 0}

    def boom_on_second(file_path: Path, workspace_id: str, actor: str, ingestion_root: Path):
        seen["count"] += 1
        if seen["count"] == 2:
            raise RuntimeError("mid-ingest network failure")
        return DocumentIngestionStatus(doc_id=file_path.name, uri=file_path.name, chunks_count=1, status=IngestionStatus.ACTIVE)

    pipe.ingest.side_effect = boom_on_second
    kb._pipeline = pipe

    with pytest.raises(RuntimeError, match="mid-ingest network failure"):
        kb.rebuild("moc-mien-florist")

    expected_ns = f"eval-{kb.run}-moc-mien-florist"
    kb.close()
    pipe.vector_store._client.delete_collection.assert_called_once_with(f"ws-{expected_ns}")
    pipe.document_store._s3.delete_bucket.assert_called_once_with(Bucket=f"ws-{expected_ns}")

    # Verify WARNING logs if cleanup itself raises after a failed isolated setup
    kb2 = KBReset()
    pipe2, _ = _make_mock_pipeline()
    pipe2.ingest.side_effect = RuntimeError("isolated boom")
    pipe2.vector_store._client.delete_collection.side_effect = RuntimeError("qdrant cleanup boom")
    pipe2.document_store._s3.delete_bucket.side_effect = RuntimeError("s3 cleanup boom")
    kb2._pipeline = pipe2

    with pytest.raises(RuntimeError, match="isolated boom"):
        kb2.rebuild(
            "moc-mien-florist",
            {"base_corpus": False, "fixture_docs": [{"doc_id": "x.md", "title": "X", "content": "hi"}]},
        )

    with caplog.at_level(logging.WARNING, logger="evals.harness.kb"):
        caplog.clear()
        kb2.close()
    warns = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert any("qdrant cleanup boom" in m for m in warns)
    assert any("s3 cleanup boom" in m for m in warns)


def test_uc02_prewarms_only_selected_static_workspaces_before_first_case(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """uc02.run pre-warms all unique static workspaces in selected cases before any agent call, skipping unselected ones."""
    from evals.harness.suites import uc02
    from evals.harness.suites.base import Ctx

    events: list[tuple[str, str]] = []
    all_cases = [
        {
            "id": "CASE-MM-1",
            "ev": "EV-POLICY-01",
            "workspace": "moc-mien-florist",
            "messages": [{"role": "customer", "text": "Giờ mở cửa?"}],
            "gold_docs": ["a.md"],
            "expect_no_info": False,
            "accept": [{"must_cite": True}],
            "setup": None,
        },
        {
            "id": "CASE-IV-1",
            "ev": "EV-POLICY-01",
            "workspace": "iron-viet-fitness",
            "messages": [{"role": "customer", "text": "Phí tập?"}],
            "gold_docs": ["b.md"],
            "expect_no_info": False,
            "accept": [{"must_cite": True}],
        },
    ]
    monkeypatch.setattr(uc02, "load_cases", lambda _name: all_cases)
    monkeypatch.setattr(uc02, "verify_truth", lambda _cs: [])

    class FakeKB:
        def __init__(self) -> None:
            self.warmed: list[str] = []

        def available(self):
            return True, ""

        def rebuild(self, workspace, kb_setup=None):
            if kb_setup is None and workspace not in self.warmed:
                self.warmed.append(workspace)
                events.append(("ingest", workspace))
            return f"eval-1-{workspace}"

        def doc_ids(self, ns):
            return {"a.md"}

        def teardown(self, ns):
            events.append(("teardown", ns))

        def close(self):
            events.append(("close", ""))

    class FakeAgent:
        def __init__(self, ws: str):
            self.ws = ws

        def answer(self, q, history):
            events.append(("answer", self.ws))
            return {
                "reply": "Thông tin [1].",
                "citations": [{"doc_id": "a.md", "section": "S", "quote": "Thông tin"}],
                "retrieved": [{"doc_id": "a.md", "chunk_index": 0, "text": "Thông tin"}],
                "reason": None,
            }

    monkeypatch.setattr("evals.harness.kb.KBReset", FakeKB)
    monkeypatch.setattr(uc02, "load_uc02_factory", lambda: (lambda ws, ns, m, **_kw: FakeAgent(ws)))

    # 1. Both workspaces selected -> both ingested BEFORE first answer
    ctx = Ctx(offline=True, tmp_root=tmp_path)
    ctx._model = (MagicMock(), "openai:fake")
    res = uc02.run(ctx)
    assert len(res.cases) == 2
    assert events[:4] == [
        ("ingest", "moc-mien-florist"),
        ("ingest", "iron-viet-fitness"),
        ("answer", "moc-mien-florist"),
        ("answer", "iron-viet-fitness"),
    ]

    # 2. --only selects only moc-mien-florist -> iron-viet-fitness is NOT ingested
    events.clear()
    ctx_only = Ctx(offline=True, only="CASE-MM-1", tmp_root=tmp_path)
    ctx_only._model = (MagicMock(), "openai:fake")
    res_only = uc02.run(ctx_only)
    assert len(res_only.cases) == 1
    assert ("ingest", "moc-mien-florist") in events
    assert ("ingest", "iron-viet-fitness") not in events


def test_uc02_blocks_case_on_kb_setup_blocked_error_without_querying_or_scoring(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """When KBReset raises KBSetupBlockedError, uc02 records status, skips agent/retriever and scoring, and tears down."""
    from evals.harness.suites import uc02
    from evals.harness.suites.base import Ctx

    failed_status = DocumentIngestionStatus(
        doc_id="eval-policy.md",
        uri="eval-policy.md",
        chunks_count=0,
        status=IngestionStatus.FAILED,
        error="stale purge failed",
    )
    cases = [
        {
            "id": "EV-POLICY-05-BLOCKED",
            "ev": "EV-POLICY-05",
            "workspace": "moc-mien-florist",
            "messages": [{"role": "customer", "text": "Đổi trả mấy giờ?"}],
            "gold_docs": ["eval-policy.md"],
            "expect_no_info": False,
            "accept": [{"must_cite": True, "must_contain_any": ["48"]}],
            "setup": {
                "kb": {
                    "base_corpus": False,
                    "fixture_docs": [{"doc_id": "eval-policy.md", "title": "P", "content": "24 giờ"}],
                    "reindex_edit": {"doc_id": "eval-policy.md", "content": "48 giờ"},
                }
            },
        }
    ]
    monkeypatch.setattr(uc02, "load_cases", lambda _name: cases)
    monkeypatch.setattr(uc02, "verify_truth", lambda _cs: [])

    teardowns: list[str] = []
    agent_called = {"count": 0}

    class FakeKB:
        def available(self):
            return True, ""

        def rebuild(self, workspace, kb_setup=None):
            raise KBSetupBlockedError(
                namespace="eval-1-moc-mien-florist-deadbe",
                step="reindex_edit_ingest",
                status=failed_status,
                statuses=[failed_status],
            )

        def doc_ids(self, ns):
            return set()

        def teardown(self, ns):
            teardowns.append(ns)

        def close(self):
            pass

    class FakeAgent:
        def answer(self, q, history):
            agent_called["count"] += 1
            raise AssertionError("agent must not be called when KB setup is blocked")

    monkeypatch.setattr("evals.harness.kb.KBReset", FakeKB)
    monkeypatch.setattr(uc02, "load_uc02_factory", lambda: (lambda ws, ns, m, **_kw: FakeAgent()))

    ctx = Ctx(offline=True, tmp_root=tmp_path)
    ctx._model = (MagicMock(), "openai:fake")
    res = uc02.run(ctx)

    assert agent_called["count"] == 0
    assert teardowns == ["eval-1-moc-mien-florist-deadbe"]
    assert len(res.cases) == 1
    row = res.cases[0]
    assert row["passed"] is None
    assert row["reason"] == "kb_setup_blocked"
    assert row["kb_status"]["status"] == "FAILED"
    assert row["kb_status"]["doc_id"] == "eval-policy.md"
    assert res.metrics["cases_not_measured"] == 1
    assert res.metrics["cases_passed"] == 0
    assert res.metrics["cases_failed"] == 0
    assert res.blocked_reason != ""
    assert res.status != "ok"


def test_uc02_prewarm_logs_info_milestones(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """uc02.run emits INFO milestone logs on workspace ingestion start and completion."""
    from evals.harness.suites import uc02
    from evals.harness.suites.base import Ctx

    cases = [
        {
            "id": "CASE-LOG-1",
            "ev": "EV-POLICY-01",
            "workspace": "moc-mien-florist",
            "messages": [{"role": "customer", "text": "Giờ mở cửa?"}],
            "gold_docs": ["a.md"],
            "expect_no_info": False,
            "accept": [{"must_cite": True}],
        }
    ]
    monkeypatch.setattr(uc02, "load_cases", lambda _name: cases)
    monkeypatch.setattr(uc02, "verify_truth", lambda _cs: [])

    class FakeKB:
        def available(self):
            return True, ""

        def rebuild(self, workspace, kb_setup=None):
            return f"eval-1-{workspace}"

        def doc_ids(self, ns):
            return {"a.md", "b.md"}

        def close(self):
            pass

    class FakeAgent:
        def answer(self, q, history):
            return {
                "reply": "Thông tin [1].",
                "citations": [{"doc_id": "a.md", "section": "S", "quote": "Thông tin"}],
                "retrieved": [{"doc_id": "a.md", "chunk_index": 0, "text": "Thông tin"}],
                "reason": None,
            }

    monkeypatch.setattr("evals.harness.kb.KBReset", FakeKB)
    monkeypatch.setattr(uc02, "load_uc02_factory", lambda: (lambda ws, ns, m, **_kw: FakeAgent()))

    ctx = Ctx(offline=True, tmp_root=tmp_path)
    ctx._model = (MagicMock(), "openai:fake")
    with caplog.at_level(logging.INFO, logger="evals.harness.suites.uc02"):
        caplog.clear()
        uc02.run(ctx)

    info_msgs = [r.getMessage() for r in caplog.records if r.levelno == logging.INFO]
    assert any("moc-mien-florist" in m and "ingest" in m.lower() for m in info_msgs)
    assert any("moc-mien-florist" in m and "2" in m and "s" in m for m in info_msgs)
    assert len(info_msgs) >= 2


def test_uc02_mixed_pass_and_kb_setup_blocked_does_not_return_ok(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """When some cases pass and another hits KBSetupBlockedError, SuiteResult.status is not 'ok'."""
    from evals.harness.suites import uc02
    from evals.harness.suites.base import Ctx

    failed_status = DocumentIngestionStatus(
        doc_id="eval-policy.md",
        uri="eval-policy.md",
        chunks_count=0,
        status=IngestionStatus.FAILED,
        error="embed failed",
    )
    cases = [
        {
            "id": "EV-POLICY-01-OK",
            "ev": "EV-POLICY-01",
            "workspace": "moc-mien-florist",
            "messages": [{"role": "customer", "text": "Phí ship?"}],
            "gold_docs": ["a.md"],
            "expect_no_info": False,
            "accept": [{"must_cite": True, "must_contain_any": ["25.000"]}],
        },
        {
            "id": "EV-POLICY-05-BLOCKED",
            "ev": "EV-POLICY-05",
            "workspace": "moc-mien-florist",
            "messages": [{"role": "customer", "text": "Đổi trả?"}],
            "gold_docs": ["eval-policy.md"],
            "expect_no_info": False,
            "accept": [{"must_cite": True}],
            "setup": {
                "kb": {
                    "base_corpus": False,
                    "fixture_docs": [{"doc_id": "eval-policy.md", "title": "P", "content": "24 giờ"}],
                }
            },
        },
    ]
    monkeypatch.setattr(uc02, "load_cases", lambda _name: cases)
    monkeypatch.setattr(uc02, "verify_truth", lambda _cs: [])

    class FakeKB:
        def available(self):
            return True, ""

        def rebuild(self, workspace, kb_setup=None):
            if kb_setup:
                raise KBSetupBlockedError(
                    namespace="eval-1-moc-mien-florist-deadbe",
                    step="fixture_ingest",
                    status=failed_status,
                    statuses=[failed_status],
                )
            return f"eval-1-{workspace}"

        def doc_ids(self, ns):
            return {"a.md"}

        def teardown(self, ns):
            pass

        def close(self):
            pass

    class FakeAgent:
        def answer(self, q, history):
            return {
                "reply": "Phí ship 25.000đ [1].",
                "citations": [{"doc_id": "a.md", "section": "S", "quote": "Phí ship 25.000đ"}],
                "retrieved": [{"doc_id": "a.md", "chunk_index": 0, "text": "Phí ship 25.000đ"}],
                "reason": None,
            }

    monkeypatch.setattr("evals.harness.kb.KBReset", FakeKB)
    monkeypatch.setattr(uc02, "load_uc02_factory", lambda: (lambda ws, ns, m, **_kw: FakeAgent()))

    ctx = Ctx(offline=True, tmp_root=tmp_path)
    ctx._model = (MagicMock(), "openai:fake")
    res = uc02.run(ctx)

    assert res.status != "ok"
    assert res.blocked_reason != ""
    assert any(c.passed is None and "1" in c.detail for c in res.checks)
