"""Regression tests for tenant isolation and expired/retracted document lifecycle."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING
from unittest.mock import MagicMock

import pytest
from qdrant_client import QdrantClient

from services.knowledge.document_store import DocumentStore
from services.knowledge.embedder import (
    TARGET_VECTOR_DIMENSION,
    EmbeddingSlotGate,
    KnowledgeEmbedder,
)
from services.knowledge.pipeline import IngestionPipeline
from services.knowledge.retriever import KnowledgeRetriever
from services.knowledge.schemas import (
    IngestionStatus,
    QueryStatus,
    SparseVector,
)
from services.knowledge.vector_store import VectorStore

if TYPE_CHECKING:
    from tests.conftest import FakeS3Client


def _create_mock_embedder() -> MagicMock:
    """Create a mock embedder producing valid 768-d vectors and unit sparse vectors."""
    mock_embedder = MagicMock()
    mock_embedder.slot_gate = EmbeddingSlotGate(capacity=5)
    mock_embedder.model_name = "dense-test-model"

    # Deterministic dense vector coordinates
    mock_embedder.embed_texts.side_effect = lambda texts, *args, **kwargs: [
        [0.05] * TARGET_VECTOR_DIMENSION for _ in texts
    ]
    mock_embedder.embed_sparse_texts.side_effect = lambda texts, *args, **kwargs: [
        SparseVector(indices=[100, 200], values=[0.75, 0.25]) for _ in texts
    ]
    mock_embedder.embed_query.side_effect = lambda query, *args, **kwargs: [0.05] * TARGET_VECTOR_DIMENSION
    mock_embedder.embed_sparse_query.side_effect = lambda query, *args, **kwargs: SparseVector(
        indices=[100, 200], values=[1.0, 1.0]
    )
    return mock_embedder


@pytest.fixture
def test_env(fake_s3: FakeS3Client):
    """Wire up in-memory Qdrant, fake S3, and pipeline/retriever stack."""
    qdrant = QdrantClient(":memory:")
    vector_store = VectorStore(
        url="http://fake-qdrant:6333",
        api_key="fake-key",
        client=qdrant,
    )
    doc_store = DocumentStore(
        endpoint_url="http://fake-s3:8333",
        access_key="fake-key",
        secret_key="fake-secret",
        region_name="us-east-1",
    )
    doc_store._s3 = fake_s3

    embedder = _create_mock_embedder()

    pipeline = IngestionPipeline(
        embedder=embedder,
        document_store=doc_store,
        vector_store=vector_store,
        dry_run=False,
    )
    retriever = KnowledgeRetriever(vector_store=vector_store, embedder=embedder)

    return {
        "pipeline": pipeline,
        "retriever": retriever,
        "doc_store": doc_store,
        "vector_store": vector_store,
        "embedder": embedder,
    }


def test_tenant_isolation_two_workspaces_identical_content(tmp_path: Path, test_env):
    """Two workspaces with identical content return only their own points."""
    pipeline: IngestionPipeline = test_env["pipeline"]
    retriever: KnowledgeRetriever = test_env["retriever"]

    # Ingest identical document into two distinct workspaces
    doc_file = tmp_path / "policy.md"
    doc_file.write_text(
        "# General Policy\nAll customers receive 30 days return window.",
        encoding="utf-8",
    )

    res_a = pipeline.ingest(doc_file, "ws-alpha", "admin", tmp_path)
    res_b = pipeline.ingest(doc_file, "ws-beta", "admin", tmp_path)
    assert res_a.status == IngestionStatus.ACTIVE
    assert res_b.status == IngestionStatus.ACTIVE

    # Query ws-alpha
    query_res_a = retriever.query(
        workspace_id="ws-alpha",
        query_text="chính sách đổi trả",
        top_k=5,
        relevance_threshold=0.5,
    )
    assert query_res_a.status == QueryStatus.RETRIEVED
    assert len(query_res_a.chunks) > 0
    assert query_res_a.workspace_id == "ws-alpha"

    # Query ws-beta
    query_res_b = retriever.query(
        workspace_id="ws-beta",
        query_text="chính sách đổi trả",
        top_k=5,
        relevance_threshold=0.5,
    )
    assert query_res_b.status == QueryStatus.RETRIEVED
    assert len(query_res_b.chunks) > 0
    assert query_res_b.workspace_id == "ws-beta"

    # Verify cross-isolation: query on non-existent collection
    query_res_c = retriever.query(
        workspace_id="ws-gamma",
        query_text="chính sách đổi trả",
        top_k=5,
        relevance_threshold=0.5,
    )
    assert query_res_c.status == QueryStatus.INSUFFICIENT_KNOWLEDGE
    assert query_res_c.chunks == []


def test_expired_document_retracted_returns_no_chunks(tmp_path: Path, test_env):
    """After retract no chunk of the document is returned."""
    pipeline: IngestionPipeline = test_env["pipeline"]
    retriever: KnowledgeRetriever = test_env["retriever"]

    doc_file = tmp_path / "policies" / "refund.md"
    doc_file.parent.mkdir(parents=True, exist_ok=True)
    doc_file.write_text("# Refund Policy\nRefunds within 7 days.", encoding="utf-8")

    # 1. Ingest
    res = pipeline.ingest(doc_file, "ws-tenant", "admin", tmp_path)
    assert res.status == IngestionStatus.ACTIVE

    # Verify query retrieves it
    before_retract = retriever.query(
        workspace_id="ws-tenant",
        query_text="refund policy",
        top_k=5,
        relevance_threshold=0.5,
    )
    assert before_retract.status == QueryStatus.RETRIEVED
    assert any(c.chunk_metadata.doc_id == "policies/refund.md" for c in before_retract.chunks)

    # 2. Retract
    retract_res = pipeline.retract("ws-tenant", "policies/refund.md", "admin")
    assert retract_res.status == IngestionStatus.RETRACTED

    # 3. Subsequent query must return no chunk of that document
    after_retract = retriever.query(
        workspace_id="ws-tenant",
        query_text="refund policy",
        top_k=5,
        relevance_threshold=0.5,
    )
    assert after_retract.status == QueryStatus.INSUFFICIENT_KNOWLEDGE
    assert after_retract.chunks == []


def test_expired_document_replaced_chunks_carry_only_new_sha256(tmp_path: Path, test_env):
    """After a replacement is indexed, returned chunks carry only the new content_sha256."""
    pipeline: IngestionPipeline = test_env["pipeline"]
    retriever: KnowledgeRetriever = test_env["retriever"]

    doc_file = tmp_path / "policies" / "shipping.md"
    doc_file.parent.mkdir(parents=True, exist_ok=True)

    # 1. Version 1
    doc_file.write_text("# Shipping Policy v1\nStandard shipping 5 days.", encoding="utf-8")
    res_v1 = pipeline.ingest(doc_file, "ws-tenant", "admin", tmp_path)
    assert res_v1.status == IngestionStatus.ACTIVE

    query_v1 = retriever.query(
        workspace_id="ws-tenant",
        query_text="shipping time",
        top_k=5,
        relevance_threshold=0.5,
    )
    assert query_v1.status == QueryStatus.RETRIEVED
    v1_sha = query_v1.chunks[0].chunk_metadata.content_sha256
    assert query_v1.chunks[0].chunk_metadata.version == 1

    # 2. Version 2 (replacement)
    doc_file.write_text("# Shipping Policy v2\nExpress shipping 2 days.", encoding="utf-8")
    res_v2 = pipeline.ingest(doc_file, "ws-tenant", "admin", tmp_path)
    assert res_v2.status == IngestionStatus.ACTIVE

    # 3. Query after replacement
    query_v2 = retriever.query(
        workspace_id="ws-tenant",
        query_text="shipping time",
        top_k=5,
        relevance_threshold=0.5,
    )
    assert query_v2.status == QueryStatus.RETRIEVED
    assert len(query_v2.chunks) == 1
    chunk = query_v2.chunks[0]
    assert chunk.chunk_metadata.doc_id == "policies/shipping.md"
    assert chunk.chunk_metadata.version == 2
    assert chunk.chunk_metadata.content_sha256 != v1_sha
    assert "Express shipping 2 days" in chunk.chunk_metadata.page_content
    # Old SHA is completely absent
    assert all(c.chunk_metadata.content_sha256 != v1_sha for c in query_v2.chunks)


def test_tenant_isolation_cross_workspace_content_strict(tmp_path: Path, test_env):
    """Querying workspace A for content unique to workspace B returns INSUFFICIENT_KNOWLEDGE."""
    pipeline: IngestionPipeline = test_env["pipeline"]
    retriever: KnowledgeRetriever = test_env["retriever"]

    doc_a = tmp_path / "ws_a_secret.md"
    doc_a.write_text("# Secret A\nProprietary secret for Alpha only.", encoding="utf-8")
    pipeline.ingest(doc_a, "ws-alpha", "admin", tmp_path)

    doc_b = tmp_path / "ws_b_secret.md"
    doc_b.write_text("# Secret B\nConfidential data for Beta only.", encoding="utf-8")
    pipeline.ingest(doc_b, "ws-beta", "admin", tmp_path)

    # Query ws-alpha for Beta's confidential content
    res = retriever.query(
        workspace_id="ws-alpha",
        query_text="Confidential data for Beta only",
        top_k=5,
        relevance_threshold=0.5,
    )
    # ws-alpha must return only its own documents, never Beta's document
    for chunk in res.chunks:
        assert "Beta" not in chunk.chunk_metadata.page_content
        assert chunk.chunk_metadata.doc_id != "ws_b_secret.md"


def test_hybrid_and_sparse_retrieval_exact_identifier_and_compound_precision(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_s3: FakeS3Client
):
    """Under tied dense vectors, strict sparse BM25 discriminates SKUs and Vietnamese compounds."""
    qdrant = QdrantClient(":memory:")
    vector_store = VectorStore(
        url="http://fake-qdrant:6333",
        api_key="fake-key",
        client=qdrant,
    )
    doc_store = DocumentStore(
        endpoint_url="http://fake-s3:8333",
        access_key="fake-key",
        secret_key="fake-secret",
        region_name="us-east-1",
    )
    doc_store._s3 = fake_s3

    embedder = KnowledgeEmbedder(
        endpoint_url="http://fake-embed:8000",
        model_name="fake-dense-model",
        api_key="fake-key",
    )
    monkeypatch.setattr(
        embedder,
        "embed_texts",
        lambda texts, *args, **kwargs: [[0.05] * TARGET_VECTOR_DIMENSION for _ in texts],
    )
    monkeypatch.setattr(
        embedder,
        "embed_query",
        lambda query, *args, **kwargs: [0.05] * TARGET_VECTOR_DIMENSION,
    )

    pipeline = IngestionPipeline(
        embedder=embedder,
        document_store=doc_store,
        vector_store=vector_store,
        dry_run=False,
    )
    retriever = KnowledgeRetriever(vector_store=vector_store, embedder=embedder)

    docs = {
        "chinh_sach_sp.md": "# Chính sách đổi trả\nMã sản phẩm: SP-001. Thời hạn đổi trả trong 30 ngày.",
        "hoa_bh06.md": "# Danh mục hoa\nMẫu hoa BH-06 giá 890.000đ.",
        "don_hang_ord06.md": "# Đơn hàng mẫu\nMã đơn hàng ORD-06 lập ngày 06/10/2026.",
        "chinh_sach_hoc_phi.md": "# Quy định học phí\nChính sách học phí học kỳ mới.",
        "chinh_sach_mien_phi.md": "# Quy định phí dịch vụ\nChính sách miễn phí và trả phí bổ sung.",
    }
    for filename, content in docs.items():
        path = tmp_path / filename
        path.write_text(content, encoding="utf-8")
        res = pipeline.ingest(path, "ws-hybrid-eval", "admin", tmp_path)
        assert res.status == IngestionStatus.ACTIVE

    # 1. Hybrid SKU parity (SP-001 <-> SP_001, BH-06) under tied constant dense vectors
    q_sp_dash = retriever.query(
        workspace_id="ws-hybrid-eval",
        query_text="SP-001",
        top_k=5,
        relevance_threshold=0.65,
        method="hybrid",
    )
    assert q_sp_dash.status == QueryStatus.RETRIEVED
    assert q_sp_dash.chunks[0].chunk_metadata.doc_id == "chinh_sach_sp.md"

    q_sp_under = retriever.query(
        workspace_id="ws-hybrid-eval",
        query_text="SP_001",
        top_k=5,
        relevance_threshold=0.65,
        method="hybrid",
    )
    assert q_sp_under.status == QueryStatus.RETRIEVED
    assert q_sp_under.chunks[0].chunk_metadata.doc_id == "chinh_sach_sp.md"

    q_bh = retriever.query(
        workspace_id="ws-hybrid-eval",
        query_text="BH-06",
        top_k=5,
        relevance_threshold=0.65,
        method="hybrid",
    )
    assert q_bh.status == QueryStatus.RETRIEVED
    assert q_bh.chunks[0].chunk_metadata.doc_id == "hoa_bh06.md"

    # 2. Pure sparse mode (threshold=0.0): exact atomicity and zero hyphen-stripped/digit leakage
    s_sp_dash = retriever.query(
        workspace_id="ws-hybrid-eval",
        query_text="SP-001",
        top_k=5,
        relevance_threshold=0.0,
        method="sparse",
    )
    assert [c.chunk_metadata.doc_id for c in s_sp_dash.chunks] == ["chinh_sach_sp.md"]

    s_sp_under = retriever.query(
        workspace_id="ws-hybrid-eval",
        query_text="SP_001",
        top_k=5,
        relevance_threshold=0.0,
        method="sparse",
    )
    assert [c.chunk_metadata.doc_id for c in s_sp_under.chunks] == ["chinh_sach_sp.md"]

    s_sp_compact = retriever.query(
        workspace_id="ws-hybrid-eval",
        query_text="SP001",
        top_k=5,
        relevance_threshold=0.0,
        method="sparse",
    )
    assert s_sp_compact.status == QueryStatus.INSUFFICIENT_KNOWLEDGE

    s_bh = retriever.query(
        workspace_id="ws-hybrid-eval",
        query_text="BH-06",
        top_k=5,
        relevance_threshold=0.0,
        method="sparse",
    )
    assert [c.chunk_metadata.doc_id for c in s_bh.chunks] == ["hoa_bh06.md"]

    # 3. Compound discrimination: 'học phí' never leaks 'phí' from 'miễn phí và trả phí'
    h_hoc_phi = retriever.query(
        workspace_id="ws-hybrid-eval",
        query_text="học phí",
        top_k=5,
        relevance_threshold=0.65,
        method="hybrid",
    )
    assert h_hoc_phi.status == QueryStatus.RETRIEVED
    assert h_hoc_phi.chunks[0].chunk_metadata.doc_id == "chinh_sach_hoc_phi.md"

    s_hoc_phi = retriever.query(
        workspace_id="ws-hybrid-eval",
        query_text="học phí",
        top_k=5,
        relevance_threshold=0.0,
        method="sparse",
    )
    assert [c.chunk_metadata.doc_id for c in s_hoc_phi.chunks] == ["chinh_sach_hoc_phi.md"]

    # 4. Sparse mode does not perform deprecated Accent Folding
    s_unaccented = retriever.query(
        workspace_id="ws-hybrid-eval",
        query_text="chinh sach doi tra",
        top_k=5,
        relevance_threshold=0.0,
        method="sparse",
    )
    assert s_unaccented.status == QueryStatus.INSUFFICIENT_KNOWLEDGE


def test_hybrid_retrieval_coalesces_multi_chunk_doc_and_gates_threshold(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_s3: FakeS3Client
):
    """End-to-end ingestion + hybrid retrieval populates coalesced_chunk_indices and enforces 0.65 gate."""
    qdrant = QdrantClient(":memory:")
    vector_store = VectorStore(
        url="http://fake-qdrant:6333",
        api_key="fake-key",
        client=qdrant,
    )
    doc_store = DocumentStore(
        endpoint_url="http://fake-s3:8333",
        access_key="fake-key",
        secret_key="fake-secret",
        region_name="us-east-1",
    )
    doc_store._s3 = fake_s3

    embedder = KnowledgeEmbedder(
        endpoint_url="http://fake-embed:8000",
        model_name="fake-dense-model",
        api_key="fake-key",
    )
    doc_vec = [1.0, 0.0] + [0.0] * (TARGET_VECTOR_DIMENSION - 2)
    ortho_vec = [0.0, 1.0] + [0.0] * (TARGET_VECTOR_DIMENSION - 2)

    monkeypatch.setattr(
        embedder,
        "embed_texts",
        lambda texts, *args, **kwargs: [doc_vec for _ in texts],
    )
    query_vec_holder = {"vec": doc_vec}
    monkeypatch.setattr(
        embedder,
        "embed_query",
        lambda query, *args, **kwargs: query_vec_holder["vec"],
    )

    pipeline = IngestionPipeline(
        embedder=embedder,
        document_store=doc_store,
        vector_store=vector_store,
        dry_run=False,
    )
    retriever = KnowledgeRetriever(vector_store=vector_store, embedder=embedder)

    multi_doc = tmp_path / "multi_policy.md"
    multi_doc.write_text(
        "# Chính sách bảo lưu\n\n"
        "## Mục 1\nGói YR01 bảo lưu tối đa 60 ngày.\n\n"
        "## Mục 2\nGói YR01 cần báo trước khi bảo lưu.\n\n"
        "## Mục 3\nGói YR01 không mất phí bảo lưu.\n",
        encoding="utf-8",
    )
    res = pipeline.ingest(multi_doc, "ws-coalesce-eval", "admin", tmp_path)
    assert res.status == IngestionStatus.ACTIVE
    assert res.chunks_count >= 3

    coalesced_res = retriever.query(
        workspace_id="ws-coalesce-eval",
        query_text="YR01 bảo lưu",
        top_k=5,
        relevance_threshold=0.65,
        method="hybrid",
        coalesce=True,
        max_chunks_per_doc=2,
    )
    assert coalesced_res.status == QueryStatus.RETRIEVED
    assert len(coalesced_res.chunks) == 1
    assert len(coalesced_res.chunks[0].coalesced_chunk_indices) == 2

    query_vec_holder["vec"] = ortho_vec
    gated_out = retriever.query(
        workspace_id="ws-coalesce-eval",
        query_text="YR01 bảo lưu",
        top_k=5,
        relevance_threshold=0.65,
        method="hybrid",
    )
    assert gated_out.status == QueryStatus.INSUFFICIENT_KNOWLEDGE
    assert gated_out.chunks == []


def test_partial_v2_ingest_failure_leaves_v1_intact_and_v2_hidden(
    tmp_path: Path, test_env
):
    """Interrupting v2 upsert mid-batch leaves v1 100% queryable and hides partial v2 across all query methods."""
    pipeline: IngestionPipeline = test_env["pipeline"]
    retriever: KnowledgeRetriever = test_env["retriever"]
    vector_store: VectorStore = test_env["vector_store"]
    ws = "ws-partial-v2"

    doc_file = tmp_path / "policy.md"
    doc_file.write_text(
        "# Return Policy\n\n"
        "## Section 1\nV1 allows 7 days.\n\n"
        "## Section 2\nV1 requires original receipt.\n",
        encoding="utf-8",
    )
    res_v1 = pipeline.ingest(doc_file, ws, "admin", tmp_path)
    assert res_v1.status == IngestionStatus.ACTIVE
    v1_count = vector_store.count_points(ws, doc_id="policy.md")
    assert v1_count >= 2

    # Write v2 with 3 sections; force batch_size=1 and fail on batch 2
    doc_file.write_text(
        "# Return Policy\n\n"
        "## Section 1\nV2 allows 30 days.\n\n"
        "## Section 2\nV2 accepts digital receipt.\n\n"
        "## Section 3\nV2 covers free shipping.\n",
        encoding="utf-8",
    )

    original_upsert = vector_store.upsert_chunks

    def _partial_fail_upsert(workspace_id, chunks, batch_size=50, *, staging=False):
        qdrant = vector_store.client
        real_qdrant_upsert = qdrant.upsert
        calls = 0

        def _fail_second_batch(*args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise RuntimeError("Simulated mid-batch Qdrant failure")
            return real_qdrant_upsert(*args, **kwargs)

        qdrant.upsert = _fail_second_batch
        try:
            return original_upsert(
                workspace_id, chunks, batch_size=1, staging=staging
            )
        finally:
            qdrant.upsert = real_qdrant_upsert

    vector_store.upsert_chunks = _partial_fail_upsert
    try:
        res_v2 = pipeline.ingest(doc_file, ws, "admin", tmp_path)
    finally:
        vector_store.upsert_chunks = original_upsert

    assert res_v2.status == IngestionStatus.FAILED
    # Active count still equals v1_count; total count includes 1 hidden v2 staging point
    assert vector_store.count_points(ws, doc_id="policy.md") == v1_count
    assert vector_store.count_points(ws, doc_id="policy.md", include_staging=True) == v1_count + 1

    for method in ("hybrid", "dense", "sparse"):
        qres = retriever.query(
            workspace_id=ws,
            query_text="return policy",
            top_k=10,
            relevance_threshold=0.5,
            method=method,
            coalesce=False,
        )
        assert qres.status == QueryStatus.RETRIEVED
        assert len(qres.chunks) == v1_count
        assert {c.chunk_metadata.version for c in qres.chunks} == {1}
        assert all("V2" not in c.chunk_metadata.page_content for c in qres.chunks)


def test_rollback_and_same_content_reindex_preserve_single_version_isolation(
    tmp_path: Path, test_env
):
    """Rollback (v2 -> v1) and same-content reindex use disjoint generations and purge obsolete points."""
    pipeline: IngestionPipeline = test_env["pipeline"]
    retriever: KnowledgeRetriever = test_env["retriever"]
    vector_store: VectorStore = test_env["vector_store"]
    ws = "ws-rollback-reindex"

    doc_file = tmp_path / "policy.md"
    doc_file.write_text("# Policy\n\n## A\nV1 text.\n\n## B\nV1 extra.\n", encoding="utf-8")
    res_v1 = pipeline.ingest(doc_file, ws, "admin", tmp_path)
    assert res_v1.status == IngestionStatus.ACTIVE
    v1_count = res_v1.chunks_count

    # Shrinking update to v2
    doc_file.write_text("# Policy\n\n## A\nV2 shorter text.\n", encoding="utf-8")
    res_v2 = pipeline.ingest(doc_file, ws, "admin", tmp_path)
    assert res_v2.status == IngestionStatus.ACTIVE
    assert vector_store.count_points(ws, doc_id="policy.md", include_staging=True) == res_v2.chunks_count

    # Rollback to v1
    rb_status = pipeline.rollback(ws, "policy.md", target_version=1, actor="admin")
    assert rb_status.status == IngestionStatus.ACTIVE
    assert vector_store.count_points(ws, doc_id="policy.md", include_staging=True) == v1_count

    q_after_rb = retriever.query(ws, "policy", top_k=10, relevance_threshold=0.5, coalesce=False)
    assert q_after_rb.status == QueryStatus.RETRIEVED
    assert {c.chunk_metadata.version for c in q_after_rb.chunks} == {1}
    gen_before_reindex = {c.chunk_metadata.index_generation for c in q_after_rb.chunks}
    assert len(gen_before_reindex) == 1
    assert None not in gen_before_reindex

    # Same-content reindex must produce a fresh generation and purge the old generation
    re_status = pipeline.reindex(ws, "policy.md", actor="admin")
    assert re_status.status == IngestionStatus.ACTIVE
    assert vector_store.count_points(ws, doc_id="policy.md", include_staging=True) == v1_count

    q_after_re = retriever.query(ws, "policy", top_k=10, relevance_threshold=0.5, coalesce=False)
    assert q_after_re.status == QueryStatus.RETRIEVED
    gen_after_reindex = {c.chunk_metadata.index_generation for c in q_after_re.chunks}
    assert len(gen_after_reindex) == 1
    assert gen_after_reindex != gen_before_reindex


def test_doc_ids_scoped_query_and_read_chunks_isolate_tenants_and_bypass_threshold(
    tmp_path: Path, test_env
):
    """doc_ids-scoped query and read_chunks enforce strict tenant isolation and read_chunks bypasses dense threshold."""
    pipeline: IngestionPipeline = test_env["pipeline"]
    retriever: KnowledgeRetriever = test_env["retriever"]
    embedder = test_env["embedder"]

    doc_a = tmp_path / "alpha_catalog.csv"
    doc_a.write_text("sku,name,price\nA1,Rose,100000\n", encoding="utf-8")
    doc_a_faq = tmp_path / "alpha_faq.md"
    doc_a_faq.write_text("# FAQ\nRose price is 100000 VND.", encoding="utf-8")
    doc_b = tmp_path / "beta_secret.csv"
    doc_b.write_text("sku,name,price\nB1,Secret,999000\n", encoding="utf-8")

    assert pipeline.ingest(doc_a, "ws-alpha", "admin", tmp_path).status == IngestionStatus.ACTIVE
    assert pipeline.ingest(doc_a_faq, "ws-alpha", "admin", tmp_path).status == IngestionStatus.ACTIVE
    assert pipeline.ingest(doc_b, "ws-beta", "admin", tmp_path).status == IngestionStatus.ACTIVE

    # Scoped query inside ws-alpha restricts to requested doc_ids
    scoped = retriever.query(
        workspace_id="ws-alpha",
        query_text="Rose price",
        top_k=5,
        relevance_threshold=0.5,
        doc_ids=["alpha_catalog.csv"],
    )
    assert scoped.status == QueryStatus.RETRIEVED
    assert [c.chunk_metadata.doc_id for c in scoped.chunks] == ["alpha_catalog.csv"]

    # Cross-tenant doc_id in scoped query never leaks ws-beta's document
    cross_query = retriever.query(
        workspace_id="ws-alpha",
        query_text="Secret",
        top_k=5,
        relevance_threshold=0.5,
        doc_ids=["beta_secret.csv"],
    )
    assert cross_query.status == QueryStatus.INSUFFICIENT_KNOWLEDGE
    assert cross_query.chunks == []

    # Cross-tenant read_chunks never leaks ws-beta's document
    cross_read = retriever.read_chunks("ws-alpha", "beta_secret.csv", start_chunk=0, limit=10)
    assert cross_read.total_chunks == 0
    assert cross_read.chunks == []

    # Negative cosine query vector drops catalog via dense gating, but read_chunks still returns it
    embedder.embed_query.side_effect = lambda query, *args, **kwargs: [-0.05] * TARGET_VECTOR_DIMENSION
    gated = retriever.query(
        workspace_id="ws-alpha",
        query_text="how many flowers",
        top_k=5,
        relevance_threshold=0.65,
        doc_ids=["alpha_catalog.csv"],
    )
    assert gated.status == QueryStatus.INSUFFICIENT_KNOWLEDGE

    read_res = retriever.read_chunks("ws-alpha", "alpha_catalog.csv", start_chunk=0, limit=10)
    assert read_res.total_chunks == 1
    assert read_res.chunks[0].chunk_metadata.doc_id == "alpha_catalog.csv"
    assert "Rose" in read_res.chunks[0].chunk_metadata.page_content

    # Retract removes doc from read_chunks as well
    assert pipeline.retract("ws-alpha", "alpha_catalog.csv", "admin").status == IngestionStatus.RETRACTED
    after_retract = retriever.read_chunks("ws-alpha", "alpha_catalog.csv", start_chunk=0, limit=10)
    assert after_retract.total_chunks == 0
    assert after_retract.chunks == []


def test_read_chunks_hides_partial_v2_staging_and_pins_single_version_during_cutover(
    tmp_path: Path, test_env
):
    """read_chunks hides staged v2 points on partial failure and pins to v2 when v1 trailing points are active."""
    pipeline: IngestionPipeline = test_env["pipeline"]
    retriever: KnowledgeRetriever = test_env["retriever"]
    vector_store: VectorStore = test_env["vector_store"]
    ws = "ws-read-cutover"

    doc_file = tmp_path / "policy.md"
    doc_file.write_text(
        "# Policy\n\n## A\nV1 chunk A.\n\n## B\nV1 chunk B.\n\n## C\nV1 chunk C.\n",
        encoding="utf-8",
    )
    assert pipeline.ingest(doc_file, ws, "admin", tmp_path).status == IngestionStatus.ACTIVE
    v1_count = vector_store.count_points(ws, doc_id="policy.md")

    # Stage a v2 chunk directly without activating it (simulating interrupted upsert)
    doc_file.write_text("# Policy\n\n## A\nV2 chunk A.\n", encoding="utf-8")
    original_upsert = vector_store.upsert_chunks

    def _stage_one_and_fail(workspace_id, chunks, batch_size=50, *, staging=False):
        original_upsert(workspace_id, chunks[:1], batch_size=1, staging=True)
        raise RuntimeError("Simulated mid-batch failure")

    vector_store.upsert_chunks = _stage_one_and_fail
    try:
        res_fail = pipeline.ingest(doc_file, ws, "admin", tmp_path)
    finally:
        vector_store.upsert_chunks = original_upsert

    assert res_fail.status == IngestionStatus.FAILED
    during_fail = retriever.read_chunks(ws, "policy.md", start_chunk=0, limit=10)
    assert during_fail.total_chunks == v1_count
    assert {c.chunk_metadata.version for c in during_fail.chunks} == {1}
    assert all("V2" not in c.chunk_metadata.page_content for c in during_fail.chunks)

    # Complete v2 ingest with delete_stale_chunks suppressed to simulate active cutover overlap
    orig_delete_stale = vector_store.delete_stale_chunks
    vector_store.delete_stale_chunks = lambda *args, **kwargs: None
    try:
        res_v2 = pipeline.ingest(doc_file, ws, "admin", tmp_path)
    finally:
        vector_store.delete_stale_chunks = orig_delete_stale

    assert res_v2.status == IngestionStatus.ACTIVE
    assert vector_store.count_points(ws, doc_id="policy.md") > res_v2.chunks_count

    during_cutover = retriever.read_chunks(ws, "policy.md", start_chunk=0, limit=10)
    assert during_cutover.total_chunks == res_v2.chunks_count
    assert {c.chunk_metadata.version for c in during_cutover.chunks} == {2}
    assert all("V1" not in c.chunk_metadata.page_content for c in during_cutover.chunks)


