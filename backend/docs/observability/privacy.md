# Privacy protection and PII masking index

This document outlines the privacy preservation strategies and personally identifiable information (PII) scrubbing rules implemented in [src/observability/pii_masker.py](../../src/observability/pii_masker.py).

## Detailed specification

For complete module-level constants, regex pattern definitions, and function signatures, consult the primary module document:

- [PII masking specification (pii_masker.md)](pii_masker.md)

## Core privacy requirements

1. In-memory data sanitization: Sensitive customer data and credentials must never reach disk storage or external network sockets.
2. Comprehensive coverage: Redacts authentication tokens, OTP codes, plain text passwords, Vietnamese Citizen Identity Cards (CCCD), credit cards, bank accounts, Vietnamese phone numbers, and email addresses.
3. Recursive sanitization: Sanitizes deeply nested data structures, dictionaries, lists, and string payloads.
4. Client-side integration: Passed to the Langfuse SDK v3 singleton client (`get_langfuse_client()` / `create_langfuse_handler()`) via `mask=make_external_trace_masker()` (routed through `security.hook.mask_for_trace` with `mask_sensitive_data` fallback), and flushed on shutdown via `flush_and_shutdown()` in [src/main.py](../../src/main.py).
