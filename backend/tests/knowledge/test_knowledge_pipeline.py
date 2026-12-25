"""Unit and integration tests for the ingestion pipeline."""

import json
from pathlib import Path
from typing import TYPE_CHECKING
from unittest.mock import MagicMock

import pytest
from test_knowledge_reporter import MockReporter

from services.knowledge.document_store import DocumentStore
from services.knowledge.embedder import EmbeddingSlotGate
from services.knowledge.pipeline import IngestionPipeline
from services.knowledge.schemas import (
    DocType,
    DocumentManifest,
    DocumentState,
    IngestionStatus,
    OperationErrorCode,
    OperationStage,
    OperationStatus,
    RawChunk,
    SparseVector,
)

if TYPE_CHECKING:
    from tests.conftest import FakeS3Client

pytestmark = pytest.mark.slow


def test_dry_run_ingestion_single_file(tmp_path: Path):
    """Verify that dry-run mode processes files without calling external services."""
    test_file = tmp_path / "01-policy.md"
    test_file.write_text(
        "# Chinh Sach Giao Hang\nNoi dung giao hang noi o Ninh Kieu.",
        encoding="utf-8",
    )

    pipeline = IngestionPipeline(dry_run=True)
    status = pipeline.ingest(
        test_file,
        workspace_id="moc-mien-florist",
        actor="test-runner",
        ingestion_root=tmp_path,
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
    status = pipeline.ingest(
        test_file,
        workspace_id="test-workspace",
        actor="test-runner",
        ingestion_root=tmp_path,
    )

    assert status.status == IngestionStatus.ACTIVE
    assert status.chunks_count == 1  # Exactly one chunk
    assert status.doc_id == "terms.txt"


def test_pipeline_with_mocked_stores(tmp_path: Path, fake_s3: "FakeS3Client"):
    """Verify full pipeline invocation calling mocked embedder, vector store, and document store."""
    test_file = tmp_path / "data.csv"
    test_file.write_text(
        """sku,price\nSKU1,100000\nSKU2,200000\n""",
        encoding="utf-8",
    )

    pipeline, mock_doc_store, mock_embedder, mock_vector_store = _create_test_pipeline(fake_s3)

    status = pipeline.ingest(
        test_file,
        workspace_id="moc-mien-florist",
        actor="test-runner",
        ingestion_root=tmp_path,
    )
    assert status.status == IngestionStatus.ACTIVE, status.error
    assert status.chunks_count == 1

    # Verify mock interactions (upsert then delete_stale_chunks, then record_indexed)
    mock_embedder.embed_texts.assert_called_once()
    mock_vector_store.upsert_chunks.assert_called_once()
    mock_vector_store.delete_stale_chunks.assert_called_once()
    doc_key = mock_doc_store.get_doc_key("data.csv")
    manifest = mock_doc_store.get_manifest("moc-mien-florist", doc_key)
    assert manifest is not None
    assert manifest.state == DocumentState.ACTIVE
    assert manifest.indexed_version == 1


def test_xlsx_ingestion_preserves_doc_id(tmp_path: Path, fake_s3: "FakeS3Client"):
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
    pipeline, _, _, mock_vector_store = _create_test_pipeline(fake_s3)

    status = pipeline.ingest(
        test_file,
        workspace_id="test-ws",
        actor="test-runner",
        ingestion_root=tmp_path,
    )
    assert status.status == IngestionStatus.ACTIVE, status.error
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


def test_ingest_file_custom_version(tmp_path: Path, fake_s3: "FakeS3Client"):
    """Verify incremental version allocation updates chunk metadata and document store."""
    test_file = tmp_path / "policy_v2.md"
    test_file.write_text("# Original Policy\nOriginal terms.", encoding="utf-8")

    pipeline, mock_doc_store, _, mock_vector_store = _create_test_pipeline(fake_s3)

    # Ingest version 1
    pipeline.ingest(
        test_file,
        workspace_id="test-ws",
        actor="author",
        ingestion_root=tmp_path,
    )

    # Update content and ingest version 2
    test_file.write_text("# Updated Policy\nNew policy terms v2.", encoding="utf-8")
    status = pipeline.ingest(
        test_file,
        workspace_id="test-ws",
        actor="reviewer",
        ingestion_root=tmp_path,
    )
    assert status.status == IngestionStatus.ACTIVE, status.error

    # Verify store_document stored version 2
    doc_key = mock_doc_store.get_doc_key("policy_v2.md")
    manifest = mock_doc_store.get_manifest("test-ws", doc_key)
    assert manifest is not None
    assert manifest.active_version == 2

    # Verify vector store received chunks with version 2
    upserted_chunks = mock_vector_store.upsert_chunks.call_args[0][1]
    assert upserted_chunks[0].metadata.version == 2


def test_ingest_directory_recursive_subfolders(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Verify that ingest_directory discovers files nested inside subdirectories."""
    monkeypatch.setenv("KB_INGEST_ROOT_DIR", str(tmp_path))
    ws_root = tmp_path / "test-ws"
    sub_dir = ws_root / "policies" / "shipping"
    sub_dir.mkdir(parents=True)
    doc1 = sub_dir / "ship.md"
    doc1.write_text("# Shipping Policy\nStandard shipping takes 2 days.", encoding="utf-8")
    doc2 = ws_root / "root.md"
    doc2.write_text("# Root Doc\nRoot details.", encoding="utf-8")

    pipeline = IngestionPipeline(dry_run=True)
    report = pipeline.ingest_directory(ws_root, workspace_id="test-ws", actor="test")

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
    res_dir = Path(__file__).parent.parent / "resources"
    pdf_file = res_dir / "facility_rules.pdf"
    html_file = res_dir / "19-huong-dan-cham-soc-hoa.html"
    md_file = res_dir / "faq_membership.md"

    pipeline = IngestionPipeline(dry_run=True)

    assert pdf_file.exists(), f"Missing synthetic test resource: {pdf_file}"
    pdf_status = pipeline.ingest(pdf_file, workspace_id="gym-center", actor="test", ingestion_root=res_dir)
    assert pdf_status.status == IngestionStatus.ACTIVE
    assert pdf_status.chunks_count > 0

    assert html_file.exists(), f"Missing synthetic test resource: {html_file}"
    html_status = pipeline.ingest(html_file, workspace_id="moc-mien", actor="test", ingestion_root=res_dir)
    assert html_status.status == IngestionStatus.ACTIVE
    assert html_status.chunks_count > 0

    assert md_file.exists(), f"Missing synthetic test resource: {md_file}"
    md_status = pipeline.ingest(md_file, workspace_id="gym-center", actor="test", ingestion_root=res_dir)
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
    status = pipeline.ingest(
        md_path,
        workspace_id="ws-test",
        actor="tester",
        ingestion_root=tmp_path,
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
    status = pipeline.ingest(
        html_file,
        workspace_id="ws-test",
        actor="tester",
        ingestion_root=tmp_path,
    )
    assert status.status == IngestionStatus.ACTIVE
    assert status.chunks_count >= 1


def _create_test_pipeline(fake_s3):
    from services.knowledge.document_store import DocumentStore
    from services.knowledge.schemas import SparseVector

    doc_store = DocumentStore(
        endpoint_url="http://fake-s3:8333",
        access_key="fake-key",
        secret_key="fake-secret",
        region_name="us-east-1",
    )
    doc_store._s3 = fake_s3

    mock_embedder = MagicMock()
    mock_embedder.slot_gate = EmbeddingSlotGate(capacity=2)
    mock_embedder.embed_texts.side_effect = lambda texts, *args, **kwargs: [[0.1] * 768 for _ in texts]
    mock_embedder.embed_sparse_texts.side_effect = lambda texts: [
        SparseVector(indices=[1], values=[1.0]) for _ in texts
    ]
    mock_embedder.model_name = "dense"

    mock_vector_store = MagicMock()
    mock_vector_store.upsert_chunks.return_value = 1

    pipeline = IngestionPipeline(
        embedder=mock_embedder,
        document_store=doc_store,
        vector_store=mock_vector_store,
        dry_run=False,
    )
    return pipeline, doc_store, mock_embedder, mock_vector_store


def test_pipeline_doc_id_relative_path_collision_guard(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Issues 13, 14, 15: ingest_directory must derive doc_id from relative path from root, not bare filename."""
    monkeypatch.setenv("KB_INGEST_ROOT_DIR", str(tmp_path))
    dir_path = tmp_path / "ws-test" / "docs"
    (dir_path / "hr").mkdir(parents=True)
    (dir_path / "sales").mkdir(parents=True)
    (dir_path / "hr" / "policy.md").write_text("# HR Policy", encoding="utf-8")
    (dir_path / "sales" / "policy.md").write_text("# Sales Policy", encoding="utf-8")

    pipeline = IngestionPipeline(dry_run=True)
    report = pipeline.ingest_directory(dir_path, workspace_id="ws-test", actor="tester")

    assert report.total_documents == 2
    doc_ids = {doc.doc_id for doc in report.documents}
    assert "hr/policy.md" in doc_ids
    assert "sales/policy.md" in doc_ids
    assert "policy.md" not in doc_ids


def test_pipeline_reingest_identical_content_returns_unchanged(tmp_path: Path, fake_s3: "FakeS3Client"):
    """Issues 1, 2: Re-ingesting identical content must return UNCHANGED and not allocate a new version."""
    pipeline, _doc_store, _, _mock_vec = _create_test_pipeline(fake_s3)

    file_path = tmp_path / "leave.md"
    file_path.write_text("# Leave Policy\nContent here.", encoding="utf-8")

    # 1. First ingest -> ACTIVE (v1)
    status1 = pipeline.ingest(file_path, workspace_id="ws-test", actor="tester", ingestion_root=tmp_path)
    assert status1.status == IngestionStatus.ACTIVE

    # 2. Second ingest of identical file -> UNCHANGED
    status2 = pipeline.ingest(file_path, workspace_id="ws-test", actor="tester", ingestion_root=tmp_path)
    assert status2.status == IngestionStatus.UNCHANGED
    assert status2.chunks_count == 0


def test_pipeline_ingest_directory_second_run_reports_unchanged(
    tmp_path: Path, fake_s3: "FakeS3Client", monkeypatch: pytest.MonkeyPatch
):
    """Issue 3: Second run of ingest_directory on unchanged directory must report all documents as UNCHANGED."""
    monkeypatch.setenv("KB_INGEST_ROOT_DIR", str(tmp_path))
    pipeline, _, _, _ = _create_test_pipeline(fake_s3)

    dir_path = tmp_path / "ws-test" / "knowledge"
    dir_path.mkdir(parents=True)
    (dir_path / "a.md").write_text("# Document A", encoding="utf-8")
    (dir_path / "b.md").write_text("# Document B", encoding="utf-8")

    # First run: all ACTIVE
    report1 = pipeline.ingest_directory(dir_path, workspace_id="ws-test", actor="tester")
    assert report1.total_documents == 2
    assert report1.succeeded_documents == 2
    assert report1.failed_documents == 0

    # Second run: all UNCHANGED, 0 failures
    report2 = pipeline.ingest_directory(dir_path, workspace_id="ws-test", actor="tester")
    assert report2.total_documents == 2
    assert report2.failed_documents == 0
    for doc in report2.documents:
        assert doc.status == IngestionStatus.UNCHANGED


def test_pipeline_auto_allocates_version_and_resurrects_deleted(tmp_path: Path, fake_s3: "FakeS3Client"):
    """Issues 4, 16: Pipeline must auto-allocate latest_version + 1 on change and resurrect DELETED documents."""
    pipeline, doc_store, _, _ = _create_test_pipeline(fake_s3)

    file_path = tmp_path / "policy.md"
    file_path.write_text("# Policy v1", encoding="utf-8")

    # First ingest -> v1
    s1 = pipeline.ingest(file_path, workspace_id="ws-test", actor="tester", ingestion_root=tmp_path)
    assert s1.status == IngestionStatus.ACTIVE

    # Update content -> auto-allocates v2 without caller passing version
    file_path.write_text("# Policy v2 Updated", encoding="utf-8")
    s2 = pipeline.ingest(file_path, workspace_id="ws-test", actor="tester", ingestion_root=tmp_path)
    assert s2.status == IngestionStatus.ACTIVE

    manifest = doc_store.get_manifest("ws-test", doc_store.get_doc_key("policy.md"))
    assert manifest.latest_version == 2
    assert manifest.active_version == 2

    # Retract and Delete document
    doc_store.retract("ws-test", "policy.md", actor="admin")
    doc_store.delete_document("ws-test", "policy.md", actor="admin")

    # Re-ingest (resurrection): auto-allocates v3 (continuing counter)
    file_path.write_text("# Policy v3 Resurrected", encoding="utf-8")
    s3 = pipeline.ingest(file_path, workspace_id="ws-test", actor="tester", ingestion_root=tmp_path)
    assert s3.status == IngestionStatus.ACTIVE

    manifest3 = doc_store.get_manifest("ws-test", doc_store.get_doc_key("policy.md"))
    assert manifest3.latest_version == 3
    assert manifest3.state == DocumentState.ACTIVE


def test_pipeline_upserts_before_deleting_stale_and_calls_record_indexed(tmp_path: Path, fake_s3: "FakeS3Client"):
    """Issues 5, 17 (MODIFY 14): Pipeline must upsert first, delete stale points after, and call record_indexed."""
    pipeline, doc_store, _, mock_vector_store = _create_test_pipeline(fake_s3)

    call_order = []
    mock_vector_store.upsert_chunks.side_effect = lambda *args, **kwargs: call_order.append("upsert") or 1
    mock_vector_store.delete_document_chunks.side_effect = lambda *args, **kwargs: call_order.append("delete")
    mock_vector_store.delete_stale_chunks = MagicMock(side_effect=lambda *args, **kwargs: call_order.append("delete"))

    file_path = tmp_path / "guide.md"
    file_path.write_text("# Guide", encoding="utf-8")

    status = pipeline.ingest(file_path, workspace_id="ws-test", actor="tester", ingestion_root=tmp_path)
    assert status.status == IngestionStatus.ACTIVE

    # Invariant: upsert must precede delete, not delete-before-upsert (F1 / MODIFY 14)
    if "delete" in call_order:
        assert call_order.index("upsert") < call_order.index("delete")

    # Document must be ACTIVE in manifest (record_indexed was called)
    manifest = doc_store.get_manifest("ws-test", doc_store.get_doc_key("guide.md"))
    assert manifest.state == DocumentState.ACTIVE
    assert manifest.indexed_version == 1


def test_pipeline_rejects_whitespace_only_txt(tmp_path: Path):
    """Issue 13: Whitespace-only TXT must fail instead of becoming an active 1-chunk document."""
    file_path = tmp_path / "whitespace.txt"
    file_path.write_text("   \n\t  \r\n   ", encoding="utf-8")

    pipeline = IngestionPipeline(dry_run=True)
    status = pipeline.ingest(file_path, workspace_id="ws-test", actor="tester", ingestion_root=tmp_path)
    assert status.status == IngestionStatus.FAILED
    assert status.chunks_count == 0
    assert status.error is not None
    assert "empty" in status.error.lower() or "whitespace" in status.error.lower()


def test_pipeline_fails_zero_chunk_documents_before_any_write(tmp_path: Path, fake_s3: "FakeS3Client"):
    """Issue 12: Frontmatter-only MD or empty tables yielding 0 chunks must fail before any S3/Qdrant write."""
    pipeline, doc_store, _, mock_vector_store = _create_test_pipeline(fake_s3)

    # Frontmatter only, no body
    file_path = tmp_path / "fm_only.md"
    file_path.write_text("---\ntitle: Only Frontmatter\n---\n", encoding="utf-8")

    status = pipeline.ingest(file_path, workspace_id="ws-test", actor="tester", ingestion_root=tmp_path)
    assert status.status == IngestionStatus.FAILED
    assert status.chunks_count == 0

    # Ensure no S3 manifest written and no vector store upsert
    manifest = doc_store.get_manifest("ws-test", doc_store.get_doc_key("fm_only.md"))
    assert manifest is None
    mock_vector_store.upsert_chunks.assert_not_called()


def test_pipeline_strict_zip_and_embedding_dimension_guards(tmp_path: Path, fake_s3: "FakeS3Client"):
    """Issue 11: Embedding dimension != 768 or mismatched embedding count must fail before write."""
    pipeline, doc_store, mock_embedder, _mock_vector_store = _create_test_pipeline(fake_s3)

    # Simulate embedder returning fewer vectors than chunks
    mock_embedder.embed_texts.side_effect = None
    mock_embedder.embed_texts.return_value = []  # 0 embeddings for 1 chunk

    file_path = tmp_path / "doc.md"
    file_path.write_text("# Heading\nSome content here.", encoding="utf-8")

    status = pipeline.ingest(file_path, workspace_id="ws-test", actor="tester", ingestion_root=tmp_path)
    assert status.status == IngestionStatus.FAILED

    # Ensure no S3 write occurred
    manifest = doc_store.get_manifest("ws-test", doc_store.get_doc_key("doc.md"))
    assert manifest is None


def test_pipeline_ignores_frontmatter_doc_id_and_version(tmp_path: Path):
    """Issue 2: Frontmatter cannot set doc_id or version (pipeline responsibility)."""
    file_path = tmp_path / "policy.md"
    file_path.write_text(
        "---\ndoc_id: malicious_override\nversion: 999\ntitle: Legal Policy\n---\n# Header\nContent.",
        encoding="utf-8",
    )

    pipeline = IngestionPipeline(dry_run=True)
    status = pipeline.ingest(file_path, workspace_id="ws-test", actor="tester", ingestion_root=tmp_path)
    assert status.status == IngestionStatus.ACTIVE
    assert status.doc_id == "policy.md"


def test_pipeline_vector_upsert_failure_calls_record_index_failed_and_records_audit(
    tmp_path: Path, fake_s3: "FakeS3Client"
):
    """Issues 2, 3: Qdrant upsert failure must call record_index_failed, keeping STORED and recording audit."""
    import json

    from services.knowledge.schemas import AuditEventType, DocumentState

    pipeline, doc_store, _, mock_vector_store = _create_test_pipeline(fake_s3)
    mock_vector_store.upsert_chunks.side_effect = RuntimeError("Qdrant connection refused")

    file_path = tmp_path / "upsert_fail.md"
    file_path.write_text("# Upsert Fail Test\nContent to fail index.", encoding="utf-8")

    status = pipeline.ingest(file_path, workspace_id="ws-test", actor="tester", ingestion_root=tmp_path)
    assert status.status == IngestionStatus.FAILED

    # Document must exist in S3 with state STORED and last_error recorded
    doc_key = doc_store.get_doc_key("upsert_fail.md")
    manifest = doc_store.get_manifest("ws-test", doc_key)
    assert manifest is not None
    assert manifest.state == DocumentState.STORED
    assert manifest.last_error is not None
    assert manifest.last_error.stage == "index"
    assert "Qdrant connection refused" in manifest.last_error.message

    # Verify audit event for index_failed is emitted
    bucket = doc_store.get_workspace_bucket("ws-test")
    audit_keys = [k for k in fake_s3.buckets[bucket] if k.startswith(f"audit/{doc_key}/")]
    assert len(audit_keys) >= 2  # ingest and index_failed
    audits = [json.loads(fake_s3.buckets[bucket][k].decode("utf-8")) for k in audit_keys]
    assert any(ev.get("event") == AuditEventType.INDEX_FAILED for ev in audits)


def test_pipeline_embeds_breadcrumb_plus_page_content(tmp_path: Path, fake_s3: "FakeS3Client"):
    """Issue 5: Texts sent to embedder must include breadcrumb + page_content for all chunks, including TXT and CSV."""
    pipeline, _, mock_embedder, _ = _create_test_pipeline(fake_s3)

    # 1. TXT format
    txt_file = tmp_path / "notes.txt"
    txt_file.write_text("Line 1 content\nLine 2 content", encoding="utf-8")
    status_txt = pipeline.ingest(txt_file, workspace_id="ws-test", actor="tester", ingestion_root=tmp_path)
    assert status_txt.status == IngestionStatus.ACTIVE

    txt_embedded = mock_embedder.embed_texts.call_args[0][0]
    assert len(txt_embedded) == 1
    assert txt_embedded[0].startswith("notes.txt\n\n")

    # 2. CSV format
    csv_file = tmp_path / "items.csv"
    csv_file.write_text("id,name\n1,Hoa Hong\n2,Hoa Cuc\n", encoding="utf-8")
    status_csv = pipeline.ingest(csv_file, workspace_id="ws-test", actor="tester", ingestion_root=tmp_path)
    assert status_csv.status == IngestionStatus.ACTIVE

    csv_embedded = mock_embedder.embed_texts.call_args[0][0]
    assert len(csv_embedded) >= 1
    assert csv_embedded[0].startswith("items.csv\n\n")


def test_pipeline_ingest_directory_missing_path_returns_explicit_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Issue 6: Missing directory must return explicit failure, not all-zero empty report."""
    monkeypatch.setenv("KB_INGEST_ROOT_DIR", str(tmp_path))
    ws_root = tmp_path / "ws-test"
    ws_root.mkdir()
    non_existent = ws_root / "does_not_exist"
    pipeline = IngestionPipeline(dry_run=True)
    report = pipeline.ingest_directory(non_existent, workspace_id="ws-test", actor="tester")

    assert report.total_documents == 1
    assert report.failed_documents == 1
    assert len(report.documents) == 1
    assert report.documents[0].status == IngestionStatus.FAILED
    assert "Directory not found" in (report.documents[0].error or "")


def test_pipeline_ingest_directory_handles_unsupported_extensions_and_report_counts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Issues 7, 8: Directory ingest lists unsupported files as SKIPPED and accurately counts categories."""
    monkeypatch.setenv("KB_INGEST_ROOT_DIR", str(tmp_path))
    dir_path = tmp_path / "ws-test" / "mixed_docs"
    dir_path.mkdir(parents=True)
    (dir_path / "doc.md").write_text("# Valid Doc", encoding="utf-8")
    (dir_path / "unsupported.docx").write_bytes(b"dummy docx binary")
    (dir_path / "legacy.xls").write_bytes(b"dummy xls binary")

    pipeline = IngestionPipeline(dry_run=True)
    report = pipeline.ingest_directory(dir_path, workspace_id="ws-test", actor="tester")

    assert report.total_documents == 3
    skipped_docs = [d for d in report.documents if d.status == IngestionStatus.SKIPPED]
    assert len(skipped_docs) == 2
    assert any("unsupported.docx" in d.doc_id for d in skipped_docs)
    assert any("legacy.xls" in d.doc_id for d in skipped_docs)
    assert report.skipped_documents == 2


def test_pipeline_uri_hygiene_matches_doc_id_not_absolute_path(tmp_path: Path):
    """Issue 9: uri in status must not leak absolute host filesystem paths."""
    file_path = tmp_path / "hygiene_doc.md"
    file_path.write_text("# Policy\nContent here.", encoding="utf-8")

    pipeline = IngestionPipeline(dry_run=True)
    status = pipeline.ingest(
        file_path.resolve(),
        workspace_id="ws-test",
        actor="tester",
        ingestion_root=tmp_path,
    )

    assert status.uri == status.doc_id == "hygiene_doc.md"
    assert "C:" not in status.uri
    assert str(tmp_path) not in status.uri


def test_txt_embedding_failure_exits_cleanly_without_s3_or_qdrant_writes(tmp_path: Path, fake_s3: "FakeS3Client"):
    """Verify TXT ingestion cleanly exits on embedder failure without writing to S3 or Qdrant."""
    pipeline, doc_store, mock_embedder, mock_vector_store = _create_test_pipeline(fake_s3)

    # Simulate embedding failure (e.g., token limit exceeded or model error)
    mock_embedder.embed_texts.side_effect = RuntimeError(
        "Token sequence length 5000 exceeds maximum context length 512"
    )

    txt_file = tmp_path / "long_document.txt"
    txt_file.write_text("Very long text content without headings ...", encoding="utf-8")

    rep = MockReporter()
    status = pipeline.ingest(
        txt_file,
        workspace_id="ws-test",
        actor="tester",
        ingestion_root=tmp_path,
        reporter=rep,
    )

    # Clean failure reported with safe message (raw exception stays in logs)
    assert status.status == IngestionStatus.FAILED
    assert status.chunks_count == 0
    assert status.doc_id == "long_document.txt"
    assert status.error == "Embedding request failed for document 'long_document.txt'."
    assert rep.terminals[0][1]["failed_stage"] == OperationStage.EMBEDDED
    assert rep.terminals[0][1]["error"].code == OperationErrorCode.EMBED_REJECTED

    # Zero S3 objects written
    bucket = doc_store.get_workspace_bucket("ws-test")
    assert bucket not in fake_s3.buckets or len(fake_s3.buckets[bucket]) == 0

    # No Qdrant upsert attempted
    mock_vector_store.upsert_chunks.assert_not_called()


def test_ingest_file_path_derivation_and_signature_guards(tmp_path: Path):
    """Verify ingest_file derives doc_id from explicit ingestion_root, rejects traversal, and drops overrides."""
    root = tmp_path / "knowledge_root"
    nested_dir = root / "policies" / "hr"
    nested_dir.mkdir(parents=True)
    test_file = nested_dir / "leave.md"
    test_file.write_text("# Leave Policy", encoding="utf-8")

    pipeline = IngestionPipeline(dry_run=True)

    # 1. Derives relative POSIX doc_id from ingestion_root
    status = pipeline.ingest(
        test_file,
        workspace_id="test-ws",
        actor="tester",
        ingestion_root=root,
    )
    assert status.status == IngestionStatus.ACTIVE
    assert status.doc_id == "policies/hr/leave.md"

    # 2. Rejects path outside ingestion_root or traversal
    outside_file = tmp_path / "outside.md"
    outside_file.write_text("# Outside", encoding="utf-8")
    status_outside = pipeline.ingest(
        outside_file,
        workspace_id="test-ws",
        actor="tester",
        ingestion_root=root,
    )
    assert status_outside.status == IngestionStatus.FAILED
    assert "ingestion_root" in (status_outside.error or "").lower() or "outside" in (status_outside.error or "").lower()

    # 2b. Rejects in-root traversal
    in_root_traversal = root / "policies" / ".." / "policies" / "hr" / "leave.md"
    status_traversal = pipeline.ingest(
        in_root_traversal,
        workspace_id="test-ws",
        actor="tester",
        ingestion_root=root,
    )
    assert status_traversal.status == IngestionStatus.FAILED
    assert "traversal" in (status_traversal.error or "").lower()

    # 3. Drops version, custom_doc_id, and custom_title overrides from signature
    with pytest.raises(TypeError):
        pipeline.ingest(
            test_file,
            workspace_id="test-ws",
            actor="tester",
            ingestion_root=root,
            custom_doc_id="custom/id.md",  # type: ignore[call-arg]  # ty: ignore[unknown-argument]
        )

    with pytest.raises(TypeError):
        pipeline.ingest(
            test_file,
            workspace_id="test-ws",
            actor="tester",
            ingestion_root=root,
            version=2,  # type: ignore[call-arg]  # ty: ignore[unknown-argument]
        )

    with pytest.raises(TypeError):
        pipeline.ingest(
            test_file,
            workspace_id="test-ws",
            actor="tester",
            ingestion_root=root,
            custom_title="Custom Title",  # type: ignore[call-arg]  # ty: ignore[unknown-argument]
        )

    # 4. Requires explicit ingestion_root parameter
    with pytest.raises(TypeError):
        pipeline.ingest(  # ty: ignore[missing-argument]
            test_file,
            workspace_id="test-ws",
            actor="tester",
        )  # type: ignore[call-arg]


@pytest.fixture
def mock_reporter() -> MockReporter:
    """Provide a fresh MockReporter recording instance."""
    return MockReporter()


def _track_embed_semaphore(pipeline: IngestionPipeline, mock_embedder: MagicMock) -> list[int]:
    """Wrap mock_embedder.embed_texts to record slot_gate.active during execution."""
    acquired_during_embed: list[int] = []
    original_embed_texts = mock_embedder.embed_texts.side_effect

    def wrapped_embed_texts(texts, *args, **kwargs):
        with mock_embedder.slot_gate.batch_slot():
            acquired_during_embed.append(mock_embedder.slot_gate.active)
            return original_embed_texts(texts, *args, **kwargs)

    mock_embedder.embed_texts.side_effect = wrapped_embed_texts
    return acquired_during_embed


def _put_deleted_manifest(doc_store: DocumentStore, workspace_id: str, doc_id: str) -> str:
    """Seed a DELETED DocumentManifest directly into the fake S3 bucket for guard testing."""
    doc_key = doc_store.get_doc_key(doc_id)
    bucket = doc_store.ensure_bucket_exists(workspace_id)
    deleted_manifest = DocumentManifest(
        schema_version=1,
        workspace_id=workspace_id,
        doc_id=doc_id,
        doc_key=doc_key,
        doc_type=DocType.MARKDOWN,
        state=DocumentState.DELETED,
        latest_version=1,
        latest_sha256="abc",
        active_version=1,
        active_sha256="abc",
        created_at="2026-11-03T00:00:00Z",
        updated_at="2026-11-03T00:00:00Z",
    )
    doc_store._s3.put_object(
        Bucket=bucket,
        Key=f"documents/{doc_key}/manifest.json",
        Body=json.dumps(deleted_manifest.model_dump(mode="json")).encode("utf-8"),
    )
    return doc_key


def test_discrete_ingest_operation_workflow_and_embedding_cap(tmp_path: Path, fake_s3, mock_reporter: MockReporter):
    """Verify discrete ingest workflow:
    parse -> embed under E cap -> S3 write -> Qdrant upsert -> stale purge -> ACTIVE.
    """
    test_file = tmp_path / "policies" / "return.md"
    test_file.parent.mkdir(parents=True, exist_ok=True)
    test_file.write_text("# Chinh Sach Doi Tra\nNoi dung doi tra trong 7 ngay.", encoding="utf-8")

    pipeline, doc_store, mock_embedder, mock_vector_store = _create_test_pipeline(fake_s3)

    assert hasattr(pipeline.embedder, "slot_gate")
    assert isinstance(pipeline.embedder.slot_gate, EmbeddingSlotGate)
    assert pipeline.embedder.slot_gate.capacity == 2

    acquired_during_embed = _track_embed_semaphore(pipeline, mock_embedder)

    status = pipeline.ingest(
        file_path=test_file,
        workspace_id="moc-mien-florist",
        actor="test-runner",
        ingestion_root=tmp_path,
        reporter=mock_reporter,
    )

    assert status.status == IngestionStatus.ACTIVE
    assert status.doc_id == "policies/return.md"

    assert len(acquired_during_embed) == 1
    assert acquired_during_embed[0] == 1

    reported_stage_names = [s[0] for s in mock_reporter.stages]
    assert reported_stage_names == [
        OperationStage.PARSED,
        OperationStage.EMBEDDED,
        OperationStage.STORED,
        OperationStage.ACTIVE,
    ]

    assert len(mock_reporter.terminals) == 1
    term_status, term_kwargs = mock_reporter.terminals[0]
    assert term_status == OperationStatus.SUCCEEDED
    assert term_kwargs.get("stage") == OperationStage.ACTIVE
    assert term_kwargs.get("doc_state") == DocumentState.ACTIVE
    assert term_kwargs.get("version") == 1

    doc_key = doc_store.get_doc_key("policies/return.md")
    manifest = doc_store.get_manifest("moc-mien-florist", doc_key)
    assert manifest is not None
    assert manifest.state == DocumentState.ACTIVE
    assert manifest.active_version == 1
    assert manifest.indexed_version == 1

    mock_vector_store.upsert_chunks.assert_called_once()
    mock_vector_store.delete_stale_chunks.assert_called_once()


def test_discrete_ingest_duplicate_and_failure_reporting(tmp_path: Path, fake_s3):
    """Verify that discrete ingest reports UNCHANGED and INDEX_FAILED appropriately."""
    test_file = tmp_path / "policies" / "return.md"
    test_file.parent.mkdir(parents=True, exist_ok=True)
    test_file.write_text("# Chinh Sach Doi Tra\nNoi dung doi tra trong 7 ngay.", encoding="utf-8")

    pipeline, _doc_store, _mock_embedder, mock_vector_store = _create_test_pipeline(fake_s3)

    # 1. Ingest once
    rep1 = MockReporter()
    pipeline.ingest(test_file, "ws-test", "tester", tmp_path, reporter=rep1)
    assert rep1.terminals[0][0] == OperationStatus.SUCCEEDED

    # 2. Reingest identical content -> UNCHANGED terminal
    rep2 = MockReporter()
    status2 = pipeline.ingest(test_file, "ws-test", "tester", tmp_path, reporter=rep2)
    assert status2.status == IngestionStatus.UNCHANGED
    assert len(rep2.terminals) == 1
    assert rep2.terminals[0][0] == OperationStatus.UNCHANGED
    assert rep2.terminals[0][1]["stage"] == OperationStage.ACCEPTED

    # 3. Ingest with Qdrant indexing error -> FAILED terminal with INDEX_FAILED & STORED state
    file2 = tmp_path / "policies" / "shipping.md"
    file2.write_text("# Van chuyen\nGiao hoa trong 2 gio.", encoding="utf-8")
    mock_vector_store.upsert_chunks.side_effect = RuntimeError("Qdrant unavailable")

    rep3 = MockReporter()
    status3 = pipeline.ingest(file2, "ws-test", "tester", tmp_path, reporter=rep3)
    assert status3.status == IngestionStatus.FAILED
    assert len(rep3.terminals) == 1
    term_status, term_kwargs = rep3.terminals[0]
    assert term_status == OperationStatus.FAILED
    assert term_kwargs["failed_stage"] == OperationStage.ACTIVE
    assert term_kwargs["error"].code == OperationErrorCode.INDEX_FAILED
    assert term_kwargs["doc_state"] == DocumentState.STORED


def test_discrete_reindex_operation_workflow_and_reporting(tmp_path: Path, fake_s3, mock_reporter: MockReporter):
    """Verify discrete reindex operation:
    reads stored S3 bytes of active_version -> parses & chunks -> embeds under E cap
    -> STORED -> upserts to Qdrant -> ACTIVE.
    """
    test_file = tmp_path / "policies" / "return.md"
    test_file.parent.mkdir(parents=True, exist_ok=True)
    test_file.write_text("# Chinh Sach Doi Tra\nNoi dung doi tra trong 7 ngay.", encoding="utf-8")

    pipeline, doc_store, mock_embedder, mock_vector_store = _create_test_pipeline(fake_s3)

    # Initial ingest leaves document in STORED state due to index failure
    mock_vector_store.upsert_chunks.side_effect = RuntimeError("Initial index glitch")
    init_status = pipeline.ingest(test_file, "moc-mien-florist", "tester", tmp_path)
    assert init_status.status == IngestionStatus.FAILED

    doc_key = doc_store.get_doc_key("policies/return.md")
    manifest = doc_store.get_manifest("moc-mien-florist", doc_key)
    assert manifest is not None
    assert manifest.state == DocumentState.STORED
    assert manifest.active_version == 1
    assert manifest.indexed_version is None

    # Reset mock vector store side effect and mock calls
    mock_vector_store.upsert_chunks.side_effect = None
    mock_vector_store.upsert_chunks.reset_mock()
    mock_vector_store.delete_stale_chunks.reset_mock()

    acquired_during_embed = _track_embed_semaphore(pipeline, mock_embedder)

    # Now execute discrete reindex
    status = pipeline.reindex(
        workspace_id="moc-mien-florist",
        doc_id="policies/return.md",
        actor="reindex-runner",
        reporter=mock_reporter,
    )

    assert status.status == IngestionStatus.ACTIVE
    assert status.doc_id == "policies/return.md"
    assert status.chunks_count > 0

    assert len(acquired_during_embed) == 1
    assert acquired_during_embed[0] == 1

    reported_stage_names = [s[0] for s in mock_reporter.stages]
    assert reported_stage_names == [
        OperationStage.PARSED,
        OperationStage.EMBEDDED,
        OperationStage.STORED,
        OperationStage.ACTIVE,
    ]

    assert len(mock_reporter.terminals) == 1
    term_status, term_kwargs = mock_reporter.terminals[0]
    assert term_status == OperationStatus.SUCCEEDED
    assert term_kwargs.get("stage") == OperationStage.ACTIVE
    assert term_kwargs.get("doc_state") == DocumentState.ACTIVE
    assert term_kwargs.get("version") == 1

    # Verify document store manifest transitioned to ACTIVE
    manifest_after = doc_store.get_manifest("moc-mien-florist", doc_key)
    assert manifest_after is not None
    assert manifest_after.state == DocumentState.ACTIVE
    assert manifest_after.indexed_version == 1

    mock_vector_store.upsert_chunks.assert_called_once()
    mock_vector_store.delete_stale_chunks.assert_called_once()


def test_discrete_reindex_missing_and_deleted_guard(tmp_path: Path, fake_s3):
    """Verify reindex handles non-existent, deleted, or retracted documents cleanly."""
    pipeline, doc_store, _mock_embedder, mock_vector_store = _create_test_pipeline(fake_s3)

    # 1. Non-existent document
    rep1 = MockReporter()
    status1 = pipeline.reindex("ws-test", "non/existent.md", "tester", reporter=rep1)
    assert status1.status == IngestionStatus.FAILED
    assert len(rep1.terminals) == 1
    assert rep1.terminals[0][0] == OperationStatus.FAILED
    assert rep1.terminals[0][1]["failed_stage"] == OperationStage.ACCEPTED
    assert rep1.terminals[0][1]["error"].code == OperationErrorCode.NOT_FOUND

    # 2. Deleted document
    _put_deleted_manifest(doc_store, "ws-test", "deleted/doc.md")
    rep2 = MockReporter()
    status2 = pipeline.reindex("ws-test", "deleted/doc.md", "tester", reporter=rep2)
    assert status2.status == IngestionStatus.FAILED
    assert len(rep2.terminals) == 1
    assert rep2.terminals[0][0] == OperationStatus.FAILED
    assert rep2.terminals[0][1]["failed_stage"] == OperationStage.ACCEPTED
    assert rep2.terminals[0][1]["error"].code == OperationErrorCode.STATE_CONFLICT

    # 3. Retracted document -> rejected with STATE_CONFLICT without upserting vectors
    retracted_file = tmp_path / "retracted.md"
    retracted_file.write_text("# Retracted Doc\nSome content.", encoding="utf-8")
    pipeline.ingest(retracted_file, "ws-test", "tester", tmp_path)
    pipeline.retract("ws-test", "retracted.md", "tester")
    mock_vector_store.upsert_chunks.reset_mock()

    rep3 = MockReporter()
    status3 = pipeline.reindex("ws-test", "retracted.md", "tester", reporter=rep3)
    assert status3.status == IngestionStatus.FAILED
    assert len(rep3.terminals) == 1
    assert rep3.terminals[0][0] == OperationStatus.FAILED
    assert rep3.terminals[0][1]["failed_stage"] == OperationStage.ACCEPTED
    assert rep3.terminals[0][1]["error"].code == OperationErrorCode.STATE_CONFLICT
    assert rep3.terminals[0][1]["doc_state"] == DocumentState.RETRACTED
    mock_vector_store.upsert_chunks.assert_not_called()


def test_discrete_rollback_operation_workflow_and_reporting(tmp_path: Path, fake_s3, mock_reporter: MockReporter):
    """Verify discrete rollback operation:
    embeds target version k first -> switches manifest to STORED -> indexes to ACTIVE.
    """
    file_v1 = tmp_path / "policies" / "terms.md"
    file_v1.parent.mkdir(parents=True, exist_ok=True)
    file_v1.write_text("# Terms v1\nOriginal terms content.", encoding="utf-8")

    pipeline, doc_store, mock_embedder, mock_vector_store = _create_test_pipeline(fake_s3)

    # 1. Ingest v1
    res1 = pipeline.ingest(file_v1, "moc-mien-florist", "tester", tmp_path)
    assert res1.status == IngestionStatus.ACTIVE

    # 2. Ingest v2
    file_v2 = tmp_path / "policies" / "terms.md"
    file_v2.write_text("# Terms v2\nUpdated terms content with revisions.", encoding="utf-8")
    res2 = pipeline.ingest(file_v2, "moc-mien-florist", "tester", tmp_path)
    assert res2.status == IngestionStatus.ACTIVE

    doc_key = doc_store.get_doc_key("policies/terms.md")
    manifest2 = doc_store.get_manifest("moc-mien-florist", doc_key)
    assert manifest2 is not None
    assert manifest2.active_version == 2
    assert manifest2.latest_version == 2

    # Reset mock vector store calls
    mock_vector_store.upsert_chunks.reset_mock()
    mock_vector_store.delete_stale_chunks.reset_mock()

    acquired_during_embed = _track_embed_semaphore(pipeline, mock_embedder)

    # 3. Rollback to v1
    status = pipeline.rollback(
        workspace_id="moc-mien-florist",
        doc_id="policies/terms.md",
        target_version=1,
        actor="rollback-runner",
        reason="Reverting to v1 terms",
        reporter=mock_reporter,
    )

    assert status.status == IngestionStatus.ACTIVE
    assert status.doc_id == "policies/terms.md"
    assert status.chunks_count > 0

    assert len(acquired_during_embed) == 1
    assert acquired_during_embed[0] == 1

    reported_stage_names = [s[0] for s in mock_reporter.stages]
    assert reported_stage_names == [
        OperationStage.PARSED,
        OperationStage.EMBEDDED,
        OperationStage.STORED,
        OperationStage.ACTIVE,
    ]

    assert len(mock_reporter.terminals) == 1
    term_status, term_kwargs = mock_reporter.terminals[0]
    assert term_status == OperationStatus.SUCCEEDED
    assert term_kwargs.get("stage") == OperationStage.ACTIVE
    assert term_kwargs.get("doc_state") == DocumentState.ACTIVE
    assert term_kwargs.get("version") == 1

    # Verify manifest transitioned back to active_version = 1, indexed_version = 1
    manifest_after = doc_store.get_manifest("moc-mien-florist", doc_key)
    assert manifest_after is not None
    assert manifest_after.state == DocumentState.ACTIVE
    assert manifest_after.active_version == 1
    assert manifest_after.indexed_version == 1
    assert manifest_after.latest_version == 2

    mock_vector_store.upsert_chunks.assert_called_once()
    mock_vector_store.delete_stale_chunks.assert_called_once()


def test_discrete_rollback_guards(tmp_path: Path, fake_s3):
    """Verify rollback rejects out-of-range versions, already active version, and deleted docs."""
    pipeline, doc_store, _mock_embedder, _mock_vector_store = _create_test_pipeline(fake_s3)

    file_v1 = tmp_path / "policies" / "terms.md"
    file_v1.parent.mkdir(parents=True, exist_ok=True)
    file_v1.write_text("# Terms v1\nOriginal terms.", encoding="utf-8")
    pipeline.ingest(file_v1, "ws-test", "tester", tmp_path)

    # 1. Target version out of range (> latest_version or < 1)
    rep1 = MockReporter()
    status1 = pipeline.rollback("ws-test", "policies/terms.md", target_version=5, actor="tester", reporter=rep1)
    assert status1.status == IngestionStatus.FAILED
    assert len(rep1.terminals) == 1
    assert rep1.terminals[0][0] == OperationStatus.FAILED
    assert rep1.terminals[0][1]["failed_stage"] == OperationStage.ACCEPTED
    assert rep1.terminals[0][1]["error"].code == OperationErrorCode.STATE_CONFLICT

    # 2. Target version already active in ACTIVE state
    rep2 = MockReporter()
    status2 = pipeline.rollback("ws-test", "policies/terms.md", target_version=1, actor="tester", reporter=rep2)
    assert status2.status == IngestionStatus.FAILED
    assert len(rep2.terminals) == 1
    assert rep2.terminals[0][0] == OperationStatus.FAILED
    assert rep2.terminals[0][1]["failed_stage"] == OperationStage.ACCEPTED
    assert rep2.terminals[0][1]["error"].code == OperationErrorCode.STATE_CONFLICT

    # 3. Non-existent document
    rep3 = MockReporter()
    status3 = pipeline.rollback("ws-test", "non/existent.md", target_version=1, actor="tester", reporter=rep3)
    assert status3.status == IngestionStatus.FAILED
    assert len(rep3.terminals) == 1
    assert rep3.terminals[0][0] == OperationStatus.FAILED
    assert rep3.terminals[0][1]["failed_stage"] == OperationStage.ACCEPTED
    assert rep3.terminals[0][1]["error"].code == OperationErrorCode.NOT_FOUND

    # 4. Deleted document
    _put_deleted_manifest(doc_store, "ws-test", "deleted/doc.md")
    rep4 = MockReporter()
    status4 = pipeline.rollback("ws-test", "deleted/doc.md", target_version=1, actor="tester", reporter=rep4)
    assert status4.status == IngestionStatus.FAILED
    assert len(rep4.terminals) == 1
    assert rep4.terminals[0][0] == OperationStatus.FAILED
    assert rep4.terminals[0][1]["failed_stage"] == OperationStage.ACCEPTED
    assert rep4.terminals[0][1]["error"].code == OperationErrorCode.STATE_CONFLICT


def test_discrete_retract_operation_workflow_and_reporting(tmp_path: Path, fake_s3, mock_reporter: MockReporter):
    """Verify discrete retract operation:
    purges Qdrant points, sets indexed_version = None, and transitions manifest to RETRACTED.
    """
    test_file = tmp_path / "policies" / "refund.md"
    test_file.parent.mkdir(parents=True, exist_ok=True)
    test_file.write_text("# Chinh Sach Hoan Tien\nNoi dung hoan tien.", encoding="utf-8")
    pipeline, doc_store, _mock_embedder, mock_vector_store = _create_test_pipeline(fake_s3)

    # Ingest document to ACTIVE
    ingest_res = pipeline.ingest(test_file, "moc-mien-florist", "tester", tmp_path)
    assert ingest_res.status == IngestionStatus.ACTIVE

    # Retract
    status = pipeline.retract(
        workspace_id="moc-mien-florist",
        doc_id="policies/refund.md",
        actor="retract-runner",
        reason="Policy temporarily withdrawn",
        reporter=mock_reporter,
    )

    assert status.status == IngestionStatus.RETRACTED
    assert status.doc_id == "policies/refund.md"

    mock_vector_store.delete_document_chunks.assert_called_once_with("moc-mien-florist", "policies/refund.md")

    reported_stage_names = [s[0] for s in mock_reporter.stages]
    assert reported_stage_names == [OperationStage.RETRACTED]

    assert len(mock_reporter.terminals) == 1
    term_status, term_kwargs = mock_reporter.terminals[0]
    assert term_status == OperationStatus.SUCCEEDED
    assert term_kwargs.get("stage") == OperationStage.RETRACTED
    assert term_kwargs.get("doc_state") == DocumentState.RETRACTED

    doc_key = doc_store.get_doc_key("policies/refund.md")
    manifest = doc_store.get_manifest("moc-mien-florist", doc_key)
    assert manifest is not None
    assert manifest.state == DocumentState.RETRACTED
    assert manifest.indexed_version is None
    assert manifest.retracted_at is not None


def test_discrete_delete_operation_workflow_and_reporting(tmp_path: Path, fake_s3, mock_reporter: MockReporter):
    """Verify discrete delete operation:
    requires RETRACTED state, purges all S3 version content bytes, marks content_deleted_at, and sets manifest DELETED.
    """
    test_file = tmp_path / "policies" / "refund.md"
    test_file.parent.mkdir(parents=True, exist_ok=True)
    test_file.write_text("# Chinh Sach Hoan Tien\nNoi dung hoan tien.", encoding="utf-8")
    pipeline, doc_store, _mock_embedder, _mock_vector_store = _create_test_pipeline(fake_s3)

    # Ingest then retract
    pipeline.ingest(test_file, "moc-mien-florist", "tester", tmp_path)
    pipeline.retract("moc-mien-florist", "policies/refund.md", "tester")

    # Delete
    status = pipeline.delete(
        workspace_id="moc-mien-florist",
        doc_id="policies/refund.md",
        actor="delete-runner",
        reason="Permanent removal",
        reporter=mock_reporter,
    )

    assert status.status == IngestionStatus.DELETED
    assert status.doc_id == "policies/refund.md"

    reported_stage_names = [s[0] for s in mock_reporter.stages]
    assert reported_stage_names == [OperationStage.DELETED]

    assert len(mock_reporter.terminals) == 1
    term_status, term_kwargs = mock_reporter.terminals[0]
    assert term_status == OperationStatus.SUCCEEDED
    assert term_kwargs.get("stage") == OperationStage.DELETED
    assert term_kwargs.get("doc_state") == DocumentState.DELETED

    doc_key = doc_store.get_doc_key("policies/refund.md")
    manifest = doc_store.get_manifest("moc-mien-florist", doc_key)
    assert manifest is not None
    assert manifest.state == DocumentState.DELETED
    assert manifest.deleted_at is not None


def test_discrete_delete_outside_retracted_raises_state_conflict(tmp_path: Path, fake_s3, mock_reporter: MockReporter):
    """Verify deleting a document that is in ACTIVE state fails with STATE_CONFLICT."""
    test_file = tmp_path / "policies" / "refund.md"
    test_file.parent.mkdir(parents=True, exist_ok=True)
    test_file.write_text("# Chinh Sach Hoan Tien\nNoi dung hoan tien.", encoding="utf-8")
    pipeline, _doc_store, _mock_embedder, _mock_vector_store = _create_test_pipeline(fake_s3)

    pipeline.ingest(test_file, "moc-mien-florist", "tester", tmp_path)

    # Attempt delete while ACTIVE
    status = pipeline.delete(
        workspace_id="moc-mien-florist",
        doc_id="policies/refund.md",
        actor="delete-runner",
        reporter=mock_reporter,
    )

    assert status.status == IngestionStatus.FAILED
    assert len(mock_reporter.terminals) == 1
    assert mock_reporter.terminals[0][0] == OperationStatus.FAILED
    assert mock_reporter.terminals[0][1]["failed_stage"] == OperationStage.ACCEPTED
    assert mock_reporter.terminals[0][1]["error"].code == OperationErrorCode.STATE_CONFLICT


def test_ingest_unchanged_for_stored_and_retracted_states(tmp_path: Path, fake_s3):
    """Verify ingest with identical content terminates at ACCEPTED with UNCHANGED for STORED and RETRACTED states."""
    test_file = tmp_path / "policies" / "leave.md"
    test_file.parent.mkdir(parents=True, exist_ok=True)
    test_file.write_text("# Leave Policy\nAnnual leave is 12 days.", encoding="utf-8")
    pipeline, doc_store, mock_embedder, mock_vector_store = _create_test_pipeline(fake_s3)

    # 1. Leave document in STORED state by failing initial Qdrant upsert
    mock_vector_store.upsert_chunks.side_effect = RuntimeError("Qdrant down")
    s1 = pipeline.ingest(test_file, "ws-test", "tester", tmp_path)
    assert s1.status == IngestionStatus.FAILED
    mock_vector_store.upsert_chunks.side_effect = None
    mock_vector_store.upsert_chunks.reset_mock()
    mock_embedder.embed_texts.reset_mock()

    # Re-ingest identical content while in STORED -> automatically recovers via reindex to ACTIVE
    rep_stored = MockReporter()
    s_stored = pipeline.ingest(test_file, "ws-test", "tester", tmp_path, reporter=rep_stored)
    assert s_stored.status == IngestionStatus.ACTIVE
    assert s_stored.chunks_count > 0
    mock_embedder.embed_texts.assert_called_once()
    mock_vector_store.upsert_chunks.assert_called_once()
    manifest_stored = doc_store.get_manifest("ws-test", doc_store.get_doc_key("policies/leave.md"))
    assert manifest_stored is not None
    assert manifest_stored.state == DocumentState.ACTIVE

    # 2. Retract from ACTIVE -> RETRACTED
    s_retract = pipeline.retract("ws-test", "policies/leave.md", "tester")
    assert s_retract.status == IngestionStatus.RETRACTED
    mock_embedder.embed_texts.reset_mock()

    # Re-ingest identical content while in RETRACTED -> must return UNCHANGED at ACCEPTED
    rep_retracted = MockReporter()
    s_retracted = pipeline.ingest(test_file, "ws-test", "tester", tmp_path, reporter=rep_retracted)
    assert s_retracted.status == IngestionStatus.UNCHANGED
    assert len(rep_retracted.terminals) == 1
    assert rep_retracted.terminals[0][0] == OperationStatus.UNCHANGED
    assert rep_retracted.terminals[0][1]["stage"] == OperationStage.ACCEPTED
    assert rep_retracted.terminals[0][1]["doc_state"] == DocumentState.RETRACTED
    mock_embedder.embed_texts.assert_not_called()

    manifest = doc_store.get_manifest("ws-test", doc_store.get_doc_key("policies/leave.md"))
    assert manifest is not None
    assert manifest.state == DocumentState.RETRACTED


def test_pipeline_failure_parse_failed(tmp_path: Path, fake_s3: "FakeS3Client"):
    """Verify PARSE_FAILED at stage PARSED emits safe error code and masks host file path."""
    test_file = tmp_path / "doc.md"
    test_file.write_text("# Doc\nBody text.", encoding="utf-8")

    pipeline, _doc_store, _mock_embedder, _mock_vec = _create_test_pipeline(fake_s3)
    pipeline.normalizer.normalize_markdown = MagicMock(
        side_effect=RuntimeError("secret /host/path/doc.md parser crash")
    )
    rep = MockReporter()
    status = pipeline.ingest(test_file, "ws-test", "tester", tmp_path, reporter=rep)
    assert status.status == IngestionStatus.FAILED
    assert rep.terminals[0][1]["failed_stage"] == OperationStage.PARSED
    assert rep.terminals[0][1]["error"].code == OperationErrorCode.PARSE_FAILED
    assert "/host/path" not in rep.terminals[0][1]["error"].message


def test_pipeline_failure_embed_dim_mismatch(tmp_path: Path, fake_s3: "FakeS3Client"):
    """Verify EMBED_DIM_MISMATCH at stage EMBEDDED reports failure when embedding dimension != 768."""
    test_file = tmp_path / "doc.md"
    test_file.write_text("# Doc\nBody text.", encoding="utf-8")

    pipeline, _, mock_embedder, _ = _create_test_pipeline(fake_s3)
    mock_embedder.embed_texts.side_effect = lambda texts, *args, **kwargs: [[0.1] * 512 for _ in texts]
    rep = MockReporter()
    status = pipeline.ingest(test_file, "ws-test", "tester", tmp_path, reporter=rep)
    assert status.status == IngestionStatus.FAILED
    assert rep.terminals[0][1]["failed_stage"] == OperationStage.EMBEDDED
    assert rep.terminals[0][1]["error"].code == OperationErrorCode.EMBED_DIM_MISMATCH


def test_pipeline_failure_embed_rejected(tmp_path: Path, fake_s3: "FakeS3Client"):
    """Verify EMBED_REJECTED at stage EMBEDDED masks internal embedder stack trace."""
    test_file = tmp_path / "doc.md"
    test_file.write_text("# Doc\nBody text.", encoding="utf-8")

    pipeline, _, mock_embedder, _ = _create_test_pipeline(fake_s3)
    mock_embedder.embed_texts.side_effect = RuntimeError("internal embedder stack trace")
    rep = MockReporter()
    status = pipeline.ingest(test_file, "ws-test", "tester", tmp_path, reporter=rep)
    assert status.status == IngestionStatus.FAILED
    assert rep.terminals[0][1]["failed_stage"] == OperationStage.EMBEDDED
    assert rep.terminals[0][1]["error"].code == OperationErrorCode.EMBED_REJECTED
    assert "stack trace" not in rep.terminals[0][1]["error"].message


def test_pipeline_failure_s3_write_failed(tmp_path: Path, fake_s3: "FakeS3Client"):
    """Verify S3_WRITE_FAILED at stage STORED masks internal S3 key names."""
    test_file = tmp_path / "doc.md"
    test_file.write_text("# Doc\nBody text.", encoding="utf-8")

    pipeline, doc_store, _, _ = _create_test_pipeline(fake_s3)
    doc_store.store_document = MagicMock(side_effect=RuntimeError("S3 bucket key documents/abc/content failed"))
    rep = MockReporter()
    status = pipeline.ingest(test_file, "ws-test", "tester", tmp_path, reporter=rep)
    assert status.status == IngestionStatus.FAILED
    assert rep.terminals[0][1]["failed_stage"] == OperationStage.STORED
    assert rep.terminals[0][1]["error"].code == OperationErrorCode.S3_WRITE_FAILED
    assert "documents/abc/content" not in rep.terminals[0][1]["error"].message


def test_pipeline_staged_cutover_order_and_generation_scoped_ids(tmp_path: Path, fake_s3: "FakeS3Client"):
    """Pipeline stages upsert, activates staged points, purges stale points with generation, then records indexed."""
    pipeline, doc_store, _, mock_vector_store = _create_test_pipeline(fake_s3)

    call_order: list[str] = []
    captured_staging: list[bool] = []
    captured_generations: list[str | None] = []

    def _upsert(ws, chunks, *args, **kwargs):
        call_order.append("upsert")
        captured_staging.append(bool(kwargs.get("staging", False)))
        captured_generations.append(chunks[0].metadata.index_generation)
        return len(chunks)

    def _activate(ws, doc_id, sha, *args, **kwargs):
        call_order.append("activate")
        captured_generations.append(kwargs.get("index_generation"))

    def _delete_stale(ws, doc_id, sha, *args, **kwargs):
        call_order.append("delete_stale")
        captured_generations.append(kwargs.get("current_generation"))

    original_record_indexed = doc_store.record_indexed

    def _record_indexed(*args, **kwargs):
        call_order.append("record_indexed")
        return original_record_indexed(*args, **kwargs)

    mock_vector_store.upsert_chunks.side_effect = _upsert
    mock_vector_store.activate_document_chunks.side_effect = _activate
    mock_vector_store.delete_stale_chunks.side_effect = _delete_stale
    doc_store.record_indexed = _record_indexed

    test_file = tmp_path / "policy.md"
    test_file.write_text("# Policy\nVersion 1 content.", encoding="utf-8")

    status = pipeline.ingest(test_file, "ws-staged", "tester", tmp_path)
    assert status.status == IngestionStatus.ACTIVE
    assert call_order == ["upsert", "activate", "delete_stale", "record_indexed"]
    assert captured_staging == [True]
    gen = captured_generations[0]
    assert isinstance(gen, str) and len(gen) > 0
    assert captured_generations == [gen, gen, gen]

    upserted_chunks = mock_vector_store.upsert_chunks.call_args[0][1]
    assert gen in upserted_chunks[0].chunk_id
    assert upserted_chunks[0].metadata.content_sha256 in upserted_chunks[0].chunk_id


def test_embed_chunks_overlaps_sparse_with_dense_and_forwards_workspace_id(
    tmp_path: Path,
    fake_s3: "FakeS3Client",
):
    """Regression test: _embed_chunks overlaps embed_sparse_texts with embed_texts and forwards workspace_id."""
    import threading

    pipeline, _, mock_embedder, mock_vector_store = _create_test_pipeline(fake_s3)
    dense_started = threading.Event()
    sparse_started = threading.Event()
    captured_workspace_ids: list[str | None] = []

    def _dense_side_effect(texts, titles=None, *, workspace_id=None, **kwargs):
        captured_workspace_ids.append(workspace_id)
        dense_started.set()
        # Must overlap with sparse encoding; fails immediately if reverted to sequential execution
        assert sparse_started.wait(timeout=2.0), "embed_sparse_texts did not overlap with embed_texts"
        return [[float(i)] + [0.0] * 767 for i in range(len(texts))]

    def _sparse_side_effect(texts, **kwargs):
        sparse_started.set()
        assert dense_started.wait(timeout=2.0), "embed_texts did not overlap with embed_sparse_texts"
        return [SparseVector(indices=[i], values=[float(i + 1)]) for i in range(len(texts))]

    mock_embedder.embed_texts.side_effect = _dense_side_effect
    mock_embedder.embed_sparse_texts.side_effect = _sparse_side_effect
    pipeline.chunker.chunk_markdown = MagicMock(
        return_value=[
            RawChunk(text=f"Chunk {i}", location=f"Sec {i}", heading_path=[f"Sec {i}"], page_content=f"Body {i}")
            for i in range(4)
        ]
    )

    test_file = tmp_path / "overlap.md"
    test_file.write_text("# Overlap\nContent", encoding="utf-8")

    status = pipeline.ingest(test_file, "ws-overlap", "tester", tmp_path)
    assert status.status == IngestionStatus.ACTIVE
    assert captured_workspace_ids == ["ws-overlap"]

    upserted_chunks = mock_vector_store.upsert_chunks.call_args[0][1]
    assert len(upserted_chunks) == 4
    for idx, chunk in enumerate(upserted_chunks):
        assert chunk.metadata.chunk_index == idx
        assert chunk.embedding is not None and chunk.embedding[0] == float(idx)
        assert chunk.sparse_embedding == SparseVector(indices=[idx], values=[float(idx + 1)])


def test_embed_chunks_maps_sparse_failure_to_embed_rejected_without_mutating_chunks(
    tmp_path: Path,
    fake_s3: "FakeS3Client",
):
    """Sparse embedding failure during overlapped execution returns EMBED_REJECTED and leaves chunks unmutated."""
    pipeline, _, mock_embedder, mock_vector_store = _create_test_pipeline(fake_s3)
    mock_embedder.embed_texts.side_effect = lambda texts, *args, **kwargs: [[0.1] * 768 for _ in texts]
    mock_embedder.embed_sparse_texts.side_effect = RuntimeError("fastembed boom")

    test_file = tmp_path / "sparse_fail.md"
    test_file.write_text("# Sparse Fail\nContent", encoding="utf-8")

    reporter = MockReporter()
    status = pipeline.ingest(test_file, "ws-sparse-err", "tester", tmp_path, reporter=reporter)
    assert status.status == IngestionStatus.FAILED
    mock_vector_store.upsert_chunks.assert_not_called()
    assert reporter.terminals[0][1]["error"].code == OperationErrorCode.EMBED_REJECTED
    assert reporter.terminals[0][1]["failed_stage"] == OperationStage.EMBEDDED
