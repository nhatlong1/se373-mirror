# HTTP endpoint index and catalogue

This document provides a catalogue of HTTP endpoints exposed by the BizCare backend application programming interface (API), linking to their modular specifications organized by the `src` directory structure.

## Endpoint catalogue

The service exposes the following HTTP endpoints across root and versioned prefixes:

| Method | Canonical route | Alias route | Description | Modular documentation | Request schema | Response schema |
|---|---|---|---|---|---|---|
| GET | `/health` | None | Application liveness probe | [health.md](v1/endpoints/health.md) | None | [HealthResponse](schemas/common.md#class-specification-healthresponse) |
| POST | `/api/v1/chat/message` | `/api/chat/message` | Conversational customer turn handler | [chat.md](v1/endpoints/chat.md) | [ChatRequest](v1/endpoints/chat.md#class-specification-chatrequest) | [ChatResponse](v1/endpoints/chat.md#class-specification-chatresponse) |

## Source structure mapping

The endpoint layer implementation is partitioned according to the following file hierarchy:

- [src/api/deps.py](../../src/api/deps.py): Dependency injection providers for workspace context extraction and validation. Documented in [deps.md](deps.md).
- [src/api/v1/router.py](../../src/api/v1/router.py): Version 1 master router consolidating endpoint routers. Documented in [v1/router.md](v1/router.md).
- [src/api/v1/endpoints/health.py](../../src/api/v1/endpoints/health.py): Health check liveness probe handler. Documented in [v1/endpoints/health.md](v1/endpoints/health.md).
- [src/api/v1/endpoints/chat.py](../../src/api/v1/endpoints/chat.py): Customer chat turn handler and agent invocation. Documented in [v1/endpoints/chat.md](v1/endpoints/chat.md).

## Endpoint summaries

### 1. Health probe (/health)

- Path: `/health`
- HTTP method: `GET`
- Module: [src/api/v1/endpoints/health.py](../../src/api/v1/endpoints/health.py)
- Specification: [health.md](v1/endpoints/health.md)
- Access: Public unauthenticated probe
- Response: 200 OK with `status`, `version`, and `timestamp`.

### 2. Conversational chat (/api/v1/chat/message)

- Path: `/api/v1/chat/message` (canonical) and `/api/chat/message` (alias)
- HTTP method: `POST`
- Module: [src/api/v1/endpoints/chat.py](../../src/api/v1/endpoints/chat.py)
- Specification: [chat.md](v1/endpoints/chat.md)
- Payload: `ChatRequest` (`workspace_id`, `session_id`, `message`)
- Response: 200 OK with `ChatResponse` (`reply`, `timestamp`, `run_id`, `tool_calls_count`).
