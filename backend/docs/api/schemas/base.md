# Base schema module specification

This document details the base Pydantic schema configuration that enforces uniform validation rules across the backend. The implementation resides in [src/core/base_schema.py](../../../src/core/base_schema.py).

## Module overview

The `core.base_schema` module declares `BaseSchema`, the foundational Pydantic v2 model from which all project request payloads, response entities, domain models, and metadata objects inherit. It establishes global configuration settings governing whitespace handling, attribute aliasing, and extraneous field rejection.

- Source path: [src/core/base_schema.py](../../../src/core/base_schema.py)
- Dependencies: `pydantic.BaseModel`, `pydantic.ConfigDict`

## Class specification: BaseSchema

`BaseSchema` subclasses `pydantic.BaseModel` to provide a standardized `model_config` dictionary.

```python
class BaseSchema(BaseModel):
    """Base schema enforcing whitespace stripping and forbidding extra fields."""

    model_config = ConfigDict(
        str_strip_whitespace=True,
        populate_by_name=True,
        extra="forbid",
    )
```

### Configuration attributes

The class declares a single class attribute `model_config` initialized with `ConfigDict`:

- `str_strip_whitespace`: Enabled (`True`). Automatically strips leading and trailing whitespace characters from all inbound string fields before field-level validators execute. This prevents validation failures caused by stray whitespace or tab characters in HTTP headers and JSON bodies.
- `populate_by_name`: Enabled (`True`). Allows schemas to populate fields using either their internal Python attribute name or their external serialization alias.
- `extra`: Set to `"forbid"`. Strictly rejects any input dictionary keys not explicitly declared on the Pydantic model with a validation error (`extra_forbidden`). This prevents payload tampering, accidental field typos, and attribute injection.

### Schema in JSON format

The JSON Schema definition for `BaseSchema` is:

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "title": "BaseSchema",
  "type": "object",
  "description": "Base schema enforcing whitespace stripping and forbidding extra fields.",
  "properties": {},
  "additionalProperties": false
}
```
