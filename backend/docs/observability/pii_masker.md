# PII masking module specification

This document specifies the personally identifiable information (PII) sanitization and credential masking mechanisms used across the observability harness. The implementation resides in [src/observability/pii_masker.py](../../src/observability/pii_masker.py).

## Module overview

The `observability.pii_masker` module strips sensitive user data, authentication credentials, and privacy-impacting identifiers before telemetry data is saved to disk or transmitted to external observability backends (such as Langfuse SDK v3). Masking occurs in-memory via dictionary key inspection and regular expression pattern matching.

- Source path: [src/observability/pii_masker.py](../../src/observability/pii_masker.py)
- Dependencies: `re`, `typing.Any`

## Module-level constants

### Sensitive keys: SENSITIVE_KEYS

A set of dictionary keys that indicate credential or authentication payloads:

```python
SENSITIVE_KEYS = {
    "access_token",
    "api_key",
    "secret",
    "app_secret",
    "password",
    "passwd",
    "auth_token",
    "authorization",
    "bearer_token",
    "private_key",
    "client_secret",
}
```

Any dictionary key matching an entry in `SENSITIVE_KEYS` or containing substrings `access_token`, `api_key`, `client_secret`, or `app_secret` has its value replaced with `"[REDACTED_SECRET]"`.

### Regex sanitization patterns: PATTERNS

A list of compiled regular expression and replacement string pairs:

| Pattern category | Target format | Replacement token |
|---|---|---|
| Bearer tokens | `Bearer\s+[a-zA-Z0-9_\-\.]{10,}` | `Bearer [REDACTED_SECRET]` |
| OpenAI API keys | `sk-[a-zA-Z0-9_\-]{15,}` | `[REDACTED_SECRET]` |
| GitHub tokens | `ghp_[a-zA-Z0-9]{15,}` | `[REDACTED_SECRET]` |
| Facebook Graph tokens | `EAAG[a-zA-Z0-9]{10,}` | `[REDACTED_SECRET]` |
| LangSmith personal tokens | `lsv2_pt_[a-zA-Z0-9_\-]{15,}` | `[REDACTED_SECRET]` |
| One-Time Passwords (OTP) | 4-6 digit numeric codes following keywords | `\1: [REDACTED_OTP]` |
| Passwords | Plain text passwords following keywords | `\1: [REDACTED_PASSWORD]` |
| Vietnamese Citizen ID (CCCD) | Exactly 12 contiguous digits (`(?<!\d)\d{12}(?!\d)`) | `[REDACTED_CCCD]` |
| Credit cards / bank accounts | 13-19 digits formatted or raw | `[REDACTED_CARD]` |
| Vietnamese phone numbers | 10 digits starting with `0` or `+84` | `[REDACTED_PHONE]` |
| Email addresses | Standard RFC 5322 email patterns | `[REDACTED_EMAIL]` |

## Function specifications

### Function: mask_string

```python
def mask_string(text: str) -> str:
    """Mask sensitive patterns in a text string."""
```

- Parameters:
  - `text` (`str`): Inbound raw text string.
- Return value:
  - `str`: Sanitized string with all matched patterns replaced by redaction tokens.
- Behavior:
  - If `text` is not an instance of `str`, returns `text` unmodified.
  - Sequentially applies each compiled pattern in `PATTERNS` to produce the final redacted text.

### Function: mask_sensitive_data

```python
def mask_sensitive_data(data: Any) -> Any:
    """Recursively sanitize dict, list, tuple, or string data.
    Designed for use standalone or as the regex fallback under make_external_trace_masker() in the Langfuse SDK v3 client.
    """
```

- Parameters:
  - `data` (`Any`): Arbitrary input payload (string, dictionary, list, tuple, set, or primitive).
- Return value:
  - `Any`: Sanitized copy of the input data structure with all sensitive keys and string patterns redacted.
- Behavior:
  - Strings: Passes string to `mask_string`.
  - Dictionaries: Iterates over keys. Keys matching password patterns produce `"[REDACTED_PASSWORD]"`, phone keywords produce `"[REDACTED_PHONE]"` (unless already masked), and credential keywords produce `"[REDACTED_SECRET]"`. Other values undergo recursive sanitization.
  - Lists, tuples, and sets: Recursively sanitizes every contained element, preserving collection types.
  - Primitives (integers, floats, booleans, `None`): Returned unmodified.
