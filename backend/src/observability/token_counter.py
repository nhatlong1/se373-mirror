"""Token usage of the LLM calls made inside the main workflow (UC-01 classify, UC-02 FAQ, UC-08 reviewer).

Passed as a callback to the orchestrator graph; LangChain hands it to every nested LLM call that does not set
its own callbacks. UC-03 sets its own tracer explicitly, so UC-03 calls are counted in the UC-03 trace line and
never twice. The trace explorer adds both lines of a run (de_tai_03 §4.4: token + estimated cost per message).
"""

from __future__ import annotations

import uuid
from typing import Any

from langchain_core.callbacks.base import BaseCallbackHandler
from langchain_core.outputs import LLMResult

from core.config import load_agent_config
from observability.cost_calculator import calculate_cost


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
        self.prompt_tokens = 0
        self.completion_tokens = 0
        self.llm_calls = 0
        self.cost_usd = 0.0
        self._models: dict[str, str] = {}

    def _remember_model(
        self,
        run_id: uuid.UUID,
        serialized: dict[str, Any] | None,
        metadata: dict[str, Any] | None,
        kwargs: dict[str, Any],
    ) -> None:
        params = kwargs.get("invocation_params") or {}
        name = (
            (metadata or {}).get("ls_model_name")
            or params.get("model_name")
            or params.get("model")
            or (serialized or {}).get("name")
        )
        if name:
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

    def on_llm_end(
        self, response: LLMResult, *, run_id: uuid.UUID, **kwargs: Any
    ) -> None:
        prompt, completion = _usage(response)
        model = (
            self._models.pop(str(run_id), None)
            or (response.llm_output or {}).get("model_name")
            or load_agent_config().llm_model
        )
        self.llm_calls += 1
        self.prompt_tokens += prompt
        self.completion_tokens += completion
        self.cost_usd += calculate_cost(model, prompt, completion)

    def as_dict(self) -> dict[str, Any]:
        return {
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "total_tokens": self.prompt_tokens + self.completion_tokens,
            "estimated_cost_usd": round(self.cost_usd, 6),
            "llm_calls": self.llm_calls,
        }
