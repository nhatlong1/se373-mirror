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
        pipeline.reindex.assert_called_once_with(
            "ws-recover", "active_missing_pts.md", actor="reconcile"
        )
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
    # Qdrant exactly matches expected 4 points
    vec_store.count_points.return_value = 4

    async with KnowledgeService(pipeline=pipeline) as service:
        report = await service.reconcile(workspace_id="ws-recover")

        # Pipeline reindex must NOT be called
        pipeline.reindex.assert_not_called()
        # Stale points purge is invoked defensively
        vec_store.delete_stale_chunks.assert_called_once_with(
            "ws-recover", "healthy.md", "sha-healthy-789"
        )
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

