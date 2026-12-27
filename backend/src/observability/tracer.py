import copy
import logging
import threading
import time
import uuid
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from typing import Any, cast

from langchain_core.callbacks.base import BaseCallbackHandler
from langchain_core.documents import Document
from langchain_core.outputs import LLMResult

from core.config import load_agent_config
from core.logging import workspace_id_var
from observability.cost_calculator import calculate_cost_details
from observability.pii_masker import mask_sensitive_data
from observability.storage import save_run_trace
from observability.trace_writer import submit_trace_task
from security.hook import mask_for_trace

logger = logging.getLogger(__name__)


def _to_run_uuid(run_id: str) -> uuid.UUID:
    """Convert any string run_id to a deterministic UUID for LangChain RunnableConfig."""
    try:
        return uuid.UUID(run_id)
    except ValueError:
        return uuid.uuid5(uuid.NAMESPACE_URL, f"bizcare:{run_id}")


def run_id_to_langfuse_trace_id(run_id: str) -> str:
    """Convert any string run_id to a deterministic 32-character hex Langfuse trace ID."""
    return _to_run_uuid(run_id).hex


def sanitize_trace_payload(payload: Any, *, workspace_id: str | None = None) -> Any:
    """Sanitize trace payloads through the unified security hook with a safe regex fallback.

    Routes through ``security.hook.mask_for_trace`` (NLP PII-Tracer + canonical Vietnamese tags)
    and falls back to regex ``mask_sensitive_data`` if the hook raises unexpectedly so external
    trace export never fails open or crashes chat turns.
    """
    try:
        return mask_for_trace(payload, workspace_id=workspace_id)
    except Exception as exc:  # never fail open or crash tracing
        logger.warning("security.hook.mask_for_trace failed; falling back to regex masker: %s", exc, exc_info=True)
        return mask_sensitive_data(payload)


def make_external_trace_masker(workspace_id: str | None = None) -> Callable[..., Any]:
    """Build a reusable masking callback for external trace clients (e.g., Langfuse)."""

    def _mask(data: Any = None, **_: Any) -> Any:
        if data is None:
            return None
        resolved_workspace_id = workspace_id if workspace_id is not None else workspace_id_var.get()
        return sanitize_trace_payload(data, workspace_id=resolved_workspace_id)

    cast(Any, _mask)._is_external_trace_masker = True
    return _mask


def _persist_run_trace(workspace_id: str, trace_data: dict[str, Any], base_dir: str | None) -> None:
    save_run_trace(workspace_id=workspace_id, trace_data=trace_data, base_dir=base_dir)


def _extract_response_metadata_model(response: LLMResult) -> str | None:
    """Extract model name from generation message response_metadata (e.g., ChatGoogleGenerativeAI)."""
    for gen_list in response.generations or ():
        for gen in gen_list or ():
            msg = getattr(gen, "message", None)
            meta = getattr(msg, "response_metadata", None) if msg is not None else None
            if isinstance(meta, dict):
                for key in ("model_name", "model"):
                    candidate = meta.get(key)
                    if isinstance(candidate, str):
                        candidate = candidate.strip()
                    if candidate:
                        return str(candidate)
    return None


class HelpdeskTraceCallbackHandler(BaseCallbackHandler):
    def __init__(
        self,
        workspace_id: str,
        conversation_id: str,
        run_id: str | None = None,
        base_dir: str | None = None,
        async_save: bool = True,
        phase: str = "turn",
        langfuse_trace_id: str | None = None,
    ):
        super().__init__()
        self._lock = threading.Lock()
        self.workspace_id = workspace_id or "default"
        self.conversation_id = conversation_id or "default"
        self.run_id = run_id or str(uuid.uuid4())
        resolved_lf_trace_id = (
            langfuse_trace_id.strip() if isinstance(langfuse_trace_id, str) and langfuse_trace_id.strip() else None
        )
        self.langfuse_trace_id = resolved_lf_trace_id or run_id_to_langfuse_trace_id(self.run_id)
        self.base_dir = base_dir
        self.async_save = async_save
        self.phase = phase

        # Runtime metrics
        self.start_time: float = time.perf_counter()
        self.end_time: float | None = None
        self.total_latency_ms: float = 0.0

        # Run context & state
        self.root_run_id: str | None = None
        self.user_input: Any | None = None
        self.node_timers: dict[str, dict[str, Any]] = {}
        self.tool_timers: dict[str, dict[str, Any]] = {}
        self.retriever_timers: dict[str, dict[str, Any]] = {}
        self.llm_timers: dict[str, dict[str, Any]] = {}

        # Trace data payloads
        self.intent_classification: dict[str, Any] | None = None
        self.nodes_executed: list[dict[str, Any]] = []
        self.tool_calls: list[dict[str, Any]] = []
        self.llm_calls: list[dict[str, Any]] = []
        self.llm_errors: list[dict[str, Any]] = []
        self.embedding_calls: list[dict[str, Any]] = []
        self.rag_retrieval: dict[str, Any] | None = None
        self.rag_retrievals: list[dict[str, Any]] = []
        self.confirmations: list[dict[str, Any]] = []
        self._accumulated_cost_usd: float = 0.0
        self.token_usage: dict[str, Any] = {
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
            "estimated_cost_usd": None,
            "token_usage_available": False,
        }
        # Fallback model name when a call does not report its own model metadata.
        self.model_name: str = load_agent_config().llm_model
        self.has_finished: bool = False
        self.final_trace: dict[str, Any] | None = None
        # UC-04 ticket branch (BizCare §4.2 Observability): branch, ticket_id, status changes
        self.ticket_events: list[dict[str, Any]] = []
        self.money_guard: dict[str, Any] | None = None
        self.fast_path: dict[str, Any] | None = None
        self.compaction: dict[str, Any] | None = None

    def _sanitize_error(self, error: BaseException | str) -> str:
        """Sanitize an exception or error message via the unified trace security hook."""
        raw = str(error)
        masked = sanitize_trace_payload(raw, workspace_id=self.workspace_id)
        return masked if isinstance(masked, str) else str(masked)

    def record_retrieval(
        self,
        query: str,
        documents: Sequence[dict[str, Any] | Document],
        latency_ms: float | None = None,
        *,
        status: str = "success",
        error: BaseException | str | None = None,
    ) -> None:
        """
        Explicit helper for recording knowledge retrieval / RAG citations (UC-02 / K3).
        Enables seamless integration whether using LangChain retriever or custom vector DB query.
        """
        extracted_docs = []
        for doc in documents:
            if isinstance(doc, Document):
                meta = doc.metadata or {}
                extracted_docs.append(
                    {
                        "doc_id": meta.get("doc_id", "DOC-UNKNOWN"),
                        "title": meta.get("title", "Untitled Document"),
                        "source_url": meta.get("source_url", ""),
                        "section": meta.get("section", ""),
                        "chunk_text": mask_sensitive_data(doc.page_content),
                        "score": meta.get("score"),
                    }
                )
            elif isinstance(doc, dict):
                extracted_docs.append(
                    {
                        "doc_id": doc.get("doc_id", "DOC-UNKNOWN"),
                        "title": doc.get("title", "Untitled Document"),
                        "source_url": doc.get("source_url", ""),
                        "section": doc.get("section", ""),
                        "chunk_text": mask_sensitive_data(doc.get("chunk_text", "")),
                        "score": doc.get("score"),
                    }
                )

        retrieval_entry: dict[str, Any] = {
            "query": mask_sensitive_data(query),
            "documents_count": len(extracted_docs),
            "documents": extracted_docs,
        }
        if latency_ms is not None:
            retrieval_entry["latency_ms"] = round(latency_ms, 2)
        if status != "success":
            retrieval_entry["status"] = status
        if error is not None:
            retrieval_entry["error"] = self._sanitize_error(error)

        with self._lock:
            self.rag_retrieval = retrieval_entry
            self.rag_retrievals.append(retrieval_entry)

    def record_embedding(
        self,
        operation: str,
        *,
        batch_size: int,
        latency_ms: float,
        status: str = "success",
        model_name: str | None = None,
        error: BaseException | str | None = None,
        metadata: dict[str, Any] | None = None,
        prompt_tokens: int | None = None,
        total_tokens: int | None = None,
        estimated_cost_usd: float | None = None,
        unpriced_model: bool | None = None,
    ) -> None:
        """Record an embedding operation with token usage, estimated cost, masked metadata, and sanitized errors."""
        event: dict[str, Any] = {
            "operation": operation,
            "batch_size": batch_size,
            "latency_ms": round(latency_ms, 2),
            "status": status,
        }
        if model_name:
            event["model_name"] = model_name
        if error is not None:
            event["error"] = self._sanitize_error(error)
        if metadata:
            event["metadata"] = mask_sensitive_data(metadata)

        eff_prompt = int(prompt_tokens or 0)
        eff_total = int(total_tokens or eff_prompt)
        if eff_prompt == 0 and eff_total > 0:
            eff_prompt = eff_total

        resolved_cost: float = 0.0
        resolved_unpriced: bool = False
        resolved_model: str = ""
        if prompt_tokens is not None or total_tokens is not None or eff_total > 0:
            raw_cost = estimated_cost_usd
            raw_unpriced = unpriced_model
            resolved_model = (model_name or "").lower().strip()
            if raw_cost is None or raw_unpriced is None:
                try:
                    calc = calculate_cost_details(
                        model_name=model_name or "",
                        prompt_tokens=eff_prompt,
                        completion_tokens=0,
                    )
                    if raw_cost is None:
                        raw_cost = calc.cost_usd
                    if raw_unpriced is None:
                        raw_unpriced = calc.unpriced_model
                    resolved_model = calc.model_name
                except Exception:  # noqa: BLE001 - fail open on telemetry pricing errors
                    # logging-guardrail: ignore[broad-except]: fail-open on telemetry pricing calculation errors
                    raw_cost = float(raw_cost or 0.0)
                    raw_unpriced = bool(raw_unpriced)

            resolved_cost = float(raw_cost)
            resolved_unpriced = bool(raw_unpriced)
            event["prompt_tokens"] = eff_prompt
            event["total_tokens"] = eff_total
            event["estimated_cost_usd"] = round(resolved_cost, 6)
            if resolved_unpriced:
                event["unpriced_model"] = True

        with self._lock:
            if eff_total > 0:
                self.token_usage["prompt_tokens"] += eff_prompt
                self.token_usage["total_tokens"] += eff_total
                self.token_usage["embedding_prompt_tokens"] = (
                    int(self.token_usage.get("embedding_prompt_tokens") or 0) + eff_prompt
                )
                self.token_usage["embedding_tokens"] = int(self.token_usage.get("embedding_tokens") or 0) + eff_total
                self.token_usage["embedding_cost_usd"] = round(
                    float(self.token_usage.get("embedding_cost_usd") or 0.0) + resolved_cost,
                    6,
                )
                self._accumulated_cost_usd += resolved_cost
                self.token_usage["estimated_cost_usd"] = round(self._accumulated_cost_usd, 6)
                self.token_usage["token_usage_available"] = True
                if resolved_unpriced:
                    self.token_usage["has_unpriced_model"] = True
                    unpriced_list = self.token_usage.setdefault("unpriced_models", [])
                    if resolved_model and resolved_model not in unpriced_list:
                        unpriced_list.append(resolved_model)

            self.embedding_calls.append(event)

    def record_fast_path(self, info: dict[str, Any]) -> None:
        """Record that a read-only tool was selected deterministically, bypassing the LLM tool-choice step."""
        masked_info = mask_sensitive_data(dict(info))
        with self._lock:
            self.fast_path = masked_info

    def record_compaction(self, info: dict[str, Any]) -> None:
        """Record conversation compaction telemetry (UC-06) with PII-sanitized payload."""
        sanitized_raw = sanitize_trace_payload(dict(info), workspace_id=self.workspace_id)
        sanitized: dict[str, Any] = dict(sanitized_raw) if isinstance(sanitized_raw, dict) else {"value": sanitized_raw}
        for key in ("rejected", "error", "error_message"):
            val = sanitized.get(key)
            if isinstance(val, (str, BaseException)) and val:
                sanitized[key] = self._sanitize_error(val)
        if isinstance(sanitized.get("latency_ms"), (int, float)):
            sanitized["latency_ms"] = round(float(sanitized["latency_ms"]), 2)
        with self._lock:
            self.compaction = sanitized

    def record_confirmation(self, event: str, info: dict[str, Any]) -> None:
        """Record a step of the write confirmation (BizCare §3.5.a: customer's consent in trace)."""
        masked_entry = mask_sensitive_data({"event": event, **info})
        with self._lock:
            self.confirmations.append(masked_entry)

    def record_tool_call(
        self,
        tool_name: str,
        arguments: Any,
        output: Any,
        latency_ms: float = 0.0,
        *,
        status: str = "success",
        error: BaseException | str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        """Record a manually dispatched tool call (e.g. confirmation gate or UC-02 evidence tools)."""
        entry: dict[str, Any] = {
            "tool_name": tool_name,
            "arguments": mask_sensitive_data(arguments),
            "output": mask_sensitive_data(output),
            "latency_ms": round(latency_ms, 2),
            "status": status,
        }
        if error is not None:
            entry["error"] = self._sanitize_error(error)
        if metadata:
            entry["metadata"] = mask_sensitive_data(metadata)
        with self._lock:
            self.tool_calls.append(entry)

    def on_chain_start(
        self,
        serialized: dict[str, Any] | None,
        inputs: dict[str, Any],
        *,
        run_id: uuid.UUID,
        parent_run_id: uuid.UUID | None = None,
        tags: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        run_id_str = str(run_id)
        has_user_input = False
        extracted_user_input: Any = None
        if parent_run_id is None and isinstance(inputs, dict):
            if "message" in inputs:
                has_user_input = True
                extracted_user_input = inputs["message"]
            elif inputs.get("messages"):
                has_user_input = True
                last_msg = inputs["messages"][-1]
                if isinstance(last_msg, tuple):
                    extracted_user_input = last_msg[1]
                elif hasattr(last_msg, "content"):
                    extracted_user_input = last_msg.content
                else:
                    extracted_user_input = str(last_msg)

        # Node name determination
        node_name = None
        if serialized and "name" in serialized:
            node_name = serialized["name"]
        elif metadata and "langgraph_node" in metadata:
            node_name = metadata["langgraph_node"]
        elif tags:
            for tag in tags:
                if tag.startswith("node:"):
                    node_name = tag.split(":", 1)[1]
                    break

        if not node_name:
            node_name = (metadata or {}).get("node", "graph_node")

        timer_entry = {
            "node": node_name,
            "start": time.perf_counter(),
        }
        with self._lock:
            if parent_run_id is None and self.root_run_id is None:
                self.root_run_id = run_id_str
                if has_user_input:
                    self.user_input = extracted_user_input
            self.node_timers[run_id_str] = timer_entry

    def on_chain_end(
        self,
        outputs: dict[str, Any] | Any,
        *,
        run_id: uuid.UUID,
        parent_run_id: uuid.UUID | None = None,
        **kwargs: Any,
    ) -> None:
        run_id_str = str(run_id)
        with self._lock:
            node_info = self.node_timers.pop(run_id_str, None)

        node_entry: dict[str, Any] | None = None
        has_intent = False
        intent_classification: dict[str, Any] | None = None
        if node_info:
            latency_ms = round((time.perf_counter() - node_info["start"]) * 1000, 2)
            node_name = node_info["node"]

            # Only record internal execution nodes (skip outer container duplicate)
            if parent_run_id is not None or node_name not in (
                "LangGraph",
                "RunnableSequence",
                "StateGraph",
            ):
                node_entry = {
                    "node": node_name,
                    "latency_ms": latency_ms,
                    "status": "success",
                }

            # Extract intent classification if emitted by classifier node
            if isinstance(outputs, dict):
                if "primary_intent" in outputs:
                    has_intent = True
                    intent_classification = {
                        "primary_intent": outputs.get("primary_intent"),
                        "confidence": outputs.get("confidence", 0.95),
                        "route": outputs.get("route", "lookup"),
                        "entities": mask_sensitive_data(outputs.get("entities", {})),
                    }
                elif "intent_result" in outputs and isinstance(outputs["intent_result"], dict):
                    has_intent = True
                    intent_classification = mask_sensitive_data(outputs["intent_result"])

        with self._lock:
            if node_entry is not None:
                self.nodes_executed.append(node_entry)
            if has_intent:
                self.intent_classification = intent_classification
            should_finalize = (self.root_run_id is not None and run_id_str == self.root_run_id) or (
                self.root_run_id is None and parent_run_id is None
            )

        # Finalize trace when root graph concludes
        if should_finalize:
            self._finalize_and_save(status="success")

    def on_chain_error(
        self,
        error: BaseException,
        *,
        run_id: uuid.UUID,
        parent_run_id: uuid.UUID | None = None,
        **kwargs: Any,
    ) -> None:
        run_id_str = str(run_id)
        with self._lock:
            node_info = self.node_timers.pop(run_id_str, None)
        masked_error = self._sanitize_error(error)
        node_entry: dict[str, Any] | None = None
        if node_info:
            latency_ms = round((time.perf_counter() - node_info["start"]) * 1000, 2)
            node_entry = {
                "node": node_info["node"],
                "latency_ms": latency_ms,
                "status": "error",
                "error": masked_error,
            }

        with self._lock:
            if node_entry is not None:
                self.nodes_executed.append(node_entry)
            should_finalize = (self.root_run_id is not None and run_id_str == self.root_run_id) or (
                self.root_run_id is None and parent_run_id is None
            )

        if should_finalize:
            self._finalize_and_save(status="error", error_message=masked_error)

    def on_tool_start(
        self,
        serialized: dict[str, Any] | None,
        input_str: str,
        *,
        run_id: uuid.UUID,
        parent_run_id: uuid.UUID | None = None,
        tags: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
        inputs: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        tool_name = (serialized or {}).get("name") or "unnamed_tool"
        args_payload = inputs if inputs is not None else input_str
        timer_entry = {
            "tool_name": tool_name,
            "start": time.perf_counter(),
            "arguments": mask_sensitive_data(args_payload),
        }
        with self._lock:
            self.tool_timers[str(run_id)] = timer_entry

    def on_tool_end(
        self,
        output: Any,
        *,
        run_id: uuid.UUID,
        parent_run_id: uuid.UUID | None = None,
        **kwargs: Any,
    ) -> None:
        run_id_str = str(run_id)
        with self._lock:
            tool_info = self.tool_timers.pop(run_id_str, None)
        if tool_info:
            latency_ms = round((time.perf_counter() - tool_info["start"]) * 1000, 2)
            tool_entry = {
                "tool_name": tool_info["tool_name"],
                "arguments": tool_info["arguments"],
                "output": mask_sensitive_data(output),
                "latency_ms": latency_ms,
                "status": "success",
            }
            with self._lock:
                self.tool_calls.append(tool_entry)

    def on_tool_error(
        self,
        error: BaseException,
        *,
        run_id: uuid.UUID,
        parent_run_id: uuid.UUID | None = None,
        **kwargs: Any,
    ) -> None:
        run_id_str = str(run_id)
        with self._lock:
            tool_info = self.tool_timers.pop(run_id_str, None)
        if tool_info:
            latency_ms = round((time.perf_counter() - tool_info["start"]) * 1000, 2)
            tool_entry = {
                "tool_name": tool_info["tool_name"],
                "arguments": tool_info["arguments"],
                "output": None,
                "latency_ms": latency_ms,
                "status": "error",
                "error": self._sanitize_error(error),
            }
            with self._lock:
                self.tool_calls.append(tool_entry)

    def on_retriever_start(
        self,
        serialized: dict[str, Any] | None,
        query: str,
        *,
        run_id: uuid.UUID,
        parent_run_id: uuid.UUID | None = None,
        tags: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        """Capture start time and query for vector store retriever (UC-02 / K3)."""
        timer_entry = {
            "query": query,
            "start": time.perf_counter(),
        }
        with self._lock:
            self.retriever_timers[str(run_id)] = timer_entry

    def on_retriever_end(
        self,
        documents: list[Document],
        *,
        run_id: uuid.UUID,
        parent_run_id: uuid.UUID | None = None,
        **kwargs: Any,
    ) -> None:
        """Capture retrieved citations with exact metadata schema (UC-02 / K3)."""
        run_id_str = str(run_id)
        with self._lock:
            ret_info = self.retriever_timers.pop(run_id_str, None)
        latency_ms = None
        query = ""
        if ret_info:
            query = ret_info.get("query", "")
            latency_ms = round((time.perf_counter() - ret_info["start"]) * 1000, 2)

        self.record_retrieval(query=query, documents=documents, latency_ms=latency_ms)

    def on_retriever_error(
        self,
        error: BaseException,
        *,
        run_id: uuid.UUID,
        parent_run_id: uuid.UUID | None = None,
        **kwargs: Any,
    ) -> None:
        run_id_str = str(run_id)
        with self._lock:
            ret_info = self.retriever_timers.pop(run_id_str, None)
        latency_ms = 0.0
        query = ""
        if ret_info:
            query = ret_info.get("query", "")
            latency_ms = round((time.perf_counter() - ret_info["start"]) * 1000, 2)

        retrieval_entry: dict[str, Any] = {
            "query": mask_sensitive_data(query),
            "documents_count": 0,
            "documents": [],
            "latency_ms": latency_ms,
            "status": "error",
            "error": self._sanitize_error(error),
        }
        with self._lock:
            self.rag_retrieval = retrieval_entry
            self.rag_retrievals.append(retrieval_entry)

    def _record_llm_start(
        self,
        run_id: uuid.UUID,
        serialized: dict[str, Any] | None,
        metadata: dict[str, Any] | None,
        kwargs: dict[str, Any],
    ) -> None:
        meta = metadata or {}
        params = kwargs.get("invocation_params") or {}
        model_name = (
            meta.get("ls_model_name") or meta.get("model_name") or params.get("model_name") or params.get("model")
        )
        timer_entry = {
            "model_name": str(model_name) if model_name else None,
            "start": time.perf_counter(),
        }
        with self._lock:
            self.llm_timers[str(run_id)] = timer_entry

    def on_chat_model_start(
        self,
        serialized: dict[str, Any],
        messages: list[list[Any]],
        *,
        run_id: uuid.UUID,
        parent_run_id: uuid.UUID | None = None,
        tags: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        self._record_llm_start(run_id, serialized, metadata, kwargs)

    def on_llm_start(
        self,
        serialized: dict[str, Any] | None,
        prompts: list[str],
        *,
        run_id: uuid.UUID,
        parent_run_id: uuid.UUID | None = None,
        tags: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        self._record_llm_start(run_id, serialized, metadata, kwargs)

    def on_llm_end(
        self,
        response: LLMResult,
        *,
        run_id: uuid.UUID,
        parent_run_id: uuid.UUID | None = None,
        **kwargs: Any,
    ) -> None:
        with self._lock:
            llm_info = self.llm_timers.pop(str(run_id), None)
        latency_ms = round((time.perf_counter() - llm_info["start"]) * 1000, 2) if llm_info else 0.0

        # 1. Check llm_output token usage
        usage = (response.llm_output or {}).get("token_usage") or {}
        prompt_tokens = int(usage.get("prompt_tokens") or 0)
        completion_tokens = int(usage.get("completion_tokens") or 0)
        total_tokens = int(usage.get("total_tokens") or (prompt_tokens + completion_tokens))

        # 2. Check generation usage metadata if llm_output is empty
        if total_tokens == 0 and response.generations:
            for gen_list in response.generations:
                for gen in gen_list:
                    gen_meta = getattr(gen, "message", None)
                    if gen_meta and hasattr(gen_meta, "usage_metadata") and gen_meta.usage_metadata:
                        u = gen_meta.usage_metadata
                        in_tok = int(u.get("input_tokens") or 0)
                        out_tok = int(u.get("output_tokens") or 0)
                        prompt_tokens += in_tok
                        completion_tokens += out_tok
                        total_tokens += int(u.get("total_tokens") or (in_tok + out_tok))

        model_name = (
            (llm_info or {}).get("model_name")
            or (response.llm_output or {}).get("model_name")
            or _extract_response_metadata_model(response)
            or self.model_name
        )
        llm_call_entry: dict[str, Any] = {
            "model_name": str(model_name),
            "latency_ms": latency_ms,
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": total_tokens,
            "status": "success",
        }

        calc = None
        if total_tokens > 0:
            calc = calculate_cost_details(
                model_name=str(model_name),
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
            )
            if calc.unpriced_model:
                llm_call_entry["unpriced_model"] = True

        masked_entry = mask_sensitive_data(llm_call_entry)

        with self._lock:
            if calc is not None:
                self.token_usage["prompt_tokens"] += prompt_tokens
                self.token_usage["completion_tokens"] += completion_tokens
                self.token_usage["total_tokens"] += total_tokens
                self._accumulated_cost_usd += calc.cost_usd
                self.token_usage["estimated_cost_usd"] = round(self._accumulated_cost_usd, 6)
                self.token_usage["token_usage_available"] = True
                if calc.unpriced_model:
                    self.token_usage["has_unpriced_model"] = True
                    unpriced_list = self.token_usage.setdefault("unpriced_models", [])
                    if calc.model_name not in unpriced_list:
                        unpriced_list.append(calc.model_name)

            self.llm_calls.append(masked_entry)

    def on_llm_error(
        self,
        error: BaseException,
        *,
        run_id: uuid.UUID,
        parent_run_id: uuid.UUID | None = None,
        **kwargs: Any,
    ) -> None:
        with self._lock:
            llm_info = self.llm_timers.pop(str(run_id), None)
        latency_ms = 0.0
        model_name = self.model_name
        if llm_info:
            latency_ms = round((time.perf_counter() - llm_info["start"]) * 1000, 2)
            model_name = llm_info.get("model_name") or self.model_name
        error_entry = {
            "model_name": model_name,
            "latency_ms": latency_ms,
            "status": "error",
            "error": self._sanitize_error(error),
        }
        with self._lock:
            self.llm_errors.append(error_entry)

    def record_ticket_event(self, event: str, info: dict[str, Any]) -> None:
        """One step of the ticket branch: created / deduplicated / looked_up / status_changed / blocked."""
        masked_entry = mask_sensitive_data({"branch": "ticket", "event": event, **info})
        with self._lock:
            self.ticket_events.append(masked_entry)

    def record_money_guard(self, findings: list[dict[str, Any]], replaced: bool) -> None:
        """The reply promised money or a perk (BizCare §6) and was replaced before sending."""
        masked_guard = mask_sensitive_data({"findings": findings, "reply_replaced": replaced})
        with self._lock:
            self.money_guard = masked_guard

    def _finalize_and_save(
        self,
        status: str = "success",
        error_message: str | None = None,
    ) -> dict[str, Any]:
        """Aggregate trace and persist to local JSONL."""
        sanitized_error_message = self._sanitize_error(error_message) if error_message else None

        with self._lock:
            if self.has_finished:
                return self.final_trace or {}
            raw_user_input = self.user_input

        masked_user_input = mask_sensitive_data(raw_user_input) if raw_user_input is not None else None

        with self._lock:
            if self.has_finished:
                return self.final_trace or {}

            self.end_time = time.perf_counter()
            self.total_latency_ms = round((self.end_time - self.start_time) * 1000, 2)

            # Record actual intent classification without fabricating a default intent
            intent_data = self.intent_classification

            # Build comprehensive trace payload
            trace_record: dict[str, Any] = {
                "run_id": self.run_id,
                "langfuse_trace_id": self.langfuse_trace_id,
                "node": "callback",
                "phase": self.phase,
                "workspace_id": self.workspace_id,
                "conversation_id": self.conversation_id,
                "timestamp": datetime.now(UTC).isoformat(),
                "status": status,
                "total_latency_ms": self.total_latency_ms,
                "intent_classification": intent_data,
                "nodes_executed": self.nodes_executed,
                "tool_calls": self.tool_calls,
                "token_usage": self.token_usage,
            }

            if self.llm_calls:
                trace_record["llm_calls"] = self.llm_calls

            if self.llm_errors:
                trace_record["llm_errors"] = self.llm_errors

            if self.embedding_calls:
                trace_record["embedding_calls"] = self.embedding_calls

            if self.rag_retrieval is not None:
                trace_record["retrieval"] = self.rag_retrieval

            if self.rag_retrievals:
                trace_record["retrievals"] = self.rag_retrievals

            if self.confirmations:
                trace_record["confirmations"] = self.confirmations

            if masked_user_input is not None:
                trace_record["input_message"] = masked_user_input

            if sanitized_error_message:
                trace_record["error"] = sanitized_error_message

            if self.ticket_events:
                trace_record["ticket_branch"] = self.ticket_events
            if self.money_guard is not None:
                trace_record["money_guard"] = self.money_guard
            if self.fast_path is not None:
                trace_record["fast_path"] = self.fast_path
            if self.compaction is not None:
                trace_record["compaction"] = self.compaction

            # Snapshot under lock so concurrent callbacks cannot mutate during deepcopy or after finalization
            trace_snapshot = copy.deepcopy(trace_record)
            self.has_finished = True
            self.final_trace = trace_snapshot

        # Persist to workspace-isolated storage outside the lock to avoid I/O contention or deadlocks
        try:
            submitted = submit_trace_task(
                _persist_run_trace,
                self.workspace_id,
                trace_snapshot,
                self.base_dir,
                sync=not self.async_save,
            )
            if not submitted:
                _persist_run_trace(
                    workspace_id=self.workspace_id,
                    trace_data=trace_snapshot,
                    base_dir=self.base_dir,
                )
        except Exception as e:
            sanitized = self._sanitize_error(e)
            logger.warning(
                "Failed to persist run trace: workspace_id=%s run_id=%s error=%s",
                self.workspace_id,
                self.run_id,
                sanitized,
                exc_info=True,
            )
            with self._lock:
                trace_snapshot["storage_error"] = sanitized

        return trace_snapshot
