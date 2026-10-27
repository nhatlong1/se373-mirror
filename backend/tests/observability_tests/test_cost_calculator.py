from observability.cost_calculator import calculate_cost


def test_calculate_cost_gpt4o_mini():
    # gpt-4o-mini: $0.15/1M input, $0.60/1M output
    cost = calculate_cost(
        "gpt-4o-mini", prompt_tokens=1_000_000, completion_tokens=1_000_000
    )
    assert round(cost, 2) == 0.75

    # Small token count
    small_cost = calculate_cost(
        "gpt-4o-mini", prompt_tokens=1000, completion_tokens=500
    )
    expected = (1000 / 1e6 * 0.15) + (500 / 1e6 * 0.60)
    assert small_cost == round(expected, 6)


def test_calculate_cost_gemini():
    # gemini-1.5-flash: $0.075/1M input, $0.30/1M output
    cost = calculate_cost(
        "gemini-1.5-flash", prompt_tokens=1_000_000, completion_tokens=1_000_000
    )
    assert round(cost, 3) == 0.375


def test_calculate_cost_zero_for_local():
    cost = calculate_cost("local-model", prompt_tokens=5000, completion_tokens=2000)
    assert cost == 0.0


def test_default_fallback_pricing():
    # Unknown model falls back to standard default pricing
    cost = calculate_cost(
        "unknown-future-model", prompt_tokens=1000, completion_tokens=1000
    )
    assert cost > 0.0
