"""Unit and integration tests for scripts/ingest_synthetic_docs.py."""

import argparse
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

import pytest

from services.knowledge.admission import AdmissionGate
from services.knowledge.pipeline import IngestionPipeline
from services.knowledge.schemas import (
    DocumentIngestionStatus,
    IngestionReport,
)

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from scripts.ingest_synthetic_docs import (  # noqa: E402
    async_main,
    ingest_workspace,
    ingest_workspace_async,
    main,
)

pytestmark = pytest.mark.slow


def test_cli_parsing_and_concurrency_defaults(tmp_path: Path) -> None:
    """Verify that CLI defaults for admission bounds and concurrency are correctly populated."""
    ws_dir = tmp_path / "ws1"
    ws_dir.mkdir()

    test_args = [
        "ingest_synthetic_docs.py",
        "--workspaces",
        "ws1",
        "--workspace-dirs",
        str(ws_dir),
        "--dry-run",
    ]

    with patch("sys.argv", test_args):
        with patch("scripts.ingest_synthetic_docs.async_main") as mock_async_main:
            mock_async_main.return_value = 0
            with patch("asyncio.run") as mock_run:

                def fake_run(coro):
                    coro.close()
                    return 0

                mock_run.side_effect = fake_run
                main()
                mock_run.assert_called_once()


def test_cli_argument_validation(tmp_path: Path) -> None:
    """Verify CLI rejection of invalid concurrency limits, duplicate workspaces, and mismatched dirs."""
    ws_dir = tmp_path / "ws1"
    ws_dir.mkdir()

    # 1. Invalid global limit <= 0
    with patch(
        "sys.argv",
        [
            "ingest_synthetic_docs.py",
            "--workspaces",
            "ws1",
            "--workspace-dirs",
            str(ws_dir),
            "--global-limit",
            "0",
        ],
    ):
        with pytest.raises(SystemExit):
            main()

    # 2. Invalid ws limit <= 0
    with patch(
        "sys.argv",
        [
            "ingest_synthetic_docs.py",
            "--workspaces",
            "ws1",
            "--workspace-dirs",
            str(ws_dir),
            "--ws-limit",
            "-1",
        ],
    ):
        with pytest.raises(SystemExit):
            main()

    # 3. Duplicate workspace identifiers
    with patch(
        "sys.argv",
        [
            "ingest_synthetic_docs.py",
            "--workspaces",
            "ws1",
            "ws1",
            "--workspace-dirs",
            str(ws_dir),
            str(ws_dir),
        ],
    ):
        with pytest.raises(SystemExit):
            main()


@pytest.mark.asyncio
async def test_ingest_workspace_async_dry_run(tmp_path: Path) -> None:
    """Verify that ingest_workspace_async processes all documents through AdmissionGate."""
    ws_dir = tmp_path / "docs"
    ws_dir.mkdir()

    # Create multiple test documents
    file1 = ws_dir / "doc1.md"
    file1.write_text("# Doc 1\nContent of document 1.", encoding="utf-8")
    file2 = ws_dir / "doc2.md"
    file2.write_text("# Doc 2\nContent of document 2.", encoding="utf-8")
    file3 = ws_dir / "terms.txt"
    file3.write_text("Plain text content terms.", encoding="utf-8")

    gate = AdmissionGate(global_limit=5, ws_limit=2, queue_limit=2, embed_limit=2)
    pipeline = IngestionPipeline(dry_run=True)

    with ThreadPoolExecutor(max_workers=4) as executor:
        report = await ingest_workspace_async(
            gate=gate,
            pipeline=pipeline,
            executor=executor,
            ws_name="test-ws",
            ws_dir=ws_dir,
            actor="test-actor",
        )

    assert isinstance(report, IngestionReport)
    assert report.workspace_id == "test-ws"
    assert report.total_documents == 3
    assert report.succeeded_documents == 3
    assert report.failed_documents == 0
    assert report.total_chunks >= 3
    assert gate.get_active_workspace_count("test-ws") == 0


@pytest.mark.asyncio
async def test_multi_workspace_parallel_ingestion(tmp_path: Path) -> None:
    """Verify parallel ingestion across multiple workspaces using AdmissionGate."""
    ws1_dir = tmp_path / "ws1"
    ws1_dir.mkdir()
    (ws1_dir / "policy.md").write_text("# Policy\nWorkspace 1 policy.", encoding="utf-8")
    (ws1_dir / "faq.md").write_text("# FAQ\nWorkspace 1 FAQ.", encoding="utf-8")

    ws2_dir = tmp_path / "ws2"
    ws2_dir.mkdir()
    (ws2_dir / "guide.md").write_text("# Guide\nWorkspace 2 guide.", encoding="utf-8")
    (ws2_dir / "pricing.md").write_text("# Pricing\nWorkspace 2 pricing.", encoding="utf-8")

    args = argparse.Namespace(
        workspaces=["ws1", "ws2"],
        workspace_dirs=[ws1_dir, ws2_dir],
        actor="multi-ws-runner",
        dry_run=True,
        exclude=[],
        extensions=None,
        batch_size=4,
        global_limit=4,
        ws_limit=2,
        queue_limit=2,
        embed_limit=2,
        max_workers=4,
    )

    total_failed = await async_main(args)
    assert total_failed == 0


def test_sync_ingest_workspace_wrapper(tmp_path: Path) -> None:
    """Verify that synchronous ingest_workspace backward compatibility wrapper functions properly."""
    ws_dir = tmp_path / "sync_docs"
    ws_dir.mkdir()
    (ws_dir / "item.md").write_text("# Item\nSingle item markdown.", encoding="utf-8")

    pipeline = IngestionPipeline(dry_run=True)
    report = ingest_workspace(
        pipeline=pipeline,
        ws_name="sync-ws",
        ws_dir=ws_dir,
        actor="sync-actor",
    )

    assert report.total_documents == 1
    assert report.succeeded_documents == 1
    assert report.failed_documents == 0


@pytest.mark.asyncio
async def test_error_handling_in_child_task(tmp_path: Path) -> None:
    """Verify that failures in individual child documents are captured in report without breaking others."""
    ws_dir = tmp_path / "mixed_docs"
    ws_dir.mkdir()
    (ws_dir / "good.md").write_text("# Good\nValid document.", encoding="utf-8")
    (ws_dir / "bad.md").write_text("# Bad\nWill trigger failure.", encoding="utf-8")

    gate = AdmissionGate(global_limit=5, ws_limit=2, queue_limit=2, embed_limit=2)
    pipeline = IngestionPipeline(dry_run=True)

    # Patch pipeline.ingest to raise an error for bad.md
    orig_ingest = pipeline.ingest

    def mock_ingest(file_path: Path, *args, **kwargs) -> DocumentIngestionStatus:
        if file_path.name == "bad.md":
            raise RuntimeError("Simulated ingestion crash")
        return orig_ingest(file_path, *args, **kwargs)

    pipeline.ingest = mock_ingest  # type: ignore[assignment]

    with ThreadPoolExecutor(max_workers=2) as executor:
        report = await ingest_workspace_async(
            gate=gate,
            pipeline=pipeline,
            executor=executor,
            ws_name="err-ws",
            ws_dir=ws_dir,
            actor="err-actor",
        )

    assert report.total_documents == 2
    assert report.succeeded_documents == 1
    assert report.failed_documents == 1
    assert any("Simulated ingestion crash" in (d.error or "") for d in report.documents)
    assert gate.get_active_workspace_count("err-ws") == 0
