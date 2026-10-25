"""Qdrant vector store adapter for tenant collection management and chunk indexing."""

import logging

from qdrant_client import QdrantClient
from qdrant_client.http import models

from core.config import get_settings
from services.knowledge.document_store import validate_workspace_id
from services.knowledge.schemas import ProcessedChunk

logger = logging.getLogger(__name__)

TARGET_VECTOR_DIMENSION = 768


class VectorStore:
    """Manages workspace-isolated Qdrant vector collections and chunk upserts."""

    def __init__(
        self,
        url: str | None = None,
        api_key: str | None = None,
    ) -> None:
        settings = get_settings()
        self.url = url or settings.qdrant_url
        self.api_key = api_key or settings.qdrant_api_key

        if not self.url or not self.api_key:
            raise ValueError("Qdrant URL and API key must be provided.")

        self._client = QdrantClient(url=self.url, api_key=self.api_key)

    @staticmethod
    def get_workspace_collection_name(workspace_id: str) -> str:
        """Derive standard Qdrant collection name for a tenant workspace."""
        valid_id = validate_workspace_id(workspace_id)
        sanitized = valid_id.replace("-", "_")
        return f"workspace_{sanitized}"

    def ensure_collection_exists(self, workspace_id: str) -> str:
        """Ensure the collection exists with 768 dimensions and keyword payload indexes."""
        collection_name = self.get_workspace_collection_name(workspace_id)
        if not self._client.collection_exists(collection_name):
            self._client.create_collection(
                collection_name=collection_name,
                vectors_config=models.VectorParams(
                    size=TARGET_VECTOR_DIMENSION,
                    distance=models.Distance.COSINE,
                ),
            )
            logger.info(
                "Created Qdrant collection '%s' (dim=%d, distance=COSINE)",
                collection_name,
                TARGET_VECTOR_DIMENSION,
            )

            # Create payload indexes on metadata fields for fast retrieval filtering
            indexed_fields = ["doc_id", "workspace_id", "status", "version", "section"]
            for field in indexed_fields:
                self._client.create_payload_index(
                    collection_name=collection_name,
                    field_name=field,
                    field_schema=models.PayloadSchemaType.KEYWORD,
                )
                logger.debug("Created payload index on field '%s'", field)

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

        import uuid

        for chunk in chunks:
            if not chunk.embedding:
                raise ValueError(
                    f"Chunk '{chunk.chunk_id}' is missing embedding vector."
                )

            # Generate deterministic UUID from chunk_id string for Qdrant point ID
            point_uuid = str(uuid.uuid5(uuid.NAMESPACE_DNS, chunk.chunk_id))
            payload = chunk.metadata.model_dump(mode="json")
            payload["page_content"] = chunk.text

            points.append(
                models.PointStruct(
                    id=point_uuid,
                    vector=chunk.embedding,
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

    def get_collection_point_count(self, workspace_id: str) -> int:
        """Return total point count in the workspace collection."""
        collection_name = self.get_workspace_collection_name(workspace_id)
        info = self._client.get_collection(collection_name)
        count = info.points_count or 0
        logger.info(
            "Retrieved point count %d for collection '%s'",
            count,
            collection_name,
        )
        return count
