from observability.cost_calculator import calculate_cost


def test_calculate_cost_gpt4o_mini():
    # gpt-4o-mini: $0.15/1M input, $0.60/1M output
    cost = calculate_cost("gpt-4o-mini", prompt_tokens=1_000_000, completion_tokens=1_000_000)
    assert round(cost, 2) == 0.75

    # Small token count
    small_cost = calculate_cost("gpt-4o-mini", prompt_tokens=1000, completion_tokens=500)
    expected = (1000 / 1e6 * 0.15) + (500 / 1e6 * 0.60)
    assert small_cost == round(expected, 6)


def test_calculate_cost_gemini():
    # gemini-1.5-flash: $0.075/1M input, $0.30/1M output
    cost = calculate_cost("gemini-1.5-flash", prompt_tokens=1_000_000, completion_tokens=1_000_000)
    assert round(cost, 3) == 0.375


def test_calculate_cost_zero_for_local():
    cost = calculate_cost("local-model", prompt_tokens=5000, completion_tokens=2000)
    assert cost == 0.0


def test_default_fallback_pricing():
    # Unknown model falls back to standard default pricing
    cost = calculate_cost("unknown-future-model", prompt_tokens=1000, completion_tokens=1000)
    assert cost > 0.0


def test_current_provider_models_and_longest_key_matching():
    # OpenAI: gpt-4.1-mini ($0.40/$1.60) vs gpt-4.1 ($2.00/$8.00)
    assert calculate_cost("gpt-4.1-mini-2025-04-14", prompt_tokens=1_000_000, completion_tokens=1_000_000) == 2.0
    assert calculate_cost("gpt-4.1-2025-04-14", prompt_tokens=1_000_000, completion_tokens=1_000_000) == 10.0

    # OpenAI: gpt-5-mini ($0.25/$2.00) vs gpt-5 ($1.25/$10.00)
    assert calculate_cost("gpt-5-mini", prompt_tokens=1_000_000, completion_tokens=1_000_000) == 2.25
    assert calculate_cost("gpt-5", prompt_tokens=1_000_000, completion_tokens=1_000_000) == 11.25

    # Gemini: gemini-2.5-flash-lite ($0.10/$0.40) vs gemini-2.5-flash ($0.30/$2.50) vs gemini-2.5-pro ($1.25/$10.00)
    assert calculate_cost("gemini-2.5-flash-lite", prompt_tokens=1_000_000, completion_tokens=1_000_000) == 0.5
    assert calculate_cost("gemini-2.5-flash", prompt_tokens=1_000_000, completion_tokens=1_000_000) == 2.8
    assert calculate_cost("gemini-2.5-pro", prompt_tokens=1_000_000, completion_tokens=1_000_000) == 11.25

    # Anthropic: claude-sonnet-4-5 ($3.00/$15.00), claude-3-5-haiku ($0.80/$4.00), claude-opus-4 ($15.00/$75.00)
    assert calculate_cost("claude-sonnet-4-5-20250929", prompt_tokens=1_000_000, completion_tokens=1_000_000) == 18.0
    assert calculate_cost("claude-3-5-haiku-20241022", prompt_tokens=1_000_000, completion_tokens=1_000_000) == 4.8
    assert calculate_cost("claude-opus-4-20250514", prompt_tokens=1_000_000, completion_tokens=1_000_000) == 90.0
