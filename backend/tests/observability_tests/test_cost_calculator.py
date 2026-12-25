import json
import logging

from observability.cost_calculator import (
    calculate_cost,
    calculate_cost_details,
    load_pricing_overrides,
)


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
    details = calculate_cost_details("local-model", prompt_tokens=5000, completion_tokens=2000)
    assert details.cost_usd == 0.0
    assert details.is_priced is True
    assert details.unpriced_model is False


def test_unknown_model_records_zero_cost_with_unpriced_flag_and_warning(caplog):
    with caplog.at_level(logging.WARNING, logger="observability.cost_calculator"):
        details = calculate_cost_details("unknown-future-model", prompt_tokens=1000, completion_tokens=1000)
    assert details.cost_usd == 0.0
    assert details.is_priced is False
    assert details.unpriced_model is True
    assert details.matched_key is None
    assert calculate_cost("unknown-future-model", prompt_tokens=1000, completion_tokens=1000) == 0.0
    assert any("Unpriced model 'unknown-future-model'" in rec.getMessage() for rec in caplog.records)


def test_expanded_pricing_catalog_embeddings_deepseek_qwen_and_self_hosted():
    # OpenAI embeddings
    assert calculate_cost("text-embedding-3-small", prompt_tokens=1_000_000) == 0.02
    assert calculate_cost("text-embedding-3-large", prompt_tokens=1_000_000) == 0.13
    assert calculate_cost("text-embedding-ada-002", prompt_tokens=1_000_000) == 0.10

    # DeepSeek
    assert calculate_cost("deepseek-chat", prompt_tokens=1_000_000, completion_tokens=1_000_000) == 1.37
    assert calculate_cost("deepseek-reasoner", prompt_tokens=1_000_000, completion_tokens=1_000_000) == 2.74
    assert calculate_cost("deepseek-r1", prompt_tokens=1_000_000, completion_tokens=1_000_000) == 2.74

    # Qwen
    assert calculate_cost("qwen-turbo", prompt_tokens=1_000_000, completion_tokens=1_000_000) == 0.25
    assert calculate_cost("qwen-plus", prompt_tokens=1_000_000, completion_tokens=1_000_000) == 1.60
    assert calculate_cost("qwen-max", prompt_tokens=1_000_000, completion_tokens=1_000_000) == 8.00
    assert calculate_cost("qwen-2.5-72b-instruct", prompt_tokens=1_000_000, completion_tokens=1_000_000) == 1.60

    # Local / self-hosted embeddings and models are explicitly priced at $0.00 (not unpriced)
    for self_hosted in ("embeddinggemma-2-text-270m", "ollama/qwen2.5:7b", "vllm/llama3", "Qdrant/bm25"):
        details = calculate_cost_details(self_hosted, prompt_tokens=2000, completion_tokens=500)
        assert details.cost_usd == 0.0
        assert details.is_priced is True
        assert details.unpriced_model is False


def test_operator_pricing_overrides_via_env_and_parameter(monkeypatch, caplog):
    overrides = {
        "custom-enterprise-embed": {"input": 0.50, "output": 0.0},
        "gpt-4o-mini": {"input": 1.00, "output": 2.00},
    }
    monkeypatch.setenv("MODEL_PRICING_OVERRIDES", json.dumps(overrides))

    custom = calculate_cost_details("custom-enterprise-embed-v2", prompt_tokens=1_000_000)
    assert custom.is_priced is True
    assert custom.cost_usd == 0.50

    overridden = calculate_cost_details("gpt-4o-mini", prompt_tokens=1_000_000, completion_tokens=1_000_000)
    assert overridden.is_priced is True
    assert overridden.cost_usd == 3.00

    # Explicit parameter override wins over env
    param_details = calculate_cost_details(
        "my-private-model",
        prompt_tokens=1_000_000,
        completion_tokens=500_000,
        pricing_overrides={"my-private-model": {"input": 2.0, "output": 4.0}},
    )
    assert param_details.is_priced is True
    assert param_details.cost_usd == 4.0

    # Malformed env JSON logs warning and falls back gracefully
    monkeypatch.setenv("MODEL_PRICING_OVERRIDES", "{bad-json")
    with caplog.at_level(logging.WARNING, logger="observability.cost_calculator"):
        assert load_pricing_overrides() == {}
    assert any("Invalid JSON in MODEL_PRICING_OVERRIDES" in rec.getMessage() for rec in caplog.records)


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
