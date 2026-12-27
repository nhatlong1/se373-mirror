"""Unit tests for Qdrant VectorStore hybrid BM25 dual-vector and stale cleanup."""

import logging
from types import SimpleNamespace
from unittest.mock import MagicMock

import httpx
import pytest
from httpx import Headers
from qdrant_client import QdrantClient
from qdrant_client.http import models
from qdrant_client.http.exceptions import ResponseHandlingException, UnexpectedResponse

from services.knowledge.embedder import TARGET_VECTOR_DIMENSION, KnowledgeEmbedder
from services.knowledge.schemas import (
    ChunkMetadata,
    DocType,
    ProcessedChunk,
    SparseVector,
)
from services.knowledge.vector_store import VectorStore


@pytest.fixture
def in_memory_qdrant() -> QdrantClient:
    """Provide an isolated in-memory QdrantClient instance."""
    return QdrantClient(":memory:")


@pytest.fixture
def vector_store(in_memory_qdrant) -> VectorStore:
    """Create VectorStore wired to in-memory Qdrant."""
    store = VectorStore(
        url="http://fake-qdrant:6333",
        api_key="fake-api-key",
        client=in_memory_qdrant,
    )
    return store


def _make_chunk(
    chunk_id: str,
    doc_id: str,
    content_sha256: str,
    clean_text: str = "Clean paragraph content.",
    location: str = "Policy > Leave",
    chunk_index: int = 0,
    chunk_count: int = 1,
) -> ProcessedChunk:
    chunk_meta = ChunkMetadata(
        doc_id=doc_id,
        content_sha256=content_sha256,
        version=1,
        title="Leave Policy",
        doc_type=DocType.MARKDOWN,
        location=location,
        heading_path=["Policy", "Leave"],
        chunk_index=chunk_index,
        chunk_count=chunk_count,
        embedding_model="dense",
        indexed_at="2026-10-26T12:00:00Z",
        page_content=clean_text,
    )
    return ProcessedChunk(
        chunk_id=chunk_id,
        text=f"{location}\n\n{clean_text}",
        metadata=chunk_meta,
        embedding=[0.05] * TARGET_VECTOR_DIMENSION,
        sparse_embedding=SparseVector(indices=[100, 200], values=[0.75, 0.25]),
    )


def test_ensure_collection_exists_configures_named_dense_and_sparse_vectors(in_memory_qdrant, vector_store):
    """Test collection creation configures named dense and sparse vectors and correct payload indexes."""
    workspace_id = "tenant-test"
    col_name = vector_store.ensure_collection_exists(workspace_id)

    assert col_name == "ws-tenant-test"
    col_info = in_memory_qdrant.get_collection(col_name)

    # Validate named dense vectors config
    vectors_cfg = col_info.config.params.vectors
    assert isinstance(vectors_cfg, dict), "vectors_config must be named vector mapping"
    assert "dense" in vectors_cfg
    assert vectors_cfg["dense"].size == TARGET_VECTOR_DIMENSION
    assert vectors_cfg["dense"].distance == models.Distance.COSINE

    # Validate named sparse vectors config
    sparse_cfg = col_info.config.params.sparse_vectors
    assert isinstance(sparse_cfg, dict), "sparse_vectors_config must be named mapping"
    assert "sparse" in sparse_cfg
    assert isinstance(sparse_cfg["sparse"], models.SparseVectorParams)


def test_ensure_collection_exists_repairs_missing_indexes_on_preexisting_collection(
    in_memory_qdrant,
):
    """Verify that if a collection already exists without indexes (e.g., after a crash),

    calling ensure_collection_exists ensures the payload indexes are created.
    """
    workspace_id = "tenant-repair"
    col_name = VectorStore.get_workspace_collection_name(workspace_id)
    # Pre-create collection directly on client without payload indexes
    in_memory_qdrant.create_collection(
        collection_name=col_name,
        vectors_config={"dense": models.VectorParams(size=TARGET_VECTOR_DIMENSION, distance=models.Distance.COSINE)},
    )
    assert in_memory_qdrant.collection_exists(col_name)

    mock_client = MagicMock(wraps=in_memory_qdrant)
    store = VectorStore(
        url="http://fake-qdrant:6333",
        api_key="fake-api-key",
        client=mock_client,
    )

    result_col = store.ensure_collection_exists(workspace_id)
    assert result_col == col_name
    # create_collection should NOT have been called again
    mock_client.create_collection.assert_not_called()
    # create_payload_index MUST have been called for doc_id and content_sha256
    index_calls = [c[1]["field_name"] for c in mock_client.create_payload_index.call_args_list]
    assert "doc_id" in index_calls
    assert "content_sha256" in index_calls


def test_get_workspace_collection_name_uses_ws_prefix_and_preserves_dashes():
    """Verify collection name matches ws-{workspace_id} prefix and preserves dashes."""
    assert VectorStore.get_workspace_collection_name("moc-mien-florist") == "ws-moc-mien-florist"
    assert VectorStore.get_workspace_collection_name("tenant123") == "ws-tenant123"


def test_upsert_chunks_validates_target_vector_dimension(vector_store):
    """Verify that vector_store independently validates chunk dense embedding dimension."""
    workspace_id = "tenant-dim"
    chunk = _make_chunk("c1", "doc1", "sha1")
    chunk.embedding = [0.1] * 512  # Invalid dimension (not 768)

    with pytest.raises(ValueError, match="embedding dimension 512 != 768"):
        vector_store.upsert_chunks(workspace_id, [chunk])


def test_upsert_chunks_stores_dual_vectors_and_unpolluted_page_content(in_memory_qdrant, vector_store):
    """Test upsert_chunks stores both named dense and sparse vectors and keeps page_content unpolluted."""
    workspace_id = "tenant-test"
    chunk = _make_chunk(
        chunk_id="chunk_1",
        doc_id="policies/leave.md",
        content_sha256="sha256_v1",
        clean_text="Clean body text for citations.",
        location="HR > Leave Policy",
    )

    upserted_count = vector_store.upsert_chunks(workspace_id, [chunk])
    assert upserted_count == 1

    col_name = vector_store.get_workspace_collection_name(workspace_id)
    records, _ = in_memory_qdrant.scroll(
        collection_name=col_name,
        with_vectors=True,
        with_payload=True,
    )
    assert len(records) == 1
    record = records[0]

    # Verify dual vectors
    assert isinstance(record.vector, dict)
    assert "dense" in record.vector
    assert len(record.vector["dense"]) == TARGET_VECTOR_DIMENSION
    assert "sparse" in record.vector
    assert record.vector["sparse"].indices == [100, 200]
    assert record.vector["sparse"].values == [0.75, 0.25]

    # Verify payload schema and unpolluted page_content
    payload = record.payload
    assert payload["doc_id"] == "policies/leave.md"
    assert payload["content_sha256"] == "sha256_v1"
    assert payload["page_content"] == "Clean body text for citations."
    assert "HR > Leave Policy\n\n" not in payload["page_content"]
    assert "status" not in payload
    assert "workspace_id" not in payload
    assert "section" not in payload


@pytest.mark.external_service
def test_knowledge_embedder_embed_sparse_texts_fastembed():
    """Test that KnowledgeEmbedder integrates FastEmbed BM25 for sparse embeddings."""
    embedder = KnowledgeEmbedder(
        endpoint_url="http://fake-embed:8000/v1",
        model_name="fake-model",
        api_key="fake-key",
    )
    sparse_vecs = embedder.embed_sparse_texts(["Standard delivery takes 3 to 5 business days."])
    assert len(sparse_vecs) == 1
    assert isinstance(sparse_vecs[0], SparseVector)
    assert len(sparse_vecs[0].indices) > 0
    assert len(sparse_vecs[0].values) > 0


def test_delete_stale_chunks_purges_only_outdated_hash_for_same_doc_id(in_memory_qdrant, vector_store):
    """Test delete_stale_chunks purges points where doc_id matches and content_sha256 differs."""
    workspace_id = "tenant-stale"

    old_chunk = _make_chunk(
        chunk_id="chunk_doc1_old",
        doc_id="policies/return.md",
        content_sha256="sha256_old",
        clean_text="Old return policy text.",
    )
    new_chunk = _make_chunk(
        chunk_id="chunk_doc1_new",
        doc_id="policies/return.md",
        content_sha256="sha256_new",
        clean_text="New return policy text.",
    )
    other_chunk = _make_chunk(
        chunk_id="chunk_doc2",
        doc_id="policies/shipping.md",
        content_sha256="sha256_old",
        clean_text="Shipping policy.",
    )

    vector_store.upsert_chunks(workspace_id, [old_chunk, new_chunk, other_chunk])
    assert vector_store.get_collection_point_count(workspace_id) == 3

    # Purge stale points for return.md keeping sha256_new
    vector_store.delete_stale_chunks(
        workspace_id=workspace_id,
        doc_id="policies/return.md",
        current_sha256="sha256_new",
    )

    assert vector_store.get_collection_point_count(workspace_id) == 2
    col_name = vector_store.get_workspace_collection_name(workspace_id)
    records, _ = in_memory_qdrant.scroll(
        collection_name=col_name,
        with_payload=True,
    )
    remaining_keys = [(r.payload["doc_id"], r.payload["content_sha256"]) for r in records]
    assert ("policies/return.md", "sha256_new") in remaining_keys
    assert ("policies/shipping.md", "sha256_old") in remaining_keys
    assert ("policies/return.md", "sha256_old") not in remaining_keys


def test_delete_document_chunks_purges_all_versions_of_doc_id(in_memory_qdrant, vector_store):
    """Test delete_document_chunks purges all points matching doc_id regardless of sha."""
    workspace_id = "tenant-retract"

    chunk1 = _make_chunk(
        chunk_id="c1",
        doc_id="policies/refund.md",
        content_sha256="hash1",
    )
    chunk2 = _make_chunk(
        chunk_id="c2",
        doc_id="policies/refund.md",
        content_sha256="hash2",
    )
    chunk3 = _make_chunk(
        chunk_id="c3",
        doc_id="policies/terms.md",
        content_sha256="hash3",
    )

    vector_store.upsert_chunks(workspace_id, [chunk1, chunk2, chunk3])
    assert vector_store.get_collection_point_count(workspace_id) == 3

    vector_store.delete_document_chunks(workspace_id, "policies/refund.md")

    assert vector_store.get_collection_point_count(workspace_id) == 1
    col_name = vector_store.get_workspace_collection_name(workspace_id)
    records, _ = in_memory_qdrant.scroll(collection_name=col_name, with_payload=True)
    assert records[0].payload["doc_id"] == "policies/terms.md"


def test_get_collection_point_count_logs_info_and_propagates_error(vector_store, caplog):
    """Test get_collection_point_count logs INFO on success and raises exception on failure."""
    workspace_id = "tenant-info"
    chunk = _make_chunk("c1", "doc1", "sha1")

    with caplog.at_level(logging.DEBUG):
        vector_store.upsert_chunks(workspace_id, [chunk])
        count = vector_store.get_collection_point_count(workspace_id)
        assert count == 1
        assert "Retrieved point count 1 for collection 'ws-tenant-info'" in caplog.text

    # Propagate error if collection does not exist
    with pytest.raises(ValueError):
        vector_store.get_collection_point_count("non-existent-workspace")


def test_count_points_filtered(in_memory_qdrant, vector_store):
    """Test count_points with doc_id and content_sha256 filters."""
    workspace_id = "tenant-count"
    c1 = _make_chunk("c1", "doc1.md", "sha_a")
    c2 = _make_chunk("c2", "doc1.md", "sha_a")
    c3 = _make_chunk("c3", "doc1.md", "sha_b")
    c4 = _make_chunk("c4", "doc2.md", "sha_c")

    vector_store.upsert_chunks(workspace_id, [c1, c2, c3, c4])

    assert vector_store.count_points(workspace_id) == 4
    assert vector_store.count_points(workspace_id, doc_id="doc1.md") == 3
    assert vector_store.count_points(workspace_id, doc_id="doc1.md", content_sha256="sha_a") == 2
    assert vector_store.count_points(workspace_id, doc_id="doc1.md", content_sha256="sha_b") == 1
    assert vector_store.count_points("nonexistent-workspace") == 0


def test_hybrid_query_calls_query_points_with_correct_parameters():
    """Assert direct query_points call on ws-{workspace_id} with dense and sparse
    prefetch and RRF fusion without collection_exists.
    """
    mock_client = MagicMock()
    fake_point = MagicMock()
    mock_client.query_points.return_value = MagicMock(points=[fake_point])

    store = VectorStore(client=mock_client)
    dense_vec = [0.1] * TARGET_VECTOR_DIMENSION
    sparse_vec = SparseVector(indices=[10, 20], values=[0.8, 0.2])

    result = store.hybrid_query(
        workspace_id="tenant-test",
        dense_vector=dense_vec,
        sparse_vector=sparse_vec,
        prefetch_limit=50,
    )

    assert result == [fake_point]
    mock_client.collection_exists.assert_not_called()
    mock_client.query_points.assert_called_once()
    kwargs = mock_client.query_points.call_args.kwargs

    assert kwargs["collection_name"] == "ws-tenant-test"
    assert kwargs["limit"] == 50
    assert kwargs["with_payload"] is True
    assert kwargs["with_vectors"] == ["dense"]
    assert isinstance(kwargs["query"], models.FusionQuery)
    assert kwargs["query"].fusion == models.Fusion.RRF

    prefetch = kwargs["prefetch"]
    assert len(prefetch) == 2
    dense_prefetch = prefetch[0]
    assert dense_prefetch.using == "dense"
    assert dense_prefetch.limit == 50
    assert dense_prefetch.query == dense_vec

    sparse_prefetch = prefetch[1]
    assert sparse_prefetch.using == "sparse"
    assert sparse_prefetch.limit == 50
    assert isinstance(sparse_prefetch.query, models.SparseVector)
    assert sparse_prefetch.query.indices == [10, 20]
    assert sparse_prefetch.query.values == [0.8, 0.2]


def test_hybrid_query_missing_collection_404_returns_empty_candidate_list():
    """Missing Qdrant collection (HTTP 404 UnexpectedResponse) returns an empty candidate list without error."""
    mock_client = MagicMock()
    err = UnexpectedResponse(status_code=404, reason_phrase="Not Found", content=b"Not found", headers=Headers())
    mock_client.query_points.side_effect = err

    store = VectorStore(client=mock_client)
    dense_vec = [0.1] * TARGET_VECTOR_DIMENSION
    sparse_vec = SparseVector(indices=[10], values=[1.0])

    result = store.hybrid_query(
        workspace_id="non-existent-ws",
        dense_vector=dense_vec,
        sparse_vector=sparse_vec,
        prefetch_limit=50,
    )

    assert result == []
    mock_client.collection_exists.assert_not_called()
    mock_client.query_points.assert_called_once()


def test_hybrid_query_missing_collection_value_error_returns_empty_candidate_list():
    """Missing Qdrant collection in local/in-memory mode (ValueError) returns an empty candidate list."""
    mock_client = MagicMock()
    mock_client.query_points.side_effect = ValueError("Collection ws-non-existent-ws not found")

    store = VectorStore(client=mock_client)
    dense_vec = [0.1] * TARGET_VECTOR_DIMENSION
    sparse_vec = SparseVector(indices=[10], values=[1.0])

    result = store.hybrid_query(
        workspace_id="non-existent-ws",
        dense_vector=dense_vec,
        sparse_vector=sparse_vec,
        prefetch_limit=50,
    )

    assert result == []
    mock_client.collection_exists.assert_not_called()
    mock_client.query_points.assert_called_once()


def test_hybrid_query_server_error_500_raises():
    """UnexpectedResponse with non-404 status (e.g. 500) is re-raised."""
    mock_client = MagicMock()
    err = UnexpectedResponse(
        status_code=500,
        reason_phrase="Internal Error",
        content=b"Internal Error",
        headers=Headers(),
    )
    mock_client.query_points.side_effect = err

    store = VectorStore(client=mock_client)
    dense_vec = [0.1] * TARGET_VECTOR_DIMENSION
    sparse_vec = SparseVector(indices=[10], values=[1.0])

    with pytest.raises(UnexpectedResponse):
        store.hybrid_query(
            workspace_id="tenant-err",
            dense_vector=dense_vec,
            sparse_vector=sparse_vec,
        )


def test_hybrid_query_in_memory_integration(in_memory_qdrant, vector_store):
    """Integration test verifying hybrid_query executes against in-memory Qdrant and retrieves stored point."""
    ws = "tenant-hybrid"
    chunk = _make_chunk("c1", "doc1", "sha1", clean_text="Hybrid search target.")
    vector_store.upsert_chunks(ws, [chunk])

    dense_vec = [0.05] * TARGET_VECTOR_DIMENSION
    sparse_vec = SparseVector(indices=[100], values=[1.0])

    candidates = vector_store.hybrid_query(
        workspace_id=ws,
        dense_vector=dense_vec,
        sparse_vector=sparse_vec,
        prefetch_limit=10,
    )

    assert len(candidates) == 1
    point = candidates[0]
    assert point.payload["doc_id"] == "doc1"
    assert point.payload["page_content"] == "Hybrid search target."
    assert "dense" in point.vector
    assert len(point.vector["dense"]) == TARGET_VECTOR_DIMENSION


@pytest.mark.parametrize("invalid_prefetch", [0, -1, 2.5, True, False])
def test_hybrid_query_invalid_prefetch_limit_raises_value_error(invalid_prefetch):
    """prefetch_limit < 1 or non-integer raises ValueError."""
    store = VectorStore(client=MagicMock())
    with pytest.raises(ValueError, match="prefetch_limit.*integer >= 1"):
        store.hybrid_query(
            workspace_id="test-ws",
            dense_vector=[0.1] * TARGET_VECTOR_DIMENSION,
            sparse_vector=SparseVector(indices=[], values=[]),
            prefetch_limit=invalid_prefetch,
        )


def test_hybrid_query_invalid_dense_dimension_raises_value_error():
    """dense_vector dimension != TARGET_VECTOR_DIMENSION raises ValueError."""
    store = VectorStore(client=MagicMock())
    with pytest.raises(ValueError, match="dense_vector dimension must be 768"):
        store.hybrid_query(
            workspace_id="test-ws",
            dense_vector=[0.1] * 10,
            sparse_vector=SparseVector(indices=[], values=[]),
            prefetch_limit=50,
        )


def test_hybrid_query_invalid_sparse_vector_raises_type_error():
    """sparse_vector not an instance of SparseVector raises TypeError."""
    store = VectorStore(client=MagicMock())
    with pytest.raises(TypeError, match="sparse_vector must be a SparseVector instance"):
        store.hybrid_query(
            workspace_id="test-ws",
            dense_vector=[0.1] * TARGET_VECTOR_DIMENSION,
            sparse_vector={"indices": [], "values": []},  # type: ignore
            prefetch_limit=50,
        )


def test_vector_store_client_property_and_close():
    """VectorStore exposes client property and closes client session cleanly."""
    mock_qdrant_client = MagicMock()
    store = VectorStore(client=mock_qdrant_client)

    assert store.client is mock_qdrant_client
    store.close()
    mock_qdrant_client.close.assert_called_once()


def test_vector_store_default_timeout_passes_to_qdrant_client(monkeypatch):
    """VectorStore passes default 30s timeout to QdrantClient."""
    captured_kwargs = {}

    def mock_qdrant_init(self, *args, **kwargs):
        captured_kwargs.update(kwargs)

    monkeypatch.setattr(QdrantClient, "__init__", mock_qdrant_init)
    store = VectorStore(
        url="http://fake-qdrant:6333",
        api_key="fake-key",
    )
    assert store.timeout == 30.0
    assert captured_kwargs.get("timeout") == 30.0


def test_dense_query_calls_query_points_with_correct_parameters():
    """dense_query sends dense vector query with payload and defaults to with_vectors=False."""
    mock_client = MagicMock()
    fake_point = MagicMock()
    mock_client.query_points.return_value = MagicMock(points=[fake_point])

    store = VectorStore(client=mock_client)
    dense_vec = [0.2] * TARGET_VECTOR_DIMENSION

    result = store.dense_query(
        workspace_id="tenant-dense",
        dense_vector=dense_vec,
        limit=25,
    )

    assert result == [fake_point]
    mock_client.collection_exists.assert_not_called()
    mock_client.query_points.assert_called_once_with(
        collection_name="ws-tenant-dense",
        query=dense_vec,
        using="dense",
        query_filter=VectorStore._active_points_filter(),
        limit=25,
        with_payload=True,
        with_vectors=False,
    )

    mock_client.query_points.reset_mock()
    store.dense_query(
        workspace_id="tenant-dense",
        dense_vector=dense_vec,
        limit=25,
        with_vectors=["dense"],
    )
    assert mock_client.query_points.call_args.kwargs["with_vectors"] == ["dense"]


def test_dense_query_missing_collection_returns_empty_and_500_raises():
    """dense_query returns [] on missing collection (404/ValueError) and re-raises 500."""
    mock_client = MagicMock()
    store = VectorStore(client=mock_client)
    dense_vec = [0.2] * TARGET_VECTOR_DIMENSION

    mock_client.query_points.side_effect = UnexpectedResponse(
        status_code=404, reason_phrase="Not Found", content=b"Not found", headers=Headers()
    )
    assert store.dense_query("missing-ws", dense_vec) == []

    mock_client.query_points.side_effect = ValueError("Collection ws-missing not found")
    assert store.dense_query("missing-ws", dense_vec) == []

    mock_client.query_points.side_effect = UnexpectedResponse(
        status_code=500, reason_phrase="Error", content=b"Error", headers=Headers()
    )
    with pytest.raises(UnexpectedResponse):
        store.dense_query("err-ws", dense_vec)


def test_sparse_query_calls_query_points_with_correct_parameters():
    """sparse_query sends sparse vector query on 'sparse' index defaulting to with_vectors=False."""
    mock_client = MagicMock()
    fake_point = MagicMock()
    mock_client.query_points.return_value = MagicMock(points=[fake_point])

    store = VectorStore(client=mock_client)
    sparse_vec = SparseVector(indices=[7, 19], values=[1.5, 0.5])

    result = store.sparse_query(
        workspace_id="tenant-sparse",
        sparse_vector=sparse_vec,
        limit=30,
    )

    assert result == [fake_point]
    mock_client.collection_exists.assert_not_called()
    mock_client.query_points.assert_called_once()
    kwargs = mock_client.query_points.call_args.kwargs
    assert kwargs["collection_name"] == "ws-tenant-sparse"
    assert kwargs["using"] == "sparse"
    assert kwargs["limit"] == 30
    assert kwargs["with_payload"] is True
    assert kwargs["with_vectors"] is False
    assert isinstance(kwargs["query"], models.SparseVector)
    assert kwargs["query"].indices == [7, 19]
    assert kwargs["query"].values == [1.5, 0.5]

    mock_client.query_points.reset_mock()
    store.sparse_query(
        workspace_id="tenant-sparse",
        sparse_vector=sparse_vec,
        limit=30,
        with_vectors=["dense"],
    )
    assert mock_client.query_points.call_args.kwargs["with_vectors"] == ["dense"]


def test_hybrid_query_respects_explicit_with_vectors_override():
    """hybrid_query defaults to with_vectors=['dense'] and forwards explicit overrides."""
    mock_client = MagicMock()
    mock_client.query_points.return_value = MagicMock(points=[])

    store = VectorStore(client=mock_client)
    dense_vec = [0.1] * TARGET_VECTOR_DIMENSION
    sparse_vec = SparseVector(indices=[1], values=[1.0])

    store.hybrid_query("tenant-hybrid", dense_vec, sparse_vec, with_vectors=False)
    assert mock_client.query_points.call_args.kwargs["with_vectors"] is False

    store.hybrid_query("tenant-hybrid", dense_vec, sparse_vec, with_vectors=True)
    assert mock_client.query_points.call_args.kwargs["with_vectors"] is True

    store.hybrid_query("tenant-hybrid", dense_vec, sparse_vec, with_vectors=["dense"])
    assert mock_client.query_points.call_args.kwargs["with_vectors"] == ["dense"]


def test_sparse_query_missing_collection_returns_empty_and_500_raises():
    """sparse_query returns [] on missing collection (404/ValueError) and re-raises 500."""
    mock_client = MagicMock()
    store = VectorStore(client=mock_client)
    sparse_vec = SparseVector(indices=[1], values=[1.0])

    mock_client.query_points.side_effect = UnexpectedResponse(
        status_code=404, reason_phrase="Not Found", content=b"Not found", headers=Headers()
    )
    assert store.sparse_query("missing-ws", sparse_vec) == []

    mock_client.query_points.side_effect = ValueError("Collection ws-missing not found")
    assert store.sparse_query("missing-ws", sparse_vec) == []

    mock_client.query_points.side_effect = UnexpectedResponse(
        status_code=500, reason_phrase="Error", content=b"Error", headers=Headers()
    )
    with pytest.raises(UnexpectedResponse):
        store.sparse_query("err-ws", sparse_vec)


def test_dense_and_sparse_query_in_memory_integration(in_memory_qdrant, vector_store):
    """dense_query and sparse_query omit vectors by default and return dense vectors when requested."""
    ws = "tenant-single-branch"
    chunk = _make_chunk("c1", "doc1", "sha1", clean_text="Single branch search.")
    vector_store.upsert_chunks(ws, [chunk])

    dense_hits = vector_store.dense_query(
        workspace_id=ws,
        dense_vector=[0.05] * TARGET_VECTOR_DIMENSION,
        limit=5,
    )
    assert len(dense_hits) == 1
    assert dense_hits[0].payload["doc_id"] == "doc1"
    assert dense_hits[0].vector is None
    assert dense_hits[0].score == pytest.approx(1.0, abs=1e-4)

    dense_hits_with_vec = vector_store.dense_query(
        workspace_id=ws,
        dense_vector=[0.05] * TARGET_VECTOR_DIMENSION,
        limit=5,
        with_vectors=["dense"],
    )
    assert len(dense_hits_with_vec) == 1
    assert len(dense_hits_with_vec[0].vector["dense"]) == TARGET_VECTOR_DIMENSION

    sparse_hits = vector_store.sparse_query(
        workspace_id=ws,
        sparse_vector=SparseVector(indices=[100], values=[1.0]),
        limit=5,
    )
    assert len(sparse_hits) == 1
    assert sparse_hits[0].payload["doc_id"] == "doc1"
    assert sparse_hits[0].vector is None

    sparse_hits_with_vec = vector_store.sparse_query(
        workspace_id=ws,
        sparse_vector=SparseVector(indices=[100], values=[1.0]),
        limit=5,
        with_vectors=["dense"],
    )
    assert len(sparse_hits_with_vec) == 1
    assert len(sparse_hits_with_vec[0].vector["dense"]) == TARGET_VECTOR_DIMENSION


def test_transport_failure_is_retried_once_on_the_same_client(monkeypatch):
    """A single transport failure is retried once without rebuilding the client."""
    monkeypatch.setattr("services.knowledge.vector_store.RETRY_DELAY_SECONDS", 0)
    mock_client = MagicMock()
    mock_client.get_collection.side_effect = [
        ResponseHandlingException("Server disconnected without sending a response."),
        SimpleNamespace(points_count=7),
    ]
    store = VectorStore(client=mock_client)

    assert store.get_collection_point_count("tenant-retry") == 7
    assert mock_client.get_collection.call_count == 2
    mock_client.close.assert_not_called()


def test_transport_failure_propagates_after_one_retry(monkeypatch):
    """A second transport failure is not swallowed."""
    monkeypatch.setattr("services.knowledge.vector_store.RETRY_DELAY_SECONDS", 0)
    mock_client = MagicMock()
    mock_client.get_collection.side_effect = ResponseHandlingException("boom")
    store = VectorStore(client=mock_client)

    with pytest.raises(ResponseHandlingException):
        store.get_collection_point_count("tenant-retry")
    assert mock_client.get_collection.call_count == 2


def test_ensure_collection_exists_uses_ingest_timeout_for_writes():
    """Collection and payload index writes use the 120s ingest timeout."""
    mock_client = MagicMock()
    mock_client.collection_exists.return_value = False
    store = VectorStore(client=mock_client)

    store.ensure_collection_exists("tenant-timeout")

    assert mock_client.create_collection.call_args.kwargs["timeout"] == VectorStore.INGEST_TIMEOUT
    index_calls = mock_client.create_payload_index.call_args_list
    assert len(index_calls) == 5
    assert all(call.kwargs["timeout"] == VectorStore.INGEST_TIMEOUT for call in index_calls)
    index_schemas = {call.kwargs["field_name"]: call.kwargs["field_schema"] for call in index_calls}
    assert index_schemas == {
        "doc_id": models.PayloadSchemaType.KEYWORD,
        "content_sha256": models.PayloadSchemaType.KEYWORD,
        "index_generation": models.PayloadSchemaType.KEYWORD,
        "is_staging": models.PayloadSchemaType.BOOL,
        "chunk_index": models.PayloadSchemaType.INTEGER,
    }


def test_upsert_chunks_uses_ingest_timeout_for_write():
    """Chunk upserts use the 120s ingest timeout."""
    mock_client = MagicMock()
    mock_client.collection_exists.return_value = True
    store = VectorStore(client=mock_client)
    chunk = _make_chunk("c1", "doc1", "sha1")

    assert store.upsert_chunks("tenant-timeout", [chunk]) == 1
    assert mock_client.upsert.call_args.kwargs["timeout"] == VectorStore.INGEST_TIMEOUT


def test_delete_document_chunks_uses_ingest_timeout_for_write():
    """Document deletes use the 120s ingest timeout."""
    mock_client = MagicMock()
    mock_client.collection_exists.return_value = True
    store = VectorStore(client=mock_client)

    store.delete_document_chunks("tenant-timeout", "doc1")
    assert mock_client.delete.call_args.kwargs["timeout"] == VectorStore.INGEST_TIMEOUT


def test_upsert_chunks_retries_only_failed_batch_without_reupserting_previous_batches(monkeypatch, caplog):
    """A mid-upsert disconnect retries only the failed batch without re-running earlier batches or collection checks."""
    monkeypatch.setattr("services.knowledge.vector_store.RETRY_DELAY_SECONDS", 0)
    mock_client = MagicMock()
    mock_client.collection_exists.return_value = True

    upserted_batches: list[list[str]] = []
    call_idx = 0

    def flaky_upsert(*, collection_name, points, wait, timeout):
        nonlocal call_idx
        call_idx += 1
        upserted_batches.append([p.id for p in points])
        if call_idx == 2:
            raise ResponseHandlingException("Server disconnected without sending a response.")

    mock_client.upsert.side_effect = flaky_upsert
    store = VectorStore(client=mock_client)
    chunks = [_make_chunk(f"c{i}", "doc1", "sha1", chunk_index=i, chunk_count=5) for i in range(5)]

    with caplog.at_level(logging.WARNING, logger="services.knowledge.vector_store"):
        total = store.upsert_chunks("tenant-batch", chunks, batch_size=2)

    assert total == 5
    # Batch 0 (1 call) + Batch 1 (fail + 1 retry = 2 calls) + Batch 2 (1 call) = 4 calls
    assert mock_client.upsert.call_count == 4
    assert len(upserted_batches) == 4
    # Batch 0 was NOT re-upserted; call 2 and call 3 are identical (batch 1 retry)
    assert upserted_batches[1] == upserted_batches[2]
    assert upserted_batches[0] != upserted_batches[1]
    assert len(upserted_batches[3]) == 1
    # ensure_collection_exists was NOT re-run
    assert mock_client.collection_exists.call_count == 1
    assert any(
        rec.levelno == logging.WARNING and "upsert_chunks" in rec.message and "target=ws-tenant-batch" in rec.message
        for rec in caplog.records
    )


def test_upsert_chunks_retry_exhaustion_logs_collection_target(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
    """upsert_chunks retry and exhaustion logs include collection name as target."""
    monkeypatch.setattr("services.knowledge.vector_store.RETRY_DELAY_SECONDS", 0.0)
    mock_client = MagicMock()
    mock_client.collection_exists.return_value = True
    mock_client.upsert.side_effect = [
        httpx.ReadTimeout("timeout 1"),
        httpx.ReadTimeout("timeout 2"),
    ]
    store = VectorStore(client=mock_client)
    chunk = _make_chunk("c0", "doc1", "sha1", chunk_index=0, chunk_count=1)

    with caplog.at_level(logging.WARNING, logger="services.knowledge.vector_store"):
        caplog.clear()
        with pytest.raises(httpx.ReadTimeout):
            store.upsert_chunks("tenant-upsert-err", [chunk])

    warn_msgs = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    err_records = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert len(warn_msgs) == 1
    assert "upsert_chunks" in warn_msgs[0]
    assert "target=ws-tenant-upsert-err" in warn_msgs[0]
    assert len(err_records) == 1
    assert err_records[0].exc_info is not None
    assert "upsert_chunks" in err_records[0].getMessage()
    assert "target=ws-tenant-upsert-err" in err_records[0].getMessage()


def test_transport_retry_handles_httpx_timeout_and_logs_operation_name(monkeypatch, caplog):
    """Transport retries handle httpx.TimeoutException alongside
    ResponseHandlingException with operation name logged.
    """
    monkeypatch.setattr("services.knowledge.vector_store.RETRY_DELAY_SECONDS", 0)
    mock_client = MagicMock()
    mock_client.get_collection.side_effect = [
        httpx.ReadTimeout("timed out reading Qdrant response"),
        SimpleNamespace(points_count=42),
    ]
    store = VectorStore(client=mock_client)

    with caplog.at_level(logging.WARNING, logger="services.knowledge.vector_store"):
        count = store.get_collection_point_count("tenant-timeout-retry")

    assert count == 42
    assert mock_client.get_collection.call_count == 2
    assert any(rec.levelno == logging.WARNING and "get_collection_point_count" in rec.message for rec in caplog.records)

    # Second consecutive timeout must propagate
    mock_client.get_collection.reset_mock()
    mock_client.get_collection.side_effect = httpx.ConnectTimeout("connect timed out")
    with pytest.raises(httpx.ConnectTimeout):
        store.get_collection_point_count("tenant-timeout-retry")
    assert mock_client.get_collection.call_count == 2


def test_ensure_collection_exists_caches_payload_index_readiness_per_collection():
    """create_payload_index is cached per collection within the client lifetime instead of called on every upsert."""
    mock_client = MagicMock()
    mock_client.collection_exists.return_value = True
    store = VectorStore(client=mock_client)

    store.ensure_collection_exists("tenant-a")
    assert mock_client.create_payload_index.call_count == 5

    # Second call and upsert on same collection skip create_payload_index
    store.ensure_collection_exists("tenant-a")
    store.upsert_chunks("tenant-a", [_make_chunk("c1", "doc1", "sha1")])
    assert mock_client.create_payload_index.call_count == 5

    # Different collection still initializes its own payload indexes once
    store.ensure_collection_exists("tenant-b")
    assert mock_client.create_payload_index.call_count == 10
    store.ensure_collection_exists("tenant-b")
    assert mock_client.create_payload_index.call_count == 10

    # If collection disappears and is recreated, payload indexes are recreated
    mock_client.collection_exists.return_value = False
    store.ensure_collection_exists("tenant-a")
    assert mock_client.create_payload_index.call_count == 15


def test_staged_upsert_hides_partial_v2_and_preserves_v1_across_all_query_methods(in_memory_qdrant, vector_store):
    """Partial v2 staging upsert leaves v1 100% intact and hides v2 from dense, sparse, and hybrid queries."""
    ws = "tenant-staging-partial"
    v1_chunks = [
        _make_chunk(
            chunk_id=f"doc_v1_gen1_{i}",
            doc_id="policy.md",
            content_sha256="sha-v1",
            clean_text=f"V1 chunk {i}",
            chunk_index=i,
            chunk_count=3,
        )
        for i in range(3)
    ]
    for c in v1_chunks:
        c.metadata.index_generation = "gen-v1"
    vector_store.upsert_chunks(ws, v1_chunks, staging=False)

    v2_chunks = [
        _make_chunk(
            chunk_id=f"doc_v2_gen2_{i}",
            doc_id="policy.md",
            content_sha256="sha-v2",
            clean_text=f"V2 chunk {i}",
            chunk_index=i,
            chunk_count=3,
        )
        for i in range(3)
    ]
    for c in v2_chunks:
        c.metadata.index_generation = "gen-v2"

    # Simulate partial batch failure: batch 1 (2 points) succeeds, batch 2 raises
    original_upsert = in_memory_qdrant.upsert
    upsert_calls = 0

    def failing_upsert(*args, **kwargs):
        nonlocal upsert_calls
        upsert_calls += 1
        if upsert_calls == 2:
            raise RuntimeError("Simulated mid-upsert Qdrant failure")
        return original_upsert(*args, **kwargs)

    in_memory_qdrant.upsert = failing_upsert
    with pytest.raises(RuntimeError, match="Simulated mid-upsert"):
        vector_store.upsert_chunks(ws, v2_chunks, batch_size=2, staging=True)
    in_memory_qdrant.upsert = original_upsert

    dense_vec = [0.05] * TARGET_VECTOR_DIMENSION
    sparse_vec = SparseVector(indices=[100, 200], values=[0.75, 0.25])

    for method_name, points in [
        ("dense", vector_store.dense_query(ws, dense_vec, limit=10)),
        ("sparse", vector_store.sparse_query(ws, sparse_vec, limit=10)),
        ("hybrid", vector_store.hybrid_query(ws, dense_vec, sparse_vec, prefetch_limit=10)),
    ]:
        assert len(points) == 3, f"{method_name} should return all 3 v1 chunks"
        assert {p.payload["content_sha256"] for p in points} == {"sha-v1"}

    # Active count excludes staged points; include_staging=True sees all 5
    assert vector_store.count_points(ws, doc_id="policy.md") == 3
    assert vector_store.count_points(ws, doc_id="policy.md", content_sha256="sha-v2") == 0
    assert vector_store.count_points(ws, doc_id="policy.md", include_staging=True) == 5


def test_activate_document_chunks_and_delete_stale_generation(in_memory_qdrant, vector_store):
    """Activating staged points makes them visible; delete_stale_chunks purges
    old versions, old generations, and orphans.
    """
    ws = "tenant-activate"
    v1_chunk = _make_chunk("doc_v1_g1_0", "policy.md", "sha-v1", clean_text="Old v1")
    v1_chunk.metadata.index_generation = "gen-1"
    vector_store.upsert_chunks(ws, [v1_chunk], staging=False)

    # Orphaned staging point from an earlier failed run
    orphan_chunk = _make_chunk("doc_v2_orphan_0", "policy.md", "sha-v2", clean_text="Orphan staged")
    orphan_chunk.metadata.index_generation = "gen-orphan"
    vector_store.upsert_chunks(ws, [orphan_chunk], staging=True)

    # New staged v2 run
    v2_chunk = _make_chunk("doc_v2_g2_0", "policy.md", "sha-v2", clean_text="New v2")
    v2_chunk.metadata.index_generation = "gen-2"
    vector_store.upsert_chunks(ws, [v2_chunk], staging=True)

    # Before activation: only v1 is visible
    dense_vec = [0.05] * TARGET_VECTOR_DIMENSION
    before = vector_store.dense_query(ws, dense_vec, limit=10)
    assert [p.payload["index_generation"] for p in before] == ["gen-1"]

    # Activate gen-2: both gen-1 and gen-2 are visible, orphan remains hidden
    vector_store.activate_document_chunks(ws, "policy.md", "sha-v2", index_generation="gen-2")
    during_cutover = vector_store.dense_query(ws, dense_vec, limit=10)
    assert {p.payload["index_generation"] for p in during_cutover} == {"gen-1", "gen-2"}

    # Purge stale points for gen-2: removes gen-1 AND orphan staging point
    vector_store.delete_stale_chunks(ws, "policy.md", "sha-v2", current_generation="gen-2")
    assert vector_store.count_points(ws, doc_id="policy.md", include_staging=True) == 1
    after = vector_store.dense_query(ws, dense_vec, limit=10)
    assert [p.payload["index_generation"] for p in after] == ["gen-2"]


def test_delete_stale_chunks_without_generation_purges_outdated_and_stranded_staging(
    vector_store,
):
    """delete_stale_chunks without current_generation purges mismatched sha256 AND stranded is_staging=True points."""
    ws = "tenant-stale-nogen"
    active_v2 = _make_chunk("doc_v2_active_0", "policy.md", "sha-v2", clean_text="Active v2")
    staged_v2 = _make_chunk("doc_v2_staged_0", "policy.md", "sha-v2", clean_text="Staged v2")
    old_v1 = _make_chunk("doc_v1_active_0", "policy.md", "sha-v1", clean_text="Old v1")
    other_doc = _make_chunk("other_0", "other.md", "sha-other", clean_text="Other doc")

    vector_store.upsert_chunks(ws, [active_v2, old_v1, other_doc], staging=False)
    vector_store.upsert_chunks(ws, [staged_v2], staging=True)

    vector_store.delete_stale_chunks(ws, "policy.md", "sha-v2")

    assert vector_store.count_points(ws, doc_id="policy.md", include_staging=True) == 1
    assert vector_store.count_points(ws, doc_id="policy.md", content_sha256="sha-v2") == 1
    assert vector_store.count_points(ws, doc_id="other.md") == 1


def test_legacy_points_without_is_staging_remain_queryable(in_memory_qdrant, vector_store):
    """Legacy Qdrant points lacking is_staging remain queryable across dense, sparse, and hybrid queries."""
    ws = "tenant-legacy"
    col_name = vector_store.ensure_collection_exists(ws)
    dense_vec = [0.05] * TARGET_VECTOR_DIMENSION
    sparse_vec = SparseVector(indices=[100, 200], values=[0.75, 0.25])

    legacy_payload = {
        "doc_id": "legacy.md",
        "content_sha256": "sha-legacy",
        "version": 1,
        "title": "Legacy Policy",
        "doc_type": "markdown",
        "location": "Legacy",
        "heading_path": ["Legacy"],
        "chunk_index": 0,
        "chunk_count": 1,
        "embedding_model": "dense",
        "indexed_at": "2026-10-26T12:00:00Z",
        "page_content": "Legacy content without is_staging field.",
    }
    in_memory_qdrant.upsert(
        collection_name=col_name,
        points=[
            models.PointStruct(
                id=1,
                vector={
                    "dense": dense_vec,
                    "sparse": models.SparseVector(indices=sparse_vec.indices, values=sparse_vec.values),
                },
                payload=legacy_payload,
            )
        ],
        wait=True,
    )

    assert len(vector_store.dense_query(ws, dense_vec, limit=5)) == 1
    assert len(vector_store.sparse_query(ws, sparse_vec, limit=5)) == 1
    assert len(vector_store.hybrid_query(ws, dense_vec, sparse_vec, prefetch_limit=5)) == 1
    assert vector_store.count_points(ws, doc_id="legacy.md") == 1


def test_vector_store_mundane_ops_log_at_debug_not_info(caplog: pytest.LogCaptureFixture):
    """Mundane reads, 404 empty checks, and per-doc sub-steps log at DEBUG; collection creation logs at INFO."""
    mock_client = MagicMock()
    mock_client.collection_exists.return_value = True
    mock_client.get_collection.return_value = SimpleNamespace(points_count=42)
    mock_client.query_points.side_effect = UnexpectedResponse(
        status_code=404, reason_phrase="Not Found", content=b"Not found", headers=Headers()
    )
    store = VectorStore(client=mock_client)
    chunk = _make_chunk("c1", "doc1", "sha1")

    with caplog.at_level(logging.INFO, logger="services.knowledge.vector_store"):
        caplog.clear()
        assert store.get_collection_point_count("tenant-log") == 42
        assert store.upsert_chunks("tenant-log", [chunk]) == 1
        store.delete_document_chunks("tenant-log", "doc1")
        store.delete_stale_chunks("tenant-log", "doc1", "sha1")
        assert (
            store.hybrid_query(
                "tenant-log",
                dense_vector=[0.1] * TARGET_VECTOR_DIMENSION,
                sparse_vector=SparseVector(indices=[1], values=[1.0]),
            )
            == []
        )
        assert [r for r in caplog.records if r.levelno == logging.INFO] == []

    mock_client.collection_exists.return_value = False
    with caplog.at_level(logging.INFO, logger="services.knowledge.vector_store"):
        caplog.clear()
        store.ensure_collection_exists("tenant-new")
        info_msgs = [r.getMessage() for r in caplog.records if r.levelno == logging.INFO]
        assert any("Created Qdrant collection" in m for m in info_msgs)


def test_vector_store_retry_transport_logs_warning_and_exhaustion_error(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
):
    """Transport retry logs WARNING with op, target, attempt, error; exhaustion logs ERROR."""
    monkeypatch.setattr("services.knowledge.vector_store.RETRY_DELAY_SECONDS", 0.0)
    mock_client = MagicMock()
    store = VectorStore(client=mock_client)

    mock_client.query_points.side_effect = [
        ResponseHandlingException(RuntimeError("conn reset")),
        SimpleNamespace(points=[]),
    ]
    with caplog.at_level(logging.WARNING, logger="services.knowledge.vector_store"):
        caplog.clear()
        res = store.hybrid_query(
            "tenant-retry",
            dense_vector=[0.1] * TARGET_VECTOR_DIMENSION,
            sparse_vector=SparseVector(indices=[1], values=[1.0]),
        )
        assert res == []
        warn_msgs = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
        assert len(warn_msgs) == 1
        assert "hybrid_query" in warn_msgs[0]
        assert "tenant-retry" in warn_msgs[0]
        assert "attempt=1" in warn_msgs[0]
        assert "conn reset" in warn_msgs[0]

    mock_client.query_points.side_effect = [
        ResponseHandlingException(RuntimeError("conn reset 1")),
        ResponseHandlingException(RuntimeError("conn reset 2")),
    ]
    with caplog.at_level(logging.WARNING, logger="services.knowledge.vector_store"):
        caplog.clear()
        with pytest.raises(ResponseHandlingException):
            store.hybrid_query(
                "tenant-retry",
                dense_vector=[0.1] * TARGET_VECTOR_DIMENSION,
                sparse_vector=SparseVector(indices=[1], values=[1.0]),
            )
        error_records = [r for r in caplog.records if r.levelno == logging.ERROR]
        assert len(error_records) == 1
        assert error_records[0].exc_info is not None
        assert "hybrid_query" in error_records[0].getMessage()
        assert "tenant-retry" in error_records[0].getMessage()
        assert "attempt=2" in error_records[0].getMessage()


def test_deterministic_point_order_breaks_equal_fusion_scores():
    """Equal RRF scores are ordered by doc_id and chunk_index, independent of input order."""
    pricing = SimpleNamespace(score=0.5, payload={"doc_id": "pricing_classes.pdf", "chunk_index": "5"})
    branches = SimpleNamespace(score=0.5, payload={"doc_id": "branches_info.pdf", "chunk_index": "12"})
    higher = SimpleNamespace(score=0.6, payload={"doc_id": "z.pdf", "chunk_index": "0"})

    assert VectorStore._deterministic_point_order([pricing, branches, higher]) == [higher, branches, pricing]
    assert VectorStore._deterministic_point_order([branches, pricing, higher]) == [higher, branches, pricing]


def test_query_methods_apply_doc_ids_filter_and_empty_short_circuit(
    in_memory_qdrant: QdrantClient, vector_store: VectorStore
):
    """dense_query, sparse_query, and hybrid_query scope candidates to doc_ids and return [] for empty doc_ids."""
    ws = "tenant-doc-scope"
    c_a = _make_chunk("c-a", "doc-a.md", "sha-a", clean_text="Alpha content")
    c_b = _make_chunk("c-b", "doc-b.csv", "sha-b", clean_text="Beta table")
    c_c = _make_chunk("c-c", "doc-c.pdf", "sha-c", clean_text="Gamma guide")
    vector_store.upsert_chunks(ws, [c_a, c_b, c_c])

    dense_vec = [0.05] * TARGET_VECTOR_DIMENSION
    sparse_vec = SparseVector(indices=[100], values=[1.0])

    # Single doc_id
    for hits in (
        vector_store.dense_query(ws, dense_vec, limit=10, doc_ids=["doc-b.csv"]),
        vector_store.sparse_query(ws, sparse_vec, limit=10, doc_ids=["doc-b.csv"]),
        vector_store.hybrid_query(ws, dense_vec, sparse_vec, prefetch_limit=10, doc_ids=["doc-b.csv"]),
    ):
        assert [p.payload["doc_id"] for p in hits if p.payload is not None] == ["doc-b.csv"]

    # Multiple doc_ids (with whitespace and duplicate deduplication)
    for hits in (
        vector_store.dense_query(ws, dense_vec, limit=10, doc_ids=[" doc-a.md ", "doc-c.pdf", "doc-a.md"]),
        vector_store.sparse_query(ws, sparse_vec, limit=10, doc_ids=[" doc-a.md ", "doc-c.pdf", "doc-a.md"]),
        vector_store.hybrid_query(
            ws, dense_vec, sparse_vec, prefetch_limit=10, doc_ids=[" doc-a.md ", "doc-c.pdf", "doc-a.md"]
        ),
    ):
        assert {p.payload["doc_id"] for p in hits if p.payload is not None} == {"doc-a.md", "doc-c.pdf"}

    # Empty or blank doc_ids must match zero documents, never fall back to unscoped
    for empty_ids in ([], ["", "   "]):
        assert vector_store.dense_query(ws, dense_vec, limit=10, doc_ids=empty_ids) == []
        assert vector_store.sparse_query(ws, sparse_vec, limit=10, doc_ids=empty_ids) == []
        assert vector_store.hybrid_query(ws, dense_vec, sparse_vec, prefetch_limit=10, doc_ids=empty_ids) == []


def test_hybrid_query_pushes_doc_ids_filter_into_both_prefetches():
    """hybrid_query attaches the doc_ids filter to both dense and sparse prefetch branches and root query_filter."""
    mock_client = MagicMock()
    mock_client.query_points.return_value = MagicMock(points=[])
    store = VectorStore(client=mock_client)

    store.hybrid_query(
        workspace_id="tenant-prefilter",
        dense_vector=[0.1] * TARGET_VECTOR_DIMENSION,
        sparse_vector=SparseVector(indices=[1], values=[1.0]),
        prefetch_limit=20,
        doc_ids=["a.csv", "b.md"],
    )

    kwargs = mock_client.query_points.call_args.kwargs
    root_filter = kwargs["query_filter"]
    assert root_filter is not None
    assert root_filter.must is not None
    assert root_filter.must[0].key == "doc_id"
    assert root_filter.must[0].match == models.MatchAny(any=["a.csv", "b.md"])
    for pf in kwargs["prefetch"]:
        assert pf.filter == root_filter


def test_query_methods_empty_doc_ids_do_not_call_qdrant():
    """Passing doc_ids=[] skips Qdrant query_points entirely."""
    mock_client = MagicMock()
    store = VectorStore(client=mock_client)
    dense_vec = [0.1] * TARGET_VECTOR_DIMENSION
    sparse_vec = SparseVector(indices=[1], values=[1.0])

    assert store.dense_query("ws-empty", dense_vec, doc_ids=[]) == []
    assert store.sparse_query("ws-empty", sparse_vec, doc_ids=[]) == []
    assert store.hybrid_query("ws-empty", dense_vec, sparse_vec, doc_ids=["   "]) == []
    mock_client.query_points.assert_not_called()


def test_scroll_document_chunks_paginates_excludes_staging_and_isolates_workspace(
    in_memory_qdrant: QdrantClient, vector_store: VectorStore
):
    """scroll_document_chunks returns all active records across pages, excludes staging, and isolates workspace."""
    ws_a = "tenant-scroll-a"
    ws_b = "tenant-scroll-b"
    active_chunks = [
        _make_chunk(f"c-{i}", "catalog.csv", "sha-v1", clean_text=f"row {i}", chunk_index=i, chunk_count=5)
        for i in range(5)
    ]
    other_doc = _make_chunk("other-0", "faq.md", "sha-faq", clean_text="other", chunk_index=0, chunk_count=1)
    staged_chunk = _make_chunk(
        "staged-0", "catalog.csv", "sha-v2", clean_text="staged v2", chunk_index=0, chunk_count=1
    )
    ws_b_chunk = _make_chunk("b-0", "catalog.csv", "sha-b", clean_text="tenant b", chunk_index=0, chunk_count=1)

    vector_store.upsert_chunks(ws_a, active_chunks + [other_doc])
    vector_store.upsert_chunks(ws_a, [staged_chunk], staging=True)
    vector_store.upsert_chunks(ws_b, [ws_b_chunk])

    records = vector_store.scroll_document_chunks(ws_a, "catalog.csv", page_size=2)
    assert len(records) == 5
    assert {r.payload["content_sha256"] for r in records if r.payload is not None} == {"sha-v1"}
    assert {r.payload["chunk_index"] for r in records if r.payload is not None} == {0, 1, 2, 3, 4}

    assert vector_store.scroll_document_chunks(ws_a, "missing.csv") == []
    assert vector_store.scroll_document_chunks(ws_a, "   ") == []


def test_scroll_document_chunks_missing_collection_returns_empty_and_500_raises():
    """scroll_document_chunks returns [] on missing collection (404/ValueError) and re-raises 500."""
    mock_client = MagicMock()
    store = VectorStore(client=mock_client)

    mock_client.scroll.side_effect = UnexpectedResponse(
        status_code=404, reason_phrase="Not Found", content=b"Not found", headers=Headers()
    )
    assert store.scroll_document_chunks("missing-ws", "doc.csv") == []

    mock_client.scroll.side_effect = ValueError("Collection ws-missing not found")
    assert store.scroll_document_chunks("missing-ws", "doc.csv") == []

    mock_client.scroll.side_effect = UnexpectedResponse(
        status_code=500, reason_phrase="Error", content=b"Error", headers=Headers()
    )
    with pytest.raises(UnexpectedResponse):
        store.scroll_document_chunks("err-ws", "doc.csv")


def test_scroll_document_chunks_bounded_range_version_filter_and_payload_projection(
    in_memory_qdrant: QdrantClient, vector_store: VectorStore
):
    """scroll_document_chunks pushes chunk_index range, version/generation filters, and payload projection."""
    ws = "tenant-scroll-bounded"
    v1_chunks = [
        _make_chunk(f"v1-{i}", "manual.pdf", "sha-v1", clean_text=f"v1 body {i}", chunk_index=i, chunk_count=6)
        for i in range(6)
    ]
    for c in v1_chunks:
        c.metadata.index_generation = "gen-1"
    v2_chunks = [
        _make_chunk(f"v2-{i}", "manual.pdf", "sha-v2", clean_text=f"v2 body {i}", chunk_index=i, chunk_count=4)
        for i in range(4)
    ]
    for c in v2_chunks:
        c.metadata.index_generation = "gen-2"
    staged_v2 = _make_chunk("v2-staged-1", "manual.pdf", "sha-v2", clean_text="staged", chunk_index=1, chunk_count=4)
    staged_v2.metadata.index_generation = "gen-2"

    vector_store.upsert_chunks(ws, v1_chunks + v2_chunks)
    vector_store.upsert_chunks(ws, [staged_v2], staging=True)

    # Projected metadata-only scan omits page_content
    pin_fields = ["doc_id", "content_sha256", "index_generation", "version", "indexed_at", "chunk_index"]
    meta_records = vector_store.scroll_document_chunks(ws, "manual.pdf", page_size=3, with_payload=pin_fields)
    assert len(meta_records) == 10
    assert all(r.payload is not None and "page_content" not in r.payload for r in meta_records)
    assert all(set(r.payload.keys()) <= set(pin_fields) for r in meta_records if r.payload)

    # Bounded slice with version/generation filter fetches only requested range
    slice_records = vector_store.scroll_document_chunks(
        ws,
        "manual.pdf",
        start_chunk=1,
        end_chunk=3,
        content_sha256="sha-v2",
        index_generation="gen-2",
        with_payload=True,
    )
    assert {r.payload["chunk_index"] for r in slice_records if r.payload} == {1, 2}
    assert {r.payload["content_sha256"] for r in slice_records if r.payload} == {"sha-v2"}
    assert all("page_content" in r.payload for r in slice_records if r.payload)
    assert all(r.payload["page_content"] != "staged" for r in slice_records if r.payload)

    # Empty ranges and blank scope filters return [] without hitting Qdrant
    mock_client = MagicMock()
    mock_store = VectorStore(client=mock_client)
    assert mock_store.scroll_document_chunks(ws, "manual.pdf", start_chunk=5, end_chunk=5) == []
    assert mock_store.scroll_document_chunks(ws, "manual.pdf", end_chunk=0) == []
    assert mock_store.scroll_document_chunks(ws, "manual.pdf", content_sha256="   ") == []
    assert mock_store.scroll_document_chunks(ws, "manual.pdf", index_generation="   ") == []
    mock_client.scroll.assert_not_called()

    with pytest.raises(ValueError, match="start_chunk"):
        mock_store.scroll_document_chunks(ws, "manual.pdf", start_chunk=-1)
    with pytest.raises(ValueError, match="end_chunk"):
        mock_store.scroll_document_chunks(ws, "manual.pdf", end_chunk=True)


def test_ensure_collection_exists_creates_chunk_index_integer_index_on_cold_cache(
    in_memory_qdrant: QdrantClient,
):
    """Pre-existing collections receive the chunk_index INTEGER payload index idempotently on cold cache."""
    ws = "tenant-cold-index"
    col_name = VectorStore.get_workspace_collection_name(ws)
    in_memory_qdrant.create_collection(
        collection_name=col_name,
        vectors_config={"dense": models.VectorParams(size=TARGET_VECTOR_DIMENSION, distance=models.Distance.COSINE)},
    )
    mock_client = MagicMock(wraps=in_memory_qdrant)
    store = VectorStore(client=mock_client)

    store.ensure_collection_exists(ws)
    index_schemas = {
        call.kwargs["field_name"]: call.kwargs["field_schema"]
        for call in mock_client.create_payload_index.call_args_list
    }
    assert index_schemas["chunk_index"] == models.PayloadSchemaType.INTEGER
    assert index_schemas == {
        "doc_id": models.PayloadSchemaType.KEYWORD,
        "content_sha256": models.PayloadSchemaType.KEYWORD,
        "index_generation": models.PayloadSchemaType.KEYWORD,
        "is_staging": models.PayloadSchemaType.BOOL,
        "chunk_index": models.PayloadSchemaType.INTEGER,
    }


def test_count_points_filters_by_index_generation_and_excludes_staging(
    in_memory_qdrant: QdrantClient, vector_store: VectorStore
):
    """count_points filters by index_generation, excludes staged points by default, and short-circuits blank gen."""
    ws = "tenant-count-gen"
    gen1_chunks = [_make_chunk(f"g1-{i}", "policy.md", "sha-same", chunk_index=i, chunk_count=3) for i in range(3)]
    for c in gen1_chunks:
        c.metadata.index_generation = "gen-1"

    gen2_chunks = [_make_chunk(f"g2-{i}", "policy.md", "sha-same", chunk_index=i, chunk_count=2) for i in range(2)]
    for c in gen2_chunks:
        c.metadata.index_generation = "gen-2"

    staged_gen2 = _make_chunk("g2-staged", "policy.md", "sha-same", chunk_index=2, chunk_count=3)
    staged_gen2.metadata.index_generation = "gen-2"

    legacy_chunk = _make_chunk("legacy-0", "legacy.md", "sha-legacy", chunk_index=0, chunk_count=1)
    legacy_chunk.metadata.index_generation = None

    vector_store.upsert_chunks(ws, gen1_chunks + gen2_chunks + [legacy_chunk])
    vector_store.upsert_chunks(ws, [staged_gen2], staging=True)

    assert vector_store.count_points(ws, doc_id="policy.md", content_sha256="sha-same", index_generation="gen-1") == 3
    assert vector_store.count_points(ws, doc_id="policy.md", content_sha256="sha-same", index_generation="gen-2") == 2
    assert (
        vector_store.count_points(
            ws, doc_id="policy.md", content_sha256="sha-same", index_generation="gen-2", include_staging=True
        )
        == 3
    )
    assert vector_store.count_points(ws, doc_id="policy.md", content_sha256="sha-same", index_generation="gen-9") == 0
    assert vector_store.count_points(ws, doc_id="legacy.md", content_sha256="sha-legacy", index_generation=None) == 1

    mock_client = MagicMock()
    mock_store = VectorStore(client=mock_client)
    assert mock_store.count_points(ws, doc_id="policy.md", index_generation="   ") == 0
    mock_client.count.assert_not_called()


def test_upsert_chunks_pipelines_intermediate_wait_false_and_final_wait_true(monkeypatch):
    """Regression test: upsert_chunks sends wait=False for batches 0..N-2 and wait=True for N-1 / single-batch."""
    monkeypatch.setattr("services.knowledge.vector_store.RETRY_DELAY_SECONDS", 0)
    mock_client = MagicMock()
    mock_client.collection_exists.return_value = True
    store = VectorStore(client=mock_client)

    # Multi-batch: 125 chunks with batch_size=50 -> 3 batches ([False, False, True])
    chunks_multi = [_make_chunk(f"m-{i}", "doc1", "sha1", chunk_index=i, chunk_count=125) for i in range(125)]
    assert store.upsert_chunks("tenant-pipe", chunks_multi, batch_size=50, staging=True) == 125
    wait_flags_multi = [call.kwargs["wait"] for call in mock_client.upsert.call_args_list]
    assert wait_flags_multi == [False, False, True]

    # Single-batch (exact boundary len == batch_size): wait=True
    mock_client.upsert.reset_mock()
    chunks_single = [_make_chunk(f"s-{i}", "doc2", "sha2", chunk_index=i, chunk_count=50) for i in range(50)]
    assert store.upsert_chunks("tenant-pipe", chunks_single, batch_size=50, staging=True) == 50
    wait_flags_single = [call.kwargs["wait"] for call in mock_client.upsert.call_args_list]
    assert wait_flags_single == [True]

    # Retry on intermediate batch keeps wait=False on retry and wait=True on final batch
    mock_client.upsert.reset_mock()
    retry_waits: list[bool] = []
    call_num = 0

    def _flaky_intermediate(*, collection_name, points, wait, timeout):
        nonlocal call_num
        call_num += 1
        retry_waits.append(wait)
        if call_num == 1:
            raise ResponseHandlingException(RuntimeError("transient disconnect on batch 0"))

    mock_client.upsert.side_effect = _flaky_intermediate
    chunks_retry = [_make_chunk(f"r-{i}", "doc3", "sha3", chunk_index=i, chunk_count=5) for i in range(5)]
    assert store.upsert_chunks("tenant-pipe", chunks_retry, batch_size=2, staging=True) == 5
    # Batch 0 fail (False), Batch 0 retry (False), Batch 1 (False), Batch 2 final (True)
    assert retry_waits == [False, False, False, True]


def test_staged_upsert_flushes_durably_before_activate_document_chunks():
    """Durability guard: final staged upsert uses wait=True before activate_document_chunks runs with wait=True."""
    events: list[tuple[str, bool]] = []
    mock_client = MagicMock()
    mock_client.collection_exists.return_value = True
    mock_client.upsert.side_effect = lambda **kwargs: events.append(("upsert", kwargs["wait"]))
    mock_client.set_payload.side_effect = lambda **kwargs: events.append(("activate", kwargs["wait"]))

    store = VectorStore(client=mock_client)
    chunks = [_make_chunk(f"d-{i}", "doc-durable", "sha-dur", chunk_index=i, chunk_count=120) for i in range(120)]
    for c in chunks:
        c.metadata.index_generation = "gen-dur"

    assert store.upsert_chunks("tenant-dur", chunks, batch_size=50, staging=True) == 120
    store.activate_document_chunks("tenant-dur", "doc-durable", "sha-dur", index_generation="gen-dur")

    assert events == [
        ("upsert", False),
        ("upsert", False),
        ("upsert", True),
        ("activate", True),
    ]


def test_delete_collection_deletes_existing_collection_and_clears_index_cache(
    in_memory_qdrant: QdrantClient,
    vector_store: VectorStore,
):
    """delete_collection removes existing ws-{workspace_id} collection and evicts _indexed_collections."""
    ws = "tenant-delete-ok"
    col_name = vector_store.ensure_collection_exists(ws)
    assert in_memory_qdrant.collection_exists(col_name)
    assert col_name in vector_store._indexed_collections

    assert vector_store.delete_collection(ws) is True
    assert not in_memory_qdrant.collection_exists(col_name)
    assert col_name not in vector_store._indexed_collections


def test_delete_collection_returns_false_when_absent_and_validates_workspace_id():
    """delete_collection skips client deletion when absent, evicts stale cache entry, and validates workspace_id."""
    mock_client = MagicMock()
    mock_client.collection_exists.return_value = False
    store = VectorStore(client=mock_client)
    col_name = VectorStore.get_workspace_collection_name("tenant-absent")
    store._indexed_collections.add(col_name)

    assert store.delete_collection("tenant-absent") is False
    mock_client.collection_exists.assert_called_once_with(col_name)
    mock_client.delete_collection.assert_not_called()
    assert col_name not in store._indexed_collections

    with pytest.raises(ValueError):
        store.delete_collection("../escape")


def test_delete_collection_retries_once_on_transport_failure(monkeypatch: pytest.MonkeyPatch):
    """delete_collection retries once when Qdrant raises a transient transport exception."""
    monkeypatch.setattr("services.knowledge.vector_store.RETRY_DELAY_SECONDS", 0)
    mock_client = MagicMock()
    mock_client.collection_exists.return_value = True
    mock_client.delete_collection.side_effect = [
        ResponseHandlingException(RuntimeError("transient reset")),
        True,
    ]
    store = VectorStore(client=mock_client)
    col_name = VectorStore.get_workspace_collection_name("tenant-retry-del")
    store._indexed_collections.add(col_name)

    assert store.delete_collection("tenant-retry-del") is True
    assert mock_client.delete_collection.call_count == 2
    assert col_name not in store._indexed_collections
