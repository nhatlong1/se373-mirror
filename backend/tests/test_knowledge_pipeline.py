"""Unit and integration tests for the ingestion pipeline."""

from pathlib import Path
from unittest.mock import MagicMock

from services.knowledge.pipeline import IngestionPipeline
from services.knowledge.schemas import IngestionStatus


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

    assert status.status == IngestionStatus.ACTIVE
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

    assert status.status == IngestionStatus.ACTIVE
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
    mock_embedder.model_name = "dense"

    mock_doc_store = MagicMock()
    mock_doc_store.store_document.return_value = "documents/data.csv/versions/000001/content"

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
    assert status.status == IngestionStatus.ACTIVE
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
    mock_embedder.model_name = "dense"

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
    assert status.status == IngestionStatus.ACTIVE
    assert status.doc_id == "catalog.xlsx"

    # Verify that all upserted chunks have the same doc_id ("catalog.xlsx") and different indices
    upserted_chunks = mock_vector_store.upsert_chunks.call_args[0][1]
    assert len(upserted_chunks) == 2
    assert upserted_chunks[0].metadata.doc_id == "catalog.xlsx"
    assert upserted_chunks[1].metadata.doc_id == "catalog.xlsx"
    assert upserted_chunks[0].metadata.chunk_index == 0
    assert upserted_chunks[1].metadata.chunk_index == 1
    assert upserted_chunks[0].metadata.location == "Sheet1"
    assert upserted_chunks[1].metadata.location == "Sheet2"


def test_ingest_file_custom_version(tmp_path: Path):
    """Verify custom version integer is passed to chunk metadata and document store."""
    test_file = tmp_path / "policy_v2.md"
    test_file.write_text("# Updated Policy\nNew policy terms.", encoding="utf-8")

    mock_embedder = MagicMock()
    mock_embedder.embed_texts.return_value = [[0.1] * 768]
    mock_embedder.model_name = "dense"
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
        version=2,
    )
    assert status.status == IngestionStatus.ACTIVE

    # Verify store_document received version 2
    mock_doc_store.store_document.assert_called_once()
    assert mock_doc_store.store_document.call_args[1]["version"] == 2

    # Verify vector store received chunks with version 2
    upserted_chunks = mock_vector_store.upsert_chunks.call_args[0][1]
    assert upserted_chunks[0].metadata.version == 2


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
    """Verify bucket name <= 63 characters and S3 versioning storage layout."""
    import json

    from botocore.exceptions import ClientError

    from services.knowledge.document_store import DocumentStore

    # Verify bucket name length limit <= 63 chars for 60-character workspace_id
    long_ws_id = "a" * 60
    bucket_name = DocumentStore.get_workspace_bucket(long_ws_id)
    assert len(bucket_name) <= 63
    assert bucket_name == f"ws-{long_ws_id}"

    # Mock S3 client to verify S3 versioning layout
    mock_s3 = MagicMock()
    mock_s3.get_object.side_effect = ClientError({"Error": {"Code": "NoSuchKey"}}, "GetObject")
    doc_store = DocumentStore.__new__(DocumentStore)
    doc_store._s3 = mock_s3
    doc_store.region_name = "us-east-1"
    doc_store._known_buckets = set()
    doc_store._doc_locks = {}
    doc_store._doc_locks_guard = MagicMock()
    doc_store._doc_locks_guard.__enter__ = MagicMock(return_value=None)
    doc_store._doc_locks_guard.__exit__ = MagicMock(return_value=None)
    doc_store._ws_locks = {}
    doc_store._ws_locks_guard = MagicMock()
    doc_store._ws_locks_guard.__enter__ = MagicMock(return_value=None)
    doc_store._ws_locks_guard.__exit__ = MagicMock(return_value=None)
    doc_store.ensure_bucket_exists = MagicMock(return_value="ws-test-ws")

    doc_key = DocumentStore.get_doc_key("Chính sách bảo hành.md")
    content_key = doc_store.store_document(
        workspace_id="test-ws",
        doc_id="Chính sách bảo hành.md",
        version=1,
        filename="Chính sách bảo hành.md",
        content_bytes=b"sample content",
        actor="test",
    )

    assert content_key == f"documents/{doc_key}/versions/000001/content"
    put_keys = [call[1]["Key"] for call in mock_s3.put_object.call_args_list]
    assert f"documents/{doc_key}/versions/000001/content" in put_keys
    assert f"documents/{doc_key}/versions/000001/meta.json" in put_keys
    assert f"documents/{doc_key}/manifest.json" in put_keys
    assert "index.json" in put_keys
    assert any(k.startswith(f"audit/{doc_key}/") for k in put_keys)

    # Verify version in meta.json is strictly integer 1
    meta_call = next(call for call in mock_s3.put_object.call_args_list if call[1]["Key"].endswith("meta.json"))
    meta_body = json.loads(meta_call[1]["Body"])
    assert meta_body["version"] == 1
    assert isinstance(meta_body["version"], int)
    assert meta_body["doc_id"] == "Chính sách bảo hành.md"


def test_ingest_synthetic_resources_end_to_end():
    """Verify dry-run ingestion of PDF, HTML, and Markdown test resources through the full pipeline."""
    res_dir = Path("tests/resources")
    pdf_file = res_dir / "facility_rules.pdf"
    html_file = res_dir / "19-huong-dan-cham-soc-hoa.html"
    md_file = res_dir / "faq_membership.md"

    pipeline = IngestionPipeline(dry_run=True)

    assert pdf_file.exists(), f"Missing synthetic test resource: {pdf_file}"
    pdf_status = pipeline.ingest_file(
        pdf_file, workspace_id="gym-center", actor="test"
    )
    assert pdf_status.status == IngestionStatus.ACTIVE
    assert pdf_status.chunks_count > 0

    assert html_file.exists(), f"Missing synthetic test resource: {html_file}"
    html_status = pipeline.ingest_file(
        html_file, workspace_id="moc-mien", actor="test"
    )
    assert html_status.status == IngestionStatus.ACTIVE
    assert html_status.chunks_count > 0

    assert md_file.exists(), f"Missing synthetic test resource: {md_file}"
    md_status = pipeline.ingest_file(
        md_file, workspace_id="gym-center", actor="test"
    )
    assert md_status.status == IngestionStatus.ACTIVE
    assert md_status.chunks_count > 0


def test_ingest_file_synchronizes_metadata_from_frontmatter(tmp_path: Path):
    """Verify that IngestionPipeline strips frontmatter and does not let it override doc_id/version (F6)."""
    md_path = tmp_path / "original_filename.md"
    md_path.write_text(
        "---\n"
        "doc_id: FM-DOC-99\n"
        "title: Frontmatter Custom Title\n"
        "version: 3.5.0\n"
        "---\n\n"
        "# Tiêu Đề\n\n"
        "Nội dung văn bản.",
        encoding="utf-8",
    )
    pipeline = IngestionPipeline(dry_run=True)
    status = pipeline.ingest_file(
        md_path, workspace_id="ws-test", actor="tester", version=1
    )
    assert status.status == IngestionStatus.ACTIVE
    # doc_id is preserved from path/filename, frontmatter override is forbidden (F6)
    assert status.doc_id == "original_filename.md"
    assert status.chunks_count == 1


def test_html_ingestion_preserves_horizontal_rules(tmp_path: Path):
    """Verify HTML documents with horizontal rules are not stripped by frontmatter parser (F5/F8)."""
    html_file = tmp_path / "page.html"
    html_file.write_text(
        "<html><body><hr/><p>Nội dung quan trọng</p><hr/><p>Phần tiếp theo</p></body></html>",
        encoding="utf-8",
    )
    pipeline = IngestionPipeline(dry_run=True)
    status = pipeline.ingest_file(
        html_file, workspace_id="ws-test", actor="tester", version=1
    )
    assert status.status == IngestionStatus.ACTIVE
    assert status.chunks_count >= 1

