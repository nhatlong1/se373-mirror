# pii-tracer-client

Lightweight, PyTorch-free client for `PII-Tracer` running on `llama-server`.

## Features
- **Zero PyTorch or Transformers dependencies**: Uses only `numpy`, `tokenizers`, and `safetensors` (~30 MB vs 3+ GB footprint).
- **Self-contained**: Embeds classification heads (`heads.safetensors`), configuration (`pii_head_config.json`), and tokenizer (`tokenizer.json`).
- **Fast CPU execution**: Employs vectorised NumPy linear algebra and constrained BIOES Viterbi decoding.

## Installation

```bash
pip install .
# or
pip install numpy tokenizers safetensors
```

## Quick Start

```python
from pii_tracer_client import PiiTracerClient

client = PiiTracerClient(
    endpoint="http://oracle-vps-arm-1:8980",
    model="pii-tracer",
)

text = "Hi, I'm Daniel Whitfield. Reach me at daniels@meridiancap.com or 415-555-0123."

# Detect spans and sensitivity
spans, sensitivity = client.predict(text)
print(f"Sensitivity: {sensitivity:.4f}")
for span in spans:
    print(f"[{span.label}] {text[span.start:span.end]} ({span.score:.2f})")

# Mask text directly
masked = client.mask(text)
print(masked)
# Hi, I'm [PRIVATE_PERSON]. Reach me at [PRIVATE_EMAIL] or [PRIVATE_PHONE].
```
