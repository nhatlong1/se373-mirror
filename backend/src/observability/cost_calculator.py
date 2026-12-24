from core.config import load_agent_config

# Pricing per 1,000,000 tokens (USD). A price list keyed by model name (data, not the model the agent uses:
# that one comes from OPENAI_MODEL / MODEL_ID in core/config.py).
# Format: model_key: (input_price_per_1m, output_price_per_1m)
MODEL_PRICING: dict[str, tuple[float, float]] = {
    # OpenAI Models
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
    # Local Models / Mock
    "local-model": (0.0, 0.0),
    "mock-model": (0.15, 0.60),
}

DEFAULT_MODEL_PRICING = (0.15, 0.60)


def calculate_cost(
    model_name: str,
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
) -> float:
    """
    Calculate estimated cost in USD based on model pricing per 1M tokens.
    Returns cost rounded to 6 decimal places.
    """
    normalized_name = (model_name or load_agent_config().llm_model).lower().strip()

    # Find matching pricing (longest key first so specific variants match before prefixes)
    pricing = None
    for key in sorted(MODEL_PRICING, key=len, reverse=True):
        if key in normalized_name:
            pricing = MODEL_PRICING[key]
            break

    if pricing is None:
        pricing = DEFAULT_MODEL_PRICING

    input_price_per_m, output_price_per_m = pricing

    input_cost = (prompt_tokens / 1_000_000.0) * input_price_per_m
    output_cost = (completion_tokens / 1_000_000.0) * output_price_per_m

    return round(input_cost + output_cost, 6)
