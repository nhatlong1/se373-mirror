# API v1 master router specification

This document specifies the routing configuration for version 1 of the application programming interface (API). The implementation resides in [src/api/v1/router.py](../../../src/api/v1/router.py).

## Module overview

The `api.v1.router` module aggregates all version 1 route definitions into a single `APIRouter` instance, `api_v1_router`. This instance is registered by the application entry point in [src/main.py](../../../src/main.py).

- Source path: [src/api/v1/router.py](../../../src/api/v1/router.py)
- Dependencies: `fastapi.APIRouter`, [src/api/v1/endpoints/chat.py](../../../src/api/v1/endpoints/chat.py), [src/api/v1/endpoints/kb.py](../../../src/api/v1/endpoints/kb.py)

## Router instance: api_v1_router

The module initializes and exposes the master version 1 router:

```python
api_v1_router = APIRouter()
api_v1_router.include_router(chat_router, tags=["Chat"])
api_v1_router.include_router(kb_router, prefix="/kb", tags=["Knowledge Base"])
```

### Attached sub-routers

- `chat_router`: Imported from [src/api/v1/endpoints/chat.py](../../../src/api/v1/endpoints/chat.py). Provides conversational messaging operations tagged under `"Chat"`. Documented in [chat.md](endpoints/chat.md).
- `kb_router`: Imported from [src/api/v1/endpoints/kb.py](../../../src/api/v1/endpoints/kb.py). Provides knowledge base document ingestion, indexing, and lifecycle operations under prefix `"/kb"`, tagged under `"Knowledge Base"`, enforcing workspace-owner RBAC and `X-Workspace-ID` validation across all attached `/kb` routes via its router-level `require_portal_owner` dependency. Documented in [kb.md](endpoints/kb.md).

### Application mount points

In [src/main.py](../../../src/main.py), `api_v1_router` is mounted under two URL prefixes:

1. Canonical prefix: `/api/v1` (`app.include_router(api_v1_router, prefix="/api/v1")`).
2. Legacy prefix: `/api` (`app.include_router(api_v1_router, prefix="/api")`), maintaining backward compatibility for existing client applications.
