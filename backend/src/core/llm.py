"""The one place that builds the chat model from AgentConfig (model, endpoint, key, timeout, and retries)."""

from __future__ import annotations

from typing import Any

from core.config import AgentConfig, load_agent_config


def build_chat_model(
    config: AgentConfig | None = None,
    *,
    model: str | None = None,
    temperature: float = 0.0,
) -> Any:
    """ChatOpenAI for an OpenAI-compatible endpoint (OpenAI, Groq, a local server...)."""
    from langchain_openai import ChatOpenAI

    cfg = config or load_agent_config()
    kwargs: dict[str, Any] = {
        "model": model or cfg.llm_model,
        "temperature": temperature,
        "timeout": cfg.llm_timeout_seconds,
        "max_retries": cfg.llm_max_retries,
    }
    if cfg.llm_base_url:
        kwargs["base_url"] = cfg.llm_base_url
    if cfg.llm_api_key:
        kwargs["api_key"] = cfg.llm_api_key
    return ChatOpenAI(**kwargs)
