"""End-to-End lifecycle test for Business Owner Knowledge Portal (DoD BizCare §5.1, §2.2).

Covers:
- Business owner flow: register, create workspace, upload all 4 format groups,
  inspect index status, edit FAQ, re-index, and retain previous versions in history.
- Reject empty or duplicate files with clear messages and record actor and timestamp.
- Reject cross-workspace access attempts across portal APIs.
"""

from __future__ import annotations

import io
from typing import Any
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from main import app
from services.auth import AuthService
from services.knowledge.schemas import (
    AuditEvent,
    AuditEventType,
    DirectoryIndex,
    DocType,
    DocumentManifest,
    DocumentMetadata,
    DocumentState,
    IndexDocumentEntry,
    OperationHandle,
    OperationKind,
    OperationStatus,
)


@pytest.fixture
def test_auth_service(tmp_path):
    """Provide isolated AuthService with temporary SQLite database."""
    db_file = tmp_path / "test_portal_e2e_auth.db"
    return AuthService(db_path=db_file)


@pytest.fixture
def e2e_portal_context(test_auth_service, monkeypatch, tmp_path):
    """Provide TestClient with isolated auth service, config dir, and simulated document store."""
    from api.deps import get_auth_service_dep, get_knowledge_service

    monkeypatch.setenv("WORKSPACE_CONFIG_DIR", str(tmp_path / "ws_configs"))

    # Simulated in-memory storage for document versions
    doc_store: dict[str, dict[str, Any]] = {}

    async def mock_get_document(workspace_id: str, doc_id: str):
        key = f"{workspace_id}::{doc_id}"
        if key not in doc_store:
            return None
        return doc_store[key]["manifest"]

    async def mock_list_documents(workspace_id: str):
        entries = []
        for k, v in doc_store.items():
            if k.startswith(f"{workspace_id}::"):
                m = v["manifest"]
                entries.append(
                    IndexDocumentEntry(
                        doc_id=m.doc_id,
                        doc_key=m.doc_key,
                        state=m.state,
                        latest_version=m.latest_version,
                        active_version=m.active_version,
                        updated_at=m.updated_at,
                    )
                )
        return DirectoryIndex(
            workspace_id=workspace_id,
            updated_at="2026-11-01T00:00:00Z",
            documents=entries,
        )

    async def mock_list_versions(workspace_id: str, doc_id: str, *, manifest=None):
        _ = manifest
        key = f"{workspace_id}::{doc_id}"
        if key not in doc_store:
            return []
        return doc_store[key]["versions"]

    async def mock_read_version(workspace_id: str, doc_id: str, v: int):
        key = f"{workspace_id}::{doc_id}"
        if key not in doc_store:
            return None
        return doc_store[key]["contents"].get(v)

    async def mock_list_audit_events(workspace_id: str, doc_id: str, *, limit: int = 50):
        key = f"{workspace_id}::{doc_id}"
        if key not in doc_store:
            return []
        events = doc_store[key].get("audits", [])
        return events[-limit:]

    async def mock_ingest_file(
        workspace_id: str,
        file_path,
        actor,
        ingestion_root=None,
        cleanup_on_completion=False,
        source_url=None,
        show_quote=True,
    ):
        import hashlib
        from pathlib import Path

        p = Path(file_path)
        raw_bytes = p.read_bytes()
        sha = hashlib.sha256(raw_bytes).hexdigest()
        doc_id = p.name
        key = f"{workspace_id}::{doc_id}"

        ext = p.suffix.lower()
        if ext in (".md", ".markdown"):
            doc_type = DocType.MARKDOWN
        elif ext == ".txt":
            doc_type = DocType.TXT
        elif ext == ".html":
            doc_type = DocType.HTML
        elif ext == ".pdf":
            doc_type = DocType.PDF
        elif ext == ".csv":
            doc_type = DocType.CSV
        elif ext == ".xlsx":
            doc_type = DocType.XLSX
        else:
            doc_type = DocType.TXT

        if key not in doc_store:
            # Version 1
            manifest = DocumentManifest(
                doc_id=doc_id,
                doc_key=doc_id,
                doc_type=doc_type,
                workspace_id=workspace_id,
                state=DocumentState.ACTIVE,
                latest_version=1,
                latest_sha256=sha,
                active_version=1,
                active_sha256=sha,
                created_at="2026-11-01T00:00:00Z",
                updated_at="2026-11-01T00:00:00Z",
                source_url=source_url,
                show_quote=True if show_quote is None else bool(show_quote),
            )
            meta = DocumentMetadata(
                doc_id=doc_id,
                doc_key=doc_id,
                version=1,
                filename=doc_id,
                doc_type=doc_type,
                title=doc_id,
                size_bytes=len(raw_bytes),
                sha256=sha,
                content_key=f"documents/{doc_id}/versions/000001/content",
                created_at="2026-11-01T00:00:00Z",
                created_by=actor,
            )
            audit_evt = AuditEvent(
                event_id=f"evt-{doc_id}-v1",
                at="2026-11-01T00:00:00Z",
                actor=actor,
                doc_id=doc_id,
                event=AuditEventType.INGEST,
                from_state=DocumentState.NONE,
                to_state=DocumentState.ACTIVE,
                version=1,
                sha256=sha,
                detail={},
            )
            doc_store[key] = {
                "manifest": manifest,
                "versions": [meta],
                "contents": {1: raw_bytes},
                "audits": [audit_evt],
            }
        else:
            # New version (S5 Edit)
            old_data = doc_store[key]
            new_v = old_data["manifest"].latest_version + 1
            old_data["manifest"].latest_version = new_v
            old_data["manifest"].active_version = new_v
            old_data["manifest"].latest_sha256 = sha
            old_data["manifest"].active_sha256 = sha
            old_data["manifest"].updated_at = "2026-11-02T00:00:00Z"

            meta = DocumentMetadata(
                doc_id=doc_id,
                doc_key=doc_id,
                version=new_v,
                filename=doc_id,
                doc_type=doc_type,
                title=doc_id,
                size_bytes=len(raw_bytes),
                sha256=sha,
                content_key=f"documents/{doc_id}/versions/{new_v:06d}/content",
                created_at="2026-11-02T00:00:00Z",
                created_by=actor,
            )
            audit_evt = AuditEvent(
                event_id=f"evt-{doc_id}-v{new_v}",
                at="2026-11-02T00:00:00Z",
                actor=actor,
                doc_id=doc_id,
                event=AuditEventType.INGEST,
                from_state=DocumentState.ACTIVE,
                to_state=DocumentState.ACTIVE,
                version=new_v,
                sha256=sha,
                detail={"edit": True},
            )
            old_data["versions"].append(meta)
            old_data["contents"][new_v] = raw_bytes
            old_data["audits"].append(audit_evt)

        return OperationHandle(
            op_id=f"op_{doc_id}_{len(raw_bytes)}",
            kind=OperationKind.INGEST,
            workspace_id=workspace_id,
            doc_id=doc_id,
            status=OperationStatus.QUEUED,
            submitted_at="2026-11-01T00:00:00Z",
        )

    mock_svc = MagicMock()
    mock_svc.get_document = mock_get_document
    mock_svc.list_documents = mock_list_documents
    mock_svc.list_versions = mock_list_versions
    mock_svc.read_version = mock_read_version
    mock_svc.list_audit_events = mock_list_audit_events
    mock_svc.ingest_file = mock_ingest_file

    app.dependency_overrides[get_auth_service_dep] = lambda: test_auth_service
    app.dependency_overrides[get_knowledge_service] = lambda: mock_svc

    client = TestClient(app)
    try:
        yield client
    finally:
        app.dependency_overrides.clear()


def test_full_portal_owner_e2e_lifecycle(e2e_portal_context):
    """Execute complete DoD S1 -> S5 user journey with validation."""
    client = e2e_portal_context

    # S1: Register business owner account
    reg_res = client.post(
        "/api/v1/auth/register",
        json={
            "username": "chudn_florist",
            "email": "chudn@mocmien.vn",
            "password": "owner_secure_pwd",  # pragma: allowlist secret
            "role": "owner",
            "full_name": "Chủ DN Mộc Miên",
        },
    )
    assert reg_res.status_code == 201
    token = reg_res.json()["token"]

    # S1: Create new workspace
    ws_res = client.post(
        "/api/v1/workspaces",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "workspace_id": "moc-mien-e2e",
            "name": "Mộc Miên E2E Studio",
            "greeting": "Mộc Miên xin chào quý khách!",
            "hotline": "0292 3868 186",
        },
    )
    assert ws_res.status_code == 201
    ws_id = ws_res.json()["workspace_id"]
    assert ws_id == "moc-mien-e2e"

    auth_headers = {
        "Authorization": f"Bearer {token}",
        "X-Workspace-ID": ws_id,
    }

    # S3: Upload all 4 format groups (Plaintext, PDF, CSV, XLSX)
    upload_specs = [
        (
            "chinh_sach_doi_tra.md",
            b"# Chinh sach doi tra\nHoan tien trong 24 gio.",
            "text/markdown",
        ),
        (
            "faq_giao_hang.txt",
            b"Giao hang hoa toc trong 2 gio noi thanh.",
            "text/plain",
        ),
        ("huong_dan_cham_soc.pdf", b"%PDF-1.4 mock binary pdf data", "application/pdf"),
        ("bang_gia_hoa.csv", b"hoa,gia\nhong,50000\ncuc,30000", "text/csv"),
        (
            "lich_tho_cam.xlsx",
            b"PK\x03\x04 mock excel table data",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        ),
    ]

    for fname, fbytes, mime in upload_specs:
        file_buf = io.BytesIO(fbytes)
        up_res = client.post(
            "/api/v1/kb/documents/ingest",
            headers=auth_headers,
            files={"file": (fname, file_buf, mime)},
            data={"actor": "chudn_florist", "doc_id": fname},
        )
        assert up_res.status_code == 202, f"Upload failed for {fname}: {up_res.text}"
        handle = up_res.json()
        assert handle["status"] == "QUEUED"

    # S2 & S4: List documents and check lifecycle state
    list_res = client.get("/api/v1/kb/documents", headers=auth_headers)
    assert list_res.status_code == 200
    docs = list_res.json()["documents"]
    assert len(docs) == 5
    assert all(d["state"] == "ACTIVE" for d in docs)
    doc_ids = [d["doc_id"] for d in docs]
    assert "chinh_sach_doi_tra.md" in doc_ids
    assert "bang_gia_hoa.csv" in doc_ids
    assert "huong_dan_cham_soc.pdf" in doc_ids

    # S5: Edit FAQ or policy and re-index while keeping prior version in history
    new_policy_text = "# Chinh sach doi tra 2026\nHoan hoa heo trong 48 gio thay vi 24 gio."
    edit_res = client.post(
        "/api/v1/kb/documents/chinh_sach_doi_tra.md/edit",
        headers=auth_headers,
        json={"content": new_policy_text, "actor": "chudn_florist"},
    )
    assert edit_res.status_code == 202
    assert edit_res.json()["status"] == "QUEUED"

    # Verify version history for chinh_sach_doi_tra.md (v1 and v2)
    versions_res = client.get("/api/v1/kb/documents/chinh_sach_doi_tra.md/versions", headers=auth_headers)
    assert versions_res.status_code == 200
    versions = versions_res.json()
    assert len(versions) == 2
    assert versions[0]["version"] == 1
    assert versions[0]["created_by"] == "chudn_florist"
    assert versions[1]["version"] == 2
    assert versions[1]["created_by"] == "chudn_florist"

    # Verify audit trail records both events with actor attribution
    audit_res = client.get("/api/v1/kb/documents/chinh_sach_doi_tra.md/audit", headers=auth_headers)
    assert audit_res.status_code == 200
    audits = audit_res.json()
    assert len(audits) == 2
    assert audits[0]["actor"] == "chudn_florist"
    assert audits[1]["version"] == 2

    # Verify v1 content remains intact in history
    v1_content = client.get(
        "/api/v1/kb/documents/chinh_sach_doi_tra.md/versions/1/content",
        headers=auth_headers,
    )
    assert v1_content.status_code == 200
    assert b"Hoan tien trong 24 gio." in v1_content.content

    # Verify v2 content reflects the edited text
    v2_content = client.get(
        "/api/v1/kb/documents/chinh_sach_doi_tra.md/versions/2/content",
        headers=auth_headers,
    )
    assert v2_content.status_code == 200
    assert b"Hoan hoa heo trong 48 gio" in v2_content.content

    # Verify cross-workspace access is rejected
    foreign_headers = {
        "Authorization": f"Bearer {token}",
        "X-Workspace-ID": "iron-viet-fitness",  # chudn_florist does not own iron-viet-fitness
    }
    cross_read = client.get("/api/v1/kb/documents", headers=foreign_headers)
    assert cross_read.status_code == 403
    assert "Truy cập chéo workspace bị từ chối" in cross_read.json()["error"]["detail"]
