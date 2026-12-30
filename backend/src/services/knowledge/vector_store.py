"""Qdrant vector store adapter for tenant collection management and chunk indexing."""

import logging
import threading
import time
import uuid
from collections.abc import Callable
from functools import wraps
from typing import Any, Concatenate, Protocol

import httpx
from qdrant_client import QdrantClient, models
from qdrant_client.http.exceptions import ResponseHandlingException, UnexpectedResponse

from core.config import get_settings
from observability.langfuse_client import langfuse_observation, update_langfuse_observation
from services.knowledge.document_store import validate_workspace_id
from services.knowledge.embedder import TARGET_VECTOR_DIMENSION
from services.knowledge.schemas import ProcessedChunk, SparseVector

logger = logging.getLogger(__name__)

RETRY_DELAY_SECONDS = 0.5
DEFAULT_SCROLL_PAGE_SIZE = 256
SLOW_QDRANT_QUERY_MS = 1000.0


def normalize_doc_ids(doc_ids: list[str]) -> list[str]:
    """Trim whitespace, drop blank entries, and deduplicate doc_ids preserving order.

    Args:
        doc_ids: Raw document identifier filters.

    Returns:
        Deduplicated list of non-empty document identifiers.
    """
    seen: set[str] = set()
    normalized: list[str] = []
    for raw_id in doc_ids:
        cleaned = raw_id.strip()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            normalized.append(cleaned)
    return normalized


def _retry_transport_call[R](
    operation_name: str,
    call: Callable[[], R],
    *,
    target_label: str = "unknown",
) -> R:
    """Retry one Qdrant transport or timeout failure and emit latency, error, and span telemetry.

    Args:
        operation_name: Log label identifying the Qdrant operation.
        call: Zero-argument callable performing the request.
        target_label: Collection or target label used in retry and telemetry logs.

    Returns:
        Value returned by the first or retried successful call.

    Raises:
        ResponseHandlingException: If the retried request also fails at transport level.
        httpx.TimeoutException: If the retried request also times out.
        UnexpectedResponse: If Qdrant returns an unhandled HTTP error response.
    """
    start_time = time.perf_counter()
    attempts = 1
    span_meta: dict[str, Any] = {
        "operation": operation_name,
        "target": target_label,
    }

    with langfuse_observation(
        f"qdrant.{operation_name}",
        as_type="span",
        metadata=span_meta,
        record_exception_as_error=False,
        require_active_trace=True,
    ) as lf_obs:
        try:
            try:
                result = call()
            except (ResponseHandlingException, httpx.TimeoutException) as exc:
                logger.warning(
                    "Qdrant transport retry (op=%s, target=%s, attempt=1): %s",
                    operation_name,
                    target_label,
                    exc,
                )
                time.sleep(RETRY_DELAY_SECONDS)
                attempts = 2
                try:
                    result = call()
                except (ResponseHandlingException, httpx.TimeoutException) as retry_exc:
                    duration_ms = round((time.perf_counter() - start_time) * 1000.0, 2)
                    logger.error(
                        "Qdrant transport retry exhausted (op=%s, target=%s, attempt=2, duration_ms=%.2f): %s",
                        operation_name,
                        target_label,
                        duration_ms,
                        retry_exc,
                        exc_info=True,
                        extra={
                            "operation": operation_name,
                            "target": target_label,
                            "attempts": attempts,
                            "duration_ms": duration_ms,
                            "error_type": type(retry_exc).__name__,
                        },
                    )
                    update_langfuse_observation(
                        lf_obs,
                        level="ERROR",
                        status_message=f"{type(retry_exc).__name__}: {retry_exc}",
                        metadata={
                            **span_meta,
                            "attempts": attempts,
                            "duration_ms": duration_ms,
                            "error_type": type(retry_exc).__name__,
                        },
                    )
                    raise
        except UnexpectedResponse as exc:
            duration_ms = round((time.perf_counter() - start_time) * 1000.0, 2)
            if exc.status_code != 404:
                logger.error(
                    "Qdrant unexpected response (op=%s, target=%s, status=%s, duration_ms=%.2f): %s",
                    operation_name,
                    target_label,
                    exc.status_code,
                    duration_ms,
                    exc,
                    extra={
                        "operation": operation_name,
                        "target": target_label,
                        "status_code": exc.status_code,
                        "attempts": attempts,
                        "duration_ms": duration_ms,
                    },
                )
                update_langfuse_observation(
                    lf_obs,
                    level="ERROR",
                    status_message=f"HTTP {exc.status_code}",
                    metadata={
                        **span_meta,
                        "status_code": exc.status_code,
                        "attempts": attempts,
                        "duration_ms": duration_ms,
                    },
                )
            raise
        except (ResponseHandlingException, httpx.TimeoutException):
            raise
        except Exception as exc:
            duration_ms = round((time.perf_counter() - start_time) * 1000.0, 2)
            logger.error(
                "Qdrant operation error (op=%s, target=%s, attempts=%d, duration_ms=%.2f): %s",
                operation_name,
                target_label,
                attempts,
                duration_ms,
                exc,
                exc_info=True,
                extra={
                    "operation": operation_name,
                    "target": target_label,
                    "attempts": attempts,
                    "duration_ms": duration_ms,
                    "error_type": type(exc).__name__,
                },
            )
            update_langfuse_observation(
                lf_obs,
                level="ERROR",
                status_message=f"{type(exc).__name__}: {exc}",
                metadata={
                    **span_meta,
                    "attempts": attempts,
                    "duration_ms": duration_ms,
                    "error_type": type(exc).__name__,
                },
            )
            raise

        duration_ms = round((time.perf_counter() - start_time) * 1000.0, 2)
        output_payload: dict[str, Any] = {"status": "ok", "attempts": attempts}
        if isinstance(result, list):
            output_payload["result_count"] = len(result)
        update_langfuse_observation(
            lf_obs,
            output=output_payload,
            metadata={
                **span_meta,
                "attempts": attempts,
                "duration_ms": duration_ms,
            },
        )
        if duration_ms >= SLOW_QDRANT_QUERY_MS:
            logger.warning(
                "Slow Qdrant operation (op=%s, target=%s, duration_ms=%.2f, attempts=%d)",
                operation_name,
                target_label,
                duration_ms,
                attempts,
                extra={
                    "operation": operation_name,
                    "target": target_label,
                    "duration_ms": duration_ms,
                    "attempts": attempts,
                },
            )
        else:
            logger.debug(
                "Qdrant operation completed (op=%s, target=%s, duration_ms=%.2f, attempts=%d)",
                operation_name,
                target_label,
                duration_ms,
                attempts,
                extra={
                    "operation": operation_name,
                    "target": target_label,
                    "duration_ms": duration_ms,
                    "attempts": attempts,
                },
            )
        return result


class _NamedOperation[S, **P, R](Protocol):
    """Callable that exposes `__name__` alongside its workspace-scoped call signature.

    The retry decorator logs the wrapped operation name, and `Callable` does not
    guarantee a `__name__` attribute.
    """

    __name__: str

    def __call__(
        self,
        instance: S,
        /,
        workspace_id: str,
        *args: P.args,
        **kwargs: P.kwargs,
    ) -> R:
        """Invoke the wrapped operation for one workspace.

        Args:
            instance: Bound VectorStore instance.
            workspace_id: Tenant workspace identifier for the collection.
            *args: Positional arguments forwarded to the wrapped operation.
            **kwargs: Keyword arguments forwarded to the wrapped operation.

        Returns:
            Value returned by the wrapped operation.
        """
        ...


def _retry_transport[S, **P, R](
    operation: _NamedOperation[S, P, R],
) -> Callable[Concatenate[S, str, P], R]:
    """Retry one Qdrant transport or timeout failure after the pool drops the dead connection.

    Args:
        operation: Workspace-scoped VectorStore method to wrap.

    Returns:
        Wrapped method applying one transport retry.
    """

    @wraps(operation)
    def wrapper(self: S, workspace_id: str, *args: P.args, **kwargs: P.kwargs) -> R:
        """Invoke the wrapped operation through one transport retry.

        Args:
            self: VectorStore instance bound to the method.
            workspace_id: Tenant workspace identifier for the collection.
            *args: Positional arguments forwarded to the wrapped method.
            **kwargs: Keyword arguments forwarded to the wrapped method.

        Returns:
            Value returned by the wrapped method.
        """
        target_label = f"ws-{workspace_id}" if workspace_id else "unknown"
        return _retry_transport_call(
            operation.__name__,
            lambda: operation(self, workspace_id, *args, **kwargs),
            target_label=target_label,
        )

    return wrapper


class VectorStore:
    """Manages workspace-isolated Qdrant vector collections and chunk upserts."""

    DEFAULT_TIMEOUT: int = 30
    INGEST_TIMEOUT: int = 120

    def __init__(
        self,
        url: str | None = None,
        api_key: str | None = None,
        client: QdrantClient | None = None,
        timeout: int = DEFAULT_TIMEOUT,
    ) -> None:
        """Initialize the Qdrant adapter for a workspace-scoped endpoint.

        Args:
            url: Optional Qdrant URL; defaults to settings.
            api_key: Optional Qdrant API key; defaults to settings.
            client: Optional preconstructed Qdrant client.
            timeout: Client timeout in seconds.

        Raises:
            ValueError: If no client is supplied and URL or API key is missing.
        """
        settings = get_settings()
        self.url = url or settings.qdrant_url
        self.api_key = api_key or settings.qdrant_api_key
        self.timeout = timeout

        if client is not None:
            self._client = client
        else:
            if not self.url or not self.api_key:
                raise ValueError("Qdrant URL and API key must be provided.")
            self._client = QdrantClient(
                url=self.url,
                api_key=self.api_key,
                timeout=self.timeout,
            )

        self._indexed_collections: set[str] = set()
        self._index_cache_lock = threading.Lock()

    @property
    def client(self) -> QdrantClient:
        """Expose underlying Qdrant client instance.

        Returns:
            QdrantClient used by this adapter.
        """
        return self._client

    def close(self) -> None:
        """Close underlying Qdrant client session."""
        self._client.close()

    @staticmethod
    def get_workspace_collection_name(workspace_id: str) -> str:
        """Derive standard Qdrant collection name for a tenant workspace matching ws- prefix.

        Args:
            workspace_id: Tenant workspace identifier.

        Returns:
            Validated collection name in the form ws-{workspace_id}.
        """
        valid_id = validate_workspace_id(workspace_id)
        return f"ws-{valid_id}"

    @staticmethod
    def _active_points_filter(doc_ids: list[str] | None = None) -> models.Filter:
        """Return Qdrant filter excluding staged points while keeping legacy points without is_staging.

        Args:
            doc_ids: Optional non-empty list of document identifiers to restrict matches.

        Returns:
            Filter that rejects points whose is_staging flag is true and optionally restricts doc_id.
        """
        must_conditions: list[models.Condition] | None = None
        if doc_ids:
            match_condition: models.Match = (
                models.MatchValue(value=doc_ids[0]) if len(doc_ids) == 1 else models.MatchAny(any=doc_ids)
            )
            must_conditions = [
                models.FieldCondition(
                    key="doc_id",
                    match=match_condition,
                )
            ]
        return models.Filter(
            must=must_conditions,
            must_not=[
                models.FieldCondition(
                    key="is_staging",
                    match=models.MatchValue(value=True),
                )
            ],
        )

    @staticmethod
    def _deterministic_point_order(
        points: list[models.ScoredPoint],
    ) -> list[models.ScoredPoint]:
        """Break equal fusion scores by doc_id and chunk_index so RRF ties are stable.

        Args:
            points: Scored candidates from a Qdrant query.

        Returns:
            Candidates ordered by score descending, then doc_id and chunk_index.
        """
        return sorted(
            points,
            key=lambda point: (
                -float(point.score or 0.0),
                str((point.payload or {}).get("doc_id") or ""),
                int((point.payload or {}).get("chunk_index") or 0),
            ),
        )

    @_retry_transport
    def collection_exists(self, workspace_id: str) -> bool:
        """Check whether the workspace Qdrant collection exists.

        Args:
            workspace_id: Tenant workspace identifier.

        Returns:
            True if the workspace collection exists in Qdrant, otherwise False.
        """
        collection_name = self.get_workspace_collection_name(workspace_id)
        return bool(self._client.collection_exists(collection_name))

    @_retry_transport
    def delete_collection(self, workspace_id: str) -> bool:
        """Delete the workspace Qdrant collection if it exists and evict it from the index cache.

        Args:
            workspace_id: Tenant workspace identifier.

        Returns:
            True if the collection existed and was deleted, otherwise False.
        """
        collection_name = self.get_workspace_collection_name(workspace_id)
        if not self._client.collection_exists(collection_name):
            with self._index_cache_lock:
                self._indexed_collections.discard(collection_name)
            logger.debug("Qdrant collection '%s' does not exist; skipping deletion", collection_name)
            return False

        deleted = bool(self._client.delete_collection(collection_name=collection_name, timeout=self.timeout))
        with self._index_cache_lock:
            self._indexed_collections.discard(collection_name)
        logger.info("Deleted Qdrant collection '%s' (deleted=%s)", collection_name, deleted)
        return deleted

    @_retry_transport
    def ensure_collection_exists(self, workspace_id: str) -> str:
        """Ensure the collection exists with named dense (768d Cosine) and sparse vector configs.

        Args:
            workspace_id: Tenant workspace identifier.

        Returns:
            Qdrant collection name backing the workspace.
        """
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
                timeout=self.INGEST_TIMEOUT,
            )
            logger.info(
                "Created Qdrant collection '%s' (dense dim=%d Cosine, sparse BM25)",
                collection_name,
                TARGET_VECTOR_DIMENSION,
            )
            with self._index_cache_lock:
                self._indexed_collections.discard(collection_name)

        # Ensure payload indexes exist (cached per collection, self-healing after crash)
        with self._index_cache_lock:
            indexes_ready = collection_name in self._indexed_collections

        if not indexes_ready:
            payload_indexes: list[tuple[str, models.PayloadSchemaType]] = [
                ("doc_id", models.PayloadSchemaType.KEYWORD),
                ("content_sha256", models.PayloadSchemaType.KEYWORD),
                ("index_generation", models.PayloadSchemaType.KEYWORD),
                ("is_staging", models.PayloadSchemaType.BOOL),
                ("chunk_index", models.PayloadSchemaType.INTEGER),
            ]
            for field, schema_type in payload_indexes:
                self._client.create_payload_index(
                    collection_name=collection_name,
                    field_name=field,
                    field_schema=schema_type,
                    timeout=self.INGEST_TIMEOUT,
                )
                logger.debug(
                    "Ensured payload index on field '%s' (%s) in '%s'",
                    field,
                    schema_type,
                    collection_name,
                )
            with self._index_cache_lock:
                self._indexed_collections.add(collection_name)

        return collection_name

    def upsert_chunks(
        self,
        workspace_id: str,
        chunks: list[ProcessedChunk],
        batch_size: int = 50,
        *,
        staging: bool = False,
    ) -> int:
        """Upsert a list of embedded processed chunks into the workspace collection.

        Args:
            workspace_id: Tenant workspace ID.
            chunks: List of ProcessedChunk objects with non-None embeddings.
            batch_size: Number of points to upsert per request.
            staging: When True, writes points with is_staging=True so they stay hidden
                from active queries until activate_document_chunks is called.

        Returns:
            Number of points successfully upserted.

        Raises:
            ValueError: If a chunk lacks an embedding or has the wrong dimension.
        """
        if not chunks:
            return 0

        collection_name = self.ensure_collection_exists(workspace_id)
        points: list[models.PointStruct] = []

        for chunk in chunks:
            if not chunk.embedding:
                raise ValueError(f"Chunk '{chunk.chunk_id}' is missing embedding vector.")
            if len(chunk.embedding) != TARGET_VECTOR_DIMENSION:
                raise ValueError(
                    f"Chunk '{chunk.chunk_id}' embedding dimension {len(chunk.embedding)} != {TARGET_VECTOR_DIMENSION}"
                )

            point_uuid = str(uuid.uuid5(uuid.NAMESPACE_DNS, chunk.chunk_id))
            # Note: chunk's own metadata is not modified. Location breadcrumb is injected to
            # *ProcessedChunk*'s text field.
            payload = chunk.metadata.model_dump(mode="json")
            if staging:
                payload["is_staging"] = True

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

        # Batch upsert with per-batch transport retry; pipeline intermediate batches
        # with wait=False and flush durability on the final batch with wait=True.
        total_upserted = 0
        total_points = len(points)
        for i in range(0, total_points, batch_size):
            batch = points[i : i + batch_size]
            is_final_batch = (i + batch_size) >= total_points
            _retry_transport_call(
                "upsert_chunks",
                lambda current_batch=batch, should_wait=is_final_batch: self._client.upsert(
                    collection_name=collection_name,
                    points=current_batch,
                    wait=should_wait,
                    timeout=self.INGEST_TIMEOUT,
                ),
                target_label=collection_name,
            )
            total_upserted += len(batch)

        logger.debug(
            "Upserted %d points into Qdrant collection '%s'",
            total_upserted,
            collection_name,
        )
        return total_upserted

    @_retry_transport
    def delete_document_chunks(self, workspace_id: str, doc_id: str) -> None:
        """Delete all points associated with a specific doc_id in the workspace collection.

        Args:
            workspace_id: Tenant workspace identifier.
            doc_id: Document identifier whose points are purged.
        """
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
            timeout=self.INGEST_TIMEOUT,
        )
        logger.debug(
            "Purged existing vector points for doc_id '%s' in collection '%s'",
            doc_id,
            collection_name,
        )

    @_retry_transport
    def activate_document_chunks(
        self,
        workspace_id: str,
        doc_id: str,
        content_sha256: str,
        index_generation: str | None = None,
    ) -> None:
        """Flip staged points for a document version/generation to active (is_staging=False).

        Args:
            workspace_id: Tenant workspace identifier.
            doc_id: Document identifier whose staged points are activated.
            content_sha256: Content hash identifying the document version.
            index_generation: Optional index generation restricting the activation.
        """
        collection_name = self.get_workspace_collection_name(workspace_id)
        if not self._client.collection_exists(collection_name):
            return

        must_conditions: list[models.FieldCondition] = [
            models.FieldCondition(
                key="doc_id",
                match=models.MatchValue(value=doc_id),
            ),
            models.FieldCondition(
                key="content_sha256",
                match=models.MatchValue(value=content_sha256),
            ),
            models.FieldCondition(
                key="is_staging",
                match=models.MatchValue(value=True),
            ),
        ]
        if index_generation is not None:
            must_conditions.append(
                models.FieldCondition(
                    key="index_generation",
                    match=models.MatchValue(value=index_generation),
                )
            )

        self._client.set_payload(
            collection_name=collection_name,
            payload={"is_staging": False},
            points=models.FilterSelector(filter=models.Filter(must=must_conditions)),
            wait=True,
            timeout=self.INGEST_TIMEOUT,
        )
        logger.info(
            "Activated staged vector points for doc_id '%s' (content_sha256=%s, index_generation=%s) in '%s'",
            doc_id,
            content_sha256,
            index_generation,
            collection_name,
        )

    @_retry_transport
    def delete_stale_chunks(
        self,
        workspace_id: str,
        doc_id: str,
        current_sha256: str,
        current_generation: str | None = None,
    ) -> None:
        """Delete outdated, superseded-generation, and stranded staging points for doc_id.

        Args:
            workspace_id: Tenant workspace identifier.
            doc_id: Document identifier whose stale points are purged.
            current_sha256: Content hash of the version that must be kept.
            current_generation: Optional index generation that must be kept.
        """
        collection_name = self.get_workspace_collection_name(workspace_id)
        if not self._client.collection_exists(collection_name):
            return

        keep_must: list[models.FieldCondition] = [
            models.FieldCondition(
                key="content_sha256",
                match=models.MatchValue(value=current_sha256),
            )
        ]
        if current_generation is not None:
            keep_must.append(
                models.FieldCondition(
                    key="index_generation",
                    match=models.MatchValue(value=current_generation),
                )
            )

        keep_filter = models.Filter(
            must=keep_must,
            must_not=[
                models.FieldCondition(
                    key="is_staging",
                    match=models.MatchValue(value=True),
                )
            ],
        )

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
                    must_not=[keep_filter],
                )
            ),
            wait=True,
            timeout=self.INGEST_TIMEOUT,
        )
        logger.debug(
            "Purged stale vector points for doc_id '%s' (keep content_sha256=%s, index_generation=%s) in '%s'",
            doc_id,
            current_sha256,
            current_generation,
            collection_name,
        )

    @_retry_transport
    def get_collection_point_count(self, workspace_id: str) -> int:
        """Return total point count in the workspace collection.

        Args:
            workspace_id: Tenant workspace identifier.

        Returns:
            Total point count reported by Qdrant, or 0 when absent.
        """
        collection_name = self.get_workspace_collection_name(workspace_id)
        info = self._client.get_collection(collection_name)
        count = info.points_count if info.points_count is not None else 0
        logger.debug(
            "Retrieved point count %d for collection '%s'",
            count,
            collection_name,
        )
        return count

    @_retry_transport
    def count_points(
        self,
        workspace_id: str,
        doc_id: str | None = None,
        content_sha256: str | None = None,
        index_generation: str | None = None,
        *,
        include_staging: bool = False,
    ) -> int:
        """Count exact points matching optional doc_id, content_sha256, and index_generation filters.

        By default excludes staged points (is_staging=True) so completeness checks count
        only active indexed points (including legacy points lacking is_staging).

        Args:
            workspace_id: Tenant workspace identifier.
            doc_id: Optional document identifier filter.
            content_sha256: Optional content hash filter.
            index_generation: Optional index generation filter.
            include_staging: Whether staged points are included in the count.

        Returns:
            Exact number of matching points, or 0 when the collection is missing.

        Raises:
            UnexpectedResponse: If Qdrant returns an unhandled non-404 response.
            ValueError: If an unhandled ValueError occurs during counting.
        """
        valid_id = validate_workspace_id(workspace_id)
        collection_name = self.get_workspace_collection_name(valid_id)

        must_conditions: list[models.FieldCondition] = []
        if doc_id is not None:
            must_conditions.append(
                models.FieldCondition(
                    key="doc_id",
                    match=models.MatchValue(value=doc_id),
                )
            )
        if content_sha256 is not None:
            must_conditions.append(
                models.FieldCondition(
                    key="content_sha256",
                    match=models.MatchValue(value=content_sha256),
                )
            )
        if index_generation is not None:
            cleaned_gen = index_generation.strip()
            if not cleaned_gen:
                return 0
            must_conditions.append(
                models.FieldCondition(
                    key="index_generation",
                    match=models.MatchValue(value=cleaned_gen),
                )
            )

        must_not_conditions: list[models.FieldCondition] = []
        if not include_staging:
            must_not_conditions.append(
                models.FieldCondition(
                    key="is_staging",
                    match=models.MatchValue(value=True),
                )
            )

        count_filter = (
            models.Filter(
                must=must_conditions or None,
                must_not=must_not_conditions or None,
            )
            if (must_conditions or must_not_conditions)
            else None
        )

        try:
            res = self._client.count(
                collection_name=collection_name,
                count_filter=count_filter,
                exact=True,
            )
            return res.count
        except UnexpectedResponse as exc:
            if exc.status_code == 404:
                return 0
            raise
        except ValueError as exc:
            if "not found" in str(exc).lower():
                return 0
            raise

    def dense_query(
        self,
        workspace_id: str,
        dense_vector: list[float],
        limit: int = 50,
        doc_ids: list[str] | None = None,
        with_vectors: bool | list[str] = False,
    ) -> list[models.ScoredPoint]:
        """Perform dense vector search against the workspace collection.

        Args:
            workspace_id: Tenant workspace ID.
            dense_vector: Dense query vector coordinates (768d).
            limit: Number of nearest neighbor candidates to return.
            doc_ids: Optional document identifier filter. Empty list returns [].
            with_vectors: Whether to return stored vectors (bool or list of named vectors).
                Defaults to False because Qdrant returns Cosine similarity in point.score.

        Returns:
            List of ScoredPoint candidates ordered by cosine similarity descending.

        Raises:
            ValueError: If limit is not an integer >= 1 or the dense vector dimension is invalid.
        """
        return self._dense_query(
            workspace_id,
            dense_vector,
            limit,
            doc_ids=doc_ids,
            with_vectors=with_vectors,
        )

    @_retry_transport
    def _dense_query(
        self,
        workspace_id: str,
        dense_vector: list[float],
        limit: int = 50,
        doc_ids: list[str] | None = None,
        with_vectors: bool | list[str] = False,
    ) -> list[models.ScoredPoint]:
        """Run dense vector search through the transport retry seam."""
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
            raise ValueError(f"limit must be an integer >= 1, got {limit!r}")
        if not dense_vector or len(dense_vector) != TARGET_VECTOR_DIMENSION:
            got_dim = len(dense_vector) if dense_vector else 0
            raise ValueError(f"dense_vector dimension must be {TARGET_VECTOR_DIMENSION}, got {got_dim}")

        valid_id = validate_workspace_id(workspace_id)
        normalized_doc_ids = normalize_doc_ids(doc_ids) if doc_ids is not None else None
        if normalized_doc_ids is not None and not normalized_doc_ids:
            return []
        collection_name = self.get_workspace_collection_name(valid_id)

        try:
            response = self._client.query_points(
                collection_name=collection_name,
                query=dense_vector,
                using="dense",
                query_filter=self._active_points_filter(normalized_doc_ids),
                limit=limit,
                with_payload=True,
                with_vectors=with_vectors,
            )
            return self._deterministic_point_order(list(response.points))
        except UnexpectedResponse as exc:
            if exc.status_code == 404:
                return []
            raise
        except ValueError as exc:
            if "not found" in str(exc).lower():
                return []
            raise

    def sparse_query(
        self,
        workspace_id: str,
        sparse_vector: SparseVector,
        limit: int = 50,
        doc_ids: list[str] | None = None,
        with_vectors: bool | list[str] = False,
    ) -> list[models.ScoredPoint]:
        """Perform sparse BM25 search against the workspace collection.

        Args:
            workspace_id: Tenant workspace ID.
            sparse_vector: Sparse query vector with indices and weights.
            limit: Number of top BM25 candidates to return.
            doc_ids: Optional document identifier filter. Empty list returns [].
            with_vectors: Whether to return stored vectors (bool or list of named vectors).
                Defaults to False; callers performing dense cosine gating pass ["dense"].

        Returns:
            List of ScoredPoint candidates ordered by BM25 score descending.

        Raises:
            ValueError: If limit is not an integer >= 1 or the workspace ID is invalid.
            TypeError: If sparse_vector is not a SparseVector instance.
        """
        return self._sparse_query(
            workspace_id,
            sparse_vector,
            limit,
            doc_ids=doc_ids,
            with_vectors=with_vectors,
        )

    @_retry_transport
    def _sparse_query(
        self,
        workspace_id: str,
        sparse_vector: SparseVector,
        limit: int = 50,
        doc_ids: list[str] | None = None,
        with_vectors: bool | list[str] = False,
    ) -> list[models.ScoredPoint]:
        """Run sparse BM25 search through the transport retry seam."""
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
            raise ValueError(f"limit must be an integer >= 1, got {limit!r}")
        if not isinstance(sparse_vector, SparseVector):
            raise TypeError("sparse_vector must be a SparseVector instance.")

        valid_id = validate_workspace_id(workspace_id)
        normalized_doc_ids = normalize_doc_ids(doc_ids) if doc_ids is not None else None
        if normalized_doc_ids is not None and not normalized_doc_ids:
            return []
        collection_name = self.get_workspace_collection_name(valid_id)

        sparse_query_obj = models.SparseVector(
            indices=sparse_vector.indices,
            values=sparse_vector.values,
        )

        try:
            response = self._client.query_points(
                collection_name=collection_name,
                query=sparse_query_obj,
                using="sparse",
                query_filter=self._active_points_filter(normalized_doc_ids),
                limit=limit,
                with_payload=True,
                with_vectors=with_vectors,
            )
            return self._deterministic_point_order(list(response.points))
        except UnexpectedResponse as exc:
            if exc.status_code == 404:
                return []
            raise
        except ValueError as exc:
            if "not found" in str(exc).lower():
                return []
            raise

    def hybrid_query(
        self,
        workspace_id: str,
        dense_vector: list[float],
        sparse_vector: SparseVector,
        prefetch_limit: int = 50,
        doc_ids: list[str] | None = None,
        with_vectors: bool | list[str] | None = None,
    ) -> list[models.ScoredPoint]:
        """Perform hybrid search using dense and sparse prefetch merged with RRF fusion.

        Args:
            workspace_id: Tenant workspace ID.
            dense_vector: Dense query vector coordinates.
            sparse_vector: Sparse query vector with indices and values.
            prefetch_limit: Number of candidates to prefetch per branch and overall.
            doc_ids: Optional document identifier filter. Empty list returns [].
            with_vectors: Whether to return stored vectors (bool or list of named vectors).
                Defaults to ["dense"] when omitted or None.

        Returns:
            List of fused models.ScoredPoint candidates, or empty list if collection is missing.

        Raises:
            ValueError: If workspace_id is invalid, prefetch_limit < 1, dense_vector dimension is invalid,
                or an unhandled ValueError occurs during search.
            TypeError: If sparse_vector is not a SparseVector instance.
            UnexpectedResponse: If Qdrant returns an unhandled non-404 HTTP response.
        """
        return self._hybrid_query(
            workspace_id,
            dense_vector,
            sparse_vector,
            prefetch_limit,
            doc_ids=doc_ids,
            with_vectors=with_vectors,
        )

    @_retry_transport
    def _hybrid_query(
        self,
        workspace_id: str,
        dense_vector: list[float],
        sparse_vector: SparseVector,
        prefetch_limit: int = 50,
        doc_ids: list[str] | None = None,
        with_vectors: bool | list[str] | None = None,
    ) -> list[models.ScoredPoint]:
        """Run hybrid RRF fusion search through the transport retry seam."""
        if isinstance(prefetch_limit, bool) or not isinstance(prefetch_limit, int) or prefetch_limit < 1:
            raise ValueError(f"prefetch_limit must be an integer >= 1, got {prefetch_limit!r}")
        if not dense_vector or len(dense_vector) != TARGET_VECTOR_DIMENSION:
            got_dim = len(dense_vector) if dense_vector else 0
            raise ValueError(f"dense_vector dimension must be {TARGET_VECTOR_DIMENSION}, got {got_dim}")
        if not isinstance(sparse_vector, SparseVector):
            raise TypeError("sparse_vector must be a SparseVector instance.")

        valid_id = validate_workspace_id(workspace_id)
        normalized_doc_ids = normalize_doc_ids(doc_ids) if doc_ids is not None else None
        if normalized_doc_ids is not None and not normalized_doc_ids:
            return []
        collection_name = self.get_workspace_collection_name(valid_id)

        sparse_query_obj = models.SparseVector(
            indices=sparse_vector.indices,
            values=sparse_vector.values,
        )

        effective_with_vectors: bool | list[str] = ["dense"] if with_vectors is None else with_vectors
        active_filter = self._active_points_filter(normalized_doc_ids)
        try:
            response = self._client.query_points(
                collection_name=collection_name,
                prefetch=[
                    models.Prefetch(
                        query=dense_vector,
                        using="dense",
                        filter=active_filter,
                        limit=prefetch_limit,
                    ),
                    models.Prefetch(
                        query=sparse_query_obj,
                        using="sparse",
                        filter=active_filter,
                        limit=prefetch_limit,
                    ),
                ],
                query=models.FusionQuery(fusion=models.Fusion.RRF),
                query_filter=active_filter,
                limit=prefetch_limit,
                with_payload=True,
                with_vectors=effective_with_vectors,
            )
            return self._deterministic_point_order(list(response.points))
        except UnexpectedResponse as exc:
            if exc.status_code == 404:
                logger.debug(
                    "Collection '%s' does not exist for workspace '%s' (HTTP 404), returning empty candidate list",
                    collection_name,
                    valid_id,
                )
                return []
            raise
        except ValueError as exc:
            if "not found" in str(exc).lower():
                logger.debug(
                    "Collection '%s' not found for workspace '%s', returning empty candidate list",
                    collection_name,
                    valid_id,
                )
                return []
            raise

    def scroll_document_chunks(
        self,
        workspace_id: str,
        doc_id: str,
        page_size: int = DEFAULT_SCROLL_PAGE_SIZE,
        *,
        start_chunk: int | None = None,
        end_chunk: int | None = None,
        content_sha256: str | None = None,
        index_generation: str | None = None,
        with_payload: bool | list[str] = True,
    ) -> list[models.Record]:
        """Fetch active vector records belonging to one document in the workspace collection.

        Args:
            workspace_id: Tenant workspace identifier.
            doc_id: Document identifier to fetch.
            page_size: Number of points requested per Qdrant scroll page (>= 1).
            start_chunk: Optional inclusive lower bound on chunk_index (>= 0).
            end_chunk: Optional exclusive upper bound on chunk_index.
            content_sha256: Optional content hash filter to restrict to one version.
            index_generation: Optional index generation filter to restrict to one run.
            with_payload: True for full payloads, False for none, or a list of payload field names.

        Returns:
            List of active models.Record objects (excludes staged points), or [] if absent.

        Raises:
            ValueError: If workspace_id is invalid, page_size < 1, or chunk bounds are invalid.
            UnexpectedResponse: If Qdrant returns an unhandled non-404 HTTP response.
        """
        return self._scroll_document_chunks(
            workspace_id,
            doc_id,
            page_size=page_size,
            start_chunk=start_chunk,
            end_chunk=end_chunk,
            content_sha256=content_sha256,
            index_generation=index_generation,
            with_payload=with_payload,
        )

    @_retry_transport
    def _scroll_document_chunks(
        self,
        workspace_id: str,
        doc_id: str,
        page_size: int = DEFAULT_SCROLL_PAGE_SIZE,
        *,
        start_chunk: int | None = None,
        end_chunk: int | None = None,
        content_sha256: str | None = None,
        index_generation: str | None = None,
        with_payload: bool | list[str] = True,
    ) -> list[models.Record]:
        """Run paginated document scroll through the transport retry seam."""
        if isinstance(page_size, bool) or not isinstance(page_size, int) or page_size < 1:
            raise ValueError(f"page_size must be an integer >= 1, got {page_size!r}")
        if start_chunk is not None and (
            isinstance(start_chunk, bool) or not isinstance(start_chunk, int) or start_chunk < 0
        ):
            raise ValueError(f"start_chunk must be a non-negative integer, got {start_chunk!r}")
        if end_chunk is not None and (isinstance(end_chunk, bool) or not isinstance(end_chunk, int)):
            raise ValueError(f"end_chunk must be an integer, got {end_chunk!r}")

        valid_id = validate_workspace_id(workspace_id)
        cleaned_doc_id = doc_id.strip()
        if not cleaned_doc_id:
            return []
        if end_chunk is not None and (end_chunk <= 0 or (start_chunk is not None and end_chunk <= start_chunk)):
            return []
        if content_sha256 is not None and not content_sha256.strip():
            return []
        if index_generation is not None and not index_generation.strip():
            return []

        collection_name = self.get_workspace_collection_name(valid_id)
        base_filter = self._active_points_filter([cleaned_doc_id])
        must_conditions: list[models.Condition] = (
            list(base_filter.must)
            if isinstance(base_filter.must, list)
            else ([base_filter.must] if base_filter.must is not None else [])
        )
        if content_sha256 is not None:
            must_conditions.append(
                models.FieldCondition(
                    key="content_sha256",
                    match=models.MatchValue(value=content_sha256.strip()),
                )
            )
        if index_generation is not None:
            must_conditions.append(
                models.FieldCondition(
                    key="index_generation",
                    match=models.MatchValue(value=index_generation.strip()),
                )
            )
        if start_chunk is not None or end_chunk is not None:
            must_conditions.append(
                models.FieldCondition(
                    key="chunk_index",
                    range=models.Range(gte=start_chunk, lt=end_chunk),
                )
            )
        scroll_filter = models.Filter(
            must=must_conditions,
            must_not=base_filter.must_not,
        )
        records: list[models.Record] = []
        offset: Any = None

        try:
            while True:
                batch, next_offset = self._client.scroll(
                    collection_name=collection_name,
                    scroll_filter=scroll_filter,
                    limit=page_size,
                    offset=offset,
                    with_payload=with_payload,
                    with_vectors=False,
                )
                records.extend(batch)
                if next_offset is None or not batch:
                    break
                offset = next_offset
            return records
        except UnexpectedResponse as exc:
            if exc.status_code == 404:
                return []
            raise
        except ValueError as exc:
            if "not found" in str(exc).lower():
                return []
            raise
