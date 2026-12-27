"""Tests for Portal Knowledge Base endpoints: Upload 4 format groups, Reject empty/duplicate, Edit FAQ (S3, S4, S5)."""

from __future__ import annotations

import asyncio
import hashlib
import io
import shutil
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from fastapi.testclient import TestClient

from api.deps import get_knowledge_service, require_portal_owner
from api.v1.endpoints import kb as kb_module
from main import app, create_app
from schemas.auth import User, UserRole
from services.knowledge import document_store as document_store_module
from services.knowledge import pipeline as pipeline_module
from services.knowledge.admission import AdmissionGate, QueueFullError
from services.knowledge.document_store import DocumentStore
from services.knowledge.embedder import EmbeddingSlotGate
from services.knowledge.operations import OperationsRegistry
from services.knowledge.pipeline import IngestionPipeline
from services.knowledge.schemas import (
    AuditEvent,
    AuditEventType,
    DirectoryIndex,
    DocType,
    DocumentError,
    DocumentManifest,
    DocumentState,
    IndexDocumentEntry,
    OperationHandle,
    OperationKind,
    OperationStage,
    OperationStatus,
    SparseVector,
)
from services.knowledge.service import KnowledgeService


@pytest.fixture
def mock_knowledge_service():
    """Mock knowledge service for HTTP controller validation."""
    svc = MagicMock()
    svc.get_document = AsyncMock(return_value=None)
    svc.list_documents = AsyncMock(
        return_value=DirectoryIndex(
            workspace_id="moc-mien-florist",
            updated_at="2026-11-01T00:00:00Z",
            documents=[],
        )
    )
    svc.list_audit_events = AsyncMock(return_value=[])
    svc.ingest_file = AsyncMock(
        return_value=OperationHandle(
            op_id="op_test_123",
            kind=OperationKind.INGEST,
            workspace_id="moc-mien-florist",
            doc_id="policy.md",
            status=OperationStatus.QUEUED,
            submitted_at="2026-11-01T00:00:00Z",
        )
    )
    return svc


@pytest.fixture
def portal_client(mock_knowledge_service):
    """Provide TestClient with mocked knowledge service and owner auth."""
    from api.deps import get_knowledge_service, require_portal_owner

    mock_owner = User(
        user_id="usr_owner_mocmien",
        username="owner_mocmien",
        email="owner@mocmien.vn",
        role=UserRole.OWNER,
        full_name="Chủ tiệm Mộc Miên",
        created_at="2026-11-01T00:00:00Z",
    )

    app.dependency_overrides[get_knowledge_service] = lambda: mock_knowledge_service
    app.dependency_overrides[require_portal_owner] = lambda: mock_owner
    client = TestClient(app)
    yield client
    app.dependency_overrides.clear()


def test_upload_empty_file_rejected_with_400(portal_client):
    """Reject empty (0-byte) file uploads with HTTP 400 and a clear error message."""
    empty_file = io.BytesIO(b"")
    res = portal_client.post(
        "/api/v1/kb/documents/ingest",
        headers={"X-Workspace-ID": "moc-mien-florist"},
        files={"file": ("empty.md", empty_file, "text/markdown")},
    )
    assert res.status_code == 400
    assert "rỗng (0 bytes)" in res.json()["error"]["detail"]


def test_upload_empty_file_does_not_create_staging_directory(portal_client, tmp_path, monkeypatch):
    """Empty (0-byte) uploads fail before creating any temporary staging directory."""
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(tmp_path))
    empty_file = io.BytesIO(b"")
    res = portal_client.post(
        "/api/v1/kb/documents/ingest",
        headers={"X-Workspace-ID": "moc-mien-florist"},
        files={"file": ("empty.md", empty_file, "text/markdown")},
    )
    assert res.status_code == 400
    assert not (tmp_path / "bizcare_uploads").exists()


def test_upload_exceeding_max_size_returns_413_and_cleans_up(portal_client, tmp_path, monkeypatch):
    """Oversized uploads exceeding MAX_UPLOAD_SIZE_BYTES return HTTP 413 and leave zero staging dirs."""
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(tmp_path))
    monkeypatch.setattr(kb_module, "MAX_UPLOAD_SIZE_BYTES", 16)
    oversized_file = io.BytesIO(b"x" * 32)
    res = portal_client.post(
        "/api/v1/kb/documents/ingest",
        headers={"X-Workspace-ID": "moc-mien-florist"},
        files={"file": ("huge.md", oversized_file, "text/markdown")},
    )
    assert res.status_code == 413
    assert res.json()["error"]["status"] == 413
    uploads_root = tmp_path / "bizcare_uploads"
    assert not uploads_root.exists() or list(uploads_root.rglob("*")) == []


def test_supported_extensions_single_source_of_truth_and_unified_message():
    """Verify KB HTTP endpoints reuse pipeline SUPPORTED_EXTENSIONS without duplicating extension tables."""
    assert "SUPPORTED_KB_EXTENSIONS" not in vars(kb_module)
    assert kb_module.SUPPORTED_EXTENSIONS is pipeline_module.SUPPORTED_EXTENSIONS


def test_upload_unsupported_format_rejected_with_400(portal_client):
    """Reject unsupported file formats outside the 4 supported groups with HTTP 400."""
    fake_exe = io.BytesIO(b"MZ\x90\x00\x03\x00")
    res = portal_client.post(
        "/api/v1/kb/documents/ingest",
        headers={"X-Workspace-ID": "moc-mien-florist"},
        files={"file": ("malware.exe", fake_exe, "application/octet-stream")},
    )
    assert res.status_code == 400
    detail = res.json()["error"]["detail"]
    assert "không được hỗ trợ" in detail
    assert "4 nhóm định dạng" in detail
    assert ".markdown" in detail


def test_upload_duplicate_file_returns_202_without_sync_manifest_precheck(portal_client, mock_knowledge_service):
    """Re-uploading identical bytes returns 202 Accepted without synchronous get_document pre-check."""
    content = b"# Chinh sach doi tra\nNoi dung chinh sach."
    content_hash = hashlib.sha256(content).hexdigest()

    mock_manifest = DocumentManifest(
        doc_id="policy.md",
        doc_key="policy.md",
        doc_type=DocType.MARKDOWN,
        workspace_id="moc-mien-florist",
        state=DocumentState.ACTIVE,
        latest_version=1,
        latest_sha256=content_hash,
        active_version=1,
        active_sha256=content_hash,
        created_at="2026-11-01T00:00:00Z",
        updated_at="2026-11-01T00:00:00Z",
    )
    mock_knowledge_service.get_document = AsyncMock(return_value=mock_manifest)

    file_obj = io.BytesIO(content)
    res = portal_client.post(
        "/api/v1/kb/documents/ingest",
        headers={"X-Workspace-ID": "moc-mien-florist"},
        files={"file": ("policy.md", file_obj, "text/markdown")},
        data={"doc_id": "policy.md"},
    )
    try:
        assert res.status_code == 202
        assert res.json()["status"] == "QUEUED"
        mock_knowledge_service.get_document.assert_not_called()
        mock_knowledge_service.ingest_file.assert_awaited_once()
    finally:
        if mock_knowledge_service.ingest_file.await_args is not None:
            staging_root = mock_knowledge_service.ingest_file.await_args.kwargs.get("ingestion_root")
            if staging_root is not None:
                shutil.rmtree(staging_root, ignore_errors=True)


def _create_real_kb_portal_service(fake_s3):
    """Build real KnowledgeService + IngestionPipeline + AdmissionGate backed by FakeS3Client."""
    doc_store = DocumentStore()
    doc_store._s3 = fake_s3  # type: ignore[assignment]

    mock_embedder = MagicMock()
    mock_embedder.slot_gate = EmbeddingSlotGate(capacity=2)
    mock_embedder.embed_texts.side_effect = lambda texts, *args, **kwargs: [[0.1] * 768 for _ in texts]
    mock_embedder.embed_sparse_texts.side_effect = lambda texts: [
        SparseVector(indices=[1], values=[1.0]) for _ in texts
    ]
    mock_embedder.model_name = "test-embed-model"

    mock_vector_store = MagicMock()
    mock_vector_store.upsert_chunks.return_value = 1

    pipeline = IngestionPipeline(
        embedder=mock_embedder,
        document_store=doc_store,
        vector_store=mock_vector_store,
        dry_run=False,
    )
    gate = AdmissionGate()
    service = KnowledgeService(pipeline=pipeline, gate=gate)
    return service, doc_store, mock_embedder, mock_vector_store


async def _wait_for_operation_terminal(service: KnowledgeService, op_id: str) -> None:
    """Wait until an admitted KnowledgeService operation reaches a terminal SSE event."""

    async def _drain() -> None:
        async for _ in service.subscribe(op_id):
            pass

    await asyncio.wait_for(_drain(), timeout=10.0)


@pytest.mark.asyncio
async def test_upload_identical_active_document_terminates_unchanged_via_admission_gate(
    fake_s3,
):
    """Re-uploading identical content for an ACTIVE document returns 202 and terminates as UNCHANGED."""
    service, doc_store, mock_embedder, mock_vector_store = _create_real_kb_portal_service(fake_s3)
    test_app = create_app()
    mock_owner = User(
        user_id="usr_owner_tester",
        username="owner_tester",
        email="owner@test.local",
        role=UserRole.OWNER,
        full_name="Owner Tester",
        created_at="2026-11-01T00:00:00Z",
    )
    test_app.dependency_overrides[get_knowledge_service] = lambda: service
    test_app.dependency_overrides[require_portal_owner] = lambda: mock_owner

    ws_id = "test-portal-ws"
    headers = {"X-Workspace-ID": ws_id}
    content = b"# Return Policy\nReturn items within 7 days."

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=test_app),
            base_url="http://testserver",
        ) as client:
            res1 = await client.post(
                "/api/v1/kb/documents/ingest",
                headers=headers,
                files={"file": ("policy.md", content, "text/markdown")},
                data={"doc_id": "policy.md"},
            )
            assert res1.status_code == 202
            op1 = res1.json()["op_id"]
            await _wait_for_operation_terminal(service, op1)

            snap1 = await client.get(
                f"/api/v1/kb/operations/{op1}",
                headers=headers,
            )
            assert snap1.status_code == 200
            assert snap1.json()["status"] == OperationStatus.SUCCEEDED.value
            assert snap1.json()["doc_state"] == DocumentState.ACTIVE.value
            assert snap1.json()["version"] == 1

            mock_embedder.embed_texts.reset_mock()
            mock_vector_store.upsert_chunks.reset_mock()

            res2 = await client.post(
                "/api/v1/kb/documents/ingest",
                headers=headers,
                files={"file": ("policy.md", content, "text/markdown")},
                data={"doc_id": "policy.md"},
            )
            assert res2.status_code == 202
            op2 = res2.json()["op_id"]
            await _wait_for_operation_terminal(service, op2)

            snap2 = await client.get(
                f"/api/v1/kb/operations/{op2}",
                headers=headers,
            )
            assert snap2.status_code == 200
            snap2_data = snap2.json()
            assert snap2_data["status"] == OperationStatus.UNCHANGED.value
            assert snap2_data["stage"] == OperationStage.ACCEPTED.value
            assert snap2_data["doc_state"] == DocumentState.ACTIVE.value
            assert snap2_data["version"] == 1

            mock_embedder.embed_texts.assert_not_called()
            mock_vector_store.upsert_chunks.assert_not_called()
            manifest = doc_store.get_manifest(ws_id, doc_store.get_doc_key("policy.md"))
            assert manifest is not None
            assert manifest.latest_version == 1
            assert manifest.active_version == 1
    finally:
        test_app.dependency_overrides.clear()
        await service.close()


@pytest.mark.asyncio
async def test_upload_identical_stored_document_resumes_indexing_via_reindex(fake_s3):
    """Re-uploading identical content for a STORED document resumes indexing via reindex to ACTIVE."""
    service, doc_store, mock_embedder, mock_vector_store = _create_real_kb_portal_service(fake_s3)
    test_app = create_app()
    mock_owner = User(
        user_id="usr_owner_tester",
        username="owner_tester",
        email="owner@test.local",
        role=UserRole.OWNER,
        full_name="Owner Tester",
        created_at="2026-11-01T00:00:00Z",
    )
    test_app.dependency_overrides[get_knowledge_service] = lambda: service
    test_app.dependency_overrides[require_portal_owner] = lambda: mock_owner

    ws_id = "test-portal-ws"
    headers = {"X-Workspace-ID": ws_id}
    content = b"# Return Policy\nReturn items within 7 days."

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=test_app),
            base_url="http://testserver",
        ) as client:
            mock_vector_store.upsert_chunks.side_effect = RuntimeError("Qdrant unavailable")
            res1 = await client.post(
                "/api/v1/kb/documents/ingest",
                headers=headers,
                files={"file": ("policy.md", content, "text/markdown")},
                data={"doc_id": "policy.md"},
            )
            assert res1.status_code == 202
            op1 = res1.json()["op_id"]
            await _wait_for_operation_terminal(service, op1)

            snap1 = await client.get(
                f"/api/v1/kb/operations/{op1}",
                headers=headers,
            )
            assert snap1.status_code == 200
            assert snap1.json()["status"] == OperationStatus.FAILED.value
            assert snap1.json()["doc_state"] == DocumentState.STORED.value

            stored_manifest = doc_store.get_manifest(ws_id, doc_store.get_doc_key("policy.md"))
            assert stored_manifest is not None
            assert stored_manifest.state == DocumentState.STORED

            mock_vector_store.upsert_chunks.side_effect = None
            mock_embedder.embed_texts.reset_mock()
            mock_vector_store.upsert_chunks.reset_mock()

            res2 = await client.post(
                "/api/v1/kb/documents/ingest",
                headers=headers,
                files={"file": ("policy.md", content, "text/markdown")},
                data={"doc_id": "policy.md"},
            )
            assert res2.status_code == 202
            op2 = res2.json()["op_id"]
            await _wait_for_operation_terminal(service, op2)

            snap2 = await client.get(
                f"/api/v1/kb/operations/{op2}",
                headers=headers,
            )
            assert snap2.status_code == 200
            snap2_data = snap2.json()
            assert snap2_data["status"] == OperationStatus.SUCCEEDED.value
            assert snap2_data["stage"] == OperationStage.ACTIVE.value
            assert snap2_data["doc_state"] == DocumentState.ACTIVE.value
            assert snap2_data["version"] == 1

            mock_embedder.embed_texts.assert_called_once()
            mock_vector_store.upsert_chunks.assert_called_once()
            active_manifest = doc_store.get_manifest(ws_id, doc_store.get_doc_key("policy.md"))
            assert active_manifest is not None
            assert active_manifest.state == DocumentState.ACTIVE
            assert active_manifest.latest_version == 1
            assert active_manifest.active_version == 1
    finally:
        test_app.dependency_overrides.clear()
        await service.close()


def test_upload_supported_four_format_groups(portal_client, mock_knowledge_service):
    """Accept uploads across all 4 supported format groups (Plaintext, PDF, CSV, XLSX)."""
    mock_knowledge_service.get_document = AsyncMock(return_value=None)

    cases = [
        ("faq.md", b"# FAQ Content", "text/markdown"),
        ("alt_faq.markdown", b"# Alt FAQ Content", "text/markdown"),
        ("document.txt", b"Plaintext rules", "text/plain"),
        ("page.html", b"<html><body>Policy</body></html>", "text/html"),
        ("guide.pdf", b"%PDF-1.4 mock pdf binary bytes", "application/pdf"),
        ("pricing.csv", b"item,price\nrose,50000", "text/csv"),
        (
            "inventory.xlsx",
            b"PK\x03\x04 mock excel openxml content",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        ),
    ]

    for filename, content, mime in cases:
        mock_knowledge_service.ingest_file.reset_mock()
        file_obj = io.BytesIO(content)
        res = portal_client.post(
            "/api/v1/kb/documents/ingest",
            headers={"X-Workspace-ID": "moc-mien-florist"},
            files={"file": (filename, file_obj, mime)},
            data={"doc_id": filename},
        )
        try:
            assert res.status_code == 202, f"Failed for {filename}: {res.text}"
            handle = res.json()
            assert handle["status"] == "QUEUED"
            assert handle["op_id"] is not None
        finally:
            if mock_knowledge_service.ingest_file.await_args is not None:
                staging_root = mock_knowledge_service.ingest_file.await_args.kwargs.get("ingestion_root")
                if staging_root is not None:
                    shutil.rmtree(staging_root, ignore_errors=True)


def test_edit_faq_empty_content_rejected(portal_client):
    """S5: Reject blank FAQ edit content with HTTP 400 or 422."""
    res = portal_client.post(
        "/api/v1/kb/documents/faq_membership.md/edit",
        headers={"X-Workspace-ID": "moc-mien-florist"},
        json={"content": "   "},
    )
    assert res.status_code in (400, 422)


@pytest.mark.asyncio
async def test_edit_faq_unchanged_content_terminates_unchanged_via_admission_gate(fake_s3):
    """S5: Editing with identical ACTIVE content returns 202 and terminates as UNCHANGED via AdmissionGate."""
    service, doc_store, mock_embedder, mock_vector_store = _create_real_kb_portal_service(fake_s3)
    test_app = create_app()
    mock_owner = User(
        user_id="usr_owner_tester",
        username="owner_tester",
        email="owner@test.local",
        role=UserRole.OWNER,
        full_name="Owner Tester",
        created_at="2026-11-01T00:00:00Z",
    )
    test_app.dependency_overrides[get_knowledge_service] = lambda: service
    test_app.dependency_overrides[require_portal_owner] = lambda: mock_owner

    ws_id = "test-portal-ws"
    headers = {"X-Workspace-ID": ws_id}
    existing_text = "# FAQ Membership\nOriginal answer."

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=test_app),
            base_url="http://testserver",
        ) as client:
            res1 = await client.post(
                "/api/v1/kb/documents/ingest",
                headers=headers,
                files={"file": ("faq_membership.md", existing_text.encode("utf-8"), "text/markdown")},
                data={"doc_id": "faq_membership.md"},
            )
            assert res1.status_code == 202
            await _wait_for_operation_terminal(service, res1.json()["op_id"])

            mock_embedder.embed_texts.reset_mock()
            mock_vector_store.upsert_chunks.reset_mock()

            res2 = await client.post(
                "/api/v1/kb/documents/faq_membership.md/edit",
                headers=headers,
                json={"content": existing_text},
            )
            assert res2.status_code == 202
            op2 = res2.json()["op_id"]
            await _wait_for_operation_terminal(service, op2)

            snap2 = await client.get(
                f"/api/v1/kb/operations/{op2}",
                headers=headers,
            )
            assert snap2.status_code == 200
            snap2_data = snap2.json()
            assert snap2_data["status"] == OperationStatus.UNCHANGED.value
            assert snap2_data["stage"] == OperationStage.ACCEPTED.value
            assert snap2_data["stage_index"] == 0
            assert snap2_data["doc_state"] == DocumentState.ACTIVE.value
            assert snap2_data["version"] == 1
            assert snap2_data["error"] is None
            assert snap2_data["failed_stage"] is None

            mock_embedder.embed_texts.assert_not_called()
            mock_vector_store.upsert_chunks.assert_not_called()
            manifest = doc_store.get_manifest(ws_id, doc_store.get_doc_key("faq_membership.md"))
            assert manifest is not None
            assert manifest.latest_version == 1
            assert manifest.active_version == 1
    finally:
        test_app.dependency_overrides.clear()
        await service.close()


def test_edit_faq_succeeds_and_triggers_reindex(portal_client, mock_knowledge_service):
    """S5: Accept valid FAQ edit and schedule ingest_file for a new version and re-indexing."""
    old_text = "# FAQ Membership\nOld policy."
    old_sha = hashlib.sha256(old_text.encode("utf-8")).hexdigest()

    mock_manifest = DocumentManifest(
        doc_id="faq_membership.md",
        doc_key="faq_membership.md",
        doc_type=DocType.MARKDOWN,
        workspace_id="moc-mien-florist",
        state=DocumentState.ACTIVE,
        latest_version=1,
        latest_sha256=old_sha,
        active_version=1,
        active_sha256=old_sha,
        created_at="2026-11-01T00:00:00Z",
        updated_at="2026-11-01T00:00:00Z",
    )
    mock_knowledge_service.get_document = AsyncMock(return_value=mock_manifest)

    new_text = "# FAQ Membership\nNew updated policy for 2026."
    res = portal_client.post(
        "/api/v1/kb/documents/faq_membership.md/edit",
        headers={"X-Workspace-ID": "moc-mien-florist"},
        json={"content": new_text},
    )
    try:
        assert res.status_code == 202
        data = res.json()
        assert data["op_id"] == "op_test_123"
        assert data["status"] == "QUEUED"
        mock_knowledge_service.ingest_file.assert_called_once()
    finally:
        if mock_knowledge_service.ingest_file.await_args is not None:
            staging_root = mock_knowledge_service.ingest_file.await_args.kwargs.get("ingestion_root")
            if staging_root is not None:
                shutil.rmtree(staging_root, ignore_errors=True)


def test_edit_nonexistent_and_deleted_document_returns_404(portal_client, mock_knowledge_service):
    """Editing a nonexistent or DELETED document returns HTTP 404 without calling ingest_file."""
    mock_knowledge_service.get_document = AsyncMock(return_value=None)
    res_missing = portal_client.post(
        "/api/v1/kb/documents/missing_faq.md/edit",
        headers={"X-Workspace-ID": "moc-mien-florist"},
        json={"content": "# Missing\nBody"},
    )
    assert res_missing.status_code == 404
    mock_knowledge_service.ingest_file.assert_not_called()

    deleted_manifest = DocumentManifest(
        doc_id="deleted_faq.md",
        doc_key="deleted_faq.md",
        doc_type=DocType.MARKDOWN,
        workspace_id="moc-mien-florist",
        state=DocumentState.DELETED,
        latest_version=1,
        latest_sha256="deadbeef",
        active_version=0,
        active_sha256="",
        created_at="2026-11-01T00:00:00Z",
        updated_at="2026-11-01T00:00:00Z",
    )
    mock_knowledge_service.get_document = AsyncMock(return_value=deleted_manifest)
    res_deleted = portal_client.post(
        "/api/v1/kb/documents/deleted_faq.md/edit",
        headers={"X-Workspace-ID": "moc-mien-florist"},
        json={"content": "# Deleted\nBody"},
    )
    assert res_deleted.status_code == 404
    mock_knowledge_service.ingest_file.assert_not_called()


@pytest.mark.parametrize(
    ("doc_id", "doc_type"),
    [
        ("guide.pdf", DocType.PDF),
        ("inventory.xlsx", DocType.XLSX),
        ("pricing.csv", DocType.CSV),
    ],
)
def test_edit_binary_and_tabular_documents_rejected_with_400(
    doc_id: str,
    doc_type: DocType,
    portal_client,
    mock_knowledge_service,
):
    """Editing non-plaintext document formats (.pdf, .xlsx, .csv) returns HTTP 400."""
    manifest = DocumentManifest(
        doc_id=doc_id,
        doc_key=doc_id,
        doc_type=doc_type,
        workspace_id="moc-mien-florist",
        state=DocumentState.ACTIVE,
        latest_version=1,
        latest_sha256="old-hash",
        active_version=1,
        active_sha256="old-hash",
        created_at="2026-11-01T00:00:00Z",
        updated_at="2026-11-01T00:00:00Z",
    )
    mock_knowledge_service.get_document = AsyncMock(return_value=manifest)

    res = portal_client.post(
        f"/api/v1/kb/documents/{doc_id}/edit",
        headers={"X-Workspace-ID": "moc-mien-florist"},
        json={"content": "Updated inline content"},
    )
    assert res.status_code == 400
    detail = res.json()["error"]["detail"]
    assert "văn bản thuần" in detail
    assert ".markdown" in detail
    mock_knowledge_service.ingest_file.assert_not_called()


def test_edit_doc_id_without_extension_never_appends_md(portal_client, mock_knowledge_service):
    """Editing a doc_id lacking an extension never silently appends .md."""
    mock_knowledge_service.get_document = AsyncMock(return_value=None)
    res_missing = portal_client.post(
        "/api/v1/kb/documents/faq_no_ext/edit",
        headers={"X-Workspace-ID": "moc-mien-florist"},
        json={"content": "# FAQ"},
    )
    assert res_missing.status_code == 404
    mock_knowledge_service.get_document.assert_awaited_once_with("moc-mien-florist", "faq_no_ext")
    detail_missing = res_missing.json()["error"]["detail"]
    assert "faq_no_ext" in detail_missing
    assert "faq_no_ext.md" not in detail_missing
    mock_knowledge_service.ingest_file.assert_not_called()

    readme_manifest = DocumentManifest(
        doc_id="README",
        doc_key="README",
        doc_type=DocType.MARKDOWN,
        workspace_id="moc-mien-florist",
        state=DocumentState.ACTIVE,
        latest_version=1,
        latest_sha256="old-hash",
        active_version=1,
        active_sha256="old-hash",
        created_at="2026-11-01T00:00:00Z",
        updated_at="2026-11-01T00:00:00Z",
    )
    mock_knowledge_service.get_document = AsyncMock(return_value=readme_manifest)
    res_no_ext = portal_client.post(
        "/api/v1/kb/documents/README/edit",
        headers={"X-Workspace-ID": "moc-mien-florist"},
        json={"content": "# Updated README"},
    )
    assert res_no_ext.status_code == 400
    mock_knowledge_service.ingest_file.assert_not_called()


def test_edit_preserves_whitespace_and_newlines_in_staged_bytes(portal_client, mock_knowledge_service):
    """Edit preserves leading/trailing whitespace and newlines in staged UTF-8 bytes."""
    original_text = "  # FAQ\nNoi dung chinh sach.\n"
    original_sha = hashlib.sha256(original_text.encode("utf-8")).hexdigest()
    manifest = DocumentManifest(
        doc_id="faq_membership.md",
        doc_key="faq_membership.md",
        doc_type=DocType.MARKDOWN,
        workspace_id="moc-mien-florist",
        state=DocumentState.ACTIVE,
        latest_version=1,
        latest_sha256=original_sha,
        active_version=1,
        active_sha256=original_sha,
        created_at="2026-11-01T00:00:00Z",
        updated_at="2026-11-01T00:00:00Z",
    )
    mock_knowledge_service.get_document = AsyncMock(return_value=manifest)

    updated_text = "  # FAQ\nNoi dung chinh sach.\n\n"
    res_diff = portal_client.post(
        "/api/v1/kb/documents/faq_membership.md/edit",
        headers={"X-Workspace-ID": "moc-mien-florist"},
        json={"content": updated_text},
    )
    try:
        assert res_diff.status_code == 202
        mock_knowledge_service.ingest_file.assert_awaited_once()
        staged_path = Path(mock_knowledge_service.ingest_file.await_args.kwargs["file_path"])
        assert staged_path.read_bytes() == updated_text.encode("utf-8")
    finally:
        if mock_knowledge_service.ingest_file.await_args is not None:
            staging_root = mock_knowledge_service.ingest_file.await_args.kwargs.get("ingestion_root")
            if staging_root is not None:
                shutil.rmtree(staging_root, ignore_errors=True)


def test_staging_directory_cleaned_up_on_ingest_failure(portal_client, mock_knowledge_service):
    """Shared staging helper deletes temp staging directory when service.ingest_file fails."""
    captured_roots: list[Path] = []

    async def fail_ingest(**kwargs):
        root = Path(kwargs["ingestion_root"])
        file_path = Path(kwargs["file_path"])
        assert file_path.exists()
        captured_roots.append(root)
        raise QueueFullError(
            workspace_id=kwargs["workspace_id"],
            doc_id=file_path.name,
            limit=5,
        )

    mock_knowledge_service.ingest_file = AsyncMock(side_effect=fail_ingest)

    res_upload = portal_client.post(
        "/api/v1/kb/documents/ingest",
        headers={"X-Workspace-ID": "moc-mien-florist"},
        files={"file": ("busy.md", b"# Busy", "text/markdown")},
        data={"doc_id": "busy.md"},
    )
    assert res_upload.status_code == 429
    assert len(captured_roots) == 1
    assert not captured_roots[0].exists()

    old_sha = hashlib.sha256(b"# Old").hexdigest()
    mock_knowledge_service.get_document = AsyncMock(
        return_value=DocumentManifest(
            doc_id="faq_membership.md",
            doc_key="faq_membership.md",
            doc_type=DocType.MARKDOWN,
            workspace_id="moc-mien-florist",
            state=DocumentState.ACTIVE,
            latest_version=1,
            latest_sha256=old_sha,
            active_version=1,
            active_sha256=old_sha,
            created_at="2026-11-01T00:00:00Z",
            updated_at="2026-11-01T00:00:00Z",
        )
    )
    res_edit = portal_client.post(
        "/api/v1/kb/documents/faq_membership.md/edit",
        headers={"X-Workspace-ID": "moc-mien-florist"},
        json={"content": "# Updated"},
    )
    assert res_edit.status_code == 429
    assert len(captured_roots) == 2
    assert not captured_roots[1].exists()


def test_list_documents_returns_raw_directory_index(portal_client, mock_knowledge_service):
    """S4: list_documents returns raw S3 DirectoryIndex entries from KnowledgeService.list_documents."""
    mock_knowledge_service.list_documents = AsyncMock(
        return_value=DirectoryIndex(
            workspace_id="moc-mien-florist",
            updated_at="2026-11-01T00:00:00Z",
            documents=[
                IndexDocumentEntry(
                    doc_id="active.md",
                    doc_key="k1",
                    state=DocumentState.ACTIVE,
                    active_version=1,
                    latest_version=1,
                    updated_at="2026-11-01T00:00:00Z",
                ),
                IndexDocumentEntry(
                    doc_id="stored.md",
                    doc_key="k2",
                    state=DocumentState.STORED,
                    active_version=1,
                    latest_version=1,
                    updated_at="2026-11-01T00:00:00Z",
                ),
            ],
        )
    )
    res = portal_client.get(
        "/api/v1/kb/documents",
        headers={"X-Workspace-ID": "moc-mien-florist"},
    )
    assert res.status_code == 200
    docs = res.json()["documents"]
    assert docs[0]["state"] == "ACTIVE"
    assert docs[1]["state"] == "STORED"
    assert "index_status" not in docs[0]
    assert "error_reason" not in docs[0]
    assert "index_status" not in docs[1]
    assert "error_reason" not in docs[1]
    mock_knowledge_service.list_documents.assert_awaited_once_with("moc-mien-florist")


def _create_portal_service_with_mock_store(
    directory_index: DirectoryIndex,
    manifests_by_key: dict[str, DocumentManifest] | None = None,
    operations: OperationsRegistry | None = None,
) -> tuple[KnowledgeService, MagicMock, OperationsRegistry]:
    """Create a real KnowledgeService backed by a mocked DocumentStore and OperationsRegistry."""
    mock_doc_store = MagicMock(spec=DocumentStore)
    mock_doc_store.get_doc_key.side_effect = DocumentStore.get_doc_key
    mock_doc_store.get_index.return_value = directory_index
    manifests = manifests_by_key or {}
    mock_doc_store.get_manifest.side_effect = lambda _ws, doc_key: manifests.get(doc_key)

    mock_pipeline = MagicMock(spec=IngestionPipeline)
    mock_pipeline.dry_run = False
    mock_pipeline.document_store = mock_doc_store
    mock_pipeline.vector_store = MagicMock()
    mock_pipeline.embedder = MagicMock()

    registry = operations or OperationsRegistry()
    service = KnowledgeService(
        pipeline=mock_pipeline,
        gate=AdmissionGate(),
        operations=registry,
    )
    return service, mock_doc_store, registry


def _create_portal_test_client(service: KnowledgeService) -> tuple[TestClient, object]:
    """Build an isolated TestClient with owner auth override for real KnowledgeService tests."""
    test_app = create_app()
    mock_owner = User(
        user_id="usr_owner_portal_test",
        username="owner_portal_test",
        email="owner@portal.local",
        role=UserRole.OWNER,
        full_name="Chủ cửa hàng kiểm thử",
        created_at="2026-11-01T00:00:00Z",
    )
    test_app.dependency_overrides[get_knowledge_service] = lambda: service
    test_app.dependency_overrides[require_portal_owner] = lambda: mock_owner
    return TestClient(test_app), test_app


def test_get_document_real_service_returns_raw_manifest_and_handles_404():
    """GET /documents returns DirectoryIndex without get_manifest calls and /documents/{doc_id} returns raw manifest."""
    ws_id = "ws-portal-test"
    key_failed = DocumentStore.get_doc_key("chinh-sach/loi.md")

    manifests_by_key = {
        key_failed: DocumentManifest(
            workspace_id=ws_id,
            doc_id="chinh-sach/loi.md",
            doc_key=key_failed,
            doc_type=DocType.MARKDOWN,
            state=DocumentState.STORED,
            latest_version=1,
            latest_sha256="c" * 64,
            active_version=0,
            active_sha256="",
            created_at="2026-11-26T08:00:00Z",
            updated_at="2026-11-26T09:00:00Z",
            last_error=DocumentError(
                stage="index",
                message="Lỗi kết nối Qdrant",
                at="2026-11-26T09:00:00Z",
            ),
        )
    }

    service, mock_doc_store, _ = _create_portal_service_with_mock_store(
        directory_index=DirectoryIndex(
            workspace_id=ws_id,
            updated_at="2026-11-26T09:00:00Z",
            documents=[
                IndexDocumentEntry(
                    doc_id="chinh-sach/loi.md",
                    doc_key=key_failed,
                    state=DocumentState.STORED,
                    active_version=0,
                    latest_version=1,
                    updated_at="2026-11-26T09:00:00Z",
                )
            ],
        ),
        manifests_by_key=manifests_by_key,
    )
    client, test_app = _create_portal_test_client(service)

    try:
        res_list = client.get(
            "/api/v1/kb/documents",
            headers={"X-Workspace-ID": ws_id},
        )
        assert res_list.status_code == 200
        list_docs = res_list.json()["documents"]
        assert len(list_docs) == 1
        assert list_docs[0]["doc_id"] == "chinh-sach/loi.md"
        assert list_docs[0]["state"] == "STORED"
        assert "index_status" not in list_docs[0]
        assert "error_reason" not in list_docs[0]
        mock_doc_store.get_manifest.assert_not_called()

        res_ok = client.get(
            "/api/v1/kb/documents/chinh-sach/loi.md",
            headers={"X-Workspace-ID": ws_id},
        )
        assert res_ok.status_code == 200
        payload = res_ok.json()
        assert payload["doc_id"] == "chinh-sach/loi.md"
        assert payload["state"] == "STORED"
        assert payload["last_error"]["message"] == "Lỗi kết nối Qdrant"
        assert "index_status" not in payload
        assert "error_reason" not in payload

        res_missing = client.get(
            "/api/v1/kb/documents/chinh-sach/khong-ton-tai.md",
            headers={"X-Workspace-ID": ws_id},
        )
        assert res_missing.status_code == 404
    finally:
        test_app.dependency_overrides.clear()
        asyncio.run(service.close())


def test_get_document_audit_log_endpoint(portal_client, mock_knowledge_service):
    """S5: GET /documents/{doc_id}/audit returns actor + timestamp audit events."""
    manifest = DocumentManifest(
        doc_id="policy.md",
        doc_key="policy-key",
        doc_type=DocType.MARKDOWN,
        workspace_id="moc-mien-florist",
        state=DocumentState.ACTIVE,
        latest_version=1,
        latest_sha256="abc",
        active_version=1,
        active_sha256="abc",
        created_at="2026-11-01T00:00:00Z",
        updated_at="2026-11-01T00:00:00Z",
        last_error=DocumentError(
            stage="index",
            message="Previously retried",
            at="2026-11-01T00:00:00Z",
        ),
    )
    mock_knowledge_service.get_document = AsyncMock(return_value=manifest)
    mock_knowledge_service.list_audit_events = AsyncMock(
        return_value=[
            AuditEvent(
                event_id="evt-1",
                at="2026-11-01T00:00:00Z",
                actor="owner_mocmien",
                doc_id="policy.md",
                event=AuditEventType.INGEST,
                from_state=DocumentState.NONE,
                to_state=DocumentState.STORED,
                version=1,
                sha256="abc",
                detail={},
            )
        ]
    )

    res = portal_client.get(
        "/api/v1/kb/documents/policy.md/audit",
        headers={"X-Workspace-ID": "moc-mien-florist"},
    )
    assert res.status_code == 200
    events = res.json()
    assert len(events) == 1
    assert events[0]["actor"] == "owner_mocmien"
    assert events[0]["event"] == "ingest"
    mock_knowledge_service.list_audit_events.assert_awaited_once_with(
        "moc-mien-florist",
        "policy.md",
        limit=50,
    )


@pytest.mark.parametrize("invalid_limit", [0, -1, 201])
def test_get_document_audit_log_endpoint_rejects_invalid_limit_with_422(
    invalid_limit: int,
    portal_client,
    mock_knowledge_service,
):
    """GET /documents/{doc_id}/audit rejects invalid limit query bounds with HTTP 422."""
    res = portal_client.get(
        "/api/v1/kb/documents/policy.md/audit",
        headers={"X-Workspace-ID": "moc-mien-florist"},
        params={"limit": invalid_limit},
    )
    assert res.status_code == 422
    mock_knowledge_service.list_audit_events.assert_not_called()


def _make_stepping_datetime(start: datetime):
    """Build a datetime replacement whose now() advances by 1 second per call."""
    current = start

    class _SteppingDateTime:
        @classmethod
        def now(cls, tz=None) -> datetime:
            nonlocal current
            current = current + timedelta(seconds=1)
            if tz is None:
                return current.replace(tzinfo=None)
            return current.astimezone(tz)

    return _SteppingDateTime


def test_document_store_list_audit_events_chronological(fake_s3, monkeypatch):
    """DocumentStore.list_audit_events retrieves ingest & index audit trail chronologically."""
    from services.knowledge.document_store import DocumentStore

    monkeypatch.setattr(
        document_store_module,
        "datetime",
        _make_stepping_datetime(datetime(2026, 11, 26, 12, 0, 0, tzinfo=UTC)),
    )

    store = DocumentStore(
        endpoint_url="http://fake-s3:8333",
        access_key="fake-key",
        secret_key="fake-secret",  # pragma: allowlist secret
        region_name="us-east-1",
    )
    store._s3 = fake_s3  # type: ignore[assignment]

    ws = "test-audit-ws"
    doc_id = "policies/return.md"
    store.store_document(
        workspace_id=ws,
        doc_id=doc_id,
        version=1,
        filename="return.md",
        content_bytes=b"# Return policy",
        actor="owner_alice",
    )
    store.record_indexed(
        workspace_id=ws,
        doc_id=doc_id,
        version=1,
        chunk_count=2,
        actor="owner_alice",
    )
    events = store.list_audit_events(ws, doc_id)
    assert len(events) == 2
    assert events[0].event.value == "ingest"
    assert events[0].actor == "owner_alice"
    assert events[1].event.value == "index"
    assert events[1].detail.get("chunk_count") == 2


def test_document_store_list_audit_events_bounds_s3_get_object_calls(fake_s3, monkeypatch):
    """DocumentStore.list_audit_events(limit=2) reads only the 2 most recent S3 audit objects."""
    from services.knowledge.document_store import DocumentStore

    monkeypatch.setattr(
        document_store_module,
        "datetime",
        _make_stepping_datetime(datetime(2026, 11, 26, 12, 0, 0, tzinfo=UTC)),
    )

    store = DocumentStore(
        endpoint_url="http://fake-s3:8333",
        access_key="fake-key",
        secret_key="fake-secret",  # pragma: allowlist secret
        region_name="us-east-1",
    )
    store._s3 = fake_s3  # type: ignore[assignment]

    ws = "test-audit-ws"
    doc_id = "policies/return.md"
    store.store_document(
        workspace_id=ws,
        doc_id=doc_id,
        version=1,
        filename="return.md",
        content_bytes=b"# Return policy v1",
        actor="owner_alice",
    )
    store.record_indexed(
        workspace_id=ws,
        doc_id=doc_id,
        version=1,
        chunk_count=2,
        actor="owner_alice",
    )
    store.store_document(
        workspace_id=ws,
        doc_id=doc_id,
        version=2,
        filename="return.md",
        content_bytes=b"# Return policy v2",
        actor="owner_alice",
    )
    store.record_index_failed(
        workspace_id=ws,
        doc_id=doc_id,
        version=2,
        error_message="Qdrant timeout",
        actor="owner_alice",
    )
    store.record_indexed(
        workspace_id=ws,
        doc_id=doc_id,
        version=2,
        chunk_count=3,
        actor="owner_alice",
    )

    get_object_calls = 0
    original_get_object = fake_s3.get_object

    def _counting_get_object(*args, **kwargs):
        nonlocal get_object_calls
        get_object_calls += 1
        return original_get_object(*args, **kwargs)

    monkeypatch.setattr(fake_s3, "get_object", _counting_get_object)

    events = store.list_audit_events(ws, doc_id, limit=2)
    assert len(events) == 2
    assert events[0].event == AuditEventType.INDEX_FAILED
    assert events[0].version == 2
    assert events[1].event == AuditEventType.INDEX
    assert events[1].version == 2
    assert events[0].at < events[1].at
    assert get_object_calls == 2

    get_object_calls = 0
    all_events = store.list_audit_events(ws, doc_id)
    assert len(all_events) == 5
    assert get_object_calls == 5


def test_document_store_list_audit_events_paginates_all_pages_before_slicing(fake_s3, monkeypatch):
    """DocumentStore.list_audit_events paginates all S3 listing pages before slicing recent keys."""
    from services.knowledge.document_store import DocumentStore

    monkeypatch.setattr(
        document_store_module,
        "datetime",
        _make_stepping_datetime(datetime(2026, 11, 26, 12, 0, 0, tzinfo=UTC)),
    )

    store = DocumentStore(
        endpoint_url="http://fake-s3:8333",
        access_key="fake-key",
        secret_key="fake-secret",  # pragma: allowlist secret
        region_name="us-east-1",
    )
    store._s3 = fake_s3  # type: ignore[assignment]

    ws = "test-audit-ws"
    doc_id = "policies/return.md"
    store.store_document(
        workspace_id=ws,
        doc_id=doc_id,
        version=1,
        filename="return.md",
        content_bytes=b"# v1",
        actor="owner_alice",
    )
    store.record_indexed(
        workspace_id=ws,
        doc_id=doc_id,
        version=1,
        chunk_count=1,
        actor="owner_alice",
    )
    store.store_document(
        workspace_id=ws,
        doc_id=doc_id,
        version=2,
        filename="return.md",
        content_bytes=b"# v2",
        actor="owner_alice",
    )
    store.record_index_failed(
        workspace_id=ws,
        doc_id=doc_id,
        version=2,
        error_message="Qdrant timeout",
        actor="owner_alice",
    )
    store.record_indexed(
        workspace_id=ws,
        doc_id=doc_id,
        version=2,
        chunk_count=2,
        actor="owner_alice",
    )

    list_pages = 0
    get_object_calls = 0
    original_list = fake_s3.list_objects_v2
    original_get_object = fake_s3.get_object

    def _paginated_list_objects_v2(**kwargs):
        nonlocal list_pages
        list_pages += 1
        full = original_list(**kwargs)
        contents = full.get("Contents", [])
        start = int(kwargs.get("ContinuationToken") or "0")
        page_size = 2
        page = contents[start : start + page_size]
        next_start = start + page_size
        is_truncated = next_start < len(contents)
        resp = {
            "KeyCount": len(page),
            "Contents": page,
            "IsTruncated": is_truncated,
        }
        if is_truncated:
            resp["NextContinuationToken"] = str(next_start)
        return resp

    def _counting_get_object(*args, **kwargs):
        nonlocal get_object_calls
        get_object_calls += 1
        return original_get_object(*args, **kwargs)

    monkeypatch.setattr(fake_s3, "list_objects_v2", _paginated_list_objects_v2)
    monkeypatch.setattr(fake_s3, "get_object", _counting_get_object)

    events = store.list_audit_events(ws, doc_id, limit=2)
    assert list_pages >= 3
    assert get_object_calls == 2
    assert len(events) == 2
    assert events[0].event == AuditEventType.INDEX_FAILED
    assert events[0].version == 2
    assert events[1].event == AuditEventType.INDEX
    assert events[1].version == 2
    assert events[0].at < events[1].at


@pytest.mark.parametrize("invalid_limit", [0, -1, 201])
def test_document_store_list_audit_events_invalid_limit_raises_value_error(invalid_limit, fake_s3):
    """DocumentStore.list_audit_events rejects non-positive or oversized limits."""
    from services.knowledge.document_store import DocumentStore

    store = DocumentStore(
        endpoint_url="http://fake-s3:8333",
        access_key="fake-key",
        secret_key="fake-secret",  # pragma: allowlist secret
        region_name="us-east-1",
    )
    store._s3 = fake_s3  # type: ignore[assignment]

    with pytest.raises(ValueError):
        store.list_audit_events("test-audit-ws", "policies/return.md", limit=invalid_limit)


@pytest.mark.asyncio
async def test_knowledge_service_list_audit_events_forwards_limit():
    """KnowledgeService.list_audit_events forwards default and custom limit to DocumentStore."""
    service, mock_doc_store, _ = _create_portal_service_with_mock_store(
        directory_index=DirectoryIndex(
            workspace_id="ws-portal-test",
            updated_at="2026-11-26T10:00:00Z",
            documents=[],
        )
    )
    mock_doc_store.list_audit_events.return_value = []
    try:
        result_default = await service.list_audit_events("ws-portal-test", "policy.md")
        assert result_default == []
        mock_doc_store.list_audit_events.assert_called_once_with(
            "ws-portal-test",
            "policy.md",
            limit=50,
        )

        mock_doc_store.list_audit_events.reset_mock()
        result_custom = await service.list_audit_events("ws-portal-test", "policy.md", limit=7)
        assert result_custom == []
        mock_doc_store.list_audit_events.assert_called_once_with(
            "ws-portal-test",
            "policy.md",
            limit=7,
        )
    finally:
        await service.close()


def test_real_service_invalid_doc_id_returns_400_across_routes():
    """InvalidDocIdError from domain normalize_doc_id maps to HTTP 400 across non-upload KB routes."""
    ws_id = "ws-portal-test"
    service, _, _ = _create_portal_service_with_mock_store(
        directory_index=DirectoryIndex(
            workspace_id=ws_id,
            updated_at="2026-11-26T10:00:00Z",
            documents=[],
        )
    )
    client, test_app = _create_portal_test_client(service)
    try:
        res_get = client.get(
            "/api/v1/kb/documents/C:/secret.md",
            headers={"X-Workspace-ID": ws_id},
        )
        assert res_get.status_code == 400
        assert res_get.json()["error"]["status"] == 400

        res_index = client.post(
            "/api/v1/kb/documents/C:/secret.md/index",
            headers={"X-Workspace-ID": ws_id},
        )
        assert res_index.status_code == 400
        assert res_index.json()["error"]["status"] == 400
    finally:
        test_app.dependency_overrides.clear()
        asyncio.run(service.close())


def test_openapi_marks_mutating_kb_actor_deprecated_and_keeps_reconcile_active():
    """OpenAPI schema marks deprecated=true on all 7 mutating KB actor inputs and leaves reconcile active."""
    schema = create_app().openapi()
    components = schema["components"]["schemas"]
    paths = schema["paths"]

    # 3 JSON request body schemas
    for model_name in ("IngestDirectoryRequest", "RollbackRequest", "EditDocumentRequest"):
        actor_prop = components[model_name]["properties"]["actor"]
        assert actor_prop.get("deprecated") is True, f"{model_name}.actor should be deprecated in OpenAPI"

    # 1 multipart form parameter (ingest_document)
    ingest_body_schema = paths["/api/v1/kb/documents/ingest"]["post"]["requestBody"]["content"]["multipart/form-data"][
        "schema"
    ]
    if "$ref" in ingest_body_schema:
        ref_name = ingest_body_schema["$ref"].rsplit("/", 1)[-1]
        ingest_body_schema = components[ref_name]
    assert ingest_body_schema["properties"]["actor"].get("deprecated") is True

    # 3 query parameters (reindex_document, retract_document, delete_document)
    deprecated_query_endpoints = [
        ("/api/v1/kb/documents/{doc_id}/index", "post"),
        ("/api/v1/kb/documents/{doc_id}/retract", "post"),
        ("/api/v1/kb/documents/{doc_id}", "delete"),
    ]
    for path, method in deprecated_query_endpoints:
        params = paths[path][method]["parameters"]
        actor_params = [p for p in params if p["name"] == "actor" and p["in"] == "query"]
        assert len(actor_params) == 1, f"Expected query param 'actor' on {method.upper()} {path}"
        assert actor_params[0].get("deprecated") is True, f"{method.upper()} {path} actor should be deprecated"

    # reconcile_workspace keeps actor active and non-deprecated
    reconcile_params = paths["/api/v1/kb/reconcile"]["post"]["parameters"]
    reconcile_actor = [p for p in reconcile_params if p["name"] == "actor" and p["in"] == "query"]
    assert len(reconcile_actor) == 1
    assert reconcile_actor[0].get("deprecated") is not True


def test_operations_status_batch_returns_workspace_ops_and_flags_missing_or_cross_tenant(
    portal_client, mock_knowledge_service
):
    """POST /operations/status returns workspace ops and lists unknown or cross-tenant IDs in missing_op_ids."""
    from services.knowledge.schemas import OperationEvent

    op_ws1_a = OperationEvent(
        op_id="op_ws1_a",
        kind=OperationKind.INGEST,
        workspace_id="moc-mien-florist",
        doc_id="faq.md",
        seq=2,
        at="2026-11-01T00:00:05Z",
        status=OperationStatus.RUNNING,
        stage=OperationStage.EMBEDDED,
        stage_index=2,
        stage_count=5,
    )
    op_ws1_b = OperationEvent(
        op_id="op_ws1_b",
        kind=OperationKind.INDEX,
        workspace_id="moc-mien-florist",
        doc_id="policy.md",
        seq=3,
        at="2026-11-01T00:00:10Z",
        status=OperationStatus.SUCCEEDED,
        stage=OperationStage.ACTIVE,
        stage_index=4,
        stage_count=5,
    )
    op_other_ws = OperationEvent(
        op_id="op_other_ws",
        kind=OperationKind.INGEST,
        workspace_id="iron-viet-fitness",
        doc_id="secret.md",
        seq=1,
        at="2026-11-01T00:00:02Z",
        status=OperationStatus.RUNNING,
        stage=OperationStage.PARSED,
        stage_index=1,
        stage_count=5,
    )
    ops_by_id = {
        "op_ws1_a": op_ws1_a,
        "op_ws1_b": op_ws1_b,
        "op_other_ws": op_other_ws,
    }
    mock_knowledge_service.get_operation.side_effect = lambda op_id: ops_by_id.get(op_id)

    res = portal_client.post(
        "/api/v1/kb/operations/status",
        headers={"X-Workspace-ID": "moc-mien-florist"},
        json={
            "op_ids": [
                "op_ws1_a",
                "op_ws1_b",
                "op_ws1_a",  # duplicate
                "op_other_ws",  # cross-tenant
                "op_unknown",  # unknown
            ]
        },
    )

    assert res.status_code == 200
    body = res.json()
    assert set(body["operations"].keys()) == {"op_ws1_a", "op_ws1_b"}
    assert body["operations"]["op_ws1_a"]["doc_id"] == "faq.md"
    assert body["operations"]["op_ws1_b"]["status"] == "SUCCEEDED"
    assert body["missing_op_ids"] == ["op_other_ws", "op_unknown"]


def test_operations_status_batch_empty_list_returns_empty_result(portal_client, mock_knowledge_service):
    """POST /operations/status accepts an empty op_ids list and returns empty collections."""
    res = portal_client.post(
        "/api/v1/kb/operations/status",
        headers={"X-Workspace-ID": "moc-mien-florist"},
        json={"op_ids": []},
    )
    assert res.status_code == 200
    assert res.json() == {"operations": {}, "missing_op_ids": []}
    mock_knowledge_service.get_operation.assert_not_called()


def test_operations_status_batch_rejects_batches_larger_than_50(portal_client):
    """POST /operations/status rejects requests with more than 50 operation IDs with HTTP 422."""
    res = portal_client.post(
        "/api/v1/kb/operations/status",
        headers={"X-Workspace-ID": "moc-mien-florist"},
        json={"op_ids": [f"op_{i}" for i in range(51)]},
    )
    assert res.status_code == 422
