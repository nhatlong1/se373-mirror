"""Unit tests for Qdrant VectorStore hybrid BM25 dual-vector and stale cleanup."""

import logging
from unittest.mock import MagicMock

import pytest
from qdrant_client import QdrantClient
from qdrant_client.http import models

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


def test_ensure_collection_exists_configures_named_dense_and_sparse_vectors(
    in_memory_qdrant, vector_store
):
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
        vectors_config={
            "dense": models.VectorParams(
                size=TARGET_VECTOR_DIMENSION, distance=models.Distance.COSINE
            )
        },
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
    index_calls = [
        c[1]["field_name"] for c in mock_client.create_payload_index.call_args_list
    ]
    assert "doc_id" in index_calls
    assert "content_sha256" in index_calls


def test_get_workspace_collection_name_uses_ws_prefix_and_preserves_dashes():
    """Verify collection name matches ws-{workspace_id} prefix and preserves dashes."""
    assert (
        VectorStore.get_workspace_collection_name("moc-mien-florist")
        == "ws-moc-mien-florist"
    )
    assert VectorStore.get_workspace_collection_name("tenant123") == "ws-tenant123"


def test_upsert_chunks_validates_target_vector_dimension(vector_store):
    """Verify that vector_store independently validates chunk dense embedding dimension."""
    workspace_id = "tenant-dim"
    chunk = _make_chunk("c1", "doc1", "sha1")
    chunk.embedding = [0.1] * 512  # Invalid dimension (not 768)

    with pytest.raises(ValueError, match="embedding dimension 512 != 768"):
        vector_store.upsert_chunks(workspace_id, [chunk])


def test_upsert_chunks_stores_dual_vectors_and_unpolluted_page_content(
    in_memory_qdrant, vector_store
):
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


def test_knowledge_embedder_embed_sparse_texts_fastembed():
    """Test that KnowledgeEmbedder integrates FastEmbed BM25 for sparse embeddings."""
    embedder = KnowledgeEmbedder(
        endpoint_url="http://fake-embed:8000/v1",
        model_name="fake-model",
        api_key="fake-key",
    )
    sparse_vecs = embedder.embed_sparse_texts(
        ["Standard delivery takes 3 to 5 business days."]
    )
    assert len(sparse_vecs) == 1
    assert isinstance(sparse_vecs[0], SparseVector)
    assert len(sparse_vecs[0].indices) > 0
    assert len(sparse_vecs[0].values) > 0


def test_delete_stale_chunks_purges_only_outdated_hash_for_same_doc_id(
    in_memory_qdrant, vector_store
):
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
    remaining_keys = [
        (r.payload["doc_id"], r.payload["content_sha256"]) for r in records
    ]
    assert ("policies/return.md", "sha256_new") in remaining_keys
    assert ("policies/shipping.md", "sha256_old") in remaining_keys
    assert ("policies/return.md", "sha256_old") not in remaining_keys


def test_delete_document_chunks_purges_all_versions_of_doc_id(
    in_memory_qdrant, vector_store
):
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


def test_get_collection_point_count_logs_info_and_propagates_error(
    vector_store, caplog
):
    """Test get_collection_point_count logs INFO on success and raises exception on failure."""
    workspace_id = "tenant-info"
    chunk = _make_chunk("c1", "doc1", "sha1")

    with caplog.at_level(logging.INFO):
        vector_store.upsert_chunks(workspace_id, [chunk])
        count = vector_store.get_collection_point_count(workspace_id)
        assert count == 1
        assert "Retrieved point count 1 for collection 'ws-tenant-info'" in caplog.text

    # Propagate error if collection does not exist
    with pytest.raises(ValueError):
        vector_store.get_collection_point_count("non-existent-workspace")
