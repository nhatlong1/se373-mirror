"""Measure tokens, cost and latency per reply (BizCare §7: mean and p95, for every use case)."""

from __future__ import annotations

import math
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

from langchain_core.callbacks.base import BaseCallbackHandler
from langchain_core.outputs import LLMResult

from observability.cost_calculator import calculate_cost


def percentile(values: list[float], p: float) -> float | None:
    """Nearest-rank percentile (p in 0..100). Empty -> None."""
    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, math.ceil(p / 100 * len(ordered)))
    return ordered[rank - 1]


def mean(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


@dataclass
class TurnUsage:
    """One handled turn (one customer message -> one reply)."""

    case_id: str
    latency_s: float = 0.0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    llm_calls: int = 0
    cost_usd: float = 0.0

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens


class UsageCollector(BaseCallbackHandler):
    """LangChain callback collecting the tokens of every LLM call in a turn. Attached to the model at creation."""

    def __init__(self, model_name: str = "") -> None:
        super().__init__()
        self.model_name = model_name
        self.current: TurnUsage | None = None

    def on_llm_end(self, response: LLMResult, **kwargs: Any) -> None:
        if self.current is None:
            return
        prompt = completion = 0
        usage = (response.llm_output or {}).get("token_usage") or {}
        prompt += int(usage.get("prompt_tokens", 0))
        completion += int(usage.get("completion_tokens", 0))
        if not (prompt or completion):  # LangChain mới: usage_metadata nằm trên message
            for generations in response.generations:
                for gen in generations:
                    meta = getattr(getattr(gen, "message", None), "usage_metadata", None) or {}
                    prompt += int(meta.get("input_tokens", 0))
                    completion += int(meta.get("output_tokens", 0))
        self.current.prompt_tokens += prompt
        self.current.completion_tokens += completion
        self.current.llm_calls += 1
        self.current.cost_usd += calculate_cost(self.model_name, prompt, completion)


@dataclass
class Meter:
    """Aggregate the TurnUsage of a whole suite."""

    collector: UsageCollector = field(default_factory=UsageCollector)
    turns: list[TurnUsage] = field(default_factory=list)

    def reset(self) -> None:
        """Clear accumulated turns for a new suite scope."""
        self.turns.clear()
        self.collector.current = None

    @contextmanager
    def turn(self, case_id: str) -> Iterator[TurnUsage]:
        usage = TurnUsage(case_id)
        self.collector.current = usage
        start = time.perf_counter()
        try:
            yield usage
        finally:
            usage.latency_s = time.perf_counter() - start
            self.collector.current = None
            self.turns.append(usage)

    def summary(self) -> dict[str, Any]:
        t = self.turns
        lat = [x.latency_s for x in t]
        tok = [float(x.total_tokens) for x in t]
        cost = [x.cost_usd for x in t]
        r = lambda v, n=4: None if v is None else round(v, n)  # noqa: E731
        slowest = sorted(t, key=lambda x: x.latency_s, reverse=True)[:5]
        return {
            "turns": len(t),
            "llm_calls": sum(x.llm_calls for x in t),
            "prompt_tokens": sum(x.prompt_tokens for x in t),
            "completion_tokens": sum(x.completion_tokens for x in t),
            "total_tokens": int(sum(tok)),
            "cost_usd_total": r(sum(cost), 6),
            "cost_usd_avg": r(mean(cost), 6),
            "cost_usd_p95": r(percentile(cost, 95), 6),
            "tokens_avg": r(mean(tok), 1),
            "tokens_p95": r(percentile(tok, 95), 1),
            "latency_s_avg": r(mean(lat)),
            "latency_s_p95": r(percentile(lat, 95)),
            "latency_s_max": r(max(lat)) if lat else None,
            "slowest_turns": [
                {"case_id": x.case_id, "latency_s": round(x.latency_s, 4), "llm_calls": x.llm_calls}
                for x in slowest
            ],
        }


def rate(passed: int, total: int) -> float | None:
    return None if total == 0 else round(passed / total, 4)
