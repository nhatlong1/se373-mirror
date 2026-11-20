from core.config import load_agent_config

# Pricing per 1,000,000 tokens (USD). A price list keyed by model name (data, not the model the agent uses:
# that one comes from OPENAI_MODEL / MODEL_ID in core/config.py).
# Format: model_key: (input_price_per_1m, output_price_per_1m)
MODEL_PRICING: dict[str, tuple[float, float]] = {
    # OpenAI Models
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4o": (2.50, 10.00),
    "gpt-3.5-turbo": (0.50, 1.50),
    # Google Gemini Models
    "gemini-1.5-flash": (0.075, 0.30),
    "gemini-1.5-pro": (1.25, 5.00),
    "gemini-2.0-flash": (0.10, 0.40),
    # Anthropic Claude Models
    "claude-3-5-sonnet": (3.00, 15.00),
    "claude-3-haiku": (0.25, 1.25),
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

    # Find matching pricing
    pricing = None
    for key, price_tuple in MODEL_PRICING.items():
        if key in normalized_name:
            pricing = price_tuple
            break

    if pricing is None:
        pricing = DEFAULT_MODEL_PRICING

    input_price_per_m, output_price_per_m = pricing

    input_cost = (prompt_tokens / 1_000_000.0) * input_price_per_m
    output_cost = (completion_tokens / 1_000_000.0) * output_price_per_m

    return round(input_cost + output_cost, 6)
