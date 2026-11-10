"""Qdrant vector store adapter for tenant collection management and chunk indexing."""

import logging
import os
import uuid
from typing import Any

from qdrant_client import QdrantClient, models
from qdrant_client.http.exceptions import ResponseHandlingException

from core.config import get_settings
from services.knowledge.document_store import validate_workspace_id
from services.knowledge.embedder import TARGET_VECTOR_DIMENSION
from services.knowledge.schemas import ProcessedChunk

logger = logging.getLogger(__name__)


class VectorStore:
    """Manages workspace-isolated Qdrant vector collections and chunk upserts."""

    def __init__(
        self,
        url: str | None = None,
        api_key: str | None = None,
        client: QdrantClient | None = None,
    ) -> None:
        settings = get_settings()
        self.url = url or settings.qdrant_url
        self.api_key = api_key or settings.qdrant_api_key

        self._known_collections: set[str] = set()
        if client is not None:
            self._client = client
        else:
            if not self.url or not self.api_key:
                raise ValueError("Qdrant URL and API key must be provided.")
            # Mặc định của qdrant-client là 5 giây; server qua VPN có thể chậm hơn ở lần search đầu.
            timeout = int(os.getenv("QDRANT_TIMEOUT", "30") or 30)
            self._client = QdrantClient(url=self.url, api_key=self.api_key, timeout=timeout)

    @staticmethod
    def get_workspace_collection_name(workspace_id: str) -> str:
        """Derive standard Qdrant collection name for a tenant workspace matching ws- prefix."""
        valid_id = validate_workspace_id(workspace_id)
        return f"ws-{valid_id}"

    def ensure_collection_exists(self, workspace_id: str) -> str:
        """Ensure the collection exists with named dense (768d Cosine) and sparse vector configs."""
        collection_name = self.get_workspace_collection_name(workspace_id)
        if not self._client.collection_exists(collection_name):
            self._client.create_collection(
                collection_name=collection_name,
                vectors_config={
                    "dense": models.VectorParams(
                        size=TARGET_VECTOR_DIMENSION,
                        distance=models.Distance.COSINE,
                    ),
                },
                sparse_vectors_config={
                    "sparse": models.SparseVectorParams(modifier=models.Modifier.IDF),
                },
            )
            logger.info(
                "Created Qdrant collection '%s' (dense dim=%d Cosine, sparse BM25)",
                collection_name,
                TARGET_VECTOR_DIMENSION,
            )

        # Ensure payload keyword indexes on doc_id and content_sha256 exist (self-healing after crash)
        indexed_fields = ["doc_id", "content_sha256"]
        for field in indexed_fields:
            self._client.create_payload_index(
                collection_name=collection_name,
                field_name=field,
                field_schema=models.PayloadSchemaType.KEYWORD,
            )
            logger.debug(
                "Ensured payload index on field '%s' in '%s'",
                field,
                collection_name,
            )

        return collection_name

    def upsert_chunks(
        self,
        workspace_id: str,
        chunks: list[ProcessedChunk],
        batch_size: int = 50,
    ) -> int:
        """Upsert a list of embedded processed chunks into the workspace collection.

        Args:
            workspace_id: Tenant workspace ID.
            chunks: List of ProcessedChunk objects with non-None embeddings.
            batch_size: Number of points to upsert per request.

        Returns:
            Number of points successfully upserted.
        """
        if not chunks:
            return 0

        collection_name = self.ensure_collection_exists(workspace_id)
        points: list[models.PointStruct] = []

        for chunk in chunks:
            if not chunk.embedding:
                raise ValueError(
                    f"Chunk '{chunk.chunk_id}' is missing embedding vector."
                )
            if len(chunk.embedding) != TARGET_VECTOR_DIMENSION:
                raise ValueError(
                    f"Chunk '{chunk.chunk_id}' embedding dimension {len(chunk.embedding)} != {TARGET_VECTOR_DIMENSION}"
                )

            point_uuid = str(uuid.uuid5(uuid.NAMESPACE_DNS, chunk.chunk_id))
            # Note: chunk's own metadata is not modified. Location breadcrumb is injected to
            # *ProcessedChunk*'s text field.
            payload = chunk.metadata.model_dump(mode="json")

            vector: dict[str, Any] = {"dense": chunk.embedding}
            if chunk.sparse_embedding is not None:
                vector["sparse"] = models.SparseVector(
                    indices=chunk.sparse_embedding.indices,
                    values=chunk.sparse_embedding.values,
                )

            points.append(
                models.PointStruct(
                    id=point_uuid,
                    vector=vector,
                    payload=payload,
                )
            )

        # Batch upsert
        total_upserted = 0
        for i in range(0, len(points), batch_size):
            batch = points[i : i + batch_size]
            self._client.upsert(
                collection_name=collection_name,
                points=batch,
                wait=True,
            )
            total_upserted += len(batch)

        logger.info(
            "Upserted %d points into Qdrant collection '%s'",
            total_upserted,
            collection_name,
        )
        return total_upserted

    def delete_document_chunks(self, workspace_id: str, doc_id: str) -> None:
        """Delete all points associated with a specific doc_id in the workspace collection."""
        collection_name = self.get_workspace_collection_name(workspace_id)
        if not self._client.collection_exists(collection_name):
            return

        self._client.delete(
            collection_name=collection_name,
            points_selector=models.FilterSelector(
                filter=models.Filter(
                    must=[
                        models.FieldCondition(
                            key="doc_id",
                            match=models.MatchValue(value=doc_id),
                        )
                    ]
                )
            ),
            wait=True,
        )
        logger.info(
            "Purged existing vector points for doc_id '%s' in collection '%s'",
            doc_id,
            collection_name,
        )

    def delete_stale_chunks(
        self, workspace_id: str, doc_id: str, current_sha256: str
    ) -> None:
        """Delete points for doc_id where content_sha256 differs from current_sha256."""
        collection_name = self.get_workspace_collection_name(workspace_id)
        if not self._client.collection_exists(collection_name):
            return

        self._client.delete(
            collection_name=collection_name,
            points_selector=models.FilterSelector(
                filter=models.Filter(
                    must=[
                        models.FieldCondition(
                            key="doc_id",
                            match=models.MatchValue(value=doc_id),
                        )
                    ],
                    must_not=[
                        models.FieldCondition(
                            key="content_sha256",
                            match=models.MatchValue(value=current_sha256),
                        )
                    ],
                )
            ),
            wait=True,
        )
        logger.info(
            "Purged stale vector points for doc_id '%s' (content_sha256 != %s) in '%s'",
            doc_id,
            current_sha256,
            collection_name,
        )

    # ------------------------------------------------------------------ retrieval (UC-02)
    def _query(
        self,
        workspace_id: str,
        query: Any,
        using: str,
        limit: int,
        exclude_doc_ids: set[str] | None = None,
    ) -> list[models.ScoredPoint]:
        collection_name = self.get_workspace_collection_name(workspace_id)
        # Chỉ hỏi server một lần mỗi collection (mỗi lần ~0,3 s qua VPN); collection đã có thì không tự mất đi.
        if collection_name not in self._known_collections:
            if not self._client.collection_exists(collection_name):
                return []
            self._known_collections.add(collection_name)
        query_filter = None
        if exclude_doc_ids:
            query_filter = models.Filter(
                must_not=[
                    models.FieldCondition(
                        key="doc_id",
                        match=models.MatchAny(any=sorted(exclude_doc_ids)),
                    )
                ]
            )
        kwargs = {
            "collection_name": collection_name,
            "query": query,
            "using": using,
            "limit": limit,
            "query_filter": query_filter,
            "with_payload": True,
        }
        try:
            response = self._client.query_points(**kwargs)
        except ResponseHandlingException as exc:  # mất kết nối / timeout qua VPN: thử lại đúng 1 lần
            logger.warning("Qdrant %s query failed (%s), retrying once", using, exc)
            response = self._client.query_points(**kwargs)
        return list(response.points)

    def search_dense(
        self,
        workspace_id: str,
        vector: list[float],
        limit: int = 20,
        exclude_doc_ids: set[str] | None = None,
    ) -> list[models.ScoredPoint]:
        """Semantic search on the named dense vector (cosine score, higher is closer).

        Only the collection of ``workspace_id`` is queried, so one tenant can never read another tenant's chunks.
        """
        return self._query(workspace_id, vector, "dense", limit, exclude_doc_ids)

    def search_sparse(
        self,
        workspace_id: str,
        indices: list[int],
        values: list[float],
        limit: int = 20,
        exclude_doc_ids: set[str] | None = None,
    ) -> list[models.ScoredPoint]:
        """Keyword (BM25 sparse) search: catches product names, codes and numbers that embeddings blur."""
        if not indices:
            return []
        return self._query(
            workspace_id,
            models.SparseVector(indices=indices, values=values),
            "sparse",
            limit,
            exclude_doc_ids,
        )

    def get_collection_point_count(self, workspace_id: str) -> int:
        """Return total point count in the workspace collection."""
        collection_name = self.get_workspace_collection_name(workspace_id)
        info = self._client.get_collection(collection_name)
        count = info.points_count if info.points_count is not None else 0
        logger.info(
            "Retrieved point count %d for collection '%s'",
            count,
            collection_name,
        )
        return count
