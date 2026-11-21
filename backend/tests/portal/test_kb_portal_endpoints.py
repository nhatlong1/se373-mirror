"""Tests for Portal Knowledge Base endpoints: Upload 4 format groups, Reject empty/duplicate, Edit FAQ (S3, S4, S5).

STRICT CONSTRAINT: No regular expressions are used in this test file.
"""

from __future__ import annotations

import hashlib
import io
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi.testclient import TestClient

from main import app
from schemas.auth import User, UserRole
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
    OperationStatus,
)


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
    """DoD: Tệp rỗng bị từ chối kèm thông báo rõ (BizCare §2.2.c)."""
    empty_file = io.BytesIO(b"")
    res = portal_client.post(
        "/api/v1/kb/documents/ingest",
        headers={"X-Workspace-ID": "moc-mien-florist"},
        files={"file": ("empty.md", empty_file, "text/markdown")},
        data={"actor": "owner_mocmien"},
    )
    assert res.status_code == 400
    assert "rỗng (0 bytes)" in res.json()["error"]["detail"]


def test_upload_unsupported_format_rejected_with_400(portal_client):
    """DoD: Chỉ đúng 4 nhóm định dạng được hỗ trợ (từ chối .exe, .zip, etc.)."""
    fake_exe = io.BytesIO(b"MZ\x90\x00\x03\x00")
    res = portal_client.post(
        "/api/v1/kb/documents/ingest",
        headers={"X-Workspace-ID": "moc-mien-florist"},
        files={"file": ("malware.exe", fake_exe, "application/octet-stream")},
        data={"actor": "owner_mocmien"},
    )
    assert res.status_code == 400
    assert "không được hỗ trợ" in res.json()["error"]["detail"]


def test_upload_duplicate_file_rejected_with_400(portal_client, mock_knowledge_service):
    """DoD: Tệp trùng với tài liệu hiện tại bị từ chối kèm thông báo rõ (BizCare §2.2.c)."""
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
        data={"actor": "owner_mocmien", "doc_id": "policy.md"},
    )
    assert res.status_code == 400
    assert "bị trùng" in res.json()["error"]["detail"]


def test_upload_supported_four_format_groups(portal_client, mock_knowledge_service):
    """DoD: Tải tài liệu đủ 4 nhóm định dạng (Plaintext, PDF, CSV, XLSX)."""
    mock_knowledge_service.get_document = AsyncMock(return_value=None)

    cases = [
        ("faq.md", b"# FAQ Content", "text/markdown"),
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
        file_obj = io.BytesIO(content)
        res = portal_client.post(
            "/api/v1/kb/documents/ingest",
            headers={"X-Workspace-ID": "moc-mien-florist"},
            files={"file": (filename, file_obj, mime)},
            data={"actor": "owner_mocmien", "doc_id": filename},
        )
        assert res.status_code == 202, f"Failed for {filename}: {res.text}"
        handle = res.json()
        assert handle["status"] == "QUEUED"
        assert handle["op_id"] is not None


def test_edit_faq_empty_content_rejected(portal_client):
    """S5: Sửa FAQ rỗng bị từ chối với 400/422."""
    res = portal_client.post(
        "/api/v1/kb/documents/faq_membership.md/edit",
        headers={"X-Workspace-ID": "moc-mien-florist"},
        json={"content": "   ", "actor": "owner_mocmien"},
    )
    assert res.status_code in (400, 422)


def test_edit_faq_unchanged_content_rejected(portal_client, mock_knowledge_service):
    """S5: Sửa FAQ với nội dung không đổi (trùng SHA-256) bị từ chối với 400."""
    existing_text = "# FAQ Membership\nOriginal answer."
    sha = hashlib.sha256(existing_text.encode("utf-8")).hexdigest()

    mock_manifest = DocumentManifest(
        doc_id="faq_membership.md",
        doc_key="faq_membership.md",
        doc_type=DocType.MARKDOWN,
        workspace_id="moc-mien-florist",
        state=DocumentState.ACTIVE,
        latest_version=1,
        latest_sha256=sha,
        active_version=1,
        active_sha256=sha,
        created_at="2026-11-01T00:00:00Z",
        updated_at="2026-11-01T00:00:00Z",
    )
    mock_knowledge_service.get_document = AsyncMock(return_value=mock_manifest)

    res = portal_client.post(
        "/api/v1/kb/documents/faq_membership.md/edit",
        headers={"X-Workspace-ID": "moc-mien-florist"},
        json={"content": existing_text, "actor": "owner_mocmien"},
    )
    assert res.status_code == 400
    assert "trùng khớp" in res.json()["error"]["detail"]


def test_edit_faq_succeeds_and_triggers_reindex(portal_client, mock_knowledge_service):
    """S5: Sửa FAQ thành công kích hoạt ingest_file để tạo version mới và index lại."""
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
        json={"content": new_text, "actor": "owner_mocmien"},
    )
    assert res.status_code == 202
    data = res.json()
    assert data["op_id"] == "op_test_123"
    assert data["status"] == "QUEUED"
    mock_knowledge_service.ingest_file.assert_called_once()


def test_list_documents_exposes_index_status_and_error_reason(
    portal_client, mock_knowledge_service
):
    """S4: list_documents derives index_status and error_reason from manifest/state."""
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
                    doc_id="failed.md",
                    doc_key="k2",
                    state=DocumentState.STORED,
                    active_version=1,
                    latest_version=1,
                    updated_at="2026-11-01T00:00:00Z",
                    index_status="failed",
                    error_reason="Qdrant connection refused",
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
    assert docs[0]["index_status"] == "indexed"
    assert docs[1]["index_status"] == "failed"
    assert docs[1]["error_reason"] == "Qdrant connection refused"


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


def test_document_store_list_audit_events_chronological(fake_s3):
    """DocumentStore.list_audit_events retrieves ingest & index audit trail chronologically."""
    from services.knowledge.document_store import DocumentStore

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
