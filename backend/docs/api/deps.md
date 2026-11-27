# Dependency injection module specification

This document specifies the FastAPI dependency injection providers that extract, validate, and inject tenant workspace context across HTTP route handlers. The implementation resides in [src/api/deps.py](../../src/api/deps.py).

## Module overview

The `api.deps` module establishes centralized dependency providers for multi-tenant isolation. It defines header constants, regular expression validation rules, and helper functions that guarantee incoming requests carry valid tenant identifiers before route controllers execute.

- Source path: [src/api/deps.py](../../src/api/deps.py)
- Dependencies: `fastapi.Header`, `starlette.requests.Request`, [src/api/v1/ports.py](../../src/api/v1/ports.py), [src/core/config.py](../../src/core/config.py), [src/core/exceptions.py](../../src/core/exceptions.py), [src/schemas/common.py](../../src/schemas/common.py) (with lazy runtime instantiation of [src/services/knowledge/service.py](../../src/services/knowledge/service.py))

## Module-level constants

The module uses two configuration constants:

- `HEADER_WORKSPACE_ID`: `"X-Workspace-ID"`. The canonical HTTP header key used by clients to designate the target tenant workspace.
- `WORKSPACE_ID_RE` (imported from `core.config`): Compiled regular expression `^[a-z0-9][a-z0-9-]{1,58}[a-z0-9]$`. Restricts workspace identifiers to 3-60 characters consisting of lowercase alphanumeric ASCII characters and hyphens (`-`), starting and ending with an alphanumeric character. This matches the SeaweedFS S3 bucket naming rules enforced by downstream persistence layers (`DocumentStore` and `VectorStore`).

## Function specifications

### Function: _validate_workspace_id

```python
def _validate_workspace_id(raw_id: str) -> str:
    """Validate and clean tenant workspace ID format.

    Args:
        raw_id: Non-empty string containing workspace ID.

    Returns:
        Stripped valid workspace identifier.

    Raises:
        BadRequestError: If the format fails WORKSPACE_ID_RE validation.
    """
```

- Parameters:
  - `raw_id` (`str`): Raw string containing the workspace identifier.
- Return value:
  - `str`: The whitespace-stripped, validated workspace identifier.
- Exceptions raised:
  - `BadRequestError`: Raised with HTTP status 400 when `raw_id` does not match `WORKSPACE_ID_RE` (3-60 lowercase alphanumeric characters and hyphens, starting and ending with alphanumeric). Includes an `invalid_params` entry targeting `header.X-Workspace-ID`.

### Function: get_tenant_context

```python
def get_tenant_context(
    x_workspace_id: str | None = Header(
        default=None,
        alias=HEADER_WORKSPACE_ID,
        description="Tenant workspace identifier header.",
    ),
) -> TenantContext:
    """Extract and validate tenant workspace context from HTTP headers.

    Args:
        x_workspace_id: Header value containing tenant workspace ID.

    Returns:
        Validated TenantContext instance.

    Raises:
        BadRequestError: If the header is missing, empty, or format is invalid.
    """
```

- Parameters:
  - `x_workspace_id` (`str | None`): Injected from the HTTP request header `X-Workspace-ID`.
- Return value:
  - `TenantContext`: A validated context instance containing the cleaned `workspace_id`.
- Exceptions raised:
  - `BadRequestError`: Raised with HTTP status 400 if the header is missing or empty (`"Header is required and cannot be empty"`), or if the format fails regular expression validation.
- Operational usage:
  - Extracts workspace context from the `X-Workspace-ID` header. Active conversational endpoints (such as `POST /api/v1/chat/message`) currently extract `workspace_id` directly from the request JSON body (`ChatRequest.workspace_id`) rather than consuming this header dependency.

### Function: get_optional_tenant_context

```python
def get_optional_tenant_context(
    x_workspace_id: str | None = Header(
        default=None,
        alias=HEADER_WORKSPACE_ID,
        description="Optional tenant workspace identifier header.",
    ),
) -> TenantContext | None:
    """Extract optional tenant workspace context when not strictly required."""
```

- Parameters:
  - `x_workspace_id` (`str | None`): Injected from the HTTP request header `X-Workspace-ID`.
- Return value:
  - `TenantContext | None`: Returns `None` if the header is omitted or empty. Returns a validated `TenantContext` if present and valid.
- Exceptions raised:
  - `BadRequestError`: Raised if the header is non-empty but fails `WORKSPACE_ID_RE` format checks.

### Function: get_knowledge_service

```python
def get_knowledge_service(request: Request) -> KnowledgeServiceProtocol:
    """Dependency provider returning singleton or app-state KnowledgeServiceProtocol instance."""
```

- Parameters:
  - `request` (`Request`): Injected Starlette/FastAPI request context.
- Return value:
  - `KnowledgeServiceProtocol`: The active knowledge domain service port instance.
- Operational usage:
  - Inspects `request.app.state.knowledge_service`. If configured during application startup (including admission gate workers and startup crash recovery), that pre-configured instance is returned.
  - If absent or uninitialized, lazily instantiates the concrete `KnowledgeService` implementation, caches it, and returns it as `KnowledgeServiceProtocol` via `_knowledge_service_instance`.
- Exceptions raised: None.

