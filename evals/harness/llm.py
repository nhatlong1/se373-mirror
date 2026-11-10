"""Create the model for evals: same provider selection as evals/uc03/tool_selection.py (EVAL_PROVIDER / EVAL_MODEL).

No API key -> LLMUnavailable. The runner then marks LLM-dependent suites as `blocked` and does NOT make up numbers.
"""

from __future__ import annotations

import os

from evals.harness.metrics import UsageCollector


class LLMUnavailable(RuntimeError):
    pass


def provider_name() -> str:
    explicit = os.getenv("EVAL_PROVIDER")
    if explicit:
        return explicit
    if os.getenv("OPENAI_API_KEY"):
        return "openai"
    if os.getenv("GOOGLE_API_KEY"):
        return "google"
    return ""


def make_model(collector: UsageCollector | None = None):
    """Return (model, name). `collector` is attached to the model to measure tokens per turn."""
    provider = provider_name()
    callbacks = [collector] if collector else None
    try:
        if provider == "openai":
            from langchain_openai import ChatOpenAI

            name = os.getenv("EVAL_MODEL") or os.getenv("OPENAI_MODEL", "gpt-4o-mini")
            kwargs = {"model": name, "temperature": 0, "max_retries": 10, "callbacks": callbacks}
            if os.getenv("OPENAI_BASE_URL"):
                kwargs["base_url"] = os.getenv("OPENAI_BASE_URL")
            if collector:
                collector.model_name = name
            return ChatOpenAI(**kwargs), f"openai:{name}"
        if provider == "google":
            from langchain_google_genai import ChatGoogleGenerativeAI

            name = os.getenv("EVAL_MODEL", "gemini-2.5-flash")
            if collector:
                collector.model_name = name
            return ChatGoogleGenerativeAI(model=name, temperature=0, callbacks=callbacks), f"google:{name}"
    except ImportError as exc:
        raise LLMUnavailable(f"thiếu thư viện {exc.name} cho provider {provider}") from exc
    raise LLMUnavailable("chưa có OPENAI_API_KEY hoặc GOOGLE_API_KEY (xem .env.example)")
