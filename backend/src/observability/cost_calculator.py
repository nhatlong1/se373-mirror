import json
import logging
import os
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from core.config import load_agent_config

logger = logging.getLogger(__name__)

# Pricing per 1,000,000 tokens (USD). A price list keyed by model name (data, not the model the agent uses:
# that one comes from OPENAI_MODEL / MODEL_ID in core/config.py).
# Format: model_key: (input_price_per_1m, output_price_per_1m)
MODEL_PRICING: dict[str, tuple[float, float]] = {
    # OpenAI Chat Models
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4o": (2.50, 10.00),
    "gpt-4.1-nano": (0.10, 0.40),
    "gpt-4.1-mini": (0.40, 1.60),
    "gpt-4.1": (2.00, 8.00),
    "gpt-5-nano": (0.05, 0.40),
    "gpt-5-mini": (0.25, 2.00),
    "gpt-5": (1.25, 10.00),
    "o3-mini": (1.10, 4.40),
    "o4-mini": (1.10, 4.40),
    "gpt-3.5-turbo": (0.50, 1.50),
    # OpenAI Embedding Models (input-only pricing)
    "text-embedding-3-small": (0.02, 0.0),
    "text-embedding-3-large": (0.13, 0.0),
    "text-embedding-ada-002": (0.10, 0.0),
    # Google Gemini Models
    "gemini-1.5-flash": (0.075, 0.30),
    "gemini-1.5-pro": (1.25, 5.00),
    "gemini-2.0-flash-lite": (0.075, 0.30),
    "gemini-2.0-flash": (0.10, 0.40),
    "gemini-2.5-flash-lite": (0.10, 0.40),
    "gemini-2.5-flash": (0.30, 2.50),
    "gemini-2.5-pro": (1.25, 10.00),
    # Anthropic Claude Models
    "claude-3-5-sonnet": (3.00, 15.00),
    "claude-3-5-haiku": (0.80, 4.00),
    "claude-3-7-sonnet": (3.00, 15.00),
    "claude-3-haiku": (0.25, 1.25),
    "claude-sonnet-4-5": (3.00, 15.00),
    "claude-sonnet-4": (3.00, 15.00),
    "claude-opus-4": (15.00, 75.00),
    "claude-haiku-4-5": (1.00, 5.00),
    # DeepSeek Models
    "deepseek-chat": (0.27, 1.10),
    "deepseek-reasoner": (0.55, 2.19),
    "deepseek-v3": (0.27, 1.10),
    "deepseek-r1": (0.55, 2.19),
    # Qwen Models
    "qwen-turbo": (0.05, 0.20),
    "qwen-plus": (0.40, 1.20),
    "qwen-max": (1.60, 6.40),
    "qwen-2.5-72b": (0.40, 1.20),
    "qwen-2.5": (0.30, 0.90),
    "qwen2.5": (0.30, 0.90),
    "qwen3": (0.20, 0.60),
    # Local / Self-Hosted Models & Sparse Encoders
    "local-model": (0.0, 0.0),
    "local/": (0.0, 0.0),
    "self-hosted": (0.0, 0.0),
    "ollama/": (0.0, 0.0),
    "vllm/": (0.0, 0.0),
    "embeddinggemma": (0.0, 0.0),
    "bge-": (0.0, 0.0),
    "multilingual-e5": (0.0, 0.0),
    "e5-": (0.0, 0.0),
    "nomic-embed": (0.0, 0.0),
    "mxbai-embed": (0.0, 0.0),
    "qdrant/bm25": (0.0, 0.0),
    "sparse_bm25": (0.0, 0.0),
    # Mock / Test Model
    "mock-model": (0.15, 0.60),
}

PRICING_OVERRIDES_ENV = "MODEL_PRICING_OVERRIDES"


@dataclass(frozen=True)
class CostCalculation:
    """Structured cost calculation result with explicit pricing availability indicator."""

    cost_usd: float
    model_name: str
    matched_key: str | None
    is_priced: bool

    @property
    def unpriced_model(self) -> bool:
        return not self.is_priced


def _parse_rate_pair(raw_key: str, raw_val: Any) -> tuple[float, float] | None:
    """Parse an operator pricing override entry into (input_per_1m, output_per_1m)."""
    if isinstance(raw_val, int | float) and not isinstance(raw_val, bool):
        in_rate = float(raw_val)
        if in_rate < 0:
            logger.warning("Ignoring negative pricing override for '%s'", raw_key)
            return None
        return (in_rate, 0.0)
    if isinstance(raw_val, list | tuple) and len(raw_val) == 2:
        try:
            in_rate = float(raw_val[0])
            out_rate = float(raw_val[1])
        except (TypeError, ValueError):
            logger.warning("Ignoring invalid pricing override tuple for '%s'", raw_key)
            return None
        if in_rate < 0 or out_rate < 0:
            logger.warning("Ignoring negative pricing override for '%s'", raw_key)
            return None
        return (in_rate, out_rate)
    if isinstance(raw_val, Mapping):
        try:
            in_rate = float(raw_val.get("input", raw_val.get("input_per_1m", 0.0)))
            out_rate = float(raw_val.get("output", raw_val.get("output_per_1m", 0.0)))
        except (TypeError, ValueError):
            logger.warning("Ignoring invalid pricing override mapping for '%s'", raw_key)
            return None
        if in_rate < 0 or out_rate < 0:
            logger.warning("Ignoring negative pricing override for '%s'", raw_key)
            return None
        return (in_rate, out_rate)
    logger.warning("Ignoring malformed pricing override for '%s'", raw_key)
    return None


def load_pricing_overrides() -> dict[str, tuple[float, float]]:
    """Load operator-configured per-model pricing overrides from MODEL_PRICING_OVERRIDES JSON env var."""
    raw = os.getenv(PRICING_OVERRIDES_ENV, "").strip()
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        logger.warning("Invalid JSON in %s; ignoring pricing overrides: %s", PRICING_OVERRIDES_ENV, exc.msg)
        return {}
    if not isinstance(parsed, dict):
        logger.warning("%s must be a JSON object mapping model names to rates; ignoring", PRICING_OVERRIDES_ENV)
        return {}

    overrides: dict[str, tuple[float, float]] = {}
    for raw_key, raw_val in parsed.items():
        if not isinstance(raw_key, str) or not raw_key.strip():
            continue
        pair = _parse_rate_pair(raw_key, raw_val)
        if pair is not None:
            overrides[raw_key.lower().strip()] = pair
    return overrides


_SELF_HOSTED_PREFIXES: tuple[str, ...] = ("ollama/", "vllm/", "local/")


def resolve_model_pricing(
    model_name: str,
    *,
    pricing_overrides: Mapping[str, Any] | None = None,
) -> tuple[str | None, tuple[float, float] | None]:
    """Resolve (matched_key, (input_per_1m, output_per_1m)) for a model name.

    Operator overrides take precedence over MODEL_PRICING; within each table, longest keys
    match first so specific model variants match before shorter prefixes.
    Explicit self-hosted prefixes (``ollama/``, ``vllm/``, ``local/``) take precedence over
    cloud model substrings in ``MODEL_PRICING``.
    Returns (None, None) when no pricing entry matches.
    """
    normalized_name = (model_name or load_agent_config().llm_model).lower().strip()
    if pricing_overrides is not None:
        effective_overrides: dict[str, tuple[float, float]] = {}
        for raw_key, raw_val in pricing_overrides.items():
            if not raw_key or not raw_key.strip():
                continue
            pair = _parse_rate_pair(raw_key, raw_val)
            if pair is not None:
                effective_overrides[raw_key.lower().strip()] = pair
    else:
        effective_overrides = load_pricing_overrides()

    for key in sorted(effective_overrides, key=len, reverse=True):
        if key in normalized_name:
            return key, effective_overrides[key]

    for prefix in _SELF_HOSTED_PREFIXES:
        if normalized_name.startswith(prefix):
            return prefix, MODEL_PRICING[prefix]

    for key in sorted(MODEL_PRICING, key=len, reverse=True):
        if key in normalized_name:
            return key, MODEL_PRICING[key]

    return None, None


def calculate_cost_details(
    model_name: str,
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
    *,
    pricing_overrides: Mapping[str, Any] | None = None,
) -> CostCalculation:
    """Calculate estimated cost in USD and return explicit pricing metadata.

    Unknown models never fall back silently to gpt-4o-mini rates: they log a warning
    and return $0.00 with ``is_priced=False`` (``unpriced_model=True``).
    """
    normalized_name = (model_name or load_agent_config().llm_model).lower().strip()
    matched_key, pricing = resolve_model_pricing(normalized_name, pricing_overrides=pricing_overrides)

    if pricing is None:
        logger.warning(
            "Unpriced model '%s': no rate found in MODEL_PRICING or %s; recording $0.00 cost",
            normalized_name,
            PRICING_OVERRIDES_ENV,
        )
        return CostCalculation(
            cost_usd=0.0,
            model_name=normalized_name,
            matched_key=None,
            is_priced=False,
        )

    input_price_per_m, output_price_per_m = pricing
    input_cost = (prompt_tokens / 1_000_000.0) * input_price_per_m
    output_cost = (completion_tokens / 1_000_000.0) * output_price_per_m

    return CostCalculation(
        cost_usd=round(input_cost + output_cost, 6),
        model_name=normalized_name,
        matched_key=matched_key,
        is_priced=True,
    )


def calculate_cost(
    model_name: str,
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
    *,
    pricing_overrides: Mapping[str, Any] | None = None,
) -> float:
    """Calculate estimated cost in USD based on model pricing per 1M tokens.

    Returns cost rounded to 6 decimal places, or 0.0 for unpriced models.
    """
    return calculate_cost_details(
        model_name=model_name,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        pricing_overrides=pricing_overrides,
    ).cost_usd
