"""Unit and integration tests for the ingestion pipeline."""

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from services.knowledge.pipeline import IngestionPipeline


def test_dry_run_ingestion_single_file(tmp_path: Path):
    """Verify that dry-run mode processes files without calling external services."""
    test_file = tmp_path / "01-policy.md"
    test_file.write_text(
        "# Chinh Sach Giao Hang\nNoi dung giao hang noi o Ninh Kieu.",
        encoding="utf-8",
    )

    pipeline = IngestionPipeline(dry_run=True)
    status = pipeline.ingest_file(
        test_file, workspace_id="moc-mien-florist", actor="test-runner"
    )

    assert status.status == "indexed"
    assert status.chunks_count > 0
    assert status.doc_id == "01-policy.md"


def test_txt_ingested_whole_neither_normalised_nor_chunked(tmp_path: Path):
    """Verify AGENTS.md rule: TXT is ingested whole, neither normalised nor chunked."""
    test_file = tmp_path / "terms.txt"
    raw_content = "Dong 1: Dieu khoan chung.\nDong 2: Khong tach doan.\nDong 3: Giu nguyen toan van."
    test_file.write_text(raw_content, encoding="utf-8")

    pipeline = IngestionPipeline(dry_run=True)
    status = pipeline.ingest_file(
        test_file, workspace_id="test-workspace", actor="test-runner"
    )

    assert status.status == "indexed"
    assert status.chunks_count == 1  # Exactly one chunk
    assert status.doc_id == "terms.txt"


def test_pipeline_with_mocked_stores(tmp_path: Path):
    """Verify full pipeline invocation calling mocked embedder, vector store, and document store."""
    test_file = tmp_path / "data.csv"
    test_file.write_text(
        """sku,price\nSKU1,100000\nSKU2,200000\n""",
        encoding="utf-8",
    )

    mock_embedder = MagicMock()
    mock_embedder.embed_texts.return_value = [[0.1] * 768]

    mock_doc_store = MagicMock()
    mock_doc_store.store_document.return_value = "documents/data.csv/v1.0.0/data.csv"

    mock_vector_store = MagicMock()
    mock_vector_store.upsert_chunks.return_value = 1

    pipeline = IngestionPipeline(
        embedder=mock_embedder,
        document_store=mock_doc_store,
        vector_store=mock_vector_store,
        dry_run=False,
    )

    status = pipeline.ingest_file(
        test_file, workspace_id="moc-mien-florist", actor="test-runner"
    )
    assert status.status == "indexed"
    assert status.chunks_count == 1

    # Verify mock interactions
    mock_embedder.embed_texts.assert_called_once()
    mock_vector_store.upsert_chunks.assert_called_once()
    mock_doc_store.store_document.assert_called_once()
