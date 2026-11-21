"""Create the model for evals: same provider selection as evals/uc03/tool_selection.py (EVAL_PROVIDER / EVAL_MODEL).

No API key -> LLMUnavailable. The runner then marks LLM-dependent suites as `blocked` and does NOT make up numbers.
"""

from __future__ import annotations

import os

from evals.harness.metrics import UsageCollector


DEFAULT_LLM_TIMEOUT_S = 120.0
DEFAULT_LLM_MAX_RETRIES = 2


class LLMUnavailable(RuntimeError):
    pass


def _parse_positive_float(env_name: str, default: float) -> float:
    raw = os.getenv(env_name)
    if raw is None or not raw.strip():
        return default
    try:
        val = float(raw)
    except ValueError as exc:
        raise ValueError(f"{env_name} must be a positive number, got {raw!r}") from exc
    if val <= 0:
        raise ValueError(f"{env_name} must be > 0, got {raw!r}")
    return val


def _parse_positive_int(env_name: str, default: int) -> int:
    raw = os.getenv(env_name)
    if raw is None or not raw.strip():
        return default
    try:
        val = int(raw)
    except ValueError as exc:
        raise ValueError(f"{env_name} must be a positive integer, got {raw!r}") from exc
    if val <= 0:
        raise ValueError(f"{env_name} must be > 0, got {raw!r}")
    return val


def provider_name() -> str:
    explicit = os.getenv("EVAL_PROVIDER")
    if explicit:
        return explicit
    if os.getenv("OPENAI_API_KEY"):
        return "openai"
    if os.getenv("GOOGLE_API_KEY"):
        return "google"
    return ""


def make_model(collector: UsageCollector | None = None, session_id: str | None = None):
    """Return (model, name). `collector` is attached to the model to measure tokens per turn."""
    provider = provider_name()
    callbacks = [collector] if collector else None
    timeout = _parse_positive_float("EVAL_LLM_TIMEOUT_S", DEFAULT_LLM_TIMEOUT_S)
    max_retries = _parse_positive_int("EVAL_LLM_MAX_RETRIES", DEFAULT_LLM_MAX_RETRIES)
    effective_session_id = (os.getenv("EVAL_SESSION_ID") or "").strip() or session_id
    try:
        if provider == "openai":
            from langchain_openai import ChatOpenAI

            name = os.getenv("EVAL_MODEL") or os.getenv("OPENAI_MODEL", "gpt-4o-mini")
            kwargs: dict = {
                "model": name,
                "temperature": 0,
                "timeout": timeout,
                "max_retries": max_retries,
                "callbacks": callbacks,
            }
            if effective_session_id:
                kwargs["default_headers"] = {"X-Session-Id": effective_session_id}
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
            return (
                ChatGoogleGenerativeAI(
                    model=name,
                    temperature=0,
                    timeout=timeout,
                    max_retries=max_retries,
                    callbacks=callbacks,
                ),
                f"google:{name}",
            )
    except ImportError as exc:
        raise LLMUnavailable(f"thiếu thư viện {exc.name} cho provider {provider}") from exc
    raise LLMUnavailable("chưa có OPENAI_API_KEY hoặc GOOGLE_API_KEY (xem .env.example)")
