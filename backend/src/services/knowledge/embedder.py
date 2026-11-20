"""Embedding client for OpenAI-compatible embedding services and FastEmbed BM25."""

# Default task instruction prompt templates (aligned with embeddinggemma-2-text-270m in config.py).
# When environment variables are not defined, Settings imposes the following default values:
# - EMBEDDING_USE_TASK_PROMPTING: True
# - EMBEDDING_TASK_INDEXING_PROMPT: "title: {title} | text: {content}"
# - EMBEDDING_TASK_SEARCH_PROMPT: "task: search result | query: {query}"
# - EMBEDDING_TASK_QA_PROMPT: "task: question answering | query: {query}"
# - EMBEDDING_TASK_FACTCHECKING_PROMPT: "task: fact checking | query: {query}"
# - EMBEDDING_TASK_CLASSIFICATION_PROMPT: "task: classification | query: {query}"
# - EMBEDDING_TASK_CLUSTERING_PROMPT: "task: clustering | query: {query}"
# - EMBEDDING_TASK_SIMILARITY_PROMPT: "task: sentence similarity | query: {query}"

import logging
import re
import threading
import unicodedata
from contextlib import contextmanager
from typing import Any, TYPE_CHECKING

import httpx
from langchain_openai import OpenAIEmbeddings

from core.config import get_settings
from utils.text import fold
from services.knowledge.schemas import SparseVector

if TYPE_CHECKING:
    from fastembed import SparseEmbedding
    from collections.abc import Generator, Iterable, Sequence

logger = logging.getLogger(__name__)

TARGET_VECTOR_DIMENSION = 768

_CANDIDATE_SPAN = re.compile(r"[^\W_]+(?:[-/._][^\W_]+)*")
_INTERNAL_SEPARATORS = re.compile(r"[-/._]")


class EmbeddingSlotGate:
    """Manages concurrent embedding slots (capacity E) with query preemption.

    High-priority query embeddings preempt waiting low-priority document ingestion batches.
    Ingestion batches acquire and release slots per HTTP batch (batch_size=32).
    """

    def __init__(self, capacity: int = 5) -> None:
        """Initializes the EmbeddingSlotGate with maximum concurrent slots.

        Args:
            capacity: Maximum concurrent dense embedding calls allowed (E >= 1).

        Raises:
            ValueError: If capacity is less than 1.
        """
        if capacity < 1:
            raise ValueError(f"Capacity must be >= 1, got {capacity}")
        self.capacity = capacity
        self.active: int = 0
        self.query_waiters: int = 0
        self._lock = threading.Lock()
        self._condition = threading.Condition(self._lock)

    def acquire_query(self) -> None:
        """Acquire a high-priority slot for a query embedding.

        Blocks if active slots equal capacity until a slot becomes free.
        Preempts any waiting batch tasks.
        """
        with self._lock:
            self.query_waiters += 1
            try:
                while self.active >= self.capacity:
                    self._condition.wait()
                self.active += 1
            finally:
                self.query_waiters -= 1
                # If slots remain available and no more queries are waiting, notify batch waiters
                if self.active < self.capacity and self.query_waiters == 0:
                    self._condition.notify_all()

    def release_query(self) -> None:
        """Release a high-priority query slot and notify waiting threads."""
        with self._lock:
            self.active -= 1
            self._condition.notify_all()

    def acquire_batch(self) -> None:
        """Acquire a low-priority slot for an ingestion batch.

        Waits until active < capacity AND query_waiters == 0.
        """
        with self._lock:
            while self.active >= self.capacity or self.query_waiters > 0:
                self._condition.wait()
            self.active += 1

    def release_batch(self) -> None:
        """Release a low-priority ingestion batch slot and notify waiting threads."""
        with self._lock:
            self.active -= 1
            self._condition.notify_all()

    @contextmanager
    def query_slot(self) -> "Generator[None, None, None]":
        """Context manager for acquiring and releasing a query slot.

        Yields:
            None once the slot is acquired.
        """
        self.acquire_query()
        try:
            yield
        finally:
            self.release_query()

    @contextmanager
    def batch_slot(self) -> "Generator[None, None, None]":
        """Context manager for acquiring and releasing a batch slot.

        Yields:
            None once the slot is acquired.
        """
        self.acquire_batch()
        try:
            yield
        finally:
            self.release_batch()


def prepare_sparse_text(text: str) -> str:
    """Prepares text for sparse BM25 indexing and querying.

    Rules:
    1. Unicode NFC normalization and lowercasing.
    2. Extract candidate token spans matching [^\\W_]+(?:[-/._][^\\W_]+)* (outer punctuation stripped),
       and replace '_' with spaces in the base text so 'SP_001' yields sub-tokens 'sp' and '001'.
    3. Every original sub-token is kept.
    4. For every candidate span:
       - If it contains Vietnamese diacritics, append the accent-folded form (diacritics removed; 'đ' -> 'd').
       - If it contains internal '-', '/', '.', or '_' between alphanumeric characters, append the compacted form.
       - If it contains both Vietnamese diacritics and internal separators, append the combined accent-folded and compacted form.

    Args:
        text: Raw text string to prepare for BM25 encoding.

    Returns:
        Processed string with sub-tokens, folded terms, and compacted identifier forms.
    """
    if not text:
        return text

    # 1. Unicode NFC normalization and lowercasing
    text_nfc = unicodedata.normalize("NFC", text).lower()

    # 2. Extract candidate spans before replacing '_' in base text
    candidate_spans = _CANDIDATE_SPAN.findall(text_nfc)

    # Base text with '_' replaced by spaces so sub-tokens are split
    base_text = text_nfc.replace("_", " ")

    # 4. Generate additions for candidate spans
    additions: list[str] = []
    seen_additions: set[str] = set()

    for span in candidate_spans:
        folded_span = fold(span)
        has_diacritics = folded_span != span
        has_separators = bool(_INTERNAL_SEPARATORS.search(span))

        if has_diacritics:
            folded_form = folded_span.replace("_", " ")
            if folded_form not in seen_additions and folded_form != span:
                seen_additions.add(folded_form)
                additions.append(folded_form)

        if has_separators:
            compacted_form = _INTERNAL_SEPARATORS.sub("", span)
            if compacted_form not in seen_additions and compacted_form != span:
                seen_additions.add(compacted_form)
                additions.append(compacted_form)

        if has_diacritics and has_separators:
            combined_form = fold(_INTERNAL_SEPARATORS.sub("", span))
            if (
                combined_form not in seen_additions
                and combined_form != span
                and combined_form != compacted_form
            ):
                seen_additions.add(combined_form)
                additions.append(combined_form)

    if not additions:
        return base_text

    return f"{base_text} {' '.join(additions)}"


class KnowledgeEmbedder:
    """Generates dense vector embeddings and BM25 sparse vectors."""

    def __init__(
        self,
        endpoint_url: str | None = None,
        model_name: str | None = None,
        api_key: str | None = None,
        batch_size: int = 32,
        sparse_model: Any | None = None,
        slot_gate: EmbeddingSlotGate | None = None,
        embedding_limit: int = 5,
        use_task_prompting: bool | None = None,
        indexing_prompt: str | None = None,
        task_prompts: dict[str, str | None] | None = None,
    ) -> None:
        settings = get_settings()
        self.endpoint_url = (endpoint_url or settings.embedding_endpoint).strip()
        self.model_name = (model_name or settings.embedding_model).strip()
        self.api_key = (api_key or settings.openai_api_key or "none").strip()
        self.batch_size = batch_size
        self.slot_gate = slot_gate or EmbeddingSlotGate(capacity=embedding_limit)

        self.use_task_prompting: bool = (
            settings.embedding_use_task_prompting
            if use_task_prompting is None
            else use_task_prompting
        )
        self.indexing_prompt: str = (
            indexing_prompt
            if indexing_prompt is not None
            else settings.embedding_task_indexing_prompt
        )
        if task_prompts is not None:
            self.task_prompts = task_prompts
        else:
            self.task_prompts = {
                "search": settings.embedding_task_search_prompt,
                "qa": settings.embedding_task_qa_prompt,
                "factchecking": settings.embedding_task_factchecking_prompt,
                "classification": settings.embedding_task_classification_prompt,
                "clustering": settings.embedding_task_clustering_prompt,
                "similarity": settings.embedding_task_similarity_prompt,
            }

        if not self.endpoint_url:
            raise ValueError("Embedding endpoint URL is required and cannot be empty.")
        if not self.model_name:
            raise ValueError("Embedding model name is required and cannot be empty.")

        timeout = settings.embedding_timeout_seconds
        http_client = httpx.Client(
            transport=httpx.HTTPTransport(
                retries=settings.embedding_max_retries, verify=False
            ),
            timeout=httpx.Timeout(timeout=timeout, connect=timeout),
        )
        self._client = OpenAIEmbeddings(
            base_url=self.endpoint_url,
            api_key=self.api_key,
            model=self.model_name,
            http_client=http_client,
            check_embedding_ctx_length=False,
            max_retries=settings.embedding_max_retries,
        )

        if sparse_model is not None:
            self._sparse_client = sparse_model
        else:
            from fastembed import SparseTextEmbedding

            self._sparse_client = SparseTextEmbedding(
                "Qdrant/bm25", disable_stemmer=True
            )

    def _format_indexing_texts(
        self,
        texts: list[str],
        titles: "Sequence[str | None] | None" = None,
    ) -> list[str]:
        """Format document chunk texts with indexing prompt template if enabled.

        Guarantees that the returned list has the exact same length as texts.

        Args:
            texts: List of chunk content strings.
            titles: Optional parallel list of document titles. If omitted or shorter,
                missing titles fall back to 'none'.

        Returns:
            List of formatted text strings, guaranteed len(result) == len(texts).
        """
        if not texts:
            return []

        if not self.use_task_prompting or not self.indexing_prompt:
            return list(texts)

        tmpl = self.indexing_prompt

        # Fast path 1: Template does not use {title} or titles is None or empty
        if (not titles) or ("{title}" not in tmpl):
            try:
                return [tmpl.format(title="none", content=t) for t in texts]
            except Exception:
                return list(texts)

        # General path: {title} placeholder exists and titles list was provided
        # Assumption: titles are validated and processed before entering embedder.
        raw_titles = [t if t else "none" for t in titles]
        raw_titles.extend(["none"] * (len(texts) - len(titles)))
        try:
            formatted = [
                tmpl.format(title=title, content=text)
                for title, text in zip(raw_titles, texts)
            ]
        except Exception:
            return texts

        assert len(formatted) == len(
            texts
        ), "Formatted texts count must match input texts"
        return formatted

    def _format_query_text(self, query: str, task: str = "search") -> str:
        """Format query text with task instruction prompt template if enabled.

        Args:
            query: Raw user query text.
            task: Task type identifier ('search', 'qa', 'factchecking', etc.).

        Returns:
            Formatted query string prepended with task template or raw query.

        Raises:
            ValueError: If task is not supported or template formatting fails.
        """
        if not self.use_task_prompting:
            return query
        template = self.task_prompts.get(task)
        if not template:
            raise ValueError(f"No prompt template defined for task '{task}'")
        try:
            return template.format(query=query)
        except Exception:
            return query

    def embed_texts(
        self,
        texts: list[str],
        titles: "Sequence[str | None] | None" = None,
    ) -> list[list[float]]:
        """Generate embeddings for a list of document chunk texts in batches.

        Args:
            texts: List of chunk text strings.
            titles: Optional parallel list of document titles for task prompt interpolation.

        Returns:
            List of embedding coordinate vectors (each length 768).
        """
        if not texts:
            return []

        formatted_texts = self._format_indexing_texts(texts, titles=titles)

        all_embeddings: list[list[float]] = []
        for i in range(0, len(formatted_texts), self.batch_size):
            batch = formatted_texts[i : i + self.batch_size]
            with self.slot_gate.batch_slot():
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

    @staticmethod
    def _to_sparse_vector(item: Any) -> "SparseVector":
        """Convert FastEmbed sparse embedding result item to a SparseVector.

        Args:
            item: FastEmbed sparse result object with indices and values.

        Returns:
            SparseVector with integer indices and float values.
        """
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
        return SparseVector(
            indices=[int(idx) for idx in indices],
            values=[float(val) for val in values],
        )

    def embed_sparse_texts(self, texts: "Sequence[str]") -> "list[SparseVector]":
        """Generate sparse BM25 vectors for chunk texts in batches.

        Args:
            texts: List of chunk text strings.

        Returns:
            List of SparseVector objects with indices and values.
        """
        if not texts:
            return []

        prepared_texts = [prepare_sparse_text(t) for t in texts]
        return [
            self._to_sparse_vector(item)
            for item in list(self._sparse_client.embed(prepared_texts))
        ]

    def embed_sparse_query(self, query: str) -> "SparseVector":
        """Generate sparse BM25 vector for a single query string.

        Args:
            query: User query text string.

        Returns:
            SparseVector with unit weights per distinct token.
        """
        results: "Iterable[SparseEmbedding]" = self._sparse_client.query_embed(
            prepare_sparse_text(query)
        )
        return self._to_sparse_vector(results.__iter__().__next__())

    def embed_query(self, query: str, task: str = "search") -> list[float]:
        """Generate embedding for a single user query.

        Args:
            query: User query text string.
            task: Task type identifier ('search', 'qa', 'factchecking', etc.).

        Returns:
            768-dimensional dense vector coordinates.
        """
        with self.slot_gate.query_slot():
            return self._client.embed_query(self._format_query_text(query, task=task))
