"""Security regression tests for per-workspace KB ingestion filesystem confinement (CWE-22)."""

from __future__ import annotations

import asyncio
import os
import shutil
import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.deps import HEADER_WORKSPACE_ID, get_knowledge_service, require_portal_owner
from api.v1.endpoints.kb import router as kb_router
from core.exceptions import register_exception_handlers
from schemas.auth import User, UserRole
from services.knowledge.admission import AdmissionGate
from services.knowledge.document_store import DocumentStore
from services.knowledge.path_guard import InvalidIngestionPathError
from services.knowledge.pipeline import IngestionPipeline
from services.knowledge.schemas import (
    IngestionStatus,
    OperationStatus,
)
from services.knowledge.service import KnowledgeService


def _create_real_pipeline(fake_s3) -> tuple[IngestionPipeline, DocumentStore]:
    """Create a real IngestionPipeline backed by FakeS3Client and mocked embedder/vector store."""
    from services.knowledge.embedder import EmbeddingSlotGate
    from services.knowledge.schemas import SparseVector

    doc_store = DocumentStore(
        endpoint_url="http://fake-s3:8333",
        access_key="fake-key",
        secret_key="fake-secret",  # pragma: allowlist secret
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
    mock_embedder.close = MagicMock()

    mock_vector_store = MagicMock()
    mock_vector_store.upsert_chunks.return_value = 1
    mock_vector_store.delete_document_chunks.return_value = None
    mock_vector_store.close = MagicMock()
    mock_vector_store.client = MagicMock()

    pipeline = IngestionPipeline(
        document_store=doc_store,
        embedder=mock_embedder,
        vector_store=mock_vector_store,
        dry_run=False,
    )
    return pipeline, doc_store


def _create_kb_app(service: KnowledgeService) -> FastAPI:
    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(kb_router, prefix="/api/v1/kb")

    mock_owner = User(
        user_id="usr_owner_check",
        username="owner_check",
        email="owner@check.local",
        role=UserRole.OWNER,
        full_name="Owner Check",
        created_at="2026-11-01T00:00:00Z",
    )
    app.dependency_overrides[get_knowledge_service] = lambda: service
    app.dependency_overrides[require_portal_owner] = lambda: mock_owner
    return app


def test_http_ingest_directory_blocks_outside_root_canary_and_does_not_leak_host_path(
    tmp_path: Path,
    fake_s3,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reproduces the exact CWE-22 canary scenario: outside-root absolute dir_path is rejected with 400."""
    kb_root = tmp_path / "kb_root"
    (kb_root / "tenant-check" / "staged").mkdir(parents=True)
    outside_dir = tmp_path / "outside_secret"
    outside_dir.mkdir()
    (outside_dir / "canary.txt").write_text("harmless-boundary-check-canary", encoding="utf-8")

    monkeypatch.setenv("KB_INGEST_ROOT_DIR", str(kb_root))
    monkeypatch.setenv("OUTSIDE_ROOT_DIR", str(outside_dir))

    pipeline, _ = _create_real_pipeline(fake_s3)
    service = KnowledgeService(pipeline=pipeline, gate=AdmissionGate(global_limit=4))
    try:
        app = _create_kb_app(service)
        client = TestClient(app)
        headers = {HEADER_WORKSPACE_ID: "tenant-check"}

        resp = client.post(
            "/api/v1/kb/documents/ingest-directory",
            headers=headers,
            json={"dir_path": os.environ["OUTSIDE_ROOT_DIR"], "recursive": True},
        )
        assert resp.status_code in (400, 403)
        body_text = resp.text
        assert str(kb_root) not in body_text
        assert str(outside_dir) not in body_text

        # Canary must NOT have been ingested or readable
        doc_resp = client.get(
            "/api/v1/kb/documents/canary.txt",
            headers=headers,
        )
        assert doc_resp.status_code == 404
        list_resp = client.get("/api/v1/kb/documents", headers=headers)
        assert list_resp.status_code == 200
        assert list_resp.json()["documents"] == []
    finally:
        asyncio.run(service.close())


@pytest.mark.parametrize(
    "bad_dir_path",
    [
        "",
        "   ",
        "/etc",
        "../other-tenant",
        "staged/../../outside_secret",
        "..",
        "C:/Windows/System32",
        "C:relative_drive",
        "\\\\server\\share\\docs",
        "staged\x00evil",
    ],
)
def test_http_ingest_directory_rejects_traversal_and_absolute_paths(
    bad_dir_path: str,
    tmp_path: Path,
    fake_s3,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """POST /documents/ingest-directory rejects absolute, traversal, drive, and NUL paths with HTTP 400."""
    kb_root = tmp_path / "kb_root"
    (kb_root / "tenant-check" / "staged").mkdir(parents=True)
    (kb_root / "other-tenant").mkdir(parents=True)
    monkeypatch.setenv("KB_INGEST_ROOT_DIR", str(kb_root))

    pipeline, _ = _create_real_pipeline(fake_s3)
    service = KnowledgeService(pipeline=pipeline, gate=AdmissionGate(global_limit=4))
    try:
        app = _create_kb_app(service)
        client = TestClient(app)

        resp = client.post(
            "/api/v1/kb/documents/ingest-directory",
            headers={HEADER_WORKSPACE_ID: "tenant-check"},
            json={"dir_path": bad_dir_path, "recursive": True},
        )
        assert resp.status_code == 400
        assert str(kb_root) not in resp.text
    finally:
        asyncio.run(service.close())


def test_http_ingest_directory_rejects_absolute_path_even_if_inside_workspace_root(
    tmp_path: Path,
    fake_s3,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """HTTP API accepts only relative subpaths; absolute paths inside workspace root are still rejected."""
    kb_root = tmp_path / "kb_root"
    inside_dir = kb_root / "tenant-check" / "staged"
    inside_dir.mkdir(parents=True)
    monkeypatch.setenv("KB_INGEST_ROOT_DIR", str(kb_root))

    pipeline, _ = _create_real_pipeline(fake_s3)
    service = KnowledgeService(pipeline=pipeline, gate=AdmissionGate(global_limit=4))
    try:
        app = _create_kb_app(service)
        client = TestClient(app)

        resp = client.post(
            "/api/v1/kb/documents/ingest-directory",
            headers={HEADER_WORKSPACE_ID: "tenant-check"},
            json={"dir_path": str(inside_dir), "recursive": True},
        )
        assert resp.status_code == 400
        assert str(kb_root) not in resp.text
    finally:
        asyncio.run(service.close())


def test_http_ingest_directory_rejects_escaping_symlink_dir(
    tmp_path: Path,
    fake_s3,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A symlink subdirectory pointing outside the workspace root is rejected synchronously with HTTP 400."""
    kb_root = tmp_path / "kb_root"
    ws_root = kb_root / "tenant-check"
    ws_root.mkdir(parents=True)

    outside_dir = tmp_path / "outside"
    outside_dir.mkdir()
    (outside_dir / "secret.txt").write_text("top-secret-canary", encoding="utf-8")

    escape_link = ws_root / "escape_dir"
    escape_link.symlink_to(outside_dir, target_is_directory=True)
    monkeypatch.setenv("KB_INGEST_ROOT_DIR", str(kb_root))

    pipeline, _ = _create_real_pipeline(fake_s3)
    service = KnowledgeService(pipeline=pipeline, gate=AdmissionGate(global_limit=4))
    try:
        app = _create_kb_app(service)
        client = TestClient(app)

        resp = client.post(
            "/api/v1/kb/documents/ingest-directory",
            headers={HEADER_WORKSPACE_ID: "tenant-check"},
            json={"dir_path": "escape_dir", "recursive": True},
        )
        assert resp.status_code == 400
        assert str(kb_root) not in resp.text
        assert str(outside_dir) not in resp.text
    finally:
        asyncio.run(service.close())


@pytest.mark.asyncio
async def test_http_ingest_directory_ingests_valid_relative_dir_and_skips_escaping_symlinks(
    tmp_path: Path,
    fake_s3,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Valid relative subdirectory succeeds (202), ingests valid files, and skips escaping file/dir symlinks."""
    import httpx

    kb_root = tmp_path / "kb_root"
    staged_dir = kb_root / "tenant-check" / "staged"
    staged_dir.mkdir(parents=True)
    (staged_dir / "allowed.txt").write_text("Allowed workspace content for indexing.", encoding="utf-8")

    outside_dir = tmp_path / "outside"
    outside_dir.mkdir()
    outside_file = outside_dir / "secret.txt"
    outside_file.write_text("outside-secret-must-not-be-ingested", encoding="utf-8")

    # Escaping file symlink and escaping directory symlink inside valid subdirectory
    (staged_dir / "link_secret.txt").symlink_to(outside_file)
    (staged_dir / "link_outside_dir").symlink_to(outside_dir, target_is_directory=True)

    monkeypatch.setenv("KB_INGEST_ROOT_DIR", str(kb_root))

    pipeline, _ = _create_real_pipeline(fake_s3)

    async with KnowledgeService(pipeline=pipeline, gate=AdmissionGate(global_limit=4)) as service:
        app = _create_kb_app(service)
        headers = {HEADER_WORKSPACE_ID: "tenant-check"}

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            resp = await client.post(
                "/api/v1/kb/documents/ingest-directory",
                headers=headers,
                json={"dir_path": "staged", "recursive": True},
            )
            assert resp.status_code == 202
            op_id = resp.json()["op_id"]

            # Wait for background directory ingestion task to finish
            for _ in range(40):
                op = service.get_operation(op_id)
                if op is not None and op.status in (OperationStatus.SUCCEEDED, OperationStatus.FAILED):
                    break
                await asyncio.sleep(0.05)

            op = service.get_operation(op_id)
            assert op is not None
            assert op.status == OperationStatus.SUCCEEDED

            # Allowed file was ingested and readable
            allowed_resp = await client.get("/api/v1/kb/documents/allowed.txt/versions/1/content", headers=headers)
            assert allowed_resp.status_code == 200
            assert allowed_resp.content == b"Allowed workspace content for indexing."

            # Escaping symlinks were skipped and NOT ingested
            secret_resp = await client.get("/api/v1/kb/documents/link_secret.txt", headers=headers)
            assert secret_resp.status_code == 404
            nested_secret_resp = await client.get(
                "/api/v1/kb/documents/link_outside_dir/secret.txt",
                headers=headers,
            )
            assert nested_secret_resp.status_code == 404


@pytest.mark.asyncio
async def test_direct_service_ingest_directory_rejects_outside_root_before_read_bytes(
    tmp_path: Path,
    fake_s3,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Direct KnowledgeService.ingest_directory rejects outside-root and cross-tenant paths before read_bytes()."""
    kb_root = tmp_path / "kb_root"
    (kb_root / "ws-alpha").mkdir(parents=True)
    (kb_root / "ws-beta").mkdir(parents=True)
    (kb_root / "ws-beta" / "beta.txt").write_text("beta secret", encoding="utf-8")

    outside_dir = tmp_path / "outside"
    outside_dir.mkdir()
    (outside_dir / "canary.txt").write_text("outside secret", encoding="utf-8")

    monkeypatch.setenv("KB_INGEST_ROOT_DIR", str(kb_root))
    pipeline, _ = _create_real_pipeline(fake_s3)

    with patch.object(Path, "read_bytes", side_effect=AssertionError("read_bytes must not be called")):
        async with KnowledgeService(pipeline=pipeline, gate=AdmissionGate(global_limit=4)) as service:
            with pytest.raises(InvalidIngestionPathError):
                await service.ingest_directory("ws-alpha", outside_dir, actor="tester")
            with pytest.raises(InvalidIngestionPathError):
                await service.ingest_directory("ws-alpha", kb_root / "ws-beta", actor="tester")
            with pytest.raises(InvalidIngestionPathError):
                await service.ingest_directory("ws-alpha", "../ws-beta", actor="tester")


@pytest.mark.asyncio
async def test_direct_service_ingest_file_rejects_outside_root_and_allows_trusted_upload_staging(
    tmp_path: Path,
    fake_s3,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Direct KnowledgeService.ingest_file rejects outside-root/symlinks and preserves upload staging."""
    kb_root = tmp_path / "kb_root"
    ws_alpha = kb_root / "ws-alpha"
    ws_beta = kb_root / "ws-beta"
    ws_alpha.mkdir(parents=True)
    ws_beta.mkdir(parents=True)

    outside_file = tmp_path / "outside.txt"
    outside_file.write_text("outside secret", encoding="utf-8")
    beta_file = ws_beta / "beta.txt"
    beta_file.write_text("beta secret", encoding="utf-8")
    symlink_file = ws_alpha / "escape.txt"
    symlink_file.symlink_to(outside_file)

    monkeypatch.setenv("KB_INGEST_ROOT_DIR", str(kb_root))
    pipeline, _ = _create_real_pipeline(fake_s3)

    with patch.object(Path, "read_bytes", side_effect=AssertionError("read_bytes must not be called")):
        async with KnowledgeService(pipeline=pipeline, gate=AdmissionGate(global_limit=4)) as service:
            with pytest.raises(InvalidIngestionPathError):
                await service.ingest_file("ws-alpha", outside_file, actor="tester")
            with pytest.raises(InvalidIngestionPathError):
                await service.ingest_file("ws-alpha", beta_file, actor="tester")
            with pytest.raises(InvalidIngestionPathError):
                await service.ingest_file("ws-alpha", symlink_file, actor="tester")

    # Verify trusted upload staging (<tempdir>/bizcare_uploads/<workspace_id>/<uuid>/...) is allowed
    staging_dir = Path(tempfile.gettempdir()) / "bizcare_uploads" / "ws-alpha" / uuid4().hex
    staging_dir.mkdir(parents=True, exist_ok=True)
    staged_file = staging_dir / "uploaded.txt"
    staged_file.write_text("Staged upload content.", encoding="utf-8")
    try:
        async with KnowledgeService(pipeline=pipeline, gate=AdmissionGate(global_limit=4)) as service:
            handle = await service.ingest_file(
                workspace_id="ws-alpha",
                file_path=staged_file,
                actor="tester",
                ingestion_root=staging_dir,
                cleanup_on_completion=True,
            )
            for _ in range(40):
                op = service.get_operation(handle.op_id)
                if op is not None and op.status in (OperationStatus.SUCCEEDED, OperationStatus.FAILED):
                    break
                await asyncio.sleep(0.05)
            op = service.get_operation(handle.op_id)
            assert op is not None
            assert op.status == OperationStatus.SUCCEEDED
            assert not staging_dir.exists()
    finally:
        shutil.rmtree(staging_dir, ignore_errors=True)

    # Cross-tenant upload staging path must still be rejected even with cleanup_on_completion=True
    other_staging = Path(tempfile.gettempdir()) / "bizcare_uploads" / "ws-beta" / uuid4().hex
    other_staging.mkdir(parents=True, exist_ok=True)
    other_file = other_staging / "stolen.txt"
    other_file.write_text("other tenant upload", encoding="utf-8")
    try:
        async with KnowledgeService(pipeline=pipeline, gate=AdmissionGate(global_limit=4)) as service:
            with pytest.raises(InvalidIngestionPathError):
                await service.ingest_file(
                    workspace_id="ws-alpha",
                    file_path=other_file,
                    actor="tester",
                    ingestion_root=other_staging,
                    cleanup_on_completion=True,
                )
    finally:
        shutil.rmtree(other_staging, ignore_errors=True)


def test_direct_pipeline_ingest_directory_rejects_outside_root_and_skips_escaping_symlinks(
    tmp_path: Path,
    fake_s3,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Direct IngestionPipeline.ingest_directory rejects outside-root and skips escaping symlinks."""
    kb_root = tmp_path / "kb_root"
    ws_alpha = kb_root / "ws-alpha"
    ws_alpha.mkdir(parents=True)
    (ws_alpha / "valid.txt").write_text("Valid workspace document content.", encoding="utf-8")

    outside_dir = tmp_path / "outside"
    outside_dir.mkdir()
    outside_file = outside_dir / "canary.txt"
    outside_file.write_text("outside-canary", encoding="utf-8")

    (ws_alpha / "escape_file.txt").symlink_to(outside_file)
    (ws_alpha / "escape_dir").symlink_to(outside_dir, target_is_directory=True)

    monkeypatch.setenv("KB_INGEST_ROOT_DIR", str(kb_root))
    pipeline, _ = _create_real_pipeline(fake_s3)

    with patch.object(Path, "read_bytes", side_effect=AssertionError("read_bytes must not be called")):
        with pytest.raises(InvalidIngestionPathError):
            pipeline.ingest_directory(outside_dir, workspace_id="ws-alpha", actor="tester")
        with pytest.raises(InvalidIngestionPathError):
            pipeline.ingest_directory(ws_alpha / "escape_dir", workspace_id="ws-alpha", actor="tester")

    # Valid workspace root ingests only valid.txt and skips both escaping symlinks
    report = pipeline.ingest_directory(ws_alpha, workspace_id="ws-alpha", actor="tester")
    assert report.total_documents == 1
    assert report.succeeded_documents == 1
    assert [doc.doc_id for doc in report.documents] == ["valid.txt"]
    assert report.documents[0].status == IngestionStatus.ACTIVE
