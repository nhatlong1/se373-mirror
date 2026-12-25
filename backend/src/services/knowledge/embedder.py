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
import time
import unicodedata
from collections import deque
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor, as_completed
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any, cast

import httpx
import openai
from pyvi import ViTokenizer

from core.config import get_settings
from core.logging import with_current_context
from observability.cost_calculator import calculate_cost_details
from observability.langfuse_client import langfuse_observation, update_langfuse_observation
from observability.middleware import get_trace_handler
from observability.pii_masker import mask_sensitive_data
from services.knowledge.schemas import SparseVector

if TYPE_CHECKING:
    from collections.abc import Generator, Iterable, Sequence

    from fastembed import SparseEmbedding

logger = logging.getLogger(__name__)

TARGET_VECTOR_DIMENSION = 768
SLOW_SLOT_WAIT_WARNING_SECONDS = 30.0
_DEFAULT_BATCH_WORKSPACE = "__default__"

_HYPHENATED_TOKEN_RE = re.compile(r"[^\W_]+(?:-[^\W_]+)+")


def _build_embedding_lf_metadata(
    *,
    operation: str,
    batch_size: int,
    latency_ms: float,
    status: str,
    model_name: str | None = None,
    error: BaseException | str | None = None,
    metadata: dict[str, Any] | None = None,
    prompt_tokens: int | None = None,
    total_tokens: int | None = None,
    estimated_cost_usd: float | None = None,
    unpriced_model: bool = False,
) -> dict[str, Any]:
    """Build bounded, PII-masked metadata for Langfuse embedding observations."""
    lf_meta: dict[str, Any] = {
        "operation": operation,
        "batch_size": batch_size,
        "latency_ms": round(latency_ms, 2),
        "status": status,
    }
    if model_name:
        lf_meta["model_name"] = model_name
    if prompt_tokens is not None:
        lf_meta["prompt_tokens"] = int(prompt_tokens)
    if total_tokens is not None:
        lf_meta["total_tokens"] = int(total_tokens)
    if estimated_cost_usd is not None:
        lf_meta["estimated_cost_usd"] = round(float(estimated_cost_usd), 6)
    if unpriced_model:
        lf_meta["unpriced_model"] = True
    if error is not None:
        lf_meta["error"] = mask_sensitive_data(str(error))
    if metadata:
        lf_meta.update(mask_sensitive_data(metadata))
    return lf_meta


def _compute_embedding_telemetry(
    model_name: str,
    usage: dict[str, int] | None,
) -> tuple[int | None, int | None, float | None, bool, dict[str, int] | None]:
    """Extract embedding token counts, estimated cost, unpriced flag, and Langfuse usage_details.

    Always fails open so telemetry or pricing errors never block indexing or retrieval.
    """
    if not usage:
        return None, None, None, False, None
    try:
        prompt_tokens = int(usage.get("prompt_tokens") or 0)
        total_tokens = int(usage.get("total_tokens") or prompt_tokens)
        if prompt_tokens == 0 and total_tokens > 0:
            prompt_tokens = total_tokens
        if prompt_tokens <= 0 and total_tokens <= 0:
            return None, None, None, False, None
        calc = calculate_cost_details(
            model_name=model_name,
            prompt_tokens=prompt_tokens,
            completion_tokens=0,
        )
        usage_details = {"input": prompt_tokens, "total": total_tokens}
        return prompt_tokens, total_tokens, calc.cost_usd, calc.unpriced_model, usage_details
    except Exception:  # noqa: BLE001 - embedding telemetry must always fail open
        logger.debug("Failed to compute embedding token/cost telemetry for model=%s", model_name, exc_info=True)
        return None, None, None, False, None


def _emit_embedding_trace(
    trace_callback: Any,
    *,
    operation: str,
    batch_size: int,
    latency_ms: float,
    status: str = "success",
    model_name: str | None = None,
    error: BaseException | str | None = None,
    metadata: dict[str, Any] | None = None,
    prompt_tokens: int | None = None,
    total_tokens: int | None = None,
    estimated_cost_usd: float | None = None,
    unpriced_model: bool = False,
    _emit_langfuse: bool = True,
) -> None:
    """Emit structured embedding telemetry to Langfuse, HelpdeskTraceCallbackHandler,
    RunnableConfig, or a callable hook.
    """
    if _emit_langfuse:
        lf_meta = _build_embedding_lf_metadata(
            operation=operation,
            batch_size=batch_size,
            latency_ms=latency_ms,
            status=status,
            model_name=model_name,
            error=error,
            metadata=metadata,
            prompt_tokens=prompt_tokens,
            total_tokens=total_tokens,
            estimated_cost_usd=estimated_cost_usd,
            unpriced_model=unpriced_model,
        )
        usage_details = (
            {"input": int(prompt_tokens or 0), "total": int(total_tokens or prompt_tokens or 0)}
            if (prompt_tokens is not None or total_tokens is not None)
            else None
        )
        with langfuse_observation(
            f"kb.embedding.{operation}",
            as_type="embedding",
            model=model_name,
            metadata=lf_meta,
            trace_callback=trace_callback,
        ) as lf_obs:
            update_langfuse_observation(
                lf_obs,
                output={"status": status, "batch_size": batch_size},
                metadata=lf_meta,
                usage_details=usage_details,
                level="ERROR" if status == "error" or error is not None else None,
                status_message=str(error) if error is not None else None,
            )

    if trace_callback is None:
        return
    try:
        handler = get_trace_handler(trace_callback)
        if handler is not None:
            handler.record_embedding(
                operation=operation,
                batch_size=batch_size,
                latency_ms=latency_ms,
                status=status,
                model_name=model_name,
                error=error,
                metadata=metadata,
                prompt_tokens=prompt_tokens,
                total_tokens=total_tokens,
                estimated_cost_usd=estimated_cost_usd,
                unpriced_model=unpriced_model if (prompt_tokens is not None or total_tokens is not None) else None,
            )
            return
        if callable(trace_callback):
            payload: dict[str, Any] = {
                "operation": operation,
                "batch_size": batch_size,
                "latency_ms": round(latency_ms, 2),
                "status": status,
            }
            if model_name:
                payload["model_name"] = model_name
            if prompt_tokens is not None:
                payload["prompt_tokens"] = int(prompt_tokens)
            if total_tokens is not None:
                payload["total_tokens"] = int(total_tokens)
            if estimated_cost_usd is not None:
                payload["estimated_cost_usd"] = round(float(estimated_cost_usd), 6)
            if unpriced_model:
                payload["unpriced_model"] = True
            if error is not None:
                payload["error"] = mask_sensitive_data(str(error))
            if metadata:
                payload["metadata"] = mask_sensitive_data(metadata)
            trace_callback(payload)
    except Exception:  # noqa: BLE001 - trace hooks must never break embedding calls
        logger.debug("Embedding trace callback failed for %s", operation, exc_info=True)


class _BatchWaiter:
    """Internal waiter token for fair-share batch slot handoff."""

    __slots__ = ("granted",)

    def __init__(self) -> None:
        self.granted: bool = False


class EmbeddingSlotGate:
    """Manages concurrent embedding slots (capacity E) with query preemption and fair-share batching.

    High-priority query embeddings preempt waiting low-priority document ingestion batches.
    Queued ingestion batches are scheduled in per-workspace round-robin order so one large
    document cannot starve competing workspaces.
    Ingestion batches acquire and release slots per HTTP batch (batch_size=32).
    """

    def __init__(
        self,
        capacity: int = 5,
        slow_wait_warning_s: float = SLOW_SLOT_WAIT_WARNING_SECONDS,
    ) -> None:
        """Initializes the EmbeddingSlotGate with maximum concurrent slots.

        Args:
            capacity: Maximum concurrent dense embedding calls allowed (E >= 1).
            slow_wait_warning_s: Threshold in seconds after which a queued waiter emits a WARNING log.

        Raises:
            ValueError: If capacity is less than 1 or slow_wait_warning_s is <= 0.
        """
        if capacity < 1:
            raise ValueError(f"Capacity must be >= 1, got {capacity}")
        if slow_wait_warning_s <= 0:
            raise ValueError(f"slow_wait_warning_s must be > 0, got {slow_wait_warning_s}")
        self.capacity = capacity
        self._slow_wait_warning_s = slow_wait_warning_s
        self.active: int = 0
        self.query_waiters: int = 0
        self._batch_waiters: dict[str, deque[_BatchWaiter]] = {}
        self._ws_waiter_order: deque[str] = deque()
        self._lock = threading.Lock()
        self._condition = threading.Condition(self._lock)

    def _remove_batch_waiter_locked(self, ws_key: str, waiter: _BatchWaiter) -> None:
        """Remove an ungranted batch waiter and clean up empty workspace queues (caller holds _lock)."""
        waiters = self._batch_waiters.get(ws_key)
        if waiters is not None:
            try:
                waiters.remove(waiter)
            except ValueError:
                pass
            if not waiters:
                self._batch_waiters.pop(ws_key, None)
                try:
                    self._ws_waiter_order.remove(ws_key)
                except ValueError:
                    pass

    def _dispatch_batch_waiters_locked(self) -> None:
        """Grant available slots to queued batch waiters in per-workspace round-robin order (caller holds _lock)."""
        granted_any = False
        while self.active < self.capacity and self.query_waiters == 0 and self._ws_waiter_order:
            next_ws = self._ws_waiter_order.popleft()
            waiters = self._batch_waiters.get(next_ws)
            if not waiters:
                self._batch_waiters.pop(next_ws, None)
                continue
            next_waiter = waiters.popleft()
            if waiters:
                self._ws_waiter_order.append(next_ws)
            else:
                self._batch_waiters.pop(next_ws, None)
            self.active += 1
            next_waiter.granted = True
            granted_any = True
        if granted_any:
            self._condition.notify_all()

    def _release_slot_locked(self) -> None:
        """Release one active slot, prioritizing waiting queries over round-robin batch waiters (caller holds _lock)."""
        self.active = max(0, self.active - 1)
        if self.query_waiters > 0:
            self._condition.notify_all()
        else:
            self._dispatch_batch_waiters_locked()

    def acquire_query(self) -> None:
        """Acquire a high-priority slot for a query embedding.

        Blocks if active slots equal capacity until a slot becomes free.
        Preempts any waiting batch tasks.
        """
        with self._lock:
            self.query_waiters += 1
            wait_start = time.monotonic()
            warned = False
            try:
                while self.active >= self.capacity:
                    self._condition.wait(timeout=self._slow_wait_warning_s)
                    if (
                        not warned
                        and self.active >= self.capacity
                        and (time.monotonic() - wait_start) >= self._slow_wait_warning_s
                    ):
                        logger.warning(
                            "EmbeddingSlotGate query waiter queued for %.1fs (active=%d/%d, query_waiters=%d)",
                            time.monotonic() - wait_start,
                            self.active,
                            self.capacity,
                            self.query_waiters,
                        )
                        warned = True
                self.active += 1
            finally:
                self.query_waiters -= 1
                # If slots remain available and no more queries are waiting, dispatch queued batch waiters.
                if self.active < self.capacity:
                    if self.query_waiters > 0:
                        self._condition.notify_all()
                    else:
                        self._dispatch_batch_waiters_locked()

    def release_query(self) -> None:
        """Release a high-priority query slot and notify waiting threads."""
        with self._lock:
            self._release_slot_locked()

    def acquire_batch(self, workspace_id: str | None = None) -> None:
        """Acquire a low-priority slot for an ingestion batch with per-workspace round-robin fairness.

        Waits until active < capacity, query_waiters == 0, and this workspace reaches the front
        of the fair-share rotation.

        Args:
            workspace_id: Optional tenant workspace identifier for fair-share scheduling.
                Omitted or empty values share a default queue.
        """
        ws_key = workspace_id or _DEFAULT_BATCH_WORKSPACE
        with self._lock:
            if self.active < self.capacity and self.query_waiters == 0 and not self._ws_waiter_order:
                self.active += 1
                return

            waiter = _BatchWaiter()
            waiters = self._batch_waiters.setdefault(ws_key, deque())
            waiters.append(waiter)
            if ws_key not in self._ws_waiter_order:
                self._ws_waiter_order.append(ws_key)

            wait_start = time.monotonic()
            warned = False
            try:
                while not waiter.granted:
                    self._condition.wait(timeout=self._slow_wait_warning_s)
                    if (
                        not warned
                        and not waiter.granted
                        and (time.monotonic() - wait_start) >= self._slow_wait_warning_s
                    ):
                        logger.warning(
                            "EmbeddingSlotGate batch waiter queued for %.1fs "
                            "(active=%d/%d, query_waiters=%d, workspace_id=%s)",
                            time.monotonic() - wait_start,
                            self.active,
                            self.capacity,
                            self.query_waiters,
                            ws_key,
                        )
                        warned = True
            except BaseException:
                if waiter.granted:
                    self._release_slot_locked()
                else:
                    self._remove_batch_waiter_locked(ws_key, waiter)
                raise

    def release_batch(self) -> None:
        """Release a low-priority ingestion batch slot and notify waiting threads."""
        with self._lock:
            self._release_slot_locked()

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
    def batch_slot(self, workspace_id: str | None = None) -> "Generator[None, None, None]":
        """Context manager for acquiring and releasing a batch slot.

        Args:
            workspace_id: Optional tenant workspace identifier for fair-share scheduling.

        Yields:
            None once the slot is acquired.
        """
        self.acquire_batch(workspace_id=workspace_id)
        try:
            yield
        finally:
            self.release_batch()


def _normalize_sku_hyphen(match: re.Match[str]) -> str:
    """Normalize '-' to '_' strictly on hyphenated tokens with both letters and digits.

    Args:
        match: Regex match for a hyphenated token.

    Returns:
        Token with hyphens replaced by underscores when it mixes letters and
        digits, otherwise the original token.
    """
    token = match.group(0)
    if any(ch.isalpha() for ch in token) and any(ch.isdigit() for ch in token):
        return token.replace("-", "_")
    return token


def prepare_sparse_text(text: str) -> str:
    """Prepare text for strict sparse BM25 indexing and querying.

    Rules:
    1. Segment Vietnamese compound words with ViTokenizer.tokenize (VLSP 2013 CRF),
       then apply Unicode NFC normalization and lowercasing.
    2. Normalize '-' to '_' strictly on hyphenated tokens containing both
       alphabetic letters and digits (e.g. 'BH-06' -> 'bh_06', 'SP-001' -> 'sp_001',
       'KM-04' -> 'km_04', 'QĐ-01' -> 'qđ_01') so Qdrant/bm25 indexes SKUs as single
       atoms while leaving prose hyphens ('no-show', 'pro-rata') and numeric/date
       hyphens ('14-15', '2026-10-01') unchanged.
    3. Emit zero unigram splits, zero accent-folded duplicates, and zero
       hyphen-stripped compactions. Raw Markdown/CSV syntax passes literally to
       ViTokenizer for make_strict parity.

    Args:
        text: Raw text string to prepare for BM25 encoding.

    Returns:
        Strict segmented lowercase NFC text with letter+digit SKU hyphens normalized.
    """
    if not text or not text.strip():
        return text

    segmented = unicodedata.normalize("NFC", ViTokenizer.tokenize(text)).lower()
    return _HYPHENATED_TOKEN_RE.sub(_normalize_sku_hyphen, segmented)


class KnowledgeEmbedder:
    """Generates dense vector embeddings and BM25 sparse vectors."""

    DEFAULT_MAX_RETRIES: int = 3
    RETRY_BACKOFF_BASE_SECONDS: float = 0.5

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
        max_retries: int = DEFAULT_MAX_RETRIES,
    ) -> None:
        """Initialize the dense and sparse embedding clients.

        Args:
            endpoint_url: Optional embedding endpoint URL; defaults to settings.
            model_name: Optional embedding model name; defaults to settings.
            api_key: Optional provider API key; defaults to settings.
            batch_size: Number of chunk texts embedded per request batch.
            sparse_model: Optional preconstructed FastEmbed sparse model.
            slot_gate: Optional embedding slot gate shared across callers.
            embedding_limit: Capacity used when constructing a default slot gate.
            use_task_prompting: Optional override for task prompt interpolation.
            indexing_prompt: Optional override for the indexing prompt template.
            task_prompts: Optional mapping of task identifiers to prompt templates.
            max_retries: Maximum retry attempts per embedding call; defaults to DEFAULT_MAX_RETRIES.

        Raises:
            ValueError: If the endpoint URL or model name resolves to empty.
        """
        settings = get_settings()
        self.endpoint_url = (endpoint_url or settings.embedding_endpoint).strip()
        self.model_name = (model_name or settings.embedding_model).strip()
        self.api_key = (api_key or settings.openai_api_key or "none").strip()
        self.batch_size = batch_size
        self.max_retries = max_retries
        self.slot_gate = slot_gate or EmbeddingSlotGate(capacity=embedding_limit)

        self.use_task_prompting: bool = (
            settings.embedding_use_task_prompting if use_task_prompting is None else use_task_prompting
        )
        self.indexing_prompt: str = (
            indexing_prompt if indexing_prompt is not None else settings.embedding_task_indexing_prompt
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

        self._http_client = httpx.Client(
            transport=httpx.HTTPTransport(retries=0, verify=False),
            timeout=httpx.Timeout(timeout=30.0, connect=30.0),
        )
        self._client = openai.OpenAI(
            base_url=self.endpoint_url,
            api_key=self.api_key,
            http_client=cast(Any, self._http_client),
            max_retries=0,
        )

        if sparse_model is not None:
            self._sparse_client = sparse_model
        else:
            from fastembed import SparseTextEmbedding

            self._sparse_client = SparseTextEmbedding("Qdrant/bm25", disable_stemmer=True)

        # Pre-warm CRF tagger and tokenizer regex offline so cold-start HTTP queries
        # do not pay model deserialization latency on first request.
        ViTokenizer._ensure_model()
        ViTokenizer._get_patterns()

    def close(self) -> None:
        """Close underlying HTTP client pool cleanly."""
        self._http_client.close()

    def _create_embeddings(self, inputs: list[str]) -> tuple[list[list[float]], dict[str, int] | None]:
        """Call OpenAI-compatible embeddings API directly and capture provider token usage."""
        response = self._client.embeddings.create(
            model=self.model_name,
            input=inputs,
        )
        data_items = list(getattr(response, "data", None) or [])
        if data_items and all(isinstance(getattr(item, "index", None), int) for item in data_items):
            data_items.sort(key=lambda item: int(item.index))
        vectors = [list(item.embedding) for item in data_items]

        usage_obj = getattr(response, "usage", None)
        usage: dict[str, int] | None = None
        if usage_obj is not None:
            try:
                prompt_tokens = int(getattr(usage_obj, "prompt_tokens", 0) or 0)
                total_tokens = int(getattr(usage_obj, "total_tokens", 0) or prompt_tokens)
                if prompt_tokens == 0 and total_tokens > 0:
                    prompt_tokens = total_tokens
                if prompt_tokens > 0 or total_tokens > 0:
                    usage = {"prompt_tokens": prompt_tokens, "total_tokens": total_tokens}
            except Exception:  # noqa: BLE001 - malformed usage metadata must fail open
                logger.debug("Failed to parse embedding response usage metadata", exc_info=True)
                usage = None

        return vectors, usage

    def _retry_embed_call[R](
        self,
        operation_name: str,
        call: Callable[[], R],
    ) -> R:
        """Execute an embedding call with explicit single-layer retries and structured logging.

        Args:
            operation_name: Log label identifying the embedding operation.
            call: Zero-argument callable performing the embedding request.

        Returns:
            Value returned by the first successful call attempt.

        Raises:
            Exception: The original exception when the failure is not retryable.
            httpx.TimeoutException: If retries are exhausted on a timeout.
            httpx.TransportError: If retries are exhausted on a transport error.
            openai.APIStatusError: If retries are exhausted on a retryable API status.
        """
        for attempt in range(1, self.max_retries + 2):
            try:
                return call()
            except (
                httpx.TimeoutException,
                httpx.TransportError,
                openai.APIConnectionError,
                openai.APITimeoutError,
                openai.RateLimitError,
                openai.InternalServerError,
            ) as exc:
                retryable_exc: BaseException = exc
            except openai.APIStatusError as exc:
                if exc.status_code < 500 and exc.status_code != 429:
                    logger.error(
                        "Embedding call failed (op=%s, target=%s, attempt=%d): %s",
                        operation_name,
                        self.endpoint_url,
                        attempt,
                        exc,
                        exc_info=True,
                    )
                    raise
                retryable_exc = exc
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code < 500 and exc.response.status_code != 429:
                    logger.error(
                        "Embedding call failed (op=%s, target=%s, attempt=%d): %s",
                        operation_name,
                        self.endpoint_url,
                        attempt,
                        exc,
                        exc_info=True,
                    )
                    raise
                retryable_exc = exc
            except Exception as exc:
                logger.error(
                    "Embedding call failed (op=%s, target=%s, attempt=%d): %s",
                    operation_name,
                    self.endpoint_url,
                    attempt,
                    exc,
                    exc_info=True,
                )
                raise

            if attempt > self.max_retries:
                logger.error(
                    "Embedding retry exhausted (op=%s, target=%s, attempt=%d): %s",
                    operation_name,
                    self.endpoint_url,
                    attempt,
                    retryable_exc,
                    exc_info=retryable_exc,
                )
                raise retryable_exc

            logger.warning(
                "Embedding retry (op=%s, target=%s, attempt=%d): %s",
                operation_name,
                self.endpoint_url,
                attempt,
                retryable_exc,
            )
            time.sleep(self.RETRY_BACKOFF_BASE_SECONDS * (2 ** (attempt - 1)))

        raise RuntimeError(f"Unexpected retry loop exit for {operation_name}")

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
            except Exception as exc:  # noqa: BLE001 - operator prompt template; any failure must fall back
                logger.warning(
                    "Indexing prompt template formatting failed (%s), falling back to raw texts",
                    exc,
                    exc_info=True,
                )
                return list(texts)

        # General path: {title} placeholder exists and titles list was provided
        # Assumption: titles are validated and processed before entering embedder.
        raw_titles = [t if t else "none" for t in titles]
        raw_titles.extend(["none"] * (len(texts) - len(titles)))
        try:
            formatted = [
                tmpl.format(title=title, content=text)
                for title, text in zip(raw_titles, texts)  # noqa: B905 - padded to len(texts); truncation is intended
            ]
        except Exception as exc:  # noqa: BLE001 - operator prompt template; any failure must fall back
            logger.warning(
                "Indexing prompt template formatting failed (%s), falling back to raw texts",
                exc,
                exc_info=True,
            )
            return texts

        assert len(formatted) == len(texts), "Formatted texts count must match input texts"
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
        except Exception as exc:  # noqa: BLE001 - operator prompt template; any failure must fall back
            logger.warning(
                "Query prompt template formatting failed for task '%s' (%s), falling back to raw query",
                task,
                exc,
                exc_info=True,
            )
            return query

    def embed_texts(
        self,
        texts: list[str],
        titles: "Sequence[str | None] | None" = None,
        *,
        workspace_id: str | None = None,
        trace_callback: Any = None,
    ) -> list[list[float]]:
        """Generate embeddings for a list of document chunk texts in bounded concurrent batches.

        Args:
            texts: List of chunk text strings.
            titles: Optional parallel list of document titles for task prompt interpolation.
            workspace_id: Optional tenant workspace identifier for fair-share slot scheduling.
            trace_callback: Optional HelpdeskTraceCallbackHandler, RunnableConfig, or callable span hook.

        Returns:
            List of embedding coordinate vectors (each length 768) in exact input order.

        Raises:
            ValueError: If the provider returns a vector whose length is not 768.
        """
        if not texts:
            return []

        formatted_texts = self._format_indexing_texts(texts, titles=titles)
        batches = [formatted_texts[i : i + self.batch_size] for i in range(0, len(formatted_texts), self.batch_size)]
        cancel_event = threading.Event()

        def _embed_single_batch(batch: list[str]) -> list[list[float]]:
            if cancel_event.is_set():
                return []
            t0 = time.perf_counter()
            with langfuse_observation(
                "kb.embedding.embed_texts",
                as_type="embedding",
                model=self.model_name,
                metadata={
                    "operation": "embed_texts",
                    "model_name": self.model_name,
                    "batch_size": len(batch),
                },
                trace_callback=trace_callback,
            ) as lf_obs:
                try:
                    with self.slot_gate.batch_slot(workspace_id=workspace_id):
                        if cancel_event.is_set():
                            return []
                        batch_vectors, batch_usage = self._retry_embed_call(
                            "embed_texts",
                            lambda current_batch=batch: self._create_embeddings(current_batch),
                        )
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
                except Exception as exc:
                    cancel_event.set()
                    elapsed_ms = (time.perf_counter() - t0) * 1000.0
                    update_langfuse_observation(
                        lf_obs,
                        output={"status": "error", "batch_size": len(batch)},
                        metadata=_build_embedding_lf_metadata(
                            operation="embed_texts",
                            batch_size=len(batch),
                            latency_ms=elapsed_ms,
                            status="error",
                            model_name=self.model_name,
                            error=exc,
                        ),
                        level="ERROR",
                        status_message=str(exc),
                    )
                    _emit_embedding_trace(
                        trace_callback,
                        operation="embed_texts",
                        batch_size=len(batch),
                        latency_ms=elapsed_ms,
                        status="error",
                        model_name=self.model_name,
                        error=exc,
                        _emit_langfuse=False,
                    )
                    raise
                elapsed = time.perf_counter() - t0
                elapsed_ms = elapsed * 1000.0
                prompt_tokens, total_tokens, cost_usd, is_unpriced, usage_details = _compute_embedding_telemetry(
                    self.model_name,
                    batch_usage,
                )
                update_langfuse_observation(
                    lf_obs,
                    output={"status": "success", "batch_size": len(batch)},
                    metadata=_build_embedding_lf_metadata(
                        operation="embed_texts",
                        batch_size=len(batch),
                        latency_ms=elapsed_ms,
                        status="success",
                        model_name=self.model_name,
                        prompt_tokens=prompt_tokens,
                        total_tokens=total_tokens,
                        estimated_cost_usd=cost_usd,
                        unpriced_model=is_unpriced,
                    ),
                    usage_details=usage_details,
                )
                _emit_embedding_trace(
                    trace_callback,
                    operation="embed_texts",
                    batch_size=len(batch),
                    latency_ms=elapsed_ms,
                    status="success",
                    model_name=self.model_name,
                    prompt_tokens=prompt_tokens,
                    total_tokens=total_tokens,
                    estimated_cost_usd=cost_usd,
                    unpriced_model=is_unpriced,
                    _emit_langfuse=False,
                )
            if elapsed > 5.0:
                logger.warning(
                    "Slow embedding batch (op=embed_texts, target=%s, batch_size=%d, elapsed_s=%.2f)",
                    self.endpoint_url,
                    len(batch),
                    elapsed,
                )
            return batch_vectors

        if len(batches) == 1:
            return _embed_single_batch(batches[0])

        max_workers = min(self.slot_gate.capacity, len(batches))
        if max_workers <= 1:
            all_embeddings: list[list[float]] = []
            for batch in batches:
                all_embeddings.extend(_embed_single_batch(batch))
            return all_embeddings

        batch_results: list[list[list[float]] | None] = [None] * len(batches)
        executor = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="kb-embed")
        futures: dict[Future[list[list[float]]], int] = {}
        first_exc: BaseException | None = None
        try:
            for batch_idx, batch in enumerate(batches):
                future = executor.submit(with_current_context(_embed_single_batch, batch))
                futures[future] = batch_idx
            for future in as_completed(futures):
                batch_idx = futures[future]
                try:
                    batch_results[batch_idx] = future.result()
                except BaseException as exc:  # noqa: BLE001 - captured and re-raised after cancelling pending futures
                    cancel_event.set()
                    if first_exc is None:
                        first_exc = exc
                        for pending in futures:
                            pending.cancel()
                    break
        finally:
            cancel_event.set()
            executor.shutdown(wait=True, cancel_futures=True)

        if first_exc is not None:
            raise first_exc

        all_embeddings = []
        for batch_vectors in batch_results:
            assert batch_vectors is not None
            all_embeddings.extend(batch_vectors)
        return all_embeddings

    def _sparse_model_name(self) -> str:
        """Return the active sparse embedding model identifier."""
        raw = getattr(self._sparse_client, "model_name", None)
        return str(raw) if raw else "sparse_bm25"

    @staticmethod
    def _to_sparse_vector(item: Any) -> "SparseVector":
        """Convert FastEmbed sparse embedding result item to a SparseVector.

        Args:
            item: FastEmbed sparse result object with indices and values.

        Returns:
            SparseVector with integer indices and float values.
        """
        indices = item.indices.tolist() if hasattr(item.indices, "tolist") else list(item.indices)
        values = item.values.tolist() if hasattr(item.values, "tolist") else list(item.values)
        return SparseVector(
            indices=[int(idx) for idx in indices],
            values=[float(val) for val in values],
        )

    def embed_sparse_texts(
        self,
        texts: "Sequence[str]",
        *,
        trace_callback: Any = None,
    ) -> "list[SparseVector]":
        """Generate sparse BM25 vectors for chunk texts in batches.

        Args:
            texts: List of chunk text strings.
            trace_callback: Optional HelpdeskTraceCallbackHandler, RunnableConfig, or callable span hook.

        Returns:
            List of SparseVector objects with indices and values.
        """
        if not texts:
            return []

        sparse_model = self._sparse_model_name()
        batch_size = len(texts)
        t0 = time.perf_counter()
        with langfuse_observation(
            "kb.embedding.embed_sparse_texts",
            as_type="embedding",
            model=sparse_model,
            metadata={
                "operation": "embed_sparse_texts",
                "model_name": sparse_model,
                "batch_size": batch_size,
            },
            trace_callback=trace_callback,
        ) as lf_obs:
            try:
                prepared_texts = [prepare_sparse_text(t) for t in texts]
                vectors = [self._to_sparse_vector(item) for item in list(self._sparse_client.embed(prepared_texts))]
            except Exception as exc:
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                update_langfuse_observation(
                    lf_obs,
                    output={"status": "error", "batch_size": batch_size},
                    metadata=_build_embedding_lf_metadata(
                        operation="embed_sparse_texts",
                        batch_size=batch_size,
                        latency_ms=elapsed_ms,
                        status="error",
                        model_name=sparse_model,
                        error=exc,
                    ),
                    level="ERROR",
                    status_message=str(exc),
                )
                _emit_embedding_trace(
                    trace_callback,
                    operation="embed_sparse_texts",
                    batch_size=batch_size,
                    latency_ms=elapsed_ms,
                    status="error",
                    model_name=sparse_model,
                    error=exc,
                    _emit_langfuse=False,
                )
                raise
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            update_langfuse_observation(
                lf_obs,
                output={"status": "success", "batch_size": batch_size},
                metadata=_build_embedding_lf_metadata(
                    operation="embed_sparse_texts",
                    batch_size=batch_size,
                    latency_ms=elapsed_ms,
                    status="success",
                    model_name=sparse_model,
                ),
            )
            _emit_embedding_trace(
                trace_callback,
                operation="embed_sparse_texts",
                batch_size=batch_size,
                latency_ms=elapsed_ms,
                status="success",
                model_name=sparse_model,
                _emit_langfuse=False,
            )
            return vectors

    def embed_sparse_query(
        self,
        query: str,
        *,
        trace_callback: Any = None,
    ) -> "SparseVector":
        """Generate sparse BM25 vector for a single query string.

        Args:
            query: User query text string.
            trace_callback: Optional HelpdeskTraceCallbackHandler, RunnableConfig, or callable span hook.

        Returns:
            SparseVector with unit weights per distinct token.
        """
        sparse_model = self._sparse_model_name()
        t0 = time.perf_counter()
        with langfuse_observation(
            "kb.embedding.embed_sparse_query",
            as_type="embedding",
            model=sparse_model,
            metadata={
                "operation": "embed_sparse_query",
                "model_name": sparse_model,
                "batch_size": 1,
            },
            trace_callback=trace_callback,
        ) as lf_obs:
            try:
                results: Iterable[SparseEmbedding] = self._sparse_client.query_embed(prepare_sparse_text(query))
                vector = self._to_sparse_vector(results.__iter__().__next__())
            except Exception as exc:
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                update_langfuse_observation(
                    lf_obs,
                    output={"status": "error", "batch_size": 1},
                    metadata=_build_embedding_lf_metadata(
                        operation="embed_sparse_query",
                        batch_size=1,
                        latency_ms=elapsed_ms,
                        status="error",
                        model_name=sparse_model,
                        error=exc,
                    ),
                    level="ERROR",
                    status_message=str(exc),
                )
                _emit_embedding_trace(
                    trace_callback,
                    operation="embed_sparse_query",
                    batch_size=1,
                    latency_ms=elapsed_ms,
                    status="error",
                    model_name=sparse_model,
                    error=exc,
                    _emit_langfuse=False,
                )
                raise
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            update_langfuse_observation(
                lf_obs,
                output={"status": "success", "batch_size": 1},
                metadata=_build_embedding_lf_metadata(
                    operation="embed_sparse_query",
                    batch_size=1,
                    latency_ms=elapsed_ms,
                    status="success",
                    model_name=sparse_model,
                ),
            )
            _emit_embedding_trace(
                trace_callback,
                operation="embed_sparse_query",
                batch_size=1,
                latency_ms=elapsed_ms,
                status="success",
                model_name=sparse_model,
                _emit_langfuse=False,
            )
            return vector

    def embed_query(
        self,
        query: str,
        task: str = "search",
        *,
        trace_callback: Any = None,
    ) -> list[float]:
        """Generate embedding for a single user query.

        Args:
            query: User query text string.
            task: Task type identifier ('search', 'qa', 'factchecking', etc.).
            trace_callback: Optional HelpdeskTraceCallbackHandler, RunnableConfig, or callable span hook.

        Returns:
            768-dimensional dense vector coordinates.
        """
        formatted_query = self._format_query_text(query, task=task)
        t0 = time.perf_counter()
        with langfuse_observation(
            "kb.embedding.embed_query",
            as_type="embedding",
            model=self.model_name,
            metadata={
                "operation": "embed_query",
                "model_name": self.model_name,
                "batch_size": 1,
                "task": task,
            },
            trace_callback=trace_callback,
        ) as lf_obs:
            try:
                with self.slot_gate.query_slot():
                    query_vectors, query_usage = self._retry_embed_call(
                        "embed_query",
                        lambda: self._create_embeddings([formatted_query]),
                    )
                if not query_vectors:
                    raise ValueError("Embedding provider returned empty data for query")
                vec = query_vectors[0]
            except Exception as exc:
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                update_langfuse_observation(
                    lf_obs,
                    output={"status": "error", "batch_size": 1},
                    metadata=_build_embedding_lf_metadata(
                        operation="embed_query",
                        batch_size=1,
                        latency_ms=elapsed_ms,
                        status="error",
                        model_name=self.model_name,
                        error=exc,
                        metadata={"task": task},
                    ),
                    level="ERROR",
                    status_message=str(exc),
                )
                _emit_embedding_trace(
                    trace_callback,
                    operation="embed_query",
                    batch_size=1,
                    latency_ms=elapsed_ms,
                    status="error",
                    model_name=self.model_name,
                    error=exc,
                    metadata={"task": task},
                    _emit_langfuse=False,
                )
                raise
            elapsed = time.perf_counter() - t0
            elapsed_ms = elapsed * 1000.0
            prompt_tokens, total_tokens, cost_usd, is_unpriced, usage_details = _compute_embedding_telemetry(
                self.model_name,
                query_usage,
            )
            update_langfuse_observation(
                lf_obs,
                output={"status": "success", "batch_size": 1},
                metadata=_build_embedding_lf_metadata(
                    operation="embed_query",
                    batch_size=1,
                    latency_ms=elapsed_ms,
                    status="success",
                    model_name=self.model_name,
                    metadata={"task": task},
                    prompt_tokens=prompt_tokens,
                    total_tokens=total_tokens,
                    estimated_cost_usd=cost_usd,
                    unpriced_model=is_unpriced,
                ),
                usage_details=usage_details,
            )
            _emit_embedding_trace(
                trace_callback,
                operation="embed_query",
                batch_size=1,
                latency_ms=elapsed_ms,
                status="success",
                model_name=self.model_name,
                metadata={"task": task},
                prompt_tokens=prompt_tokens,
                total_tokens=total_tokens,
                estimated_cost_usd=cost_usd,
                unpriced_model=is_unpriced,
                _emit_langfuse=False,
            )
        if elapsed > 5.0:
            logger.warning(
                "Slow embedding query (op=embed_query, target=%s, task=%s, elapsed_s=%.2f)",
                self.endpoint_url,
                task,
                elapsed,
            )
        return vec
