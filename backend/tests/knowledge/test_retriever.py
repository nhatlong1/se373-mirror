"""Unit tests for KnowledgeRetriever and hybrid retrieval schemas."""

import logging
from unittest.mock import MagicMock

import pytest
from pydantic import ValidationError

from schemas.base import BaseSchema
from services.knowledge.retriever import (
    DEFAULT_MAX_CHUNKS_PER_DOC,
    DEFAULT_PREFETCH_LIMIT,
    DEFAULT_RELEVANCE_THRESHOLD,
    KnowledgeRetriever,
    coalesce_retrieved_chunks,
)
from services.knowledge.schemas import (
    ChunkMetadata,
    DocType,
    KnowledgeQueryResult,
    QueryStatus,
    RetrievedChunk,
    SparseVector,
)


def test_query_status_values_and_strenum():
    """QueryStatus defines RETRIEVED and INSUFFICIENT_KNOWLEDGE and behaves as string."""
    assert QueryStatus.RETRIEVED == "RETRIEVED"
    assert QueryStatus.INSUFFICIENT_KNOWLEDGE == "INSUFFICIENT_KNOWLEDGE"
    assert isinstance(QueryStatus.RETRIEVED, str)


def test_retrieval_schemas_inherit_base_schema_and_roundtrip_json():
    """RetrievedChunk and KnowledgeQueryResult inherit BaseSchema and round-trip JSON."""
    assert issubclass(RetrievedChunk, BaseSchema)
    assert issubclass(KnowledgeQueryResult, BaseSchema)

    metadata = ChunkMetadata(
        doc_id="policies/leave.md",
        title="Leave Policy",
        doc_type=DocType.MARKDOWN,
        location="HR > Leave",
        heading_path=["HR", "Leave"],
        version=2,
        content_sha256="abc123sha",
        chunk_index=0,
        chunk_count=1,
        embedding_model="test-model",
        indexed_at="2026-11-05T00:00:00Z",
        page_content="Employees receive 14 days annual leave.",
    )
    chunk = RetrievedChunk(
        similarity=0.82,
        fused_rank=0,
        chunk_metadata=metadata,
    )
    chunk_json = chunk.model_dump_json()
    restored_chunk = RetrievedChunk.model_validate_json(chunk_json)
    assert restored_chunk == chunk
    assert restored_chunk.similarity == pytest.approx(0.82)
    assert restored_chunk.fused_rank == 0
    assert restored_chunk.chunk_metadata.doc_id == "policies/leave.md"
    assert (
        restored_chunk.chunk_metadata.page_content
        == "Employees receive 14 days annual leave."
    )

    result = KnowledgeQueryResult(
        workspace_id="test-workspace",
        status=QueryStatus.RETRIEVED,
        relevance_threshold=0.5,
        chunks=[chunk],
    )
    result_json = result.model_dump_json()
    restored_result = KnowledgeQueryResult.model_validate_json(result_json)
    assert restored_result == result
    assert len(restored_result.chunks) == 1
    assert restored_result.status == QueryStatus.RETRIEVED


def test_knowledge_retriever_default_constants():
    """DEFAULT_RELEVANCE_THRESHOLD is 0.65 and DEFAULT_PREFETCH_LIMIT is 50."""
    assert DEFAULT_RELEVANCE_THRESHOLD == 0.65
    assert DEFAULT_PREFETCH_LIMIT == 50


@pytest.fixture
def mock_retriever():
    """Provides a KnowledgeRetriever with mocked VectorStore and KnowledgeEmbedder."""
    return KnowledgeRetriever(vector_store=MagicMock(), embedder=MagicMock())


@pytest.mark.parametrize("empty_query", ["", "   ", "\t\n  "])
def test_query_validation_empty_query_raises_value_error(empty_query, mock_retriever):
    """Empty or whitespace-only query text raises ValueError."""
    with pytest.raises(ValueError, match="query_text.*string"):
        mock_retriever.query(workspace_id="ws-1", query_text=empty_query)


@pytest.mark.parametrize("non_string_query", [None, 123, 45.6, [], {}])
def test_query_validation_non_string_query_raises_value_error(
    non_string_query, mock_retriever
):
    """Non-string query text raises ValueError."""
    with pytest.raises(ValueError, match="query_text.*string"):
        mock_retriever.query(workspace_id="ws-1", query_text=non_string_query)


@pytest.mark.parametrize("invalid_top_k", [0, -1, -5, 2.5, True, False, "5"])
def test_query_validation_invalid_top_k_raises_value_error(
    invalid_top_k, mock_retriever
):
    """top_k < 1 or non-integer raises ValueError."""
    with pytest.raises(ValueError, match="top_k.*integer >= 1"):
        mock_retriever.query(
            workspace_id="ws-1", query_text="valid query", top_k=invalid_top_k
        )


@pytest.mark.parametrize(
    "invalid_threshold", [-0.01, -1.0, 1.01, 2.5, True, False, "0.5"]
)
def test_query_validation_threshold_outside_bounds_raises_value_error(
    invalid_threshold, mock_retriever
):
    """relevance_threshold outside [0, 1] or boolean raises ValueError."""
    with pytest.raises(ValueError, match="relevance_threshold.*between 0 and 1"):
        mock_retriever.query(
            workspace_id="ws-1",
            query_text="valid query",
            relevance_threshold=invalid_threshold,
        )


@pytest.mark.parametrize("invalid_prefetch", [5, 2.5, True, False, "50"])
def test_query_validation_invalid_prefetch_limit_raises_value_error(
    invalid_prefetch, mock_retriever
):
    """prefetch_limit < top_k or non-integer raises ValueError."""
    with pytest.raises(ValueError, match="prefetch_limit.*integer >= top_k"):
        mock_retriever.query(
            workspace_id="ws-1",
            query_text="valid query",
            top_k=10,
            prefetch_limit=invalid_prefetch,
        )


@pytest.mark.parametrize(
    "invalid_ws", ["", "   ", "ws/invalid", "../escaped", "ws@bad!"]
)
def test_query_validation_invalid_workspace_id_raises_value_error(
    invalid_ws, mock_retriever
):
    """Invalid workspace_id delegates to validate_workspace_id and raises ValueError."""
    with pytest.raises(ValueError):
        mock_retriever.query(workspace_id=invalid_ws, query_text="valid query")


def _make_point(
    doc_id: str,
    dense_vec: list[float],
    score: float = 0.5,
    content: str = "text",
    chunk_index: int = 0,
    version: int = 1,
) -> MagicMock:
    pt = MagicMock()
    metadata = ChunkMetadata(
        doc_id=doc_id,
        content_sha256="sha_" + doc_id,
        version=version,
        title=f"Title for {doc_id}",
        doc_type=DocType.MARKDOWN,
        location="Policy > General",
        heading_path=["Policy", "General"],
        chunk_index=chunk_index,
        chunk_count=1,
        embedding_model="test-mock-embed-model",
        indexed_at="2026-11-05T00:00:00Z",
        page_content=content,
    )
    pt.id = f"point_{doc_id}_{chunk_index}"
    pt.payload = metadata.model_dump(mode="json")
    pt.vector = {"dense": dense_vec}
    pt.score = score
    return pt


def test_relevance_gate_cosine_similarity_computed_including_sparse_only():
    """Cosine similarity is computed per fused candidate including sparse-only candidates."""
    mock_vs = MagicMock()
    mock_emb = MagicMock()

    query_vec = [1.0, 0.0, 0.0] + [0.0] * 765
    mock_emb.embed_query.return_value = query_vec
    mock_emb.embed_sparse_query.return_value = SparseVector(indices=[1], values=[1.0])

    p0 = _make_point("doc-identical", [1.0, 0.0, 0.0] + [0.0] * 765, score=0.5)
    p1 = _make_point("doc-partial", [1.0, 1.0, 0.0] + [0.0] * 765, score=0.33)
    p2 = _make_point("doc-orthogonal", [0.0, 1.0, 0.0] + [0.0] * 765, score=0.25)
    mock_vs.hybrid_query.return_value = [p0, p1, p2]

    retriever = KnowledgeRetriever(vector_store=mock_vs, embedder=mock_emb)
    result = retriever.query(
        workspace_id="ws-test",
        query_text="search query",
        top_k=5,
        relevance_threshold=0.0,  # keep all
    )

    assert result.status == QueryStatus.RETRIEVED
    assert len(result.chunks) == 3
    assert result.chunks[0].similarity == pytest.approx(1.0, abs=1e-4)
    assert result.chunks[0].fused_rank == 0
    assert result.chunks[1].similarity == pytest.approx(0.7071, abs=1e-3)
    assert result.chunks[1].fused_rank == 1
    assert result.chunks[2].similarity == pytest.approx(0.0, abs=1e-4)
    assert result.chunks[2].fused_rank == 2


def test_relevance_gate_threshold_exact_kept_below_dropped():
    """Candidate at exactly the threshold is kept; candidate below is dropped."""
    mock_vs = MagicMock()
    mock_emb = MagicMock()

    query_vec = [1.0, 0.0] + [0.0] * 766
    mock_emb.embed_query.return_value = query_vec
    mock_emb.embed_sparse_query.return_value = SparseVector(indices=[], values=[])

    p_above = _make_point("doc-above", [0.8, 0.6] + [0.0] * 766)
    p_exact = _make_point("doc-exact", [0.5, (1 - 0.25) ** 0.5] + [0.0] * 766)
    p_below = _make_point("doc-below", [0.49, (1 - 0.49**2) ** 0.5] + [0.0] * 766)
    mock_vs.hybrid_query.return_value = [p_above, p_exact, p_below]

    retriever = KnowledgeRetriever(vector_store=mock_vs, embedder=mock_emb)
    result = retriever.query(
        workspace_id="ws-test",
        query_text="search query",
        top_k=5,
        relevance_threshold=0.50,
    )

    assert result.status == QueryStatus.RETRIEVED
    assert len(result.chunks) == 2
    assert result.chunks[0].chunk_metadata.doc_id == "doc-above"
    assert result.chunks[0].fused_rank == 0
    assert result.chunks[1].chunk_metadata.doc_id == "doc-exact"
    assert result.chunks[1].fused_rank == 1
    assert result.chunks[1].similarity == pytest.approx(0.50, abs=1e-4)


def test_relevance_gate_preserves_rrf_order_and_truncates_to_top_k():
    """RRF order is preserved among kept candidates and truncated to top_k."""
    mock_vs = MagicMock()
    mock_emb = MagicMock()

    query_vec = [1.0] + [0.0] * 767
    mock_emb.embed_query.return_value = query_vec
    mock_emb.embed_sparse_query.return_value = SparseVector(indices=[], values=[])

    candidates = [
        _make_point("doc-first", [0.6, 0.8] + [0.0] * 766),
        _make_point("doc-second", [0.9, 0.4358] + [0.0] * 766),
        _make_point("doc-third", [0.8, 0.6] + [0.0] * 766),
        _make_point("doc-fourth", [0.7, 0.7141] + [0.0] * 766),
    ]
    mock_vs.hybrid_query.return_value = candidates

    retriever = KnowledgeRetriever(vector_store=mock_vs, embedder=mock_emb)
    result = retriever.query(
        workspace_id="ws-test",
        query_text="search query",
        top_k=2,
        relevance_threshold=0.5,
    )

    assert len(result.chunks) == 2
    assert result.chunks[0].chunk_metadata.doc_id == "doc-first"
    assert result.chunks[0].fused_rank == 0
    assert result.chunks[1].chunk_metadata.doc_id == "doc-second"
    assert result.chunks[1].fused_rank == 1


def test_relevance_gate_no_candidate_kept_returns_insufficient_knowledge():
    """When no candidate reaches threshold, return INSUFFICIENT_KNOWLEDGE with empty chunks."""
    mock_vs = MagicMock()
    mock_emb = MagicMock()

    query_vec = [1.0] + [0.0] * 767
    mock_emb.embed_query.return_value = query_vec
    mock_emb.embed_sparse_query.return_value = SparseVector(indices=[], values=[])

    candidates = [_make_point("doc-low", [0.3, 0.9539] + [0.0] * 766)]
    mock_vs.hybrid_query.return_value = candidates

    retriever = KnowledgeRetriever(vector_store=mock_vs, embedder=mock_emb)
    result = retriever.query(
        workspace_id="ws-test",
        query_text="query with low relevance",
        top_k=5,
        relevance_threshold=0.5,
    )

    assert result.status == QueryStatus.INSUFFICIENT_KNOWLEDGE
    assert result.chunks == []


def test_relevance_gate_missing_collection_returns_insufficient_knowledge():
    """Missing collection (empty candidates from hybrid_query) returns INSUFFICIENT_KNOWLEDGE."""
    mock_vs = MagicMock()
    mock_emb = MagicMock()

    mock_emb.embed_query.return_value = [1.0] + [0.0] * 767
    mock_emb.embed_sparse_query.return_value = SparseVector(indices=[], values=[])
    mock_vs.hybrid_query.return_value = []

    retriever = KnowledgeRetriever(vector_store=mock_vs, embedder=mock_emb)
    result = retriever.query(
        workspace_id="ws-empty",
        query_text="any query",
        top_k=5,
        relevance_threshold=0.5,
    )

    assert result.status == QueryStatus.INSUFFICIENT_KNOWLEDGE
    assert result.chunks == []


def test_query_logs_never_contain_raw_query_text(caplog):
    """Raw sensitive query text is masked and never written to logs."""
    mock_vs = MagicMock()
    mock_emb = MagicMock()

    mock_emb.embed_query.return_value = [1.0] + [0.0] * 767
    mock_emb.embed_sparse_query.return_value = SparseVector(indices=[], values=[])
    mock_vs.hybrid_query.return_value = []

    sensitive_query = "Số điện thoại của tôi là 0905678123 cần kiểm tra"

    retriever = KnowledgeRetriever(vector_store=mock_vs, embedder=mock_emb)
    with caplog.at_level(logging.INFO):
        retriever.query(workspace_id="ws-test", query_text=sensitive_query)

    for record in caplog.records:
        assert "0905678123" not in record.message
        assert sensitive_query not in record.message


def test_compute_cosine_similarity_edge_cases():
    """Cosine similarity handles zero magnitude, empty, and mismatched dimension vectors safely."""
    from services.knowledge.retriever import compute_cosine_similarity

    # Zero magnitude vectors return 0.0
    assert compute_cosine_similarity([0.0, 0.0], [1.0, 1.0]) == 0.0
    assert compute_cosine_similarity([1.0, 1.0], [0.0, 0.0]) == 0.0
    assert compute_cosine_similarity([0.0, 0.0], [0.0, 0.0]) == 0.0

    # Empty vectors return 0.0
    assert compute_cosine_similarity([], []) == 0.0
    assert compute_cosine_similarity([1.0], []) == 0.0

    # Dimension mismatch returns 0.0 (does not truncate or produce bogus scores)
    assert compute_cosine_similarity([1.0] * 768, [1.0] * 10) == 0.0

    # Clamping and exact alignment
    v = [0.05] * 768
    assert compute_cosine_similarity(v, v) == 1.0
    v_opp = [-0.05] * 768
    assert compute_cosine_similarity(v, v_opp) == -1.0


def test_relevance_gate_threshold_one_exact_match_kept():
    """Identical vector is kept when relevance_threshold is 1.0 without float precision drops."""
    mock_vs = MagicMock()
    mock_emb = MagicMock()

    vec = [0.05] * 768
    mock_emb.embed_query.return_value = vec
    mock_emb.embed_sparse_query.return_value = SparseVector(indices=[], values=[])

    p_ident = _make_point("doc-ident", vec)
    mock_vs.hybrid_query.return_value = [p_ident]

    retriever = KnowledgeRetriever(vector_store=mock_vs, embedder=mock_emb)
    result = retriever.query(
        workspace_id="ws-test",
        query_text="exact match query",
        top_k=5,
        relevance_threshold=1.0,
    )

    assert result.status == QueryStatus.RETRIEVED
    assert len(result.chunks) == 1
    assert result.chunks[0].similarity == 1.0
    assert result.chunks[0].chunk_metadata.doc_id == "doc-ident"


def test_candidate_vector_formats_numpy_and_tuple():
    """Candidate point dense vectors formatted as numpy arrays or tuples are parsed and gated correctly."""
    import numpy as np

    mock_vs = MagicMock()
    mock_emb = MagicMock()

    query_vec = [1.0, 0.0] + [0.0] * 766
    mock_emb.embed_query.return_value = query_vec
    mock_emb.embed_sparse_query.return_value = SparseVector(indices=[], values=[])

    p_numpy = _make_point("doc-np", [1.0, 0.0] + [0.0] * 766)
    p_numpy.vector = {"dense": np.array([1.0, 0.0] + [0.0] * 766, dtype=np.float32)}

    p_tuple = _make_point("doc-tup", [1.0, 0.0] + [0.0] * 766)
    p_tuple.vector = {"dense": tuple([1.0, 0.0] + [0.0] * 766)}

    p_list_direct = _make_point("doc-list", [1.0, 0.0] + [0.0] * 766)
    p_list_direct.vector = {"dense": [1.0, 0.0] + [0.0] * 766}

    mock_vs.hybrid_query.return_value = [p_numpy, p_tuple, p_list_direct]

    retriever = KnowledgeRetriever(vector_store=mock_vs, embedder=mock_emb)
    result = retriever.query(
        workspace_id="ws-test",
        query_text="test formats",
        top_k=5,
        relevance_threshold=0.5,
    )

    assert result.status == QueryStatus.RETRIEVED
    assert len(result.chunks) == 3
    assert result.chunks[0].chunk_metadata.doc_id == "doc-np"
    assert result.chunks[1].chunk_metadata.doc_id == "doc-tup"
    assert result.chunks[2].chunk_metadata.doc_id == "doc-list"


def test_candidate_with_missing_or_invalid_payload_is_skipped_and_logged(caplog):
    """Candidate points with None or invalid payload are skipped and logged as errors."""
    mock_vs = MagicMock()
    mock_emb = MagicMock()

    mock_emb.embed_query.return_value = [1.0] + [0.0] * 767
    mock_emb.embed_sparse_query.return_value = SparseVector(indices=[], values=[])

    p_missing = MagicMock()
    p_missing.id = "p-none"
    p_missing.payload = None
    p_missing.vector = {"dense": [1.0] + [0.0] * 767}

    p_invalid = MagicMock()
    p_invalid.id = "p-corrupt"
    p_invalid.payload = {"doc_id": "only-id"}  # Missing all required fields
    p_invalid.vector = {"dense": [1.0] + [0.0] * 767}

    p_valid = _make_point("doc-valid", [1.0] + [0.0] * 767)

    mock_vs.hybrid_query.return_value = [p_missing, p_invalid, p_valid]

    retriever = KnowledgeRetriever(vector_store=mock_vs, embedder=mock_emb)
    with caplog.at_level(logging.ERROR):
        result = retriever.query(
            workspace_id="ws-test",
            query_text="test missing payload",
            top_k=5,
            relevance_threshold=0.5,
        )

    assert result.status == QueryStatus.RETRIEVED
    assert len(result.chunks) == 1
    assert result.chunks[0].chunk_metadata.doc_id == "doc-valid"

    error_messages = [r.message for r in caplog.records if r.levelname == "ERROR"]
    assert any("p-none" in msg and "has no payload" in msg for msg in error_messages)
    assert any(
        "p-corrupt" in msg and "validation error" in msg.lower()
        for msg in error_messages
    )


def test_candidate_vector_missing_dense_or_none_or_dimension_mismatch_skipped(caplog):
    """Candidate point missing dense vector, None vector, or mismatched dimension is skipped and logged."""
    mock_vs = MagicMock()
    mock_emb = MagicMock()

    mock_emb.embed_query.return_value = [1.0] + [0.0] * 767
    mock_emb.embed_sparse_query.return_value = SparseVector(indices=[], values=[])

    p_no_dense = _make_point("doc-nodense", [1.0] + [0.0] * 767)
    p_no_dense.id = "p-no-dense"
    p_no_dense.vector = {"sparse": [1, 2]}

    p_none_vec = _make_point("doc-nonevec", [1.0] + [0.0] * 767)
    p_none_vec.id = "p-none-vec"
    p_none_vec.vector = {"dense": None}

    p_wrong_dim = _make_point("doc-wrongdim", [1.0] + [0.0] * 767)
    p_wrong_dim.id = "p-wrong-dim"
    p_wrong_dim.vector = {"dense": [1.0] * 10}

    p_valid = _make_point("doc-valid", [1.0] + [0.0] * 767)
    p_valid.id = "p-valid"

    mock_vs.hybrid_query.return_value = [p_no_dense, p_none_vec, p_wrong_dim, p_valid]

    retriever = KnowledgeRetriever(vector_store=mock_vs, embedder=mock_emb)
    with caplog.at_level(logging.WARNING):
        result = retriever.query(
            workspace_id="ws-test",
            query_text="test vector validation",
            top_k=5,
            relevance_threshold=0.5,
        )

    assert result.status == QueryStatus.RETRIEVED
    assert len(result.chunks) == 1
    assert result.chunks[0].chunk_metadata.doc_id == "doc-valid"

    warning_msgs = [r.message for r in caplog.records if r.levelname == "WARNING"]
    assert any("named dense vector" in m for m in warning_msgs)
    assert any("dense vector is None" in m for m in warning_msgs)
    assert any("dimension" in m for m in warning_msgs)


def test_retrieved_chunk_from_scored_point_valid():
    """RetrievedChunk.from_scored_point instantiates valid chunk with chunk_metadata."""
    pt = _make_point("doc-1", [1.0] * 768)
    chunk = RetrievedChunk.from_scored_point(pt, similarity=0.88, fused_rank=3)
    assert chunk.similarity == 0.88
    assert chunk.fused_rank == 3
    assert chunk.chunk_metadata.doc_id == "doc-1"
    assert chunk.chunk_metadata.version == 1
    assert chunk.chunk_metadata.page_content == "text"


def test_retrieved_chunk_from_scored_point_missing_payload_raises():
    """RetrievedChunk.from_scored_point raises ValueError if payload is missing or empty."""
    pt = MagicMock()
    pt.id = "bad-pt"
    pt.payload = None
    with pytest.raises(ValueError, match="has no payload"):
        RetrievedChunk.from_scored_point(pt, similarity=0.5, fused_rank=0)

    pt.payload = {}
    with pytest.raises(ValueError, match="has no payload"):
        RetrievedChunk.from_scored_point(pt, similarity=0.5, fused_rank=0)


def test_retrieved_chunk_from_scored_point_invalid_payload_raises():
    """RetrievedChunk.from_scored_point raises ValidationError if payload fails schema validation."""
    pt = MagicMock()
    pt.id = "bad-pt"
    pt.payload = {"doc_id": "doc-1"}
    with pytest.raises(ValidationError):
        RetrievedChunk.from_scored_point(pt, similarity=0.5, fused_rank=0)


def test_coalesce_retrieved_chunks_merges_and_caps_at_max_chunks():
    """Coalescing groups chunks by doc_id, sorts by chunk_index, formats seams, and caps at max_chunks_per_doc."""
    meta1 = ChunkMetadata(
        doc_id="policy-a.md",
        content_sha256="sha1",
        version=1,
        title="Policy A",
        doc_type=DocType.MARKDOWN,
        location="Policy A > Section 2",
        heading_path=["Policy A", "Section 2"],
        chunk_index=2,
        chunk_count=5,
        embedding_model="emb",
        indexed_at="2026-11-08T00:00:00Z",
        page_content="Text from chunk 2.",
    )
    meta2 = ChunkMetadata(
        doc_id="policy-a.md",
        content_sha256="sha1",
        version=1,
        title="Policy A",
        doc_type=DocType.MARKDOWN,
        location="Policy A > Section 1",
        heading_path=["Policy A", "Section 1"],
        chunk_index=1,
        chunk_count=5,
        embedding_model="emb",
        indexed_at="2026-11-08T00:00:00Z",
        page_content="Text from chunk 1.",
    )
    meta3 = ChunkMetadata(
        doc_id="policy-a.md",
        content_sha256="sha1",
        version=1,
        title="Policy A",
        doc_type=DocType.MARKDOWN,
        location="Policy A > Section 3",
        heading_path=["Policy A", "Section 3"],
        chunk_index=3,
        chunk_count=5,
        embedding_model="emb",
        indexed_at="2026-11-08T00:00:00Z",
        page_content="Text from chunk 3.",
    )
    meta_b = ChunkMetadata(
        doc_id="policy-b.md",
        content_sha256="sha2",
        version=1,
        title="Policy B",
        doc_type=DocType.MARKDOWN,
        location="Policy B > Overview",
        heading_path=["Policy B", "Overview"],
        chunk_index=0,
        chunk_count=2,
        embedding_model="emb",
        indexed_at="2026-11-08T00:00:00Z",
        page_content="Text from Policy B.",
    )

    c1 = RetrievedChunk(similarity=0.85, fused_rank=0, chunk_metadata=meta1)
    c2 = RetrievedChunk(similarity=0.80, fused_rank=1, chunk_metadata=meta2)
    c3 = RetrievedChunk(similarity=0.75, fused_rank=2, chunk_metadata=meta3)
    cb = RetrievedChunk(similarity=0.70, fused_rank=3, chunk_metadata=meta_b)

    coalesced = coalesce_retrieved_chunks([c1, c2, c3, cb], max_chunks_per_doc=2)
    assert len(coalesced) == 2
    assert coalesced[0].chunk_metadata.doc_id == "policy-a.md"
    assert coalesced[0].similarity == 0.85
    assert coalesced[0].fused_rank == 0

    expected_seam_1 = "=== CHUNK 1 RELEVANCY SCORE 0.80 ===\nPolicy A > Section 1\n\nText from chunk 1."
    expected_seam_2 = "=== CHUNK 2 RELEVANCY SCORE 0.85 ===\nPolicy A > Section 2\n\nText from chunk 2."
    assert expected_seam_1 in coalesced[0].chunk_metadata.page_content
    assert expected_seam_2 in coalesced[0].chunk_metadata.page_content
    assert "Text from chunk 3." not in coalesced[0].chunk_metadata.page_content

    assert coalesced[1].chunk_metadata.doc_id == "policy-b.md"
    assert coalesced[1].similarity == 0.70
    assert coalesced[1].fused_rank == 3
    assert (
        "=== CHUNK 0 RELEVANCY SCORE 0.70 ==="
        in coalesced[1].chunk_metadata.page_content
    )


def test_query_coalescing_promotes_distinct_documents_and_respects_parameters():
    """KnowledgeRetriever.query promotes distinct documents with coalesce=True and validates params."""
    mock_vs = MagicMock()
    mock_emb = MagicMock()

    mock_emb.embed_query.return_value = [1.0] + [0.0] * 767
    mock_emb.embed_sparse_query.return_value = SparseVector(indices=[], values=[])

    candidates = [
        _make_point("doc-1", [0.9] + [0.0] * 767, score=0.9),
        _make_point("doc-1", [0.88] + [0.0] * 767, score=0.88),
        _make_point("doc-1", [0.85] + [0.0] * 767, score=0.85),
        _make_point("doc-1", [0.80] + [0.0] * 767, score=0.80),
        _make_point("doc-2", [0.75] + [0.0] * 767, score=0.75),
    ]
    mock_vs.hybrid_query.return_value = candidates

    retriever = KnowledgeRetriever(vector_store=mock_vs, embedder=mock_emb)

    res_unmerged = retriever.query(
        workspace_id="ws-test",
        query_text="query",
        top_k=2,
        coalesce=False,
    )
    assert len(res_unmerged.chunks) == 2
    assert res_unmerged.chunks[0].chunk_metadata.doc_id == "doc-1"
    assert res_unmerged.chunks[1].chunk_metadata.doc_id == "doc-1"

    res_coalesced = retriever.query(
        workspace_id="ws-test",
        query_text="query",
        top_k=2,
        coalesce=True,
        max_chunks_per_doc=2,
    )
    assert len(res_coalesced.chunks) == 2
    assert res_coalesced.chunks[0].chunk_metadata.doc_id == "doc-1"
    assert res_coalesced.chunks[1].chunk_metadata.doc_id == "doc-2"

    with pytest.raises(ValueError, match="max_chunks_per_doc must be an integer >= 1"):
        retriever.query(
            workspace_id="ws-test", query_text="query", max_chunks_per_doc=0
        )
