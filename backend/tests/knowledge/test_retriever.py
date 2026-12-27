"""Unit tests for KnowledgeRetriever and hybrid retrieval schemas."""

import logging
from typing import Any, cast
from unittest.mock import MagicMock

import pytest
from pydantic import ValidationError

from core.base_schema import BaseSchema
from services.knowledge import retriever as retriever_module
from services.knowledge.retriever import (
    DEFAULT_PREFETCH_LIMIT,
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
    assert restored_chunk.chunk_metadata.page_content == "Employees receive 14 days annual leave."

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
    """The relevance default lives on AgentConfig (0.65 until calibrated); prefetch limit is 50."""
    from core.config import load_agent_config

    assert load_agent_config().kb_relevance_threshold == 0.65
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
def test_query_validation_non_string_query_raises_value_error(non_string_query, mock_retriever):
    """Non-string query text raises ValueError."""
    with pytest.raises(ValueError, match="query_text.*string"):
        mock_retriever.query(workspace_id="ws-1", query_text=non_string_query)


@pytest.mark.parametrize("invalid_top_k", [0, -1, -5, 2.5, True, False, "5"])
def test_query_validation_invalid_top_k_raises_value_error(invalid_top_k, mock_retriever):
    """top_k < 1 or non-integer raises ValueError."""
    with pytest.raises(ValueError, match="top_k.*integer >= 1"):
        mock_retriever.query(workspace_id="ws-1", query_text="valid query", top_k=invalid_top_k)


@pytest.mark.parametrize("invalid_threshold", [-0.01, -1.0, 1.01, 2.5, True, False, "0.5"])
def test_query_validation_threshold_outside_bounds_raises_value_error(invalid_threshold, mock_retriever):
    """relevance_threshold outside [0, 1] or boolean raises ValueError."""
    with pytest.raises(ValueError, match="relevance_threshold.*between 0 and 1"):
        mock_retriever.query(
            workspace_id="ws-1",
            query_text="valid query",
            relevance_threshold=invalid_threshold,
        )


@pytest.mark.parametrize("invalid_prefetch", [5, 2.5, True, False, "50"])
def test_query_validation_invalid_prefetch_limit_raises_value_error(invalid_prefetch, mock_retriever):
    """prefetch_limit < top_k or non-integer raises ValueError."""
    with pytest.raises(ValueError, match="prefetch_limit.*integer >= top_k"):
        mock_retriever.query(
            workspace_id="ws-1",
            query_text="valid query",
            top_k=10,
            prefetch_limit=invalid_prefetch,
        )


@pytest.mark.parametrize("invalid_ws", ["", "   ", "ws/invalid", "../escaped", "ws@bad!"])
def test_query_validation_invalid_workspace_id_raises_value_error(invalid_ws, mock_retriever):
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
    """Candidate points with None or invalid payload are skipped and logged as warnings."""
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
    with caplog.at_level(logging.WARNING):
        result = retriever.query(
            workspace_id="ws-test",
            query_text="test missing payload",
            top_k=5,
            relevance_threshold=0.5,
        )

    assert result.status == QueryStatus.RETRIEVED
    assert len(result.chunks) == 1
    assert result.chunks[0].chunk_metadata.doc_id == "doc-valid"

    warning_messages = [r.message for r in caplog.records if r.levelname == "WARNING"]
    assert any("p-none" in msg and "has no payload" in msg for msg in warning_messages)
    assert any("p-corrupt" in msg and "validation error" in msg.lower() for msg in warning_messages)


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
    assert "=== CHUNK 0 RELEVANCY SCORE 0.70 ===" in coalesced[1].chunk_metadata.page_content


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
        retriever.query(workspace_id="ws-test", query_text="query", max_chunks_per_doc=0)


@pytest.mark.parametrize("invalid_max_chunks", [True, False, 0, -1, 1.5, "2"])
def test_query_validation_invalid_max_chunks_per_doc_raises_value_error(invalid_max_chunks, mock_retriever):
    """max_chunks_per_doc rejects booleans, non-integers, and integers < 1."""
    with pytest.raises(ValueError, match="max_chunks_per_doc must be an integer >= 1"):
        mock_retriever.query(
            workspace_id="ws-1",
            query_text="valid query",
            max_chunks_per_doc=invalid_max_chunks,
        )


def test_query_method_sparse_with_positive_threshold_calls_sparse_query_and_gates():
    """method='sparse' with threshold > 0 routes to sparse_query and gates by dense similarity."""
    mock_vs = MagicMock()
    mock_emb = MagicMock()

    query_vec = [1.0, 0.0] + [0.0] * 766
    mock_emb.embed_query.return_value = query_vec
    mock_emb.embed_sparse_query.return_value = SparseVector(indices=[10], values=[2.0])

    p_high = _make_point("doc-high", [0.8, 0.6] + [0.0] * 766, score=12.5)
    p_low = _make_point("doc-low", [0.4, (1 - 0.16) ** 0.5] + [0.0] * 766, score=20.0)
    mock_vs.sparse_query.return_value = [p_high, p_low]

    retriever = KnowledgeRetriever(vector_store=mock_vs, embedder=mock_emb)
    result = retriever.query(
        workspace_id="ws-test",
        query_text="SP-001",
        top_k=5,
        relevance_threshold=0.65,
        prefetch_limit=25,
        method="sparse",
        task="search",
        coalesce=False,
    )

    mock_emb.embed_sparse_query.assert_called_once_with("SP-001")
    mock_emb.embed_query.assert_called_once_with("SP-001", task="search")
    mock_vs.sparse_query.assert_called_once_with(
        workspace_id="ws-test",
        sparse_vector=SparseVector(indices=[10], values=[2.0]),
        limit=25,
        with_vectors=["dense"],
    )
    mock_vs.hybrid_query.assert_not_called()
    mock_vs.dense_query.assert_not_called()

    assert result.status == QueryStatus.RETRIEVED
    assert len(result.chunks) == 1
    assert result.chunks[0].chunk_metadata.doc_id == "doc-high"
    assert result.chunks[0].similarity == pytest.approx(0.8, abs=1e-4)
    assert result.chunks[0].coalesced_chunk_indices == []


def test_query_method_sparse_with_zero_threshold_skips_dense_embedding():
    """method='sparse' with threshold=0.0 executes pure CPU sparse search without embed_query or dense vectors."""
    mock_vs = MagicMock()
    mock_emb = MagicMock()

    mock_emb.embed_sparse_query.return_value = SparseVector(indices=[42], values=[3.5])

    p_no_vec = _make_point("doc-1", [0.1] * 768, score=9.4, chunk_index=2)
    p_no_vec.vector = None
    p_sparse_only = _make_point("doc-2", [0.1] * 768, score=4.2, chunk_index=0)
    p_sparse_only.vector = {}
    mock_vs.sparse_query.return_value = [p_no_vec, p_sparse_only]

    retriever = KnowledgeRetriever(vector_store=mock_vs, embedder=mock_emb)
    result = retriever.query(
        workspace_id="ws-test",
        query_text="SP-001",
        top_k=5,
        relevance_threshold=0.0,
        prefetch_limit=15,
        method="sparse",
        coalesce=True,
    )

    mock_emb.embed_sparse_query.assert_called_once_with("SP-001")
    mock_emb.embed_query.assert_not_called()
    mock_vs.sparse_query.assert_called_once_with(
        workspace_id="ws-test",
        sparse_vector=SparseVector(indices=[42], values=[3.5]),
        limit=15,
        with_vectors=False,
    )
    mock_vs.hybrid_query.assert_not_called()
    mock_vs.dense_query.assert_not_called()

    assert result.status == QueryStatus.RETRIEVED
    assert [c.chunk_metadata.doc_id for c in result.chunks] == ["doc-1", "doc-2"]
    assert all(c.similarity == 0.0 for c in result.chunks)
    assert result.chunks[0].coalesced_chunk_indices == [2]
    assert result.chunks[1].coalesced_chunk_indices == [0]


def test_query_method_dense_calls_dense_query_without_sparse_embedding():
    """method='dense' calls vector_store.dense_query with with_vectors=False and reuses Cosine point.score."""
    mock_vs = MagicMock()
    mock_emb = MagicMock()

    query_vec = [1.0, 0.0] + [0.0] * 766
    mock_emb.embed_query.return_value = query_vec

    p_keep = _make_point("doc-keep", [0.9, (1 - 0.81) ** 0.5] + [0.0] * 766, score=0.9)
    p_keep.vector = None
    p_drop = _make_point("doc-drop", [0.2, (1 - 0.04) ** 0.5] + [0.0] * 766, score=0.2)
    p_drop.vector = None
    mock_vs.dense_query.return_value = [p_keep, p_drop]

    retriever = KnowledgeRetriever(vector_store=mock_vs, embedder=mock_emb)
    result = retriever.query(
        workspace_id="ws-test",
        query_text="chinh sach bao hanh",
        top_k=5,
        relevance_threshold=0.65,
        prefetch_limit=20,
        method="dense",
        task="qa",
        coalesce=False,
    )

    mock_emb.embed_query.assert_called_once_with("chinh sach bao hanh", task="qa")
    mock_emb.embed_sparse_query.assert_not_called()
    mock_vs.dense_query.assert_called_once_with(
        workspace_id="ws-test",
        dense_vector=query_vec,
        limit=20,
        with_vectors=False,
    )
    mock_vs.hybrid_query.assert_not_called()
    mock_vs.sparse_query.assert_not_called()

    assert result.status == QueryStatus.RETRIEVED
    assert len(result.chunks) == 1
    assert result.chunks[0].chunk_metadata.doc_id == "doc-keep"
    assert result.chunks[0].similarity == pytest.approx(0.9, abs=1e-6)


def test_query_method_dense_clamps_scores_and_skips_malformed_scores(caplog):
    """method='dense' clamps scores to [-1.0, 1.0] and skips missing, bool, non-numeric, or non-finite scores."""
    mock_vs = MagicMock()
    mock_emb = MagicMock()
    mock_emb.embed_query.return_value = [1.0] + [0.0] * 767

    p_high_clamp = _make_point("doc-clamp-hi", [], score=1.0000002)
    p_high_clamp.vector = None

    p_low_clamp = _make_point("doc-clamp-lo", [], score=-1.0000002)
    p_low_clamp.vector = None

    malformed_scores = [None, True, False, "0.95", float("nan"), float("inf"), float("-inf")]
    bad_points = []
    for idx, bad_score in enumerate(malformed_scores):
        pt = _make_point(f"doc-bad-{idx}", [], score=0.9)
        pt.id = f"bad-score-{idx}"
        pt.score = bad_score
        pt.vector = None
        bad_points.append(pt)

    mock_vs.dense_query.return_value = [p_high_clamp, p_low_clamp, *bad_points]

    retriever = KnowledgeRetriever(vector_store=mock_vs, embedder=mock_emb)
    with caplog.at_level(logging.WARNING):
        result = retriever.query(
            workspace_id="ws-test",
            query_text="score edge cases",
            top_k=10,
            relevance_threshold=0.0,
            method="dense",
            coalesce=False,
        )

    assert result.status == QueryStatus.RETRIEVED
    assert [c.chunk_metadata.doc_id for c in result.chunks] == ["doc-clamp-hi"]
    assert result.chunks[0].similarity == 1.0

    warning_msgs = [r.message for r in caplog.records if r.levelname == "WARNING"]
    for idx in range(len(malformed_scores)):
        assert any(f"bad-score-{idx}" in msg for msg in warning_msgs)


def test_hybrid_vectorized_cosine_parity_and_malformed_dense_vector_rejection(caplog):
    """Hybrid vectorized cosine matches compute_cosine_similarity and skips bool/non-finite/wrong-shape vectors."""
    import numpy as np

    from services.knowledge.retriever import compute_cosine_similarity

    mock_vs = MagicMock()
    mock_emb = MagicMock()

    rng = np.random.default_rng(42)
    query_vec = rng.normal(size=768).tolist()
    mock_emb.embed_query.return_value = query_vec
    mock_emb.embed_sparse_query.return_value = SparseVector(indices=[1], values=[1.0])

    v_ident = list(query_vec)
    v_general = rng.normal(size=768).tolist()
    if compute_cosine_similarity(query_vec, v_general) < 0.0:
        v_general = [-x for x in v_general]
    v_np_f32 = np.asarray(v_general, dtype=np.float32)

    p_ident = _make_point("doc-ident", v_ident)
    p_general = _make_point("doc-general", v_general)
    p_np = _make_point("doc-np-f32", v_general)
    p_np.vector = {"dense": v_np_f32}

    p_bool_list = _make_point("doc-bool-list", [0.0] * 768)
    p_bool_list.id = "p-bool-list"
    p_bool_list.vector = {"dense": [True] + [0.0] * 767}
    p_bool_np = _make_point("doc-bool-np", [0.0] * 768)
    p_bool_np.id = "p-bool-np"
    p_bool_np.vector = {"dense": np.array([True] * 768, dtype=np.bool_)}
    p_nan = _make_point("doc-nan", [float("nan")] + [0.0] * 767)
    p_nan.id = "p-nan"
    p_inf = _make_point("doc-inf", [float("inf")] + [0.0] * 767)
    p_inf.id = "p-inf"
    p_2d = _make_point("doc-2d", [0.0] * 768)
    p_2d.id = "p-2d"
    p_2d.vector = {"dense": np.ones((768, 1), dtype=np.float64)}
    p_str = _make_point("doc-str", [0.0] * 768)
    p_str.id = "p-str"
    p_str.vector = {"dense": ["1.0"] + [0.0] * 767}

    mock_vs.hybrid_query.return_value = [
        p_ident,
        p_general,
        p_np,
        p_bool_list,
        p_bool_np,
        p_nan,
        p_inf,
        p_2d,
        p_str,
    ]

    retriever = KnowledgeRetriever(vector_store=mock_vs, embedder=mock_emb)
    with caplog.at_level(logging.WARNING):
        result = retriever.query(
            workspace_id="ws-parity",
            query_text="parity check",
            top_k=10,
            relevance_threshold=0.0,
            method="hybrid",
            coalesce=False,
        )

    assert result.status == QueryStatus.RETRIEVED
    assert [c.chunk_metadata.doc_id for c in result.chunks] == ["doc-ident", "doc-general", "doc-np-f32"]
    assert result.chunks[0].similarity == compute_cosine_similarity(query_vec, v_ident)
    assert result.chunks[1].similarity == pytest.approx(compute_cosine_similarity(query_vec, v_general), abs=1e-12)
    assert result.chunks[2].similarity == pytest.approx(
        compute_cosine_similarity(query_vec, v_np_f32.tolist()), abs=1e-12
    )

    warning_msgs = [r.message for r in caplog.records if r.levelname == "WARNING"]
    for bad_id in ("p-bool-list", "p-bool-np", "p-nan", "p-inf", "p-2d", "p-str"):
        assert any(bad_id in msg for msg in warning_msgs)


def test_coalesce_retrieved_chunks_tracks_coalesced_chunk_indices_and_defaults_empty():
    """Coalescing records all merged chunk indices cleanly while uncoalesced chunks default to []."""
    meta_a_primary = ChunkMetadata(
        doc_id="policy_cancellation.md",
        content_sha256="sha-cancel",
        version=1,
        title="Cancellation Policy",
        doc_type=DocType.MARKDOWN,
        location="Policy > Cancel 6",
        heading_path=["Policy", "Cancel 6"],
        chunk_index=9,
        chunk_count=10,
        embedding_model="emb",
        indexed_at="2026-11-16T00:00:00Z",
        page_content="Primary chunk 9.",
    )
    meta_a_secondary = meta_a_primary.model_copy(
        update={
            "location": "Policy > Cancel 2",
            "heading_path": ["Policy", "Cancel 2"],
            "chunk_index": 2,
            "page_content": "Secondary chunk 2.",
        }
    )

    chunk_9 = RetrievedChunk(similarity=0.88, fused_rank=0, chunk_metadata=meta_a_primary)
    chunk_2 = RetrievedChunk(similarity=0.79, fused_rank=2, chunk_metadata=meta_a_secondary)
    assert chunk_9.coalesced_chunk_indices == []

    legacy_json = '{"similarity": 0.88, "fused_rank": 0, "chunk_metadata": ' + meta_a_primary.model_dump_json() + "}"
    restored = RetrievedChunk.model_validate_json(legacy_json)
    assert restored.coalesced_chunk_indices == []

    coalesced = coalesce_retrieved_chunks([chunk_9, chunk_2], max_chunks_per_doc=2)
    assert len(coalesced) == 1
    assert coalesced[0].chunk_metadata.chunk_index == 9
    assert coalesced[0].coalesced_chunk_indices == [2, 9]


def test_coalesce_retrieved_chunks_never_merges_mismatched_versions_or_generations():
    """coalesce_retrieved_chunks pins each doc_id to its highest-ranked version identity and drops other versions."""
    v2_chunk0 = RetrievedChunk(
        similarity=0.92,
        fused_rank=0,
        chunk_metadata=ChunkMetadata(
            doc_id="policy.md",
            content_sha256="sha-v2",
            index_generation="gen-2",
            version=2,
            title="Policy",
            doc_type=DocType.MARKDOWN,
            location="Section 1",
            heading_path=["Section 1"],
            chunk_index=0,
            chunk_count=2,
            embedding_model="emb",
            indexed_at="2026-11-21T00:00:00Z",
            page_content="New v2 policy: 30 days.",
        ),
    )
    v1_chunk1 = RetrievedChunk(
        similarity=0.90,
        fused_rank=1,
        chunk_metadata=ChunkMetadata(
            doc_id="policy.md",
            content_sha256="sha-v1",
            index_generation="gen-1",
            version=1,
            title="Policy",
            doc_type=DocType.MARKDOWN,
            location="Section 2",
            heading_path=["Section 2"],
            chunk_index=1,
            chunk_count=4,
            embedding_model="emb",
            indexed_at="2026-11-20T00:00:00Z",
            page_content="Old v1 policy: 7 days.",
        ),
    )
    v2_chunk1 = RetrievedChunk(
        similarity=0.85,
        fused_rank=2,
        chunk_metadata=v2_chunk0.chunk_metadata.model_copy(
            update={"chunk_index": 1, "page_content": "New v2 appendix."}
        ),
    )
    # Same content_sha256, different index_generation (same-content reindex cutover)
    v2_old_gen = RetrievedChunk(
        similarity=0.88,
        fused_rank=3,
        chunk_metadata=v2_chunk0.chunk_metadata.model_copy(
            update={
                "index_generation": "gen-old",
                "chunk_index": 2,
                "page_content": "Stale generation text.",
            }
        ),
    )

    coalesced = coalesce_retrieved_chunks([v2_chunk0, v1_chunk1, v2_chunk1, v2_old_gen], max_chunks_per_doc=3)
    assert len(coalesced) == 1
    merged = coalesced[0]
    assert merged.chunk_metadata.content_sha256 == "sha-v2"
    assert merged.chunk_metadata.index_generation == "gen-2"
    assert merged.coalesced_chunk_indices == [0, 1]
    assert "New v2 policy: 30 days." in merged.chunk_metadata.page_content
    assert "New v2 appendix." in merged.chunk_metadata.page_content
    assert "Old v1 policy: 7 days." not in merged.chunk_metadata.page_content
    assert "Stale generation text." not in merged.chunk_metadata.page_content


@pytest.mark.parametrize("method", ["hybrid", "dense", "sparse"])
@pytest.mark.parametrize("coalesce", [True, False])
def test_retriever_query_pins_single_version_during_shrinking_replacement_cutover(method, coalesce):
    """During cutover when both v2 and trailing v1 points are active, query returns only one version per doc_id."""
    from qdrant_client import models as qdrant_models

    mock_vs = MagicMock()
    mock_emb = MagicMock()

    query_vec = [1.0, 0.0] + [0.0] * 766
    mock_emb.embed_query.return_value = query_vec
    mock_emb.embed_sparse_query.return_value = SparseVector(indices=[1], values=[1.0])

    def _pt(pid, doc_id, sha, ver, idx, count, text, gen):
        return qdrant_models.ScoredPoint(
            id=pid,
            version=1,
            score=0.95,
            vector={"dense": query_vec},
            payload={
                "doc_id": doc_id,
                "content_sha256": sha,
                "index_generation": gen,
                "version": ver,
                "title": "Policy",
                "doc_type": "markdown",
                "location": f"Sec {idx}",
                "heading_path": [f"Sec {idx}"],
                "chunk_index": idx,
                "chunk_count": count,
                "embedding_model": "emb",
                "indexed_at": "2026-11-21T00:00:00Z",
                "page_content": text,
            },
        )

    # Shrinking replacement: v2 has 2 chunks (0, 1), v1 had 4 chunks (trailing 2, 3 still active)
    candidates = [
        _pt(1, "policy.md", "sha-v2", 2, 0, 2, "V2 chunk 0", "gen-2"),
        _pt(2, "policy.md", "sha-v1", 1, 2, 4, "V1 trailing chunk 2", "gen-1"),
        _pt(3, "policy.md", "sha-v1", 1, 3, 4, "V1 trailing chunk 3", "gen-1"),
        _pt(4, "policy.md", "sha-v2", 2, 1, 2, "V2 chunk 1", "gen-2"),
        _pt(5, "other.md", "sha-other", 1, 0, 1, "Other doc chunk 0", "gen-other"),
    ]
    mock_vs.hybrid_query.return_value = candidates
    mock_vs.dense_query.return_value = candidates
    mock_vs.sparse_query.return_value = candidates

    retriever = KnowledgeRetriever(vector_store=mock_vs, embedder=mock_emb)
    result = retriever.query(
        workspace_id="ws-cutover",
        query_text="return policy",
        top_k=3,
        relevance_threshold=0.65,
        prefetch_limit=10,
        method=method,
        coalesce=coalesce,
        max_chunks_per_doc=2,
    )

    assert result.status == QueryStatus.RETRIEVED
    policy_chunks = [c for c in result.chunks if c.chunk_metadata.doc_id == "policy.md"]
    assert len(policy_chunks) >= 1
    assert {c.chunk_metadata.content_sha256 for c in policy_chunks} == {"sha-v2"}
    for c in policy_chunks:
        assert "V1 trailing" not in c.chunk_metadata.page_content

    if coalesce:
        assert len(result.chunks) == 2
        assert policy_chunks[0].coalesced_chunk_indices == [0, 1]
    else:
        # V1 trailing chunks were dropped BEFORE top_k=3 truncation, so v2 chunk 1 & other.md enter top_k
        assert len(result.chunks) == 3
        assert [c.chunk_metadata.doc_id for c in result.chunks] == [
            "policy.md",
            "policy.md",
            "other.md",
        ]
        assert [c.chunk_metadata.chunk_index for c in policy_chunks] == [0, 1]


def test_retriever_query_logging_severity_info_vs_debug(
    caplog: pytest.LogCaptureFixture,
):
    """Normal query emits zero INFO logs; DEBUG emits start and completion with elapsed time and status."""
    mock_vs = MagicMock()
    mock_vs.hybrid_query.return_value = []
    mock_embedder = MagicMock()
    mock_embedder.embed_query.return_value = [0.1] * 4
    mock_embedder.embed_sparse_query.return_value = SparseVector(indices=[1], values=[1.0])

    retriever = KnowledgeRetriever(vector_store=mock_vs, embedder=mock_embedder)

    with caplog.at_level(logging.INFO, logger="services.knowledge.retriever"):
        caplog.clear()
        res = retriever.query("ws-test", "giờ mở cửa")
        assert res.status == QueryStatus.INSUFFICIENT_KNOWLEDGE
        assert [r for r in caplog.records if r.levelno == logging.INFO] == []

    with caplog.at_level(logging.DEBUG, logger="services.knowledge.retriever"):
        caplog.clear()
        res = retriever.query("ws-test", "giờ mở cửa")
        assert res.status == QueryStatus.INSUFFICIENT_KNOWLEDGE
        debug_msgs = [r.getMessage() for r in caplog.records if r.levelno == logging.DEBUG]
        assert len(debug_msgs) >= 2
        assert any("Executing knowledge query" in m for m in debug_msgs)
        assert any("Completed knowledge query" in m and "INSUFFICIENT_KNOWLEDGE" in m and "ms" in m for m in debug_msgs)


def test_retriever_query_logs_error_with_exc_info_on_failure(
    caplog: pytest.LogCaptureFixture,
):
    """Unexpected failure during query emits ERROR with exc_info and re-raises."""
    mock_vs = MagicMock()
    mock_embedder = MagicMock()
    mock_embedder.embed_query.side_effect = RuntimeError("embed boom")

    retriever = KnowledgeRetriever(vector_store=mock_vs, embedder=mock_embedder)

    with caplog.at_level(logging.ERROR, logger="services.knowledge.retriever"):
        caplog.clear()
        with pytest.raises(RuntimeError, match="embed boom"):
            retriever.query("ws-test", "giờ mở cửa")
        error_records = [r for r in caplog.records if r.levelno == logging.ERROR]
        assert len(error_records) == 1
        assert error_records[0].exc_info is not None
        assert "ws-test" in error_records[0].getMessage()


@pytest.mark.parametrize("coalesce", [True, False])
def test_retriever_query_pins_single_version_once_per_query(
    coalesce: bool,
    monkeypatch: pytest.MonkeyPatch,
):
    """KnowledgeRetriever.query runs pin_single_version_per_doc once for coalesced and non-coalesced queries."""
    mock_vs = MagicMock()
    mock_emb = MagicMock()

    query_vec = [1.0, 0.0] + [0.0] * 766
    mock_emb.embed_query.return_value = query_vec
    mock_emb.embed_sparse_query.return_value = SparseVector(indices=[1], values=[1.0])

    def _make_versioned_point(content: str, *, score: float, chunk_index: int, version: int):
        point = _make_point(
            "policy.md",
            query_vec,
            score=score,
            content=content,
            chunk_index=chunk_index,
            version=version,
        )
        point.payload["content_sha256"] = f"sha-v{version}"
        point.payload["index_generation"] = f"gen-{version}"
        point.payload["chunk_count"] = 2
        return point

    p_v2_0 = _make_versioned_point("Chính sách phiên bản 2 đoạn 0", score=0.95, chunk_index=0, version=2)
    p_v1_1 = _make_versioned_point("Chính sách phiên bản 1 cũ đoạn 1", score=0.90, chunk_index=1, version=1)
    p_v2_1 = _make_versioned_point("Chính sách phiên bản 2 đoạn 1", score=0.85, chunk_index=1, version=2)

    mock_vs.hybrid_query.return_value = [p_v2_0, p_v1_1, p_v2_1]

    pin_spy = MagicMock(wraps=retriever_module.pin_single_version_per_doc)
    monkeypatch.setattr(retriever_module, "pin_single_version_per_doc", pin_spy)

    retriever = KnowledgeRetriever(vector_store=mock_vs, embedder=mock_emb)
    result = retriever.query(
        workspace_id="ws-pin-once",
        query_text="chính sách đổi trả",
        top_k=5,
        relevance_threshold=0.65,
        method="hybrid",
        coalesce=coalesce,
        max_chunks_per_doc=2,
    )

    assert pin_spy.call_count == 1
    assert result.status == QueryStatus.RETRIEVED
    assert {c.chunk_metadata.content_sha256 for c in result.chunks} == {"sha-v2"}
    assert {c.chunk_metadata.index_generation for c in result.chunks} == {"gen-2"}
    assert all("phiên bản 1 cũ" not in c.chunk_metadata.page_content for c in result.chunks)
    if coalesce:
        assert len(result.chunks) == 1
        assert result.chunks[0].coalesced_chunk_indices == [0, 1]
    else:
        assert len(result.chunks) == 2
        assert [c.chunk_metadata.chunk_index for c in result.chunks] == [0, 1]


def test_chunk_read_result_inherits_base_schema_and_roundtrips_json():
    """ChunkReadResult inherits BaseSchema and round-trips JSON cleanly."""
    from services.knowledge.schemas import ChunkReadResult

    assert issubclass(ChunkReadResult, BaseSchema)
    meta = ChunkMetadata(
        doc_id="catalog.csv",
        content_sha256="sha-cat",
        version=1,
        title="Product Catalog",
        doc_type=DocType.CSV,
        location="Sheet1",
        heading_path=["Sheet1"],
        chunk_index=0,
        chunk_count=2,
        embedding_model="emb",
        indexed_at="2026-11-21T00:00:00Z",
        page_content="sku,price\nA1,100000",
    )
    chunk = RetrievedChunk(similarity=0.0, fused_rank=0, chunk_metadata=meta)
    result = ChunkReadResult(
        workspace_id="ws-1",
        doc_id="catalog.csv",
        start_chunk=0,
        limit=10,
        total_chunks=2,
        chunks=[chunk],
    )
    restored = ChunkReadResult.model_validate_json(result.model_dump_json())
    assert restored == result
    assert restored.total_chunks == 2


@pytest.mark.parametrize("method", ["hybrid", "dense", "sparse"])
def test_query_with_doc_ids_scopes_candidates_and_keeps_relevance_gating(method):
    """Passing doc_ids forwards normalized filter to vector_store, defends against leakage, and keeps dense gating."""
    mock_vs = MagicMock()
    mock_emb = MagicMock()
    query_vec = [1.0, 0.0] + [0.0] * 766
    mock_emb.embed_query.return_value = query_vec
    mock_emb.embed_sparse_query.return_value = SparseVector(indices=[1], values=[1.0])

    # Include an allowed high-similarity point, an allowed low-similarity point, and a leaked disallowed point
    p_allowed_ok = _make_point("doc-a.csv", [0.9, (1 - 0.81) ** 0.5] + [0.0] * 766, score=0.9)
    p_allowed_low = _make_point("doc-c.md", [0.2, (1 - 0.04) ** 0.5] + [0.0] * 766, score=0.95)
    p_leaked = _make_point("doc-other.md", query_vec, score=1.0)
    p_dense_ok = _make_point("doc-a.csv", [0.9, (1 - 0.81) ** 0.5] + [0.0] * 766, score=0.9)
    p_dense_ok.vector = None
    p_dense_low = _make_point("doc-c.md", [0.2, (1 - 0.04) ** 0.5] + [0.0] * 766, score=0.2)
    p_dense_low.vector = None
    p_dense_leaked = _make_point("doc-other.md", query_vec, score=1.0)
    p_dense_leaked.vector = None
    mock_vs.hybrid_query.return_value = [p_leaked, p_allowed_ok, p_allowed_low]
    mock_vs.dense_query.return_value = [p_dense_leaked, p_dense_ok, p_dense_low]
    mock_vs.sparse_query.return_value = [p_leaked, p_allowed_ok, p_allowed_low]

    retriever = KnowledgeRetriever(vector_store=mock_vs, embedder=mock_emb)
    result = retriever.query(
        workspace_id="ws-scoped",
        query_text="giá hoa",
        top_k=5,
        relevance_threshold=0.65,
        prefetch_limit=20,
        method=method,
        coalesce=False,
        doc_ids=[" doc-a.csv ", "doc-c.md", "doc-a.csv"],
    )

    assert result.status == QueryStatus.RETRIEVED
    assert [c.chunk_metadata.doc_id for c in result.chunks] == ["doc-a.csv"]

    if method == "hybrid":
        assert mock_vs.hybrid_query.call_args.kwargs["doc_ids"] == ["doc-a.csv", "doc-c.md"]
    elif method == "dense":
        assert mock_vs.dense_query.call_args.kwargs["doc_ids"] == ["doc-a.csv", "doc-c.md"]
    else:
        assert mock_vs.sparse_query.call_args.kwargs["doc_ids"] == ["doc-a.csv", "doc-c.md"]


def test_query_with_empty_doc_ids_returns_insufficient_knowledge_without_calling_deps():
    """Passing doc_ids=[] or blank-only doc_ids returns INSUFFICIENT_KNOWLEDGE without embedding or querying."""
    mock_vs = MagicMock()
    mock_emb = MagicMock()
    retriever = KnowledgeRetriever(vector_store=mock_vs, embedder=mock_emb)

    for empty_ids in ([], ["", "   "]):
        result = retriever.query(
            workspace_id="ws-scoped",
            query_text="giá hoa",
            doc_ids=empty_ids,
        )
        assert result.status == QueryStatus.INSUFFICIENT_KNOWLEDGE
        assert result.chunks == []

    mock_emb.embed_query.assert_not_called()
    mock_emb.embed_sparse_query.assert_not_called()
    mock_vs.hybrid_query.assert_not_called()


def test_read_chunks_orders_paginates_and_bypasses_dense_threshold():
    """read_chunks returns ordered chunks sorted by chunk_index with total_chunks without calling embedder."""
    from qdrant_client import models as qdrant_models

    mock_vs = MagicMock()
    mock_emb = MagicMock()

    def _rec(
        idx: int,
        content: str,
        *,
        doc_id: str = "catalog.csv",
        ver: int = 1,
        sha: str = "sha-v1",
        indexed_at: str = "2026-11-20T00:00:00Z",
        gen: str | None = "gen-1",
    ):
        return qdrant_models.Record(
            id=f"{doc_id}-{sha}-{idx}",
            payload={
                "doc_id": doc_id,
                "content_sha256": sha,
                "index_generation": gen,
                "version": ver,
                "title": "Catalog",
                "doc_type": "csv",
                "location": f"Row batch {idx}",
                "heading_path": ["Catalog"],
                "chunk_index": idx,
                "chunk_count": 4,
                "embedding_model": "emb",
                "indexed_at": indexed_at,
                "page_content": content,
            },
        )

    # Return records deliberately out of order
    mock_vs.scroll_document_chunks.return_value = [
        _rec(3, "chunk 3"),
        _rec(1, "chunk 1"),
        _rec(0, "chunk 0"),
        _rec(2, "chunk 2"),
    ]
    mock_vs.count_points.return_value = 4

    retriever = KnowledgeRetriever(vector_store=mock_vs, embedder=mock_emb)
    page = retriever.read_chunks(
        workspace_id="ws-1",
        doc_id="catalog.csv",
        start_chunk=1,
        limit=2,
    )

    assert mock_vs.scroll_document_chunks.call_count == 2
    first_call, second_call = mock_vs.scroll_document_chunks.call_args_list
    assert first_call.kwargs == {
        "workspace_id": "ws-1",
        "doc_id": "catalog.csv",
        "start_chunk": 0,
        "end_chunk": 1,
        "with_payload": retriever_module.READ_PIN_PAYLOAD_FIELDS,
    }
    mock_vs.count_points.assert_called_once_with(
        "ws-1",
        doc_id="catalog.csv",
        content_sha256="sha-v1",
        index_generation="gen-1",
    )
    assert second_call.kwargs == {
        "workspace_id": "ws-1",
        "doc_id": "catalog.csv",
        "start_chunk": 1,
        "end_chunk": 3,
        "content_sha256": "sha-v1",
        "index_generation": "gen-1",
        "with_payload": True,
    }
    mock_emb.embed_query.assert_not_called()
    mock_emb.embed_sparse_query.assert_not_called()

    assert page.workspace_id == "ws-1"
    assert page.doc_id == "catalog.csv"
    assert page.start_chunk == 1
    assert page.limit == 2
    assert page.total_chunks == 4
    assert [c.chunk_metadata.chunk_index for c in page.chunks] == [1, 2]
    assert [c.chunk_metadata.page_content for c in page.chunks] == ["chunk 1", "chunk 2"]
    assert all(c.similarity == 0.0 for c in page.chunks)


def test_read_chunks_pins_latest_version_and_generation_and_filters_mismatched_doc():
    """read_chunks pins to latest active version/indexed_at during cutover and drops foreign or corrupt records."""
    from qdrant_client import models as qdrant_models

    mock_vs = MagicMock()
    mock_emb = MagicMock()

    def _rec(pid: str, doc_id: str, sha: str, ver: int, idx: int, count: int, text: str, gen: str, indexed_at: str):
        return qdrant_models.Record(
            id=pid,
            payload={
                "doc_id": doc_id,
                "content_sha256": sha,
                "index_generation": gen,
                "version": ver,
                "title": "Policy",
                "doc_type": "markdown",
                "location": f"Sec {idx}",
                "heading_path": [f"Sec {idx}"],
                "chunk_index": idx,
                "chunk_count": count,
                "embedding_model": "emb",
                "indexed_at": indexed_at,
                "page_content": text,
            },
        )

    # Shrinking replacement: v2 has 2 chunks, trailing v1 chunks 2 & 3 remain active, plus foreign doc & corrupt payload
    mock_vs.scroll_document_chunks.return_value = [
        _rec("v1-2", "policy.md", "sha-v1", 1, 2, 4, "V1 trailing 2", "gen-1", "2026-11-20T00:00:00Z"),
        _rec("v1-3", "policy.md", "sha-v1", 1, 3, 4, "V1 trailing 3", "gen-1", "2026-11-20T00:00:00Z"),
        _rec("v2-1", "policy.md", "sha-v2", 2, 1, 2, "V2 chunk 1", "gen-2", "2026-11-21T00:00:00Z"),
        _rec("v2-0", "policy.md", "sha-v2", 2, 0, 2, "V2 chunk 0", "gen-2", "2026-11-21T00:00:00Z"),
        _rec("foreign", "other.md", "sha-o", 9, 0, 1, "Leak!", "gen-o", "2026-12-01T00:00:00Z"),
        qdrant_models.Record(id="corrupt", payload={"doc_id": "policy.md"}),
    ]

    retriever = KnowledgeRetriever(vector_store=mock_vs, embedder=mock_emb)
    result = retriever.read_chunks("ws-cutover", "policy.md", start_chunk=0, limit=10)

    assert result.total_chunks == 2
    assert [c.chunk_metadata.chunk_index for c in result.chunks] == [0, 1]
    assert {c.chunk_metadata.content_sha256 for c in result.chunks} == {"sha-v2"}
    assert all("V1 trailing" not in c.chunk_metadata.page_content for c in result.chunks)
    assert all("Leak!" not in c.chunk_metadata.page_content for c in result.chunks)

    # Same-content reindex cutover: same version=1, newer indexed_at wins
    mock_vs.scroll_document_chunks.return_value = [
        _rec("old-0", "policy.md", "sha-same", 1, 0, 1, "Old gen text", "gen-old", "2026-11-20T00:00:00Z"),
        _rec("new-0", "policy.md", "sha-same", 1, 0, 1, "New gen text", "gen-new", "2026-11-22T00:00:00Z"),
    ]
    reindexed = retriever.read_chunks("ws-cutover", "policy.md", start_chunk=0, limit=10)
    assert reindexed.total_chunks == 1
    assert reindexed.chunks[0].chunk_metadata.index_generation == "gen-new"
    assert reindexed.chunks[0].chunk_metadata.page_content == "New gen text"


def test_read_chunks_edge_cases_unknown_doc_out_of_range_and_non_positive_limit():
    """read_chunks handles unknown/blank doc_id, out-of-range/negative start_chunk, and non-positive limit."""
    from qdrant_client import models as qdrant_models

    mock_vs = MagicMock()
    mock_emb = MagicMock()
    retriever = KnowledgeRetriever(vector_store=mock_vs, embedder=mock_emb)

    # Unknown doc
    mock_vs.scroll_document_chunks.return_value = []
    unknown = retriever.read_chunks("ws-1", "does-not-exist.csv", start_chunk=0, limit=5)
    assert unknown.total_chunks == 0
    assert unknown.chunks == []

    # Out-of-range start_chunk preserves total_chunks
    mock_vs.scroll_document_chunks.return_value = [
        qdrant_models.Record(
            id="r0",
            payload={
                "doc_id": "small.csv",
                "content_sha256": "sha-1",
                "version": 1,
                "title": "Small",
                "doc_type": "csv",
                "location": "Sheet1",
                "heading_path": ["Sheet1"],
                "chunk_index": 0,
                "chunk_count": 1,
                "embedding_model": "emb",
                "indexed_at": "2026-11-21T00:00:00Z",
                "page_content": "a,b\n1,2",
            },
        )
    ]
    past_end = retriever.read_chunks("ws-1", "small.csv", start_chunk=5, limit=5)
    assert past_end.total_chunks == 1
    assert past_end.chunks == []

    # Non-positive limit, negative start_chunk, blank doc_id short-circuit without store call
    mock_vs.scroll_document_chunks.reset_mock()
    for bad_limit in (0, -3):
        res = retriever.read_chunks("ws-1", "small.csv", start_chunk=0, limit=bad_limit)
        assert res.total_chunks == 0
        assert res.chunks == []

    neg_start = retriever.read_chunks("ws-1", "small.csv", start_chunk=-1, limit=5)
    assert neg_start.total_chunks == 0
    assert neg_start.chunks == []

    blank_doc = retriever.read_chunks("ws-1", "   ", start_chunk=0, limit=5)
    assert blank_doc.total_chunks == 0
    assert blank_doc.chunks == []

    mock_vs.scroll_document_chunks.assert_not_called()

    # Invalid workspace_id raises ValueError
    with pytest.raises(ValueError):
        retriever.read_chunks("../bad-ws", "small.csv", start_chunk=0, limit=5)


def test_read_chunks_rollback_cutover_prefers_newer_indexed_at_over_higher_version():
    """During rollback cutover (v2 older indexed_at vs v1 newer indexed_at), read_chunks pins to rolled-back v1."""
    from qdrant_client import models as qdrant_models

    mock_vs = MagicMock()
    mock_emb = MagicMock()

    def _rec(pid: str, sha: str, ver: int, idx: int, count: int, text: str, gen: str, indexed_at: str):
        return qdrant_models.Record(
            id=pid,
            payload={
                "doc_id": "policy.md",
                "content_sha256": sha,
                "index_generation": gen,
                "version": ver,
                "title": "Policy",
                "doc_type": "markdown",
                "location": f"Sec {idx}",
                "heading_path": [f"Sec {idx}"],
                "chunk_index": idx,
                "chunk_count": count,
                "embedding_model": "emb",
                "indexed_at": indexed_at,
                "page_content": text,
            },
        )

    mock_vs.scroll_document_chunks.return_value = [
        _rec("v2-0", "sha-v2", 2, 0, 2, "Stale V2 chunk 0", "gen-v2", "2026-11-21T00:00:00+00:00"),
        _rec("v2-1", "sha-v2", 2, 1, 2, "Stale V2 chunk 1", "gen-v2", "2026-11-21T00:00:00+00:00"),
        _rec("v1-0", "sha-v1", 1, 0, 3, "Rolled back V1 chunk 0", "gen-rb1", "2026-11-22T00:00:00+00:00"),
        _rec("v1-1", "sha-v1", 1, 1, 3, "Rolled back V1 chunk 1", "gen-rb1", "2026-11-22T00:00:00+00:00"),
        _rec("v1-2", "sha-v1", 1, 2, 3, "Rolled back V1 chunk 2", "gen-rb1", "2026-11-22T00:00:00+00:00"),
    ]

    retriever = KnowledgeRetriever(vector_store=mock_vs, embedder=mock_emb)
    result = retriever.read_chunks("ws-rollback", "policy.md", start_chunk=0, limit=10)

    assert result.total_chunks == 3
    assert [c.chunk_metadata.version for c in result.chunks] == [1, 1, 1]
    assert {c.chunk_metadata.content_sha256 for c in result.chunks} == {"sha-v1"}
    assert {c.chunk_metadata.index_generation for c in result.chunks} == {"gen-rb1"}
    assert all("Rolled back V1" in c.chunk_metadata.page_content for c in result.chunks)


def test_read_chunks_bounds_full_payload_fetch_and_preserves_cutover_pinning():
    """read_chunks uses a metadata-only pin scan plus bounded full-payload scroll against Qdrant."""
    from qdrant_client import QdrantClient

    from services.knowledge.embedder import TARGET_VECTOR_DIMENSION
    from services.knowledge.schemas import ProcessedChunk
    from services.knowledge.vector_store import VectorStore

    qdrant = QdrantClient(":memory:")
    store = VectorStore(client=qdrant)
    retriever = KnowledgeRetriever(vector_store=store, embedder=MagicMock())
    ws = "ws-bounded-read"

    def _chunk(doc_id: str, sha: str, gen: str, ver: int, idx: int, count: int, indexed_at: str, text: str):
        return ProcessedChunk(
            chunk_id=f"{doc_id}_{sha}_{gen}_{idx}",
            text=text,
            metadata=ChunkMetadata(
                doc_id=doc_id,
                content_sha256=sha,
                index_generation=gen,
                version=ver,
                title="Big Doc",
                doc_type=DocType.MARKDOWN,
                location=f"Sec {idx}",
                heading_path=[f"Sec {idx}"],
                chunk_index=idx,
                chunk_count=count,
                embedding_model="emb",
                indexed_at=indexed_at,
                page_content=text,
            ),
            embedding=[0.05] * TARGET_VECTOR_DIMENSION,
            sparse_embedding=SparseVector(indices=[1], values=[1.0]),
        )

    store.upsert_chunks(
        ws,
        [
            _chunk("big.md", "sha-big", "gen-1", 1, i, 12, "2026-11-20T00:00:00+00:00", f"big body {i}")
            for i in range(12)
        ],
    )

    scroll_calls: list[dict[str, object]] = []
    real_scroll = qdrant.scroll

    def _spy_scroll(*args, **kwargs):
        records, next_offset = real_scroll(*args, **kwargs)
        scroll_calls.append(
            {
                "with_payload": kwargs.get("with_payload"),
                "returned_count": len(records),
                "has_page_content": any(bool(r.payload and "page_content" in r.payload) for r in records),
            }
        )
        return records, next_offset

    qdrant.scroll = _spy_scroll  # type: ignore[method-assign]
    try:
        page = retriever.read_chunks(ws, "big.md", start_chunk=4, limit=3)
    finally:
        qdrant.scroll = real_scroll  # type: ignore[method-assign]

    assert page.total_chunks == 12
    assert [c.chunk_metadata.chunk_index for c in page.chunks] == [4, 5, 6]
    assert [c.chunk_metadata.page_content for c in page.chunks] == [
        "big body 4",
        "big body 5",
        "big body 6",
    ]
    assert len(scroll_calls) == 2
    assert scroll_calls[0]["with_payload"] == retriever_module.READ_PIN_PAYLOAD_FIELDS
    assert scroll_calls[0]["has_page_content"] is False
    assert scroll_calls[1]["with_payload"] is True
    assert scroll_calls[1]["returned_count"] == 3
    assert scroll_calls[1]["has_page_content"] is True

    # Out-of-range read skips Phase 2 full-payload fetch entirely while preserving total_chunks
    scroll_calls.clear()
    qdrant.scroll = _spy_scroll  # type: ignore[method-assign]
    try:
        past_end = retriever.read_chunks(ws, "big.md", start_chunk=20, limit=3)
    finally:
        qdrant.scroll = real_scroll  # type: ignore[method-assign]

    assert past_end.total_chunks == 12
    assert past_end.chunks == []
    assert len(scroll_calls) == 1
    assert scroll_calls[0]["has_page_content"] is False

    # Overlapping shrinking cutover: v1 has 4 chunks (older), v2 has 2 chunks (newer).
    # Reading start_chunk=2, limit=2 must NOT leak v1 trailing chunks 2 & 3.
    store.upsert_chunks(
        ws,
        [_chunk("cut.md", "sha-v1", "gen-1", 1, i, 4, "2026-11-20T00:00:00+00:00", f"v1-{i}") for i in range(4)],
    )
    store.upsert_chunks(
        ws,
        [_chunk("cut.md", "sha-v2", "gen-2", 2, i, 2, "2026-11-21T00:00:00+00:00", f"v2-{i}") for i in range(2)],
    )
    shrinking_tail = retriever.read_chunks(ws, "cut.md", start_chunk=2, limit=2)
    assert shrinking_tail.total_chunks == 2
    assert shrinking_tail.chunks == []

    # Rollback cutover: v1 re-indexed at newer timestamp wins over unpurged v2
    store.upsert_chunks(
        ws,
        [_chunk("cut.md", "sha-v1", "gen-rb1", 1, i, 4, "2026-11-22T00:00:00+00:00", f"rb-v1-{i}") for i in range(4)],
    )
    rolled_back_tail = retriever.read_chunks(ws, "cut.md", start_chunk=2, limit=2)
    assert rolled_back_tail.total_chunks == 4
    assert [c.chunk_metadata.chunk_index for c in rolled_back_tail.chunks] == [2, 3]
    assert [c.chunk_metadata.page_content for c in rolled_back_tail.chunks] == [
        "rb-v1-2",
        "rb-v1-3",
    ]


def test_read_chunks_never_issues_unbounded_scroll_and_combines_start_zero():
    """read_chunks bounds every scroll on standard docs, combines start_chunk=0, and handles legacy None gen."""
    from qdrant_client import QdrantClient

    from services.knowledge.embedder import TARGET_VECTOR_DIMENSION
    from services.knowledge.schemas import ProcessedChunk
    from services.knowledge.vector_store import VectorStore

    qdrant = QdrantClient(":memory:")
    store = VectorStore(client=qdrant)
    retriever = KnowledgeRetriever(vector_store=store, embedder=MagicMock())
    ws = "ws-bounded-regression"

    def _chunk(doc_id: str, sha: str, gen: str | None, ver: int, idx: int, count: int, indexed_at: str, text: str):
        return ProcessedChunk(
            chunk_id=f"{doc_id}_{sha}_{gen}_{idx}",
            text=text,
            metadata=ChunkMetadata(
                doc_id=doc_id,
                content_sha256=sha,
                index_generation=gen,
                version=ver,
                title="Doc",
                doc_type=DocType.MARKDOWN,
                location=f"Sec {idx}",
                heading_path=[f"Sec {idx}"],
                chunk_index=idx,
                chunk_count=count,
                embedding_model="emb",
                indexed_at=indexed_at,
                page_content=text,
            ),
            embedding=[0.05] * TARGET_VECTOR_DIMENSION,
            sparse_embedding=SparseVector(indices=[1], values=[1.0]),
        )

    store.upsert_chunks(
        ws,
        [_chunk("long.md", "sha-1", "gen-1", 1, i, 20, "2026-11-20T00:00:00+00:00", f"body {i}") for i in range(20)],
    )
    store.upsert_chunks(
        ws,
        [_chunk("legacy.md", "sha-leg", None, 1, i, 5, "2026-11-20T00:00:00+00:00", f"leg {i}") for i in range(5)],
    )

    scroll_kwargs_log: list[dict[str, object]] = []
    real_scroll_doc = store.scroll_document_chunks

    def _spy_scroll_doc(*args, **kwargs):
        scroll_kwargs_log.append(dict(kwargs))
        return real_scroll_doc(*args, **kwargs)

    store.scroll_document_chunks = _spy_scroll_doc  # type: ignore[method-assign]
    try:
        # start_chunk == 0: single bounded scroll [0, 3) + count_points
        first_page = retriever.read_chunks(ws, "long.md", start_chunk=0, limit=3)
        assert first_page.total_chunks == 20
        assert [c.chunk_metadata.chunk_index for c in first_page.chunks] == [0, 1, 2]
        assert len(scroll_kwargs_log) == 1
        assert scroll_kwargs_log[0]["start_chunk"] == 0
        assert scroll_kwargs_log[0]["end_chunk"] == 3
        assert scroll_kwargs_log[0]["with_payload"] is True

        # start_chunk > 0: bounded pin probe [0, 1) + count_points + bounded slice [10, 12)
        scroll_kwargs_log.clear()
        mid_page = retriever.read_chunks(ws, "long.md", start_chunk=10, limit=2)
        assert mid_page.total_chunks == 20
        assert [c.chunk_metadata.chunk_index for c in mid_page.chunks] == [10, 11]
        assert len(scroll_kwargs_log) == 2
        assert all(
            call.get("start_chunk") is not None and call.get("end_chunk") is not None for call in scroll_kwargs_log
        )
        assert scroll_kwargs_log[0]["start_chunk"] == 0
        assert scroll_kwargs_log[0]["end_chunk"] == 1
        assert scroll_kwargs_log[1]["start_chunk"] == 10
        assert scroll_kwargs_log[1]["end_chunk"] == 12

        # Legacy document with index_generation=None works with bounded reads
        scroll_kwargs_log.clear()
        legacy_page = retriever.read_chunks(ws, "legacy.md", start_chunk=2, limit=2)
        assert legacy_page.total_chunks == 5
        assert [c.chunk_metadata.chunk_index for c in legacy_page.chunks] == [2, 3]
        assert all(
            call.get("start_chunk") is not None and call.get("end_chunk") is not None for call in scroll_kwargs_log
        )
    finally:
        store.scroll_document_chunks = real_scroll_doc  # type: ignore[method-assign]


def test_read_chunks_sparse_legacy_document_without_chunk_zero_falls_back():
    """Sparse legacy documents lacking chunk_index == 0 fall back to legacy scroll and return exact results."""
    from qdrant_client import QdrantClient

    from services.knowledge.embedder import TARGET_VECTOR_DIMENSION
    from services.knowledge.schemas import ProcessedChunk
    from services.knowledge.vector_store import VectorStore

    qdrant = QdrantClient(":memory:")
    store = VectorStore(client=qdrant)
    retriever = KnowledgeRetriever(vector_store=store, embedder=MagicMock())
    ws = "ws-sparse-legacy"

    sparse_chunks = [
        ProcessedChunk(
            chunk_id=f"sparse_{idx}",
            text=f"sparse body {idx}",
            metadata=ChunkMetadata(
                doc_id="sparse.md",
                content_sha256="sha-sparse",
                index_generation=None,
                version=1,
                title="Sparse Doc",
                doc_type=DocType.MARKDOWN,
                location=f"Sec {idx}",
                heading_path=[f"Sec {idx}"],
                chunk_index=idx,
                chunk_count=2,
                embedding_model="emb",
                indexed_at="2026-11-20T00:00:00+00:00",
                page_content=f"sparse body {idx}",
            ),
            embedding=[0.05] * TARGET_VECTOR_DIMENSION,
            sparse_embedding=SparseVector(indices=[1], values=[1.0]),
        )
        for idx in (2, 3)
    ]
    store.upsert_chunks(ws, sparse_chunks)

    # Reading at start_chunk=2 hits empty chunk_index==0 probe, detects count_points > 0, and falls back
    res = retriever.read_chunks(ws, "sparse.md", start_chunk=2, limit=2)
    assert res.total_chunks == 2
    assert [c.chunk_metadata.chunk_index for c in res.chunks] == [2, 3]
    assert [c.chunk_metadata.page_content for c in res.chunks] == ["sparse body 2", "sparse body 3"]

    # Reading at start_chunk=0, limit=2 misses [0, 2), detects count_points > 0, and preserves total_chunks
    res_zero = retriever.read_chunks(ws, "sparse.md", start_chunk=0, limit=2)
    assert res_zero.total_chunks == 2
    assert res_zero.chunks == []


def test_read_chunks_count_points_failure_emits_error_trace_and_reraises():
    """Errors raised by count_points propagate through read_chunks telemetry and re-raise."""
    from qdrant_client import models as qdrant_models

    mock_vs = MagicMock()
    mock_vs.scroll_document_chunks.return_value = [
        qdrant_models.Record(
            id="r0",
            payload={
                "doc_id": "doc.md",
                "content_sha256": "sha-1",
                "index_generation": "gen-1",
                "version": 1,
                "title": "Doc",
                "doc_type": "markdown",
                "location": "Sec 0",
                "heading_path": ["Sec 0"],
                "chunk_index": 0,
                "chunk_count": 5,
                "embedding_model": "emb",
                "indexed_at": "2026-11-20T00:00:00Z",
                "page_content": "body 0",
            },
        )
    ]
    mock_vs.count_points.side_effect = RuntimeError("qdrant count failed")

    trace_events: list[dict[str, object]] = []
    retriever = KnowledgeRetriever(vector_store=mock_vs, embedder=MagicMock())

    with pytest.raises(RuntimeError, match="qdrant count failed"):
        retriever.read_chunks("ws-1", "doc.md", start_chunk=1, limit=2, trace_callback=trace_events.append)

    assert len(trace_events) == 1
    assert trace_events[0]["status"] == "error"
    assert "qdrant count failed" in str(trace_events[0]["error"])


def test_query_tracing_success_and_error_side_effect_order(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
):
    """query() emits expected Langfuse updates, local traces, and logs in exact order on success and error."""
    from contextlib import contextmanager

    meta = ChunkMetadata(
        doc_id="policies/shipping.md",
        content_sha256="sha-ship",
        version=1,
        title="Shipping Policy",
        doc_type=DocType.MARKDOWN,
        location="Delivery",
        heading_path=["Delivery"],
        chunk_index=0,
        chunk_count=1,
        embedding_model="test-model",
        indexed_at="2026-11-20T00:00:00Z",
        page_content="RAW_CHUNK_BODY_SECRET",
    )
    point = MagicMock()
    point.id = "pt-ship-1"
    point.score = 0.91
    point.payload = meta.model_dump()

    mock_vs = MagicMock()
    mock_vs.dense_query.return_value = [point]
    mock_embedder = MagicMock()
    mock_embedder.embed_query.return_value = [1.0, 0.0]

    retriever = KnowledgeRetriever(vector_store=mock_vs, embedder=mock_embedder)

    events: list[tuple[str, dict[str, Any]]] = []

    @contextmanager
    def _fake_langfuse_observation(name: str, **kwargs):
        events.append(("obs_enter", {"name": name, **kwargs}))
        yield {"span": name}

    def _fake_update_langfuse_observation(obs, **kwargs):
        events.append(("lf_update", {"obs": obs, **kwargs}))

    real_emit = retriever_module._emit_retrieval_trace

    def _spy_emit(*args, **kwargs):
        events.append(("emit_trace", dict(kwargs)))
        return real_emit(*args, **kwargs)

    real_error_log = retriever_module.logger.error

    def _spy_error_log(msg, *args, **kwargs):
        events.append(("logger_error", {"msg": msg, "args": args, "exc_info": kwargs.get("exc_info")}))
        return real_error_log(msg, *args, **kwargs)

    monkeypatch.setattr(retriever_module, "langfuse_observation", _fake_langfuse_observation)
    monkeypatch.setattr(retriever_module, "update_langfuse_observation", _fake_update_langfuse_observation)
    monkeypatch.setattr(retriever_module, "_emit_retrieval_trace", _spy_emit)
    monkeypatch.setattr(retriever_module.logger, "error", _spy_error_log)

    # 1. Success path
    trace_payloads: list[dict[str, object]] = []
    with caplog.at_level(logging.DEBUG, logger="services.knowledge.retriever"):
        res = retriever.query(
            workspace_id="ws-trace",
            query_text="shipping for 0901234567",
            top_k=3,
            relevance_threshold=0.5,
            method="dense",
            trace_callback=trace_payloads.append,
        )

    assert res.status == QueryStatus.RETRIEVED
    assert len(res.chunks) == 1
    assert [ev[0] for ev in events] == ["obs_enter", "lf_update", "emit_trace"]
    obs_enter = events[0][1]
    assert obs_enter["name"] == "kb.retrieve"
    assert obs_enter["as_type"] == "retriever"
    assert "0901234567" not in str(obs_enter["input"])
    assert obs_enter["input"]["method"] == "dense"
    assert obs_enter["input"]["top_k"] == 3
    assert obs_enter["metadata"]["relevance_threshold"] == 0.5

    lf_success = events[1][1]
    assert lf_success["output"]["status"] == QueryStatus.RETRIEVED.value
    assert lf_success["output"]["documents_count"] == 1
    assert "RAW_CHUNK_BODY_SECRET" not in str(lf_success["output"])
    assert lf_success["metadata"]["status"] == "success"
    assert lf_success["metadata"]["query_status"] == QueryStatus.RETRIEVED.value
    assert lf_success["metadata"]["method"] == "dense"
    assert lf_success["metadata"]["scores"] == [0.91]
    assert "total_chunks" not in lf_success["metadata"]
    assert events[2][1]["_emit_langfuse"] is False
    assert events[2][1]["operation"] == "retrieve"
    assert len(trace_payloads) == 1
    assert any("Completed knowledge query for workspace 'ws-trace'" in r.getMessage() for r in caplog.records)

    # 2. Error path: exact order update_langfuse_observation -> _emit_retrieval_trace -> logger.error -> raise
    events.clear()
    trace_payloads.clear()
    mock_vs.dense_query.side_effect = RuntimeError("backend down for 0901234567")

    with pytest.raises(RuntimeError, match="backend down"):
        retriever.query(
            workspace_id="ws-trace",
            query_text="shipping question",
            method="dense",
            relevance_threshold=0.5,
            trace_callback=trace_payloads.append,
        )

    assert [ev[0] for ev in events] == ["obs_enter", "lf_update", "emit_trace", "logger_error"]
    lf_err = events[1][1]
    assert lf_err["level"] == "ERROR"
    assert lf_err["status_message"] == "backend down for 0901234567"
    assert lf_err["output"] == {"documents_count": 0, "status": "error"}
    assert lf_err["metadata"]["status"] == "error"
    assert lf_err["metadata"]["method"] == "dense"
    assert "0901234567" not in str(lf_err["metadata"]["error"])
    assert events[2][1]["_emit_langfuse"] is False
    assert events[2][1]["status"] == "error"
    assert events[3][1]["exc_info"] is True
    assert events[3][1]["msg"] == "Knowledge query failed for workspace '%s' (method='%s')"
    assert events[3][1]["args"] == ("ws-trace", "dense")
    assert len(trace_payloads) == 1
    assert trace_payloads[0]["status"] == "error"


def test_read_chunks_tracing_conditional_total_chunks_and_error_order(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
):
    """read_chunks() includes total_chunks only when doc exists and preserves error side-effect order."""
    from contextlib import contextmanager

    from qdrant_client import models as qdrant_models

    mock_vs = MagicMock()
    mock_vs.scroll_document_chunks.return_value = [
        qdrant_models.Record(
            id="r0",
            payload={
                "doc_id": "doc.md",
                "content_sha256": "sha-1",
                "index_generation": "gen-1",
                "version": 1,
                "title": "Doc",
                "doc_type": "markdown",
                "location": "Sec 0",
                "heading_path": ["Sec 0"],
                "chunk_index": 0,
                "chunk_count": 3,
                "embedding_model": "emb",
                "indexed_at": "2026-11-20T00:00:00Z",
                "page_content": "RAW_BODY_HIDDEN",
            },
        )
    ]
    mock_vs.count_points.return_value = 3

    retriever = KnowledgeRetriever(vector_store=mock_vs, embedder=MagicMock())
    events: list[tuple[str, dict[str, Any]]] = []

    @contextmanager
    def _fake_langfuse_observation(name: str, **kwargs):
        events.append(("obs_enter", {"name": name, **kwargs}))
        yield {"span": name}

    def _fake_update_langfuse_observation(obs, **kwargs):
        events.append(("lf_update", {"obs": obs, **kwargs}))

    real_emit = retriever_module._emit_retrieval_trace

    def _spy_emit(*args, **kwargs):
        events.append(("emit_trace", dict(kwargs)))
        return real_emit(*args, **kwargs)

    real_error_log = retriever_module.logger.error

    def _spy_error_log(msg, *args, **kwargs):
        events.append(("logger_error", {"msg": msg, "args": args, "exc_info": kwargs.get("exc_info")}))
        return real_error_log(msg, *args, **kwargs)

    monkeypatch.setattr(retriever_module, "langfuse_observation", _fake_langfuse_observation)
    monkeypatch.setattr(retriever_module, "update_langfuse_observation", _fake_update_langfuse_observation)
    monkeypatch.setattr(retriever_module, "_emit_retrieval_trace", _spy_emit)
    monkeypatch.setattr(retriever_module.logger, "error", _spy_error_log)

    # 1. Existing doc -> total_chunks present in metadata
    with caplog.at_level(logging.DEBUG, logger="services.knowledge.retriever"):
        res = retriever.read_chunks("ws-1", "doc.md", start_chunk=0, limit=2)
    assert res.total_chunks == 3
    assert [ev[0] for ev in events] == ["obs_enter", "lf_update", "emit_trace"]
    assert events[0][1]["name"] == "kb.read_chunks"
    assert events[1][1]["output"]["status"] == "success"
    assert "RAW_BODY_HIDDEN" not in str(events[1][1]["output"])
    assert events[1][1]["metadata"]["total_chunks"] == 3
    assert "query_status" not in events[1][1]["metadata"]
    assert events[2][1]["operation"] == "read_chunks"
    assert events[2][1]["_emit_langfuse"] is False
    assert any("Completed read_chunks for workspace 'ws-1'" in r.getMessage() for r in caplog.records)

    # 2. Missing doc -> total_chunks omitted from metadata
    events.clear()
    mock_vs.scroll_document_chunks.return_value = []
    mock_vs.count_points.return_value = 0
    missing_res = retriever.read_chunks("ws-1", "missing.md", start_chunk=0, limit=2)
    assert missing_res.total_chunks == 0
    assert "total_chunks" not in events[1][1]["metadata"]

    # 3. Error path -> exact side-effect order
    events.clear()
    mock_vs.scroll_document_chunks.side_effect = RuntimeError("scroll boom")
    with pytest.raises(RuntimeError, match="scroll boom"):
        retriever.read_chunks("ws-1", "doc.md", start_chunk=0, limit=2)
    assert [ev[0] for ev in events] == ["obs_enter", "lf_update", "emit_trace", "logger_error"]
    assert events[1][1]["level"] == "ERROR"
    assert events[1][1]["status_message"] == "scroll boom"
    assert events[2][1]["operation"] == "read_chunks"
    assert events[2][1]["_emit_langfuse"] is False
    assert events[3][1]["exc_info"] is True
    assert events[3][1]["msg"] == "read_chunks failed for workspace '%s' (doc_id='%s')"
    assert events[3][1]["args"] == ("ws-1", "doc.md")


def test_embed_sparse_query_helper_dispatches_trace_callback_for_sparse_and_hybrid():
    """Both sparse and hybrid query branches dispatch embed_sparse_query through the single helper."""
    callback = MagicMock()
    sparse_vec = SparseVector(indices=[1], values=[1.0])

    # Case 1: embed_sparse_query accepts trace_callback
    received_kwargs: list[dict[str, object]] = []

    class _TracingEmbedder:
        def embed_query(self, query_text: str, task: str = "search", trace_callback=None):
            return [1.0, 0.0]

        def embed_sparse_query(self, query_text: str, *, trace_callback=None):
            received_kwargs.append({"query_text": query_text, "trace_callback": trace_callback})
            return sparse_vec

    mock_vs = MagicMock()
    mock_vs.sparse_query.return_value = []
    mock_vs.hybrid_query.return_value = []
    retriever = KnowledgeRetriever(vector_store=mock_vs, embedder=cast(Any, _TracingEmbedder()))

    retriever.query("ws-1", "q sparse", method="sparse", relevance_threshold=0.0, trace_callback=callback)
    retriever.query("ws-1", "q hybrid", method="hybrid", relevance_threshold=0.5, trace_callback=callback)

    assert received_kwargs == [
        {"query_text": "q sparse", "trace_callback": callback},
        {"query_text": "q hybrid", "trace_callback": callback},
    ]

    # Case 2: legacy embed_sparse_query without trace_callback parameter
    legacy_calls: list[str] = []

    class _LegacyEmbedder:
        def embed_query(self, query_text: str, task: str = "search"):
            return [1.0, 0.0]

        def embed_sparse_query(self, query_text: str):
            legacy_calls.append(query_text)
            return sparse_vec

    legacy_retriever = KnowledgeRetriever(vector_store=mock_vs, embedder=cast(Any, _LegacyEmbedder()))
    legacy_retriever.query("ws-1", "legacy sparse", method="sparse", relevance_threshold=0.0, trace_callback=callback)
    legacy_retriever.query("ws-1", "legacy hybrid", method="hybrid", relevance_threshold=0.5, trace_callback=callback)

    assert legacy_calls == ["legacy sparse", "legacy hybrid"]
