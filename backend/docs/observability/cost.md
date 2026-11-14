# Token cost calculation index

This document outlines the pricing rules and token cost calculation strategies implemented in [src/observability/cost_calculator.py](../../src/observability/cost_calculator.py).

## Detailed specification

For complete pricing tables and function specifications, consult the primary module document:

- [Cost calculator specification (cost_calculator.md)](cost_calculator.md)

## Operational parameters

- Pricing basis: Per 1,000,000 tokens for prompt and completion generation in USD.
- Supported providers: OpenAI (`gpt-4o-mini`, `gpt-4o`, `gpt-3.5-turbo`), Google Gemini (`gemini-1.5-flash`, `gemini-1.5-pro`, `gemini-2.0-flash`), and Anthropic Claude (`claude-3-5-sonnet`, `claude-3-haiku`).
- Default rate: `$0.15` per 1M input tokens and `$0.60` per 1M output tokens.
- Precision: Output floats are rounded to 6 decimal places.
