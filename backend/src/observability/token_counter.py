"""Token usage of the LLM calls made inside the main workflow (UC-01 classify, UC-02 FAQ, UC-08 reviewer).

Passed as a callback to the orchestrator graph; LangChain hands it to every nested LLM call that does not set
its own callbacks. UC-03 sets its own tracer explicitly, so UC-03 calls are counted in the UC-03 trace line and
never twice. The trace explorer adds both lines of a run (de_tai_03 §4.4: token + estimated cost per message).
"""

from __future__ import annotations

import logging
import threading
import uuid
from typing import Any

from langchain_core.callbacks.base import BaseCallbackHandler
from langchain_core.outputs import LLMResult

from core.config import load_agent_config
from observability.cost_calculator import calculate_cost_details

logger = logging.getLogger(__name__)


def _usage(response: LLMResult) -> tuple[int, int]:
    usage = (response.llm_output or {}).get("token_usage") or {}
    prompt = int(usage.get("prompt_tokens") or 0)
    completion = int(usage.get("completion_tokens") or 0)
    if prompt or completion:
        return prompt, completion
    for gen_list in response.generations:
        for gen in gen_list:
            meta = getattr(getattr(gen, "message", None), "usage_metadata", None)
            if meta:
                prompt += int(meta.get("input_tokens") or 0)
                completion += int(meta.get("output_tokens") or 0)
    return prompt, completion


class TokenUsageCounter(BaseCallbackHandler):
    def __init__(self) -> None:
        super().__init__()
        self._lock = threading.Lock()
        self.prompt_tokens = 0
        self.completion_tokens = 0
        self.llm_calls = 0
        self.cost_usd = 0.0
        self.unpriced_models: list[str] = []
        self._models: dict[str, str] = {}

    def _remember_model(
        self,
        run_id: uuid.UUID,
        serialized: dict[str, Any] | None,
        metadata: dict[str, Any] | None,
        kwargs: dict[str, Any],
    ) -> None:
        params = kwargs.get("invocation_params") or {}
        name = (metadata or {}).get("ls_model_name") or params.get("model_name") or params.get("model")
        if name:
            with self._lock:
                self._models[str(run_id)] = str(name)

    def on_chat_model_start(
        self,
        serialized: dict[str, Any],
        messages: list[list[Any]],
        *,
        run_id: uuid.UUID,
        metadata: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        self._remember_model(run_id, serialized, metadata, kwargs)

    def on_llm_start(
        self,
        serialized: dict[str, Any],
        prompts: list[str],
        *,
        run_id: uuid.UUID,
        metadata: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        self._remember_model(run_id, serialized, metadata, kwargs)

    def on_llm_end(self, response: LLMResult, *, run_id: uuid.UUID, **kwargs: Any) -> None:
        prompt, completion = _usage(response)
        response_model = (response.llm_output or {}).get("model_name")
        if not response_model:
            for gen_list in response.generations or ():
                for gen in gen_list or ():
                    msg = getattr(gen, "message", None)
                    meta = getattr(msg, "response_metadata", None) if msg is not None else None
                    if isinstance(meta, dict):
                        response_model = meta.get("model_name") or meta.get("model")
                        if response_model:
                            break
                if response_model:
                    break
        with self._lock:
            remembered_model = self._models.pop(str(run_id), None)
        model = remembered_model or response_model or load_agent_config().llm_model
        calc = calculate_cost_details(model, prompt, completion)
        newly_unpriced_model: str | None = None
        with self._lock:
            self.llm_calls += 1
            self.prompt_tokens += prompt
            self.completion_tokens += completion
            self.cost_usd += calc.cost_usd
            if calc.unpriced_model and calc.model_name not in self.unpriced_models:
                self.unpriced_models.append(calc.model_name)
                newly_unpriced_model = calc.model_name
        if newly_unpriced_model is not None:
            logger.warning(
                "Recorded unpriced LLM model; cost will be reported as 0",
                extra={
                    "run_id": str(run_id),
                    "model": newly_unpriced_model,
                    "prompt_tokens": prompt,
                    "completion_tokens": completion,
                },
            )

    def on_llm_error(
        self,
        error: BaseException,
        *,
        run_id: uuid.UUID,
        parent_run_id: uuid.UUID | None = None,
        **kwargs: Any,
    ) -> None:
        with self._lock:
            model = self._models.pop(str(run_id), None)
        logger.error(
            "LLM call failed (%s)",
            type(error).__name__,
            extra={
                "run_id": str(run_id),
                "parent_run_id": str(parent_run_id) if parent_run_id is not None else None,
                "model": model,
                "error_type": type(error).__name__,
            },
        )

    def as_dict(self) -> dict[str, Any]:
        with self._lock:
            payload: dict[str, Any] = {
                "prompt_tokens": self.prompt_tokens,
                "completion_tokens": self.completion_tokens,
                "total_tokens": self.prompt_tokens + self.completion_tokens,
                "estimated_cost_usd": round(self.cost_usd, 6),
                "llm_calls": self.llm_calls,
            }
            if self.unpriced_models:
                payload["has_unpriced_model"] = True
                payload["unpriced_models"] = list(self.unpriced_models)
            return payload
