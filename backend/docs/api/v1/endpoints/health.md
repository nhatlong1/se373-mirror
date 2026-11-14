# Health endpoint specification

This document specifies the health check and liveness probe HTTP endpoint. The implementation resides in [src/api/v1/endpoints/health.py](../../../../src/api/v1/endpoints/health.py).

## Module overview

The `api.v1.endpoints.health` module provides an unauthenticated liveness probe endpoint used by container orchestrators, load balancers, and external monitoring systems to verify application availability and version metadata.

- Source path: [src/api/v1/endpoints/health.py](../../../../src/api/v1/endpoints/health.py)
- Dependencies: `datetime.UTC`, `datetime.datetime`, `fastapi.APIRouter`, [src/core/config.py](../../../../src/core/config.py), [src/schemas/common.py](../../../../src/schemas/common.py)

## Router instance: router

The module initializes an `APIRouter` with OpenAPI tags `["health"]`.

```python
router = APIRouter(tags=["health"])
```

Mounted directly at the application root path in [src/main.py](../../../../src/main.py):

```python
app.include_router(health_router)
```

## Endpoint specification: GET /health

- Path: `/health`
- HTTP method: `GET`
- Summary: Health Check Probe
- Response model: [HealthResponse](../../schemas/common.md#class-specification-healthresponse)
- Authentication: Public, unauthenticated

### Function: health_check

```python
@router.get(
    "/health",
    response_model=HealthResponse,
    summary="Health Check Probe",
    description="Liveness probe returning application health and version.",
)
def health_check() -> HealthResponse:
    """Return service liveness status, version, and current UTC timestamp."""
```

- Parameters: None.
- Return value:
  - `HealthResponse`: Instance populated with `status="ok"`, `version=SETTINGS.app_version`, and current UTC timestamp.

### Response schema in JSON format

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "title": "HealthResponse",
  "type": "object",
  "description": "Payload schema for the /health liveness probe.",
  "properties": {
    "status": {
      "type": "string",
      "default": "ok",
      "description": "Service health status."
    },
    "version": {
      "type": "string",
      "description": "Application version."
    },
    "timestamp": {
      "type": "string",
      "format": "date-time",
      "description": "Timestamp in UTC."
    }
  },
  "required": [
    "version",
    "timestamp"
  ],
  "additionalProperties": false
}
```

### Example response payload

```json
{
  "status": "ok",
  "version": "0.1.0",
  "timestamp": "2026-10-28T10:00:00.000000Z"
}
```
