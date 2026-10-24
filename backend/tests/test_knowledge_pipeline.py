"""Unit and integration tests for the ingestion pipeline."""

from pathlib import Path
from unittest.mock import MagicMock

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
    mock_vector_store.delete_document_chunks.assert_called_once_with(
        "moc-mien-florist", "data.csv"
    )
    mock_vector_store.upsert_chunks.assert_called_once()
    mock_doc_store.store_document.assert_called_once()


def test_xlsx_ingestion_preserves_doc_id(tmp_path: Path):
    """Verify that multi-sheet XLSX documents keep uniform doc_id across chunks."""
    import openpyxl

    wb = openpyxl.Workbook()
    ws1 = wb.active
    ws1.title = "Sheet1"
    ws1.append(["Col1", "Col2"])
    ws1.append(["Val1", "Val2"])

    ws2 = wb.create_sheet("Sheet2")
    ws2.append(["ColA", "ColB"])
    ws2.append(["ValA", "ValB"])

    test_file = tmp_path / "catalog.xlsx"
    wb.save(test_file)

    mock_embedder = MagicMock()
    mock_embedder.embed_texts.return_value = [[0.1] * 768, [0.2] * 768]

    mock_doc_store = MagicMock()
    mock_vector_store = MagicMock()

    pipeline = IngestionPipeline(
        embedder=mock_embedder,
        document_store=mock_doc_store,
        vector_store=mock_vector_store,
        dry_run=False,
    )

    status = pipeline.ingest_file(
        test_file, workspace_id="test-ws", actor="test-runner"
    )
    assert status.status == "indexed"
    assert status.doc_id == "catalog.xlsx"

    # Verify that all upserted chunks have the same doc_id ("catalog.xlsx") and different indices
    upserted_chunks = mock_vector_store.upsert_chunks.call_args[0][1]
    assert len(upserted_chunks) == 2
    assert upserted_chunks[0].metadata.doc_id == "catalog.xlsx"
    assert upserted_chunks[1].metadata.doc_id == "catalog.xlsx"
    assert upserted_chunks[0].metadata.chunk_index == 0
    assert upserted_chunks[1].metadata.chunk_index == 1
    assert upserted_chunks[0].metadata.section == "Sheet1"
    assert upserted_chunks[1].metadata.section == "Sheet2"


def test_ingest_file_custom_version(tmp_path: Path):
    """Verify custom version string is passed to chunk metadata and document store."""
    test_file = tmp_path / "policy_v2.md"
    test_file.write_text("# Updated Policy\nNew policy terms.", encoding="utf-8")

    mock_embedder = MagicMock()
    mock_embedder.embed_texts.return_value = [[0.1] * 768]
    mock_doc_store = MagicMock()
    mock_vector_store = MagicMock()

    pipeline = IngestionPipeline(
        embedder=mock_embedder,
        document_store=mock_doc_store,
        vector_store=mock_vector_store,
        dry_run=False,
    )

    status = pipeline.ingest_file(
        test_file,
        workspace_id="test-ws",
        actor="reviewer",
        version="2.0.0",
    )
    assert status.status == "indexed"

    # Verify store_document received version "2.0.0"
    mock_doc_store.store_document.assert_called_once()
    assert mock_doc_store.store_document.call_args[1]["version"] == "2.0.0"

    # Verify vector store received chunks with version "2.0.0"
    upserted_chunks = mock_vector_store.upsert_chunks.call_args[0][1]
    assert upserted_chunks[0].metadata.version == "2.0.0"


def test_ingest_directory_recursive_subfolders(tmp_path: Path):
    """Verify that ingest_directory discovers files nested inside subdirectories."""
    sub_dir = tmp_path / "policies" / "shipping"
    sub_dir.mkdir(parents=True)
    doc1 = sub_dir / "ship.md"
    doc1.write_text("# Shipping Policy\nStandard shipping takes 2 days.", encoding="utf-8")
    doc2 = tmp_path / "root.md"
    doc2.write_text("# Root Doc\nRoot details.", encoding="utf-8")

    pipeline = IngestionPipeline(dry_run=True)
    report = pipeline.ingest_directory(tmp_path, workspace_id="test-ws", actor="test")

    assert report.total_documents == 2
    assert report.succeeded_documents == 2
    uris = [d.uri for d in report.documents]
    assert any("ship.md" in u for u in uris)
    assert any("root.md" in u for u in uris)


def test_document_store_workspace_bucket_and_unicode_metadata():
    """Verify bucket name <= 63 characters and metadata URL-encoding for non-ASCII doc_id."""
    from services.knowledge.document_store import DocumentStore

    # Verify bucket name length limit <= 63 chars for 64-character workspace_id
    long_ws_id = "a" * 64
    bucket_name = DocumentStore.get_workspace_bucket(long_ws_id)
    assert len(bucket_name) <= 63
    assert bucket_name.startswith("ws-")
    assert not bucket_name.endswith("-")

    # Mock S3 client to verify URL-encoding of non-ASCII metadata
    mock_s3 = MagicMock()
    doc_store = DocumentStore.__new__(DocumentStore)
    doc_store._s3 = mock_s3
    doc_store.region_name = "us-east-1"
    doc_store.ensure_bucket_exists = MagicMock(return_value="ws-test")

    doc_store.store_document(
        workspace_id="test-ws",
        doc_id="Chính sách bảo hành.md",
        version="1.0.0",
        filename="Chính sách bảo hành.md",
        content_bytes=b"sample content",
        actor="test",
    )

    mock_s3.put_object.assert_called()
    first_call_kwargs = mock_s3.put_object.call_args_list[0][1]
    assert "Metadata" in first_call_kwargs
    meta = first_call_kwargs["Metadata"]
    # doc_id must be ASCII / URL-encoded, containing no raw non-ASCII unicode
    assert meta["doc_id"].isascii()
    assert "%" in meta["doc_id"]


def test_ingest_synthetic_resources_end_to_end():
    """Verify dry-run ingestion of PDF, HTML, and Markdown test resources through the full pipeline."""
    res_dir = Path("tests/resources")
    pdf_file = res_dir / "facility_rules.pdf"
    html_file = res_dir / "19-huong-dan-cham-soc-hoa.html"
    md_file = res_dir / "faq_membership.md"

    pipeline = IngestionPipeline(dry_run=True)

    if pdf_file.exists():
        pdf_status = pipeline.ingest_file(
            pdf_file, workspace_id="gym_center", actor="test"
        )
        assert pdf_status.status == "indexed"
        assert pdf_status.chunks_count > 0

    if html_file.exists():
        html_status = pipeline.ingest_file(
            html_file, workspace_id="moc-mien", actor="test"
        )
        assert html_status.status == "indexed"
        assert html_status.chunks_count > 0

    if md_file.exists():
        md_status = pipeline.ingest_file(
            md_file, workspace_id="gym_center", actor="test"
        )
        assert md_status.status == "indexed"
        assert md_status.chunks_count > 0

