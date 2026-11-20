# Token cost calculation module specification

This document specifies the token usage pricing tables and financial cost estimation functions for LLM invocations. The implementation resides in [src/observability/cost_calculator.py](../../src/observability/cost_calculator.py).

## Module overview

The `observability.cost_calculator` module computes operational expenses in United States Dollars (USD) based on prompt token count, completion token count, and model family pricing rates.

- Source path: [src/observability/cost_calculator.py](../../src/observability/cost_calculator.py)
- Dependencies: None (pure Python standard library)

## Module-level constants

### Pricing table: MODEL_PRICING

A dictionary mapping model family identifier substrings to tuples of `(input_price_per_1m_tokens, output_price_per_1m_tokens)` in USD:

| Model identifier key | Input price per 1M tokens (USD) | Output price per 1M tokens (USD) |
|---|---|---|
| `gpt-4o-mini` | $0.15 | $0.60 |
| `gpt-4o` | $2.50 | $10.00 |
| `gpt-3.5-turbo` | $0.50 | $1.50 |
| `gemini-1.5-flash` | $0.075 | $0.30 |
| `gemini-1.5-pro` | $1.25 | $5.00 |
| `gemini-2.0-flash` | $0.10 | $0.40 |
| `claude-3-5-sonnet` | $3.00 | $15.00 |
| `claude-3-haiku` | $0.25 | $1.25 |
| `local-model` | $0.00 | $0.00 |
| `mock-model` | $0.15 | $0.60 |

### Fallback pricing: DEFAULT_MODEL_PRICING

`DEFAULT_MODEL_PRICING = (0.15, 0.60)`. Applied whenever an unlisted or unrecognized model identifier is supplied, ensuring reasonable cost estimation without crashing.

## Function specifications

### Function: calculate_cost

```python
def calculate_cost(
    model_name: str,
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
) -> float:
    """Calculate estimated cost in USD based on model pricing per 1M tokens.
    Returns cost rounded to 6 decimal places.
    """
```

- Parameters:
  - `model_name` (`str`): Name or identifier of the language model invoked. Defaults to `"gpt-4o-mini"` if empty or `None`.
  - `prompt_tokens` (`int`): Count of input tokens consumed. Defaults to `0`.
  - `completion_tokens` (`int`): Count of generated output tokens. Defaults to `0`.
- Return value:
  - `float`: Total estimated cost in USD, rounded to 6 decimal places.
- Calculation formula:
  $$\text{cost} = \left(\frac{\text{prompt\_tokens}}{1\,000\,000} \times \text{input\_rate}\right) + \left(\frac{\text{completion\_tokens}}{1\,000\,000} \times \text{output\_rate}\right)$$
