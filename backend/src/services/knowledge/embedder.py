"""Embedding client for OpenAI-compatible embedding services and FastEmbed BM25."""

import logging
from typing import Any

from langchain_openai import OpenAIEmbeddings

from core.config import get_settings
from services.knowledge.schemas import SparseVector

logger = logging.getLogger(__name__)

TARGET_VECTOR_DIMENSION = 768


class KnowledgeEmbedder:
    """Generates dense vector embeddings and BM25 sparse vectors."""

    def __init__(
        self,
        endpoint_url: str | None = None,
        model_name: str | None = None,
        api_key: str | None = None,
        batch_size: int = 32,
        sparse_model: Any | None = None,
    ) -> None:
        settings = get_settings()
        self.endpoint_url = (endpoint_url or settings.embedding_endpoint).strip()
        self.model_name = (model_name or settings.embedding_model).strip()
        self.api_key = (api_key or settings.openai_api_key or "none").strip()
        self.batch_size = batch_size

        if not self.endpoint_url:
            raise ValueError("Embedding endpoint URL is required and cannot be empty.")
        if not self.model_name:
            raise ValueError("Embedding model name is required and cannot be empty.")

        self._client = OpenAIEmbeddings(
            base_url=self.endpoint_url,
            api_key=self.api_key,
            model=self.model_name,
            check_embedding_ctx_length=False,
        )

        if sparse_model is not None:
            self._sparse_client = sparse_model
        else:
            from fastembed import SparseTextEmbedding

            self._sparse_client = SparseTextEmbedding("Qdrant/bm25")

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        """Generate embeddings for a list of document chunk texts in batches.

        Args:
            texts: List of chunk text strings.

        Returns:
            List of embedding coordinate vectors (each length 768).
        """
        if not texts:
            return []

        all_embeddings: list[list[float]] = []
        for i in range(0, len(texts), self.batch_size):
            batch = texts[i : i + self.batch_size]
            batch_vectors = self._client.embed_documents(batch)
            for vec in batch_vectors:
                if len(vec) != TARGET_VECTOR_DIMENSION:
                    logger.error(
                        "Embedding dimension mismatch: expected %d, got %d",
                        TARGET_VECTOR_DIMENSION,
                        len(vec),
                    )
                    raise ValueError(
                        f"Embedding dimension mismatch: expected {TARGET_VECTOR_DIMENSION}, got {len(vec)}"
                    )
            all_embeddings.extend(batch_vectors)

        return all_embeddings

    def embed_sparse_texts(self, texts: list[str]) -> list[SparseVector]:
        """Generate sparse BM25 vectors for chunk texts in batches.

        Args:
            texts: List of chunk text strings.

        Returns:
            List of SparseVector objects with indices and values.
        """
        if not texts:
            return []

        results = list(self._sparse_client.embed(texts))
        sparse_vectors: list[SparseVector] = []
        for item in results:
            indices = (
                item.indices.tolist()
                if hasattr(item.indices, "tolist")
                else list(item.indices)
            )
            values = (
                item.values.tolist()
                if hasattr(item.values, "tolist")
                else list(item.values)
            )
            sparse_vectors.append(SparseVector(indices=indices, values=values))
        return sparse_vectors

    def embed_query(self, query: str) -> list[float]:
        """Generate embedding for a single user query."""
        return self._client.embed_query(query)

    def embed_sparse_query(self, query: str) -> SparseVector:
        """BM25 vector for a search query (query side of BM25: no term-frequency weighting)."""
        if hasattr(self._sparse_client, "query_embed"):
            item = next(iter(self._sparse_client.query_embed(query)))
        else:
            item = next(iter(self._sparse_client.embed([query])))
        indices = item.indices.tolist() if hasattr(item.indices, "tolist") else list(item.indices)
        values = item.values.tolist() if hasattr(item.values, "tolist") else list(item.values)
        return SparseVector(indices=indices, values=values)
