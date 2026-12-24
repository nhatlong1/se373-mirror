"""Unit and integration tests for crash recovery, state reconciliation, and startup healing."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from core.config import get_settings
from services.knowledge.admission import AdmissionGate
from services.knowledge.document_store import DocumentStore
from services.knowledge.pipeline import IngestionPipeline
from services.knowledge.schemas import (
    DirectoryIndex,
    DocType,
    DocumentManifest,
    DocumentMetadata,
    DocumentState,
    IndexDocumentEntry,
)
from services.knowledge.service import KnowledgeService
from services.knowledge.vector_store import VectorStore


@pytest.fixture
def mock_stores():
    """Provide coordinated mock document store and vector store."""
    doc_store = MagicMock(spec=DocumentStore)
    doc_store.list_workspaces.return_value = ["ws-recover"]
    doc_store.get_doc_key.side_effect = lambda doc_id: f"key_{doc_id}"

    vec_store = MagicMock(spec=VectorStore)

    pipeline = MagicMock(spec=IngestionPipeline)
    pipeline.dry_run = False
    pipeline.document_store = doc_store
    pipeline.vector_store = vec_store
    pipeline.embedder = MagicMock()

    return doc_store, vec_store, pipeline


@pytest.mark.asyncio
async def test_reconcile_resumes_stranded_stored_document(mock_stores):
    """Reconcile discovers documents stranded in STORED state and triggers re-indexing to ACTIVE."""
    doc_store, _vec_store, pipeline = mock_stores

    # Directory contains one document stranded in STORED
    doc_store.rebuild_index.return_value = DirectoryIndex(
        workspace_id="ws-recover",
        updated_at="2026-11-07T00:00:00Z",
        documents=[
            IndexDocumentEntry(
                doc_id="interrupted.md",
                doc_key="key_interrupted.md",
                active_version=1,
                latest_version=1,
                state=DocumentState.STORED,
                updated_at="2026-11-07T00:00:00Z",
            )
        ],
    )
    doc_store.get_manifest.return_value = DocumentManifest(
        workspace_id="ws-recover",
        doc_id="interrupted.md",
        doc_key="key_interrupted.md",
        doc_type=DocType.MARKDOWN,
        state=DocumentState.STORED,
        latest_version=1,
        latest_sha256="sha-stored-123",
        active_version=1,
        active_sha256="sha-stored-123",
        indexed_version=None,
        created_at="2026-11-07T00:00:00Z",
        updated_at="2026-11-07T00:00:00Z",
    )

    async with KnowledgeService(pipeline=pipeline) as service:
        report = await service.reconcile(workspace_id="ws-recover")

        # Verify pipeline.reindex was called for the stranded document
        pipeline.reindex.assert_called_once_with("ws-recover", "interrupted.md", actor="reconcile")
        assert report["resumed_stored"] == 1
        assert report["repaired_active"] == 0
        assert report["documents_checked"] == 1


@pytest.mark.asyncio
async def test_reconcile_verifies_point_completeness_and_repairs_missing_points(mock_stores):
    """Reconcile checks Qdrant point completeness against meta.chunk_count and repairs desyncs."""
    doc_store, vec_store, pipeline = mock_stores

    doc_store.rebuild_index.return_value = DirectoryIndex(
        workspace_id="ws-recover",
        updated_at="2026-11-07T00:00:00Z",
        documents=[
            IndexDocumentEntry(
                doc_id="active_missing_pts.md",
                doc_key="key_active_missing_pts.md",
                active_version=2,
                latest_version=2,
                state=DocumentState.ACTIVE,
                updated_at="2026-11-07T00:00:00Z",
            )
        ],
    )
    doc_store.get_manifest.return_value = DocumentManifest(
        workspace_id="ws-recover",
        doc_id="active_missing_pts.md",
        doc_key="key_active_missing_pts.md",
        doc_type=DocType.MARKDOWN,
        state=DocumentState.ACTIVE,
        latest_version=2,
        latest_sha256="sha-active-456",
        active_version=2,
        active_sha256="sha-active-456",
        indexed_version=2,
        created_at="2026-11-07T00:00:00Z",
        updated_at="2026-11-07T00:00:00Z",
    )
    # Expected 5 chunks in meta.json
    doc_store.get_version_metadata.return_value = DocumentMetadata(
        doc_id="active_missing_pts.md",
        doc_key="key_active_missing_pts.md",
        version=2,
        filename="active_missing_pts.md",
        doc_type=DocType.MARKDOWN,
        title="Title",
        size_bytes=500,
        sha256="sha-active-456",
        chunk_count=5,
        content_key="key",
        created_at="2026-11-07T00:00:00Z",
        created_by="tester",
    )
    # But Qdrant only has 3 points matching this doc and sha
    vec_store.count_points.return_value = 3

    async with KnowledgeService(pipeline=pipeline) as service:
        report = await service.reconcile(workspace_id="ws-recover")

        # Must trigger reindex to repair the missing points
        pipeline.reindex.assert_called_once_with("ws-recover", "active_missing_pts.md", actor="reconcile")
        assert report["repaired_active"] == 1
        assert report["resumed_stored"] == 0


@pytest.mark.asyncio
async def test_reconcile_healthy_active_document_cleans_stale_points_without_reindex(mock_stores):
    """Reconcile on healthy document (points match meta.chunk_count) only cleans stale points."""
    doc_store, vec_store, pipeline = mock_stores

    doc_store.rebuild_index.return_value = DirectoryIndex(
        workspace_id="ws-recover",
        updated_at="2026-11-07T00:00:00Z",
        documents=[
            IndexDocumentEntry(
                doc_id="healthy.md",
                doc_key="key_healthy.md",
                active_version=1,
                latest_version=1,
                state=DocumentState.ACTIVE,
                updated_at="2026-11-07T00:00:00Z",
            )
        ],
    )
    doc_store.get_manifest.return_value = DocumentManifest(
        workspace_id="ws-recover",
        doc_id="healthy.md",
        doc_key="key_healthy.md",
        doc_type=DocType.MARKDOWN,
        state=DocumentState.ACTIVE,
        latest_version=1,
        latest_sha256="sha-healthy-789",
        active_version=1,
        active_sha256="sha-healthy-789",
        indexed_version=1,
        created_at="2026-11-07T00:00:00Z",
        updated_at="2026-11-07T00:00:00Z",
    )
    doc_store.get_version_metadata.return_value = DocumentMetadata(
        doc_id="healthy.md",
        doc_key="key_healthy.md",
        version=1,
        filename="healthy.md",
        doc_type=DocType.MARKDOWN,
        title="Healthy Title",
        size_bytes=500,
        sha256="sha-healthy-789",
        chunk_count=4,
        content_key="key",
        created_at="2026-11-07T00:00:00Z",
        created_by="tester",
    )
    # Qdrant has exact expected 4 active points and 4 total points (no stale/staging remnants)
    vec_store.count_points.return_value = 4

    async with KnowledgeService(pipeline=pipeline) as service:
        report = await service.reconcile(workspace_id="ws-recover")

        # Pipeline reindex must NOT be called
        pipeline.reindex.assert_not_called()
        # Healthy document with no stale or staged points must skip delete_stale_chunks
        vec_store.delete_stale_chunks.assert_not_called()
        assert report["repaired_active"] == 0
        assert report["resumed_stored"] == 0


@pytest.mark.asyncio
async def test_reconcile_active_document_with_stale_points_invokes_delete_stale_chunks(mock_stores):
    """Reconcile invokes delete_stale_chunks only when total points exceed active points."""
    doc_store, vec_store, pipeline = mock_stores

    doc_store.rebuild_index.return_value = DirectoryIndex(
        workspace_id="ws-recover",
        updated_at="2026-11-07T00:00:00Z",
        documents=[
            IndexDocumentEntry(
                doc_id="stale.md",
                doc_key="key_stale.md",
                active_version=2,
                latest_version=2,
                state=DocumentState.ACTIVE,
                updated_at="2026-11-07T00:00:00Z",
            )
        ],
    )
    doc_store.get_manifest.return_value = DocumentManifest(
        workspace_id="ws-recover",
        doc_id="stale.md",
        doc_key="key_stale.md",
        doc_type=DocType.MARKDOWN,
        state=DocumentState.ACTIVE,
        latest_version=2,
        latest_sha256="sha-stale-v2",
        active_version=2,
        active_sha256="sha-stale-v2",
        indexed_version=2,
        created_at="2026-11-07T00:00:00Z",
        updated_at="2026-11-07T00:00:00Z",
    )
    doc_store.get_version_metadata.return_value = DocumentMetadata(
        doc_id="stale.md",
        doc_key="key_stale.md",
        version=2,
        filename="stale.md",
        doc_type=DocType.MARKDOWN,
        title="Stale Title",
        size_bytes=500,
        sha256="sha-stale-v2",
        chunk_count=4,
        content_key="key",
        created_at="2026-11-07T00:00:00Z",
        created_by="tester",
    )
    # 4 active points match chunk_count, but 6 total points exist (2 stale/staging remnants)
    vec_store.count_points.side_effect = lambda _ws, **_kwargs: 6 if _kwargs.get("include_staging") else 4

    async with KnowledgeService(pipeline=pipeline) as service:
        report = await service.reconcile(workspace_id="ws-recover")

        pipeline.reindex.assert_not_called()
        vec_store.delete_stale_chunks.assert_called_once_with("ws-recover", "stale.md", "sha-stale-v2")
        assert report["repaired_active"] == 0
        assert report["resumed_stored"] == 0


@pytest.mark.asyncio
async def test_reconcile_scans_all_workspaces_when_none_specified(mock_stores):
    """Calling reconcile() with None scans all workspaces discovered via list_workspaces()."""
    doc_store, _vec_store, pipeline = mock_stores
    doc_store.list_workspaces.return_value = ["ws-alpha", "ws-beta"]
    doc_store.rebuild_index.return_value = DirectoryIndex(
        workspace_id="any",
        updated_at="2026-11-07T00:00:00Z",
        documents=[],
    )

    async with KnowledgeService(pipeline=pipeline) as service:
        report = await service.reconcile()

        assert report["workspaces"] == ["ws-alpha", "ws-beta"]
        assert doc_store.rebuild_index.call_count == 2


@pytest.mark.asyncio
async def test_startup_reconcile_configurable(mock_stores):
    """KnowledgeService.startup() runs reconcile if KNOWLEDGE_RECONCILE_ON_STARTUP is enabled."""
    _, _, pipeline = mock_stores

    async with KnowledgeService(pipeline=pipeline) as service:
        service.reconcile = AsyncMock(return_value={"reconciled": True})

        with patch.object(get_settings(), "knowledge_reconcile_on_startup", True):
            await service.startup()
            service.reconcile.assert_awaited_once()

        service.reconcile.reset_mock()
        with patch.object(get_settings(), "knowledge_reconcile_on_startup", False):
            await service.startup()
            service.reconcile.assert_not_awaited()


@pytest.mark.asyncio
async def test_reconcile_skips_active_inflight_document_in_admission_gate(mock_stores):
    """Reconcile must skip documents currently undergoing active processing in AdmissionGate."""
    doc_store, _vec_store, pipeline = mock_stores

    doc_store.rebuild_index.return_value = DirectoryIndex(
        workspace_id="ws-recover",
        updated_at="2026-11-07T00:00:00Z",
        documents=[
            IndexDocumentEntry(
                doc_id="inflight.md",
                doc_key="key_inflight.md",
                active_version=1,
                latest_version=1,
                state=DocumentState.STORED,
                updated_at="2026-11-07T00:00:00Z",
            )
        ],
    )
    doc_store.get_manifest.return_value = DocumentManifest(
        workspace_id="ws-recover",
        doc_id="inflight.md",
        doc_key="key_inflight.md",
        doc_type=DocType.MARKDOWN,
        state=DocumentState.STORED,
        latest_version=1,
        latest_sha256="sha-inflight",
        active_version=1,
        active_sha256="sha-inflight",
        indexed_version=None,
        created_at="2026-11-07T00:00:00Z",
        updated_at="2026-11-07T00:00:00Z",
    )

    gate = MagicMock(spec=AdmissionGate)
    gate.global_limit = 10
    gate.embed_limit = 4
    gate.is_active.return_value = True

    async with KnowledgeService(pipeline=pipeline, gate=gate) as service:
        report = await service.reconcile(workspace_id="ws-recover")

        pipeline.reindex.assert_not_called()
        assert report["skipped_in_flight"] == 1
        assert report["resumed_stored"] == 0


@pytest.mark.asyncio
async def test_reconcile_acquires_admission_gate_for_each_repaired_document(mock_stores):
    """Reconcile must acquire AdmissionGate slots for repaired/resumed documents to respect concurrency limits."""
    doc_store, _vec_store, pipeline = mock_stores

    doc_store.rebuild_index.return_value = DirectoryIndex(
        workspace_id="ws-recover",
        updated_at="2026-11-07T00:00:00Z",
        documents=[
            IndexDocumentEntry(
                doc_id="stranded.md",
                doc_key="key_stranded.md",
                active_version=1,
                latest_version=1,
                state=DocumentState.STORED,
                updated_at="2026-11-07T00:00:00Z",
            )
        ],
    )
    doc_store.get_manifest.return_value = DocumentManifest(
        workspace_id="ws-recover",
        doc_id="stranded.md",
        doc_key="key_stranded.md",
        doc_type=DocType.MARKDOWN,
        state=DocumentState.STORED,
        latest_version=1,
        latest_sha256="sha-stranded",
        active_version=1,
        active_sha256="sha-stranded",
        indexed_version=None,
        created_at="2026-11-07T00:00:00Z",
        updated_at="2026-11-07T00:00:00Z",
    )

    gate = AdmissionGate()
    acquire_spy = AsyncMock(wraps=gate.acquire)
    gate.acquire = acquire_spy

    async with KnowledgeService(pipeline=pipeline, gate=gate) as service:
        await service.reconcile(workspace_id="ws-recover")
        acquire_spy.assert_called_once_with("ws-recover", "stranded.md")


@pytest.mark.asyncio
async def test_reconcile_purges_lingering_points_for_retracted_document(mock_stores):
    """Reconcile discovers RETRACTED document with lingering Qdrant points and purges them."""
    doc_store, vec_store, pipeline = mock_stores

    doc_store.rebuild_index.return_value = DirectoryIndex(
        workspace_id="ws-recover",
        updated_at="2026-11-07T00:00:00Z",
        documents=[
            IndexDocumentEntry(
                doc_id="retracted.md",
                doc_key="key_retracted.md",
                active_version=1,
                latest_version=1,
                state=DocumentState.RETRACTED,
                updated_at="2026-11-07T00:00:00Z",
            )
        ],
    )
    doc_store.get_manifest.return_value = DocumentManifest(
        workspace_id="ws-recover",
        doc_id="retracted.md",
        doc_key="key_retracted.md",
        doc_type=DocType.MARKDOWN,
        state=DocumentState.RETRACTED,
        latest_version=1,
        latest_sha256="sha-retracted",
        active_version=1,
        active_sha256="sha-retracted",
        indexed_version=None,
        created_at="2026-11-07T00:00:00Z",
        updated_at="2026-11-07T00:00:00Z",
    )
    vec_store.count_points.return_value = 2

    async with KnowledgeService(pipeline=pipeline) as service:
        report = await service.reconcile(workspace_id="ws-recover")

        vec_store.delete_document_chunks.assert_called_once_with("ws-recover", "retracted.md")
        assert report["purged_retracted"] == 1
        pipeline.reindex.assert_not_called()


def _make_recovery_chunk(
    chunk_id: str,
    doc_id: str,
    content_sha256: str,
    chunk_index: int,
    chunk_count: int,
    *,
    index_generation: str = "gen-1",
):
    from services.knowledge.embedder import TARGET_VECTOR_DIMENSION
    from services.knowledge.schemas import ChunkMetadata, ProcessedChunk, SparseVector

    return ProcessedChunk(
        chunk_id=chunk_id,
        text=f"Chunk {chunk_index}",
        metadata=ChunkMetadata(
            doc_id=doc_id,
            content_sha256=content_sha256,
            index_generation=index_generation,
            version=1,
            title="Doc",
            doc_type=DocType.MARKDOWN,
            location="Sec",
            heading_path=["Sec"],
            chunk_index=chunk_index,
            chunk_count=chunk_count,
            embedding_model="emb",
            indexed_at="2026-11-21T00:00:00Z",
            page_content=f"Chunk {chunk_index}",
        ),
        embedding=[0.05] * TARGET_VECTOR_DIMENSION,
        sparse_embedding=SparseVector(indices=[1], values=[1.0]),
    )


@pytest.mark.asyncio
async def test_reconcile_retracted_document_purges_stranded_staging_points():
    """Reconcile detects and purges stranded is_staging=True points on RETRACTED documents."""
    from qdrant_client import QdrantClient

    ws = "ws-retract-stage"
    vec_store = VectorStore(client=QdrantClient(":memory:"))
    staged_only = _make_recovery_chunk("ret_s_0", "retracted.md", "sha-ret", 0, 1)
    vec_store.upsert_chunks(ws, [staged_only], staging=True)
    assert vec_store.count_points(ws, doc_id="retracted.md") == 0
    assert vec_store.count_points(ws, doc_id="retracted.md", include_staging=True) == 1

    doc_store = MagicMock(spec=DocumentStore)
    doc_store.rebuild_index.return_value = DirectoryIndex(
        workspace_id=ws,
        updated_at="2026-11-21T00:00:00Z",
        documents=[
            IndexDocumentEntry(
                doc_id="retracted.md",
                doc_key="key_retracted.md",
                active_version=1,
                latest_version=1,
                state=DocumentState.RETRACTED,
                updated_at="2026-11-21T00:00:00Z",
            )
        ],
    )
    doc_store.get_manifest.return_value = DocumentManifest(
        workspace_id=ws,
        doc_id="retracted.md",
        doc_key="key_retracted.md",
        doc_type=DocType.MARKDOWN,
        state=DocumentState.RETRACTED,
        latest_version=1,
        latest_sha256="sha-ret",
        active_version=1,
        active_sha256="sha-ret",
        indexed_version=None,
        created_at="2026-11-21T00:00:00Z",
        updated_at="2026-11-21T00:00:00Z",
    )

    pipeline = MagicMock(spec=IngestionPipeline)
    pipeline.dry_run = False
    pipeline.document_store = doc_store
    pipeline.vector_store = vec_store
    pipeline.embedder = MagicMock()

    async with KnowledgeService(pipeline=pipeline) as service:
        report = await service.reconcile(workspace_id=ws)
        assert report["purged_retracted"] == 1
        assert vec_store.count_points(ws, doc_id="retracted.md", include_staging=True) == 0


@pytest.mark.asyncio
async def test_reconcile_active_excludes_staging_from_completeness_and_purges_remnants():
    """Reconcile ignores unactivated staging points in completeness checks and cleans stranded staging/stale points."""
    from qdrant_client import QdrantClient

    ws = "ws-active-stage"
    vec_store = VectorStore(client=QdrantClient(":memory:"))

    # Doc A: ACTIVE expecting 2 chunks, but only 2 unactivated staging points exist -> must repair
    vec_store.upsert_chunks(
        ws,
        [
            _make_recovery_chunk("a_0", "incomplete.md", "sha-a", 0, 2),
            _make_recovery_chunk("a_1", "incomplete.md", "sha-a", 1, 2),
        ],
        staging=True,
    )

    # Doc B: ACTIVE expecting 2 chunks, has 2 active + 1 stranded staging + 1 old version -> clean stale without reindex
    vec_store.upsert_chunks(
        ws,
        [
            _make_recovery_chunk("b_0", "healthy.md", "sha-b", 0, 2, index_generation="g2"),
            _make_recovery_chunk("b_1", "healthy.md", "sha-b", 1, 2, index_generation="g2"),
            _make_recovery_chunk("b_old_0", "healthy.md", "sha-b-old", 0, 1, index_generation="g1"),
        ],
        staging=False,
    )
    vec_store.upsert_chunks(
        ws,
        [
            _make_recovery_chunk("b_stage_0", "healthy.md", "sha-b", 0, 2, index_generation="g3"),
        ],
        staging=True,
    )

    doc_store = MagicMock(spec=DocumentStore)
    doc_store.rebuild_index.return_value = DirectoryIndex(
        workspace_id=ws,
        updated_at="2026-11-21T00:00:00Z",
        documents=[
            IndexDocumentEntry(
                doc_id="incomplete.md",
                doc_key="key_a",
                active_version=1,
                latest_version=1,
                state=DocumentState.ACTIVE,
                updated_at="2026-11-21T00:00:00Z",
            ),
            IndexDocumentEntry(
                doc_id="healthy.md",
                doc_key="key_b",
                active_version=2,
                latest_version=2,
                state=DocumentState.ACTIVE,
                updated_at="2026-11-21T00:00:00Z",
            ),
        ],
    )
    manifests = {
        "key_a": DocumentManifest(
            workspace_id=ws,
            doc_id="incomplete.md",
            doc_key="key_a",
            doc_type=DocType.MARKDOWN,
            state=DocumentState.ACTIVE,
            latest_version=1,
            latest_sha256="sha-a",
            active_version=1,
            active_sha256="sha-a",
            indexed_version=1,
            created_at="2026-11-21T00:00:00Z",
            updated_at="2026-11-21T00:00:00Z",
        ),
        "key_b": DocumentManifest(
            workspace_id=ws,
            doc_id="healthy.md",
            doc_key="key_b",
            doc_type=DocType.MARKDOWN,
            state=DocumentState.ACTIVE,
            latest_version=2,
            latest_sha256="sha-b",
            active_version=2,
            active_sha256="sha-b",
            indexed_version=2,
            created_at="2026-11-21T00:00:00Z",
            updated_at="2026-11-21T00:00:00Z",
        ),
    }
    metas = {
        ("key_a", 1): DocumentMetadata(
            doc_id="incomplete.md",
            doc_key="key_a",
            version=1,
            filename="incomplete.md",
            doc_type=DocType.MARKDOWN,
            title="A",
            size_bytes=100,
            sha256="sha-a",
            chunk_count=2,
            content_key="k",
            created_at="2026-11-21T00:00:00Z",
            created_by="tester",
        ),
        ("key_b", 2): DocumentMetadata(
            doc_id="healthy.md",
            doc_key="key_b",
            version=2,
            filename="healthy.md",
            doc_type=DocType.MARKDOWN,
            title="B",
            size_bytes=100,
            sha256="sha-b",
            chunk_count=2,
            content_key="k",
            created_at="2026-11-21T00:00:00Z",
            created_by="tester",
        ),
    }
    doc_store.get_manifest.side_effect = lambda _ws, dk: manifests[dk]
    doc_store.get_version_metadata.side_effect = lambda _ws, dk, v: metas[(dk, v)]

    pipeline = MagicMock(spec=IngestionPipeline)
    pipeline.dry_run = False
    pipeline.document_store = doc_store
    pipeline.vector_store = vec_store
    pipeline.embedder = MagicMock()

    async with KnowledgeService(pipeline=pipeline) as service:
        report = await service.reconcile(workspace_id=ws)
        pipeline.reindex.assert_called_once_with(ws, "incomplete.md", actor="reconcile")
        assert report["repaired_active"] == 1
        assert vec_store.count_points(ws, doc_id="healthy.md", include_staging=True) == 2
        assert vec_store.count_points(ws, doc_id="healthy.md", content_sha256="sha-b") == 2


def _make_test_document_store(s3_client: object) -> DocumentStore:
    """Create a DocumentStore backed by a fake or mocked S3 client."""
    store = DocumentStore(
        endpoint_url="http://fake-s3:8333",
        access_key="fake-key",
        secret_key="fake-secret",  # pragma: allowlist secret
        region_name="us-east-1",
    )
    store._s3 = s3_client  # type: ignore[assignment]
    return store


@pytest.mark.parametrize("error_code", ["NoSuchBucket", "NoSuchKey", "404", "NotFound"])
def test_get_manifest_and_version_metadata_return_none_without_head_bucket(error_code: str):
    """get_manifest and get_version_metadata return None on missing bucket/key without calling head_bucket."""
    from botocore.exceptions import ClientError

    mock_s3 = MagicMock()
    mock_s3.get_object.side_effect = ClientError(
        {"Error": {"Code": error_code, "Message": "Missing"}},
        "GetObject",
    )
    store = _make_test_document_store(mock_s3)

    assert store.get_manifest("ws-missing", "doc-key-1") is None
    assert store.get_version_metadata("ws-missing", "doc-key-1", 1) is None
    mock_s3.head_bucket.assert_not_called()
    assert mock_s3.get_object.call_count == 2


def test_get_manifest_and_version_metadata_reraise_non_404_client_error():
    """get_manifest and get_version_metadata propagate non-404 S3 errors without calling head_bucket."""
    from botocore.exceptions import ClientError

    mock_s3 = MagicMock()
    mock_s3.get_object.side_effect = ClientError(
        {"Error": {"Code": "AccessDenied", "Message": "Forbidden"}, "ResponseMetadata": {"HTTPStatusCode": 403}},
        "GetObject",
    )
    store = _make_test_document_store(mock_s3)

    with pytest.raises(ClientError):
        store.get_manifest("ws-denied", "doc-key-1")
    with pytest.raises(ClientError):
        store.get_version_metadata("ws-denied", "doc-key-1", 1)
    mock_s3.head_bucket.assert_not_called()


def test_resolve_reconcile_workers_scales_with_cpu_count_cgroup_and_overrides(monkeypatch: pytest.MonkeyPatch):
    """Default reconciliation concurrency scales dynamically with os.cpu_count(), cgroup quotas, and overrides."""
    from services.knowledge import document_store as ds_mod

    monkeypatch.setattr(ds_mod, "_read_cgroup_cpu_quota", lambda: None)

    monkeypatch.setattr(ds_mod.os, "cpu_count", lambda: 1)
    assert ds_mod.resolve_reconcile_workers() == 2

    monkeypatch.setattr(ds_mod.os, "cpu_count", lambda: 4)
    assert ds_mod.resolve_reconcile_workers() == 8
    assert ds_mod.resolve_reconcile_workers(pool_cap=10, gate_limit=10) == 8
    assert ds_mod.resolve_reconcile_workers(pool_cap=10, gate_limit=5) == 5

    monkeypatch.setattr(ds_mod.os, "cpu_count", lambda: 16)
    assert ds_mod.resolve_reconcile_workers() == 16
    assert ds_mod.resolve_reconcile_workers(pool_cap=10, gate_limit=10) == 10

    # Container cgroup quota caps effective CPUs below host os.cpu_count()
    monkeypatch.setattr(ds_mod.os, "cpu_count", lambda: 8)
    monkeypatch.setattr(ds_mod, "_read_cgroup_cpu_quota", lambda: 2)
    assert ds_mod.resolve_reconcile_workers() == 4

    # Explicit max_workers override takes precedence
    assert ds_mod.resolve_reconcile_workers(max_workers=3, pool_cap=10, gate_limit=10) == 3
    assert ds_mod.resolve_reconcile_workers(max_workers=12, pool_cap=4, gate_limit=2) == 12


@pytest.mark.asyncio
async def test_reconcile_respects_dynamic_cpu_scaling_and_explicit_max_workers(
    mock_stores, monkeypatch: pytest.MonkeyPatch
):
    """KnowledgeService.reconcile passes dynamically scaled concurrency and respects explicit max_workers."""
    from services.knowledge import document_store as ds_mod

    doc_store, _vec_store, pipeline = mock_stores
    doc_store.rebuild_index.return_value = DirectoryIndex(
        workspace_id="ws-scale",
        updated_at="2026-11-21T00:00:00Z",
        documents=[],
    )

    monkeypatch.setattr(ds_mod, "_read_cgroup_cpu_quota", lambda: None)
    monkeypatch.setattr(ds_mod.os, "cpu_count", lambda: 4)

    async with KnowledgeService(pipeline=pipeline) as service:
        await service.reconcile(workspace_id="ws-scale")
        _, default_kwargs = doc_store.rebuild_index.call_args
        assert default_kwargs["max_workers"] == 8

        doc_store.rebuild_index.reset_mock()
        await service.reconcile(workspace_id="ws-scale", max_workers=3)
        _, override_kwargs = doc_store.rebuild_index.call_args
        assert override_kwargs["max_workers"] == 3


def test_rebuild_index_parallel_preserves_sorted_doc_id_order_and_populates_manifests(fake_s3):
    """rebuild_index fetches manifests concurrently, preserves sorted doc_id order, and fills manifests_out."""
    store = _make_test_document_store(fake_s3)

    ws = "ws-order"
    doc_ids = ["z/last.md", "a/first.md", "m/middle.md", "b/second.md", "k/keep.md"]
    for doc_id in doc_ids:
        store.store_document(
            workspace_id=ws,
            doc_id=doc_id,
            version=1,
            filename=doc_id.split("/")[-1],
            content_bytes=f"# {doc_id}".encode(),
            actor="tester",
            doc_type=DocType.MARKDOWN,
            title=doc_id,
        )

    manifests_out: dict[str, DocumentManifest] = {}
    rebuilt = store.rebuild_index(ws, max_workers=4, manifests_out=manifests_out)

    assert [entry.doc_id for entry in rebuilt.documents] == sorted(doc_ids)
    assert len(manifests_out) == len(doc_ids)
    for entry in rebuilt.documents:
        assert manifests_out[entry.doc_key].doc_id == entry.doc_id


@pytest.mark.asyncio
async def test_reconcile_integration_all_document_states_stats_and_vectors(fake_s3):
    """Integration test verifying reconcile stats and vector states across all document states."""
    from qdrant_client import QdrantClient

    ws = "ws-all-states"
    doc_store = _make_test_document_store(fake_s3)
    vec_store = VectorStore(client=QdrantClient(":memory:"))

    # 1. Healthy ACTIVE document (2 active points matching chunk_count=2, no stale/staging)
    doc_store.store_document(
        workspace_id=ws,
        doc_id="01-healthy.md",
        version=1,
        filename="01-healthy.md",
        content_bytes=b"# Healthy",
        actor="seed",
        doc_type=DocType.MARKDOWN,
        title="Healthy",
    )
    healthy_manifest = doc_store.record_indexed(
        workspace_id=ws,
        doc_id="01-healthy.md",
        version=1,
        chunk_count=2,
        actor="seed",
    )
    assert healthy_manifest.active_sha256 is not None
    vec_store.upsert_chunks(
        ws,
        [
            _make_recovery_chunk("h_0", "01-healthy.md", healthy_manifest.active_sha256, 0, 2),
            _make_recovery_chunk("h_1", "01-healthy.md", healthy_manifest.active_sha256, 1, 2),
        ],
        staging=False,
    )

    # 2. Stale-chunk ACTIVE document (2 active points + 1 old hash + 1 stranded staging)
    doc_store.store_document(
        workspace_id=ws,
        doc_id="02-stale.md",
        version=1,
        filename="02-stale.md",
        content_bytes=b"# Stale",
        actor="seed",
        doc_type=DocType.MARKDOWN,
        title="Stale",
    )
    stale_manifest = doc_store.record_indexed(
        workspace_id=ws,
        doc_id="02-stale.md",
        version=1,
        chunk_count=2,
        actor="seed",
    )
    assert stale_manifest.active_sha256 is not None
    vec_store.upsert_chunks(
        ws,
        [
            _make_recovery_chunk("s_0", "02-stale.md", stale_manifest.active_sha256, 0, 2, index_generation="g2"),
            _make_recovery_chunk("s_1", "02-stale.md", stale_manifest.active_sha256, 1, 2, index_generation="g2"),
            _make_recovery_chunk("s_old", "02-stale.md", "old-sha", 0, 1, index_generation="g1"),
        ],
        staging=False,
    )
    vec_store.upsert_chunks(
        ws,
        [_make_recovery_chunk("s_stage", "02-stale.md", stale_manifest.active_sha256, 0, 2, index_generation="g3")],
        staging=True,
    )

    # 3. Mismatched ACTIVE document (expects 3 chunks, only 1 active point in Qdrant)
    doc_store.store_document(
        workspace_id=ws,
        doc_id="03-mismatch.md",
        version=1,
        filename="03-mismatch.md",
        content_bytes=b"# Mismatch",
        actor="seed",
        doc_type=DocType.MARKDOWN,
        title="Mismatch",
    )
    mismatch_manifest = doc_store.record_indexed(
        workspace_id=ws,
        doc_id="03-mismatch.md",
        version=1,
        chunk_count=3,
        actor="seed",
    )
    assert mismatch_manifest.active_sha256 is not None
    vec_store.upsert_chunks(
        ws,
        [_make_recovery_chunk("m_0", "03-mismatch.md", mismatch_manifest.active_sha256, 0, 3)],
        staging=False,
    )

    # 4. Stranded STORED document
    doc_store.store_document(
        workspace_id=ws,
        doc_id="04-stored.md",
        version=1,
        filename="04-stored.md",
        content_bytes=b"# Stored",
        actor="seed",
        doc_type=DocType.MARKDOWN,
        title="Stored",
    )

    # 5. RETRACTED document with lingering active + staging points
    doc_store.store_document(
        workspace_id=ws,
        doc_id="05-retracted.md",
        version=1,
        filename="05-retracted.md",
        content_bytes=b"# Retracted",
        actor="seed",
        doc_type=DocType.MARKDOWN,
        title="Retracted",
    )
    retracted_manifest = doc_store.record_indexed(
        workspace_id=ws,
        doc_id="05-retracted.md",
        version=1,
        chunk_count=1,
        actor="seed",
    )
    assert retracted_manifest.active_sha256 is not None
    doc_store.retract(workspace_id=ws, doc_id="05-retracted.md", actor="seed")
    vec_store.upsert_chunks(
        ws,
        [_make_recovery_chunk("r_0", "05-retracted.md", retracted_manifest.active_sha256, 0, 1)],
        staging=False,
    )
    vec_store.upsert_chunks(
        ws,
        [_make_recovery_chunk("r_s", "05-retracted.md", retracted_manifest.active_sha256, 0, 1)],
        staging=True,
    )

    # 6. In-flight STORED document guarded by AdmissionGate
    doc_store.store_document(
        workspace_id=ws,
        doc_id="06-inflight.md",
        version=1,
        filename="06-inflight.md",
        content_bytes=b"# Inflight",
        actor="seed",
        doc_type=DocType.MARKDOWN,
        title="Inflight",
    )

    gate = AdmissionGate()
    pipeline = MagicMock(spec=IngestionPipeline)
    pipeline.dry_run = False
    pipeline.document_store = doc_store
    pipeline.vector_store = vec_store
    pipeline.embedder = MagicMock()

    async with gate.admit(ws, "06-inflight.md"):
        async with KnowledgeService(pipeline=pipeline, gate=gate) as service:
            report = await service.reconcile(workspace_id=ws)

            assert report == {
                "workspaces": [ws],
                "documents_checked": 6,
                "resumed_stored": 1,
                "repaired_active": 1,
                "skipped_in_flight": 1,
                "purged_retracted": 1,
            }
            reindexed_docs = {call.args[1] for call in pipeline.reindex.call_args_list}
            assert reindexed_docs == {"03-mismatch.md", "04-stored.md"}

            # Healthy doc points untouched
            assert (
                vec_store.count_points(ws, doc_id="01-healthy.md", content_sha256=healthy_manifest.active_sha256) == 2
            )
            assert vec_store.count_points(ws, doc_id="01-healthy.md", include_staging=True) == 2

            # Stale doc remnants purged while active points remain intact
            assert vec_store.count_points(ws, doc_id="02-stale.md", content_sha256=stale_manifest.active_sha256) == 2
            assert vec_store.count_points(ws, doc_id="02-stale.md", include_staging=True) == 2

            # Retracted doc points completely purged
            assert vec_store.count_points(ws, doc_id="05-retracted.md", include_staging=True) == 0


@pytest.mark.asyncio
async def test_reconcile_20_healthy_documents_rpc_regression(fake_s3):
    """Regression test: 20 healthy docs incur zero per-doc head_bucket, zero duplicate manifest reads, zero deletes."""
    from collections import Counter

    ws = "ws-rpc-regression"
    num_docs = 20
    chunks_per_doc = 3

    doc_store = _make_test_document_store(fake_s3)

    for i in range(num_docs):
        doc_id = f"healthy/doc-{i:02d}.md"
        doc_store.store_document(
            workspace_id=ws,
            doc_id=doc_id,
            version=1,
            filename=f"doc-{i:02d}.md",
            content_bytes=f"# Healthy Doc {i}".encode(),
            actor="seed",
            doc_type=DocType.MARKDOWN,
            title=f"Doc {i}",
        )
        doc_store.record_indexed(
            workspace_id=ws,
            doc_id=doc_id,
            version=1,
            chunk_count=chunks_per_doc,
            actor="seed",
        )

    s3_counts: Counter[str] = Counter()
    orig_head_bucket = fake_s3.head_bucket
    orig_get_object = fake_s3.get_object

    def counting_head_bucket(*args, **kwargs):
        s3_counts["head_bucket"] += 1
        return orig_head_bucket(*args, **kwargs)

    def counting_get_object(*args, **kwargs):
        key = kwargs.get("Key", args[1] if len(args) > 1 else "")
        if key.endswith("/manifest.json"):
            s3_counts["get_manifest"] += 1
        elif key.endswith("/meta.json"):
            s3_counts["get_meta"] += 1
        return orig_get_object(*args, **kwargs)

    fake_s3.head_bucket = counting_head_bucket  # type: ignore[method-assign]
    fake_s3.get_object = counting_get_object  # type: ignore[method-assign]

    qdrant_counts: Counter[str] = Counter()
    mock_qdrant = MagicMock()

    def counting_collection_exists(_name):
        qdrant_counts["collection_exists"] += 1
        return True

    def counting_count(**_kwargs):
        qdrant_counts["count"] += 1
        res = MagicMock()
        res.count = chunks_per_doc
        return res

    def counting_delete(**_kwargs):
        qdrant_counts["delete"] += 1
        return MagicMock()

    mock_qdrant.collection_exists.side_effect = counting_collection_exists
    mock_qdrant.count.side_effect = counting_count
    mock_qdrant.delete.side_effect = counting_delete
    vec_store = VectorStore(client=mock_qdrant)

    pipeline = MagicMock(spec=IngestionPipeline)
    pipeline.dry_run = False
    pipeline.document_store = doc_store
    pipeline.vector_store = vec_store
    pipeline.embedder = MagicMock()

    async with KnowledgeService(pipeline=pipeline) as service:
        report = await service.reconcile(workspace_id=ws)

    assert report["documents_checked"] == num_docs
    assert report["resumed_stored"] == 0
    assert report["repaired_active"] == 0
    assert report["purged_retracted"] == 0

    # Zero per-document head_bucket calls (only 1 from ensure_bucket_exists in rebuild_index)
    assert s3_counts["head_bucket"] == 1
    # Zero duplicate manifest reads (fetched exactly once per doc in rebuild_index)
    assert s3_counts["get_manifest"] == num_docs
    # Metadata fetched once per active doc
    assert s3_counts["get_meta"] == num_docs
    # Qdrant collection existence checked once for the workspace
    assert qdrant_counts["collection_exists"] == 1
    # Zero delete_stale_chunks calls on healthy documents
    assert qdrant_counts["delete"] == 0
    assert qdrant_counts["count"] == num_docs * 2
