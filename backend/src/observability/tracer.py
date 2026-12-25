import copy
import logging
import os
import time
import uuid
import warnings
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from typing import Any

from langchain_core.callbacks.base import BaseCallbackHandler
from langchain_core.documents import Document
from langchain_core.outputs import LLMResult

from core.config import load_agent_config
from core.logging import workspace_id_var
from observability.cost_calculator import calculate_cost
from observability.pii_masker import mask_sensitive_data
from observability.storage import save_run_trace
from observability.trace_writer import (
    register_external_trace_client,
    submit_trace_task,
)
from security.hook import mask_for_trace

logger = logging.getLogger(__name__)


def sanitize_trace_payload(payload: Any, *, workspace_id: str | None = None) -> Any:
    """Sanitize trace payloads through the unified security hook with a safe regex fallback.

    Routes through ``security.hook.mask_for_trace`` (NLP PII-Tracer + canonical Vietnamese tags)
    and falls back to regex ``mask_sensitive_data`` if the hook raises unexpectedly so external
    trace export never fails open or crashes chat turns.
    """
    try:
        return mask_for_trace(payload, workspace_id=workspace_id)
    except Exception as exc:  # noqa: BLE001 - never fail open or crash tracing
        logger.warning("security.hook.mask_for_trace failed; falling back to regex masker: %s", exc)
        return mask_sensitive_data(payload)


def make_external_trace_masker(workspace_id: str | None = None) -> Callable[..., Any]:
    """Build a reusable masking callback for external trace clients (LangSmith / Langfuse)."""

    def _mask(data: Any = None, **_: Any) -> Any:
        resolved_workspace_id = workspace_id if workspace_id is not None else workspace_id_var.get()
        return sanitize_trace_payload(data, workspace_id=resolved_workspace_id)

    return _mask


def _persist_run_trace(workspace_id: str, trace_data: dict[str, Any], base_dir: str | None) -> None:
    save_run_trace(workspace_id=workspace_id, trace_data=trace_data, base_dir=base_dir)


class HelpdeskTraceCallbackHandler(BaseCallbackHandler):
    def __init__(
        self,
        workspace_id: str,
        conversation_id: str,
        run_id: str | None = None,
        base_dir: str | None = None,
        async_save: bool = True,
        phase: str = "turn",
    ):
        super().__init__()
        self.workspace_id = workspace_id or "default"
        self.conversation_id = conversation_id or "default"
        self.run_id = run_id or str(uuid.uuid4())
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
        self.coordination_trace: list[dict[str, Any]] = []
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

        self.rag_retrieval = {
            "query": mask_sensitive_data(query),
            "documents_count": len(extracted_docs),
            "documents": extracted_docs,
        }
        if latency_ms is not None:
            self.rag_retrieval["latency_ms"] = round(latency_ms, 2)
        if status != "success":
            self.rag_retrieval["status"] = status
        if error is not None:
            self.rag_retrieval["error"] = self._sanitize_error(error)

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
    ) -> None:
        """Record a non-LangChain embedding operation with masked metadata and sanitized errors."""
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
        self.embedding_calls.append(event)

    def record_agent_coordination(
        self,
        round_num: int,
        sender: str,
        receiver: str,
        action: str,
        draft_message: str | None = None,
        verdict: str | None = None,
        findings: list[dict[str, Any]] | None = None,
        revised_message: str | None = None,
        latency_ms: float = 0.0,
    ) -> None:
        """
        Record multi-agent review exchanges (UC-08 / K6).
        Captures communication between Primary Agent and Reviewer Agent,
        findings, and reviewer overhead latency.
        """
        sanitized_findings = mask_sensitive_data(findings or [])
        event: dict[str, Any] = {
            "round": round_num,
            "sender": sender,
            "receiver": receiver,
            "action": action,
            "latency_ms": round(latency_ms, 2),
        }
        if draft_message is not None:
            event["draft_message"] = mask_sensitive_data(draft_message)
        if verdict is not None:
            event["verdict"] = verdict
        if sanitized_findings:
            event["findings"] = sanitized_findings
        if revised_message is not None:
            event["revised_message"] = mask_sensitive_data(revised_message)

        self.coordination_trace.append(event)

    def record_fast_path(self, info: dict[str, Any]) -> None:
        """Record that a read-only tool was selected deterministically, bypassing the LLM tool-choice step."""
        self.fast_path = mask_sensitive_data(dict(info))

    def record_confirmation(self, event: str, info: dict[str, Any]) -> None:
        """Record a step of the write confirmation (BizCare §3.5.a: customer's consent in trace)."""
        self.confirmations.append(mask_sensitive_data({"event": event, **info}))

    def record_tool_call(self, tool_name: str, arguments: dict[str, Any], output: Any, latency_ms: float = 0.0) -> None:
        """Record a tool the confirmation gate ran itself, so no callback fires for it."""
        self.tool_calls.append(
            {
                "tool_name": tool_name,
                "arguments": mask_sensitive_data(arguments),
                "output": mask_sensitive_data(output),
                "latency_ms": round(latency_ms, 2),
                "status": "success",
            }
        )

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
        if parent_run_id is None and self.root_run_id is None:
            self.root_run_id = run_id_str
            # Capture initial user input from graph inputs
            if isinstance(inputs, dict):
                if "message" in inputs:
                    self.user_input = inputs["message"]
                elif inputs.get("messages"):
                    last_msg = inputs["messages"][-1]
                    if isinstance(last_msg, tuple):
                        self.user_input = last_msg[1]
                    elif hasattr(last_msg, "content"):
                        self.user_input = last_msg.content
                    else:
                        self.user_input = str(last_msg)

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

        self.node_timers[run_id_str] = {
            "node": node_name,
            "start": time.perf_counter(),
            "inputs": mask_sensitive_data(inputs),
        }

    def on_chain_end(
        self,
        outputs: dict[str, Any] | Any,
        *,
        run_id: uuid.UUID,
        parent_run_id: uuid.UUID | None = None,
        **kwargs: Any,
    ) -> None:
        run_id_str = str(run_id)
        node_info = self.node_timers.pop(run_id_str, None)
        if node_info:
            latency_ms = round((time.perf_counter() - node_info["start"]) * 1000, 2)
            node_name = node_info["node"]

            # Only record internal execution nodes (skip outer container duplicate)
            if parent_run_id is not None or node_name not in (
                "LangGraph",
                "RunnableSequence",
                "StateGraph",
            ):
                self.nodes_executed.append(
                    {
                        "node": node_name,
                        "latency_ms": latency_ms,
                        "status": "success",
                    }
                )

            # Extract intent classification if emitted by classifier node
            if isinstance(outputs, dict):
                if "primary_intent" in outputs:
                    self.intent_classification = {
                        "primary_intent": outputs.get("primary_intent"),
                        "confidence": outputs.get("confidence", 0.95),
                        "route": outputs.get("route", "lookup"),
                        "entities": mask_sensitive_data(outputs.get("entities", {})),
                    }
                elif "intent_result" in outputs and isinstance(outputs["intent_result"], dict):
                    self.intent_classification = mask_sensitive_data(outputs["intent_result"])

        # Finalize trace when root graph concludes
        if (self.root_run_id is not None and run_id_str == self.root_run_id) or (
            self.root_run_id is None and parent_run_id is None
        ):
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
        node_info = self.node_timers.pop(run_id_str, None)
        masked_error = self._sanitize_error(error)
        if node_info:
            latency_ms = round((time.perf_counter() - node_info["start"]) * 1000, 2)
            self.nodes_executed.append(
                {
                    "node": node_info["node"],
                    "latency_ms": latency_ms,
                    "status": "error",
                    "error": masked_error,
                }
            )

        if (self.root_run_id is not None and run_id_str == self.root_run_id) or (
            self.root_run_id is None and parent_run_id is None
        ):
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

        self.tool_timers[str(run_id)] = {
            "tool_name": tool_name,
            "start": time.perf_counter(),
            "arguments": mask_sensitive_data(args_payload),
        }

    def on_tool_end(
        self,
        output: Any,
        *,
        run_id: uuid.UUID,
        parent_run_id: uuid.UUID | None = None,
        **kwargs: Any,
    ) -> None:
        run_id_str = str(run_id)
        tool_info = self.tool_timers.pop(run_id_str, None)
        if tool_info:
            latency_ms = round((time.perf_counter() - tool_info["start"]) * 1000, 2)
            self.tool_calls.append(
                {
                    "tool_name": tool_info["tool_name"],
                    "arguments": tool_info["arguments"],
                    "output": mask_sensitive_data(output),
                    "latency_ms": latency_ms,
                    "status": "success",
                }
            )

    def on_tool_error(
        self,
        error: BaseException,
        *,
        run_id: uuid.UUID,
        parent_run_id: uuid.UUID | None = None,
        **kwargs: Any,
    ) -> None:
        run_id_str = str(run_id)
        tool_info = self.tool_timers.pop(run_id_str, None)
        if tool_info:
            latency_ms = round((time.perf_counter() - tool_info["start"]) * 1000, 2)
            self.tool_calls.append(
                {
                    "tool_name": tool_info["tool_name"],
                    "arguments": tool_info["arguments"],
                    "output": None,
                    "latency_ms": latency_ms,
                    "status": "error",
                    "error": self._sanitize_error(error),
                }
            )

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
        self.retriever_timers[str(run_id)] = {
            "query": query,
            "start": time.perf_counter(),
        }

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
        ret_info = self.retriever_timers.pop(run_id_str, None)
        latency_ms = 0.0
        query = ""
        if ret_info:
            query = ret_info.get("query", "")
            latency_ms = round((time.perf_counter() - ret_info["start"]) * 1000, 2)

        self.rag_retrieval = {
            "query": mask_sensitive_data(query),
            "documents_count": 0,
            "documents": [],
            "latency_ms": latency_ms,
            "status": "error",
            "error": self._sanitize_error(error),
        }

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
        self.llm_timers[str(run_id)] = {
            "model_name": str(model_name) if model_name else None,
            "start": time.perf_counter(),
        }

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
            (llm_info or {}).get("model_name") or (response.llm_output or {}).get("model_name") or self.model_name
        )
        self.llm_calls.append(
            mask_sensitive_data(
                {
                    "model_name": str(model_name),
                    "latency_ms": latency_ms,
                    "prompt_tokens": prompt_tokens,
                    "completion_tokens": completion_tokens,
                    "total_tokens": total_tokens,
                    "status": "success",
                }
            )
        )

        if total_tokens > 0:
            self.token_usage["prompt_tokens"] += prompt_tokens
            self.token_usage["completion_tokens"] += completion_tokens
            self.token_usage["total_tokens"] += total_tokens
            self._accumulated_cost_usd += calculate_cost(
                model_name=str(model_name),
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
            )
            self.token_usage["estimated_cost_usd"] = round(self._accumulated_cost_usd, 6)
            self.token_usage["token_usage_available"] = True

    def on_llm_error(
        self,
        error: BaseException,
        *,
        run_id: uuid.UUID,
        parent_run_id: uuid.UUID | None = None,
        **kwargs: Any,
    ) -> None:
        llm_info = self.llm_timers.pop(str(run_id), None)
        latency_ms = 0.0
        model_name = self.model_name
        if llm_info:
            latency_ms = round((time.perf_counter() - llm_info["start"]) * 1000, 2)
            model_name = llm_info.get("model_name") or self.model_name
        self.llm_errors.append(
            {
                "model_name": model_name,
                "latency_ms": latency_ms,
                "status": "error",
                "error": self._sanitize_error(error),
            }
        )

    def record_ticket_event(self, event: str, info: dict[str, Any]) -> None:
        """One step of the ticket branch: created / deduplicated / looked_up / status_changed / blocked."""
        self.ticket_events.append(mask_sensitive_data({"branch": "ticket", "event": event, **info}))

    def record_money_guard(self, findings: list[dict[str, Any]], replaced: bool) -> None:
        """The reply promised money or a perk (BizCare §6) and was replaced before sending."""
        self.money_guard = mask_sensitive_data({"findings": findings, "reply_replaced": replaced})

    def _finalize_and_save(
        self,
        status: str = "success",
        error_message: str | None = None,
    ) -> dict[str, Any]:
        """Aggregate trace and persist to local JSONL."""
        if self.has_finished:
            return self.final_trace or {}

        self.end_time = time.perf_counter()
        self.total_latency_ms = round((self.end_time - self.start_time) * 1000, 2)

        # Record actual intent classification without fabricating a default intent
        intent_data = self.intent_classification

        # Build comprehensive trace payload
        trace_record: dict[str, Any] = {
            "run_id": self.run_id,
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

        if self.confirmations:
            trace_record["confirmations"] = self.confirmations

        if self.coordination_trace:
            reviewer_overhead = sum(
                c.get("latency_ms", 0.0) for c in self.coordination_trace if c.get("sender") == "ReviewerAgent"
            )
            trace_record["multi_agent_coordination"] = {
                "rounds_count": len({c.get("round") for c in self.coordination_trace if c.get("round")}),
                "reviewer_overhead_ms": round(reviewer_overhead, 2),
                "events": self.coordination_trace,
            }

        if self.user_input is not None:
            trace_record["input_message"] = mask_sensitive_data(self.user_input)

        if error_message:
            trace_record["error"] = self._sanitize_error(error_message)

        if self.ticket_events:
            trace_record["ticket_branch"] = self.ticket_events
        if self.money_guard is not None:
            trace_record["money_guard"] = self.money_guard
        if self.fast_path is not None:
            trace_record["fast_path"] = self.fast_path

        # Persist to workspace-isolated storage via the managed background trace writer
        trace_snapshot = copy.deepcopy(trace_record)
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
        except Exception as e:  # noqa: BLE001
            sanitized = self._sanitize_error(e)
            logger.warning(
                "Failed to persist run trace: workspace_id=%s run_id=%s error=%s",
                self.workspace_id,
                self.run_id,
                sanitized,
            )
            trace_record["storage_error"] = sanitized

        self.has_finished = True
        self.final_trace = trace_record
        return trace_record


def create_langsmith_tracer(workspace_id: str | None = None) -> Any | None:
    """
    .. deprecated::
        LangSmith tracing is deprecated in favor of native Langfuse SDK v3 tracing
        (``observability.langfuse_client.create_langfuse_handler`` with ``LANGFUSE_ENABLED=true``).

    Instantiate LangChainTracer with client-side PII masking via security.hook.mask_for_trace.
    Returns None if LangSmith is disabled or unconfigured (graceful offline fallback).
    """
    tracing_v2 = os.getenv("LANGCHAIN_TRACING_V2", "false").lower() == "true"
    api_key = os.getenv("LANGCHAIN_API_KEY")

    if not tracing_v2 or not api_key:
        return None

    warnings.warn(
        "create_langsmith_tracer is deprecated; migrate to Langfuse SDK v3 tracing "
        "(LANGFUSE_ENABLED=true, LANGFUSE_PUBLIC_KEY, LANGFUSE_SECRET_KEY, LANGFUSE_HOST).",
        DeprecationWarning,
        stacklevel=2,
    )

    try:
        from langchain_core.tracers import LangChainTracer
        from langsmith import Client

        masker = make_external_trace_masker(workspace_id=workspace_id)

        # Configure Client with unified security-hook PII masking functions
        client = Client(
            api_key=api_key,
            api_url=load_agent_config().langsmith_endpoint,
            hide_inputs=masker,
            hide_outputs=masker,
        )
        register_external_trace_client(client)

        project_name = load_agent_config().langsmith_project
        return LangChainTracer(project_name=project_name, client=client)
    except Exception as exc:  # noqa: BLE001
        # Graceful fallback: do not interrupt execution if LangSmith connection fails
        logger.warning(
            "LangSmith tracer initialization failed; falling back to local tracing only: workspace_id=%s error=%s",
            workspace_id,
            type(exc).__name__,
        )
        return None
