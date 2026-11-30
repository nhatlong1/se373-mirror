# Chat endpoint specification

This document specifies the conversational customer interaction HTTP endpoint, data contracts, and agent execution lifecycle. The implementation resides in [src/api/v1/endpoints/chat.py](../../../../src/api/v1/endpoints/chat.py).

## Module overview

The `api.v1.endpoints.chat` module exposes the HTTP interface connecting client frontends directly to the conversational agent loop (`UC03Agent`). It accepts inbound customer messages, allocates execution run identifiers, dispatches execution to the tenant-scoped agent graph, and returns structured agent replies.

- Source path: [src/api/v1/endpoints/chat.py](../../../../src/api/v1/endpoints/chat.py)
- Dependencies: `uuid`, `datetime.UTC`, `datetime.datetime`, `fastapi.APIRouter`, `pydantic.Field`, [src/agents/uc03_agent/agent.py](../../../../src/agents/uc03_agent/agent.py), [src/core/base_schema.py](../../../../src/core/base_schema.py)

## Router instance: router

The module initializes an `APIRouter` instance mounted onto `api_v1_router` in [src/api/v1/router.py](../../../../src/api/v1/router.py) (documented in [v1 router](../router.md)).

```python
router = APIRouter()
```

## Class specification: ChatRequest

`ChatRequest` defines the inbound JSON body submitted by clients to send a message to the agent. The tenant workspace identifier is provided directly within this JSON payload body (`workspace_id`), rather than through the `X-Workspace-ID` HTTP header.

### Class attributes and fields

- `workspace_id` (`str`): Target tenant workspace identifier. Required.
- `session_id` (`str`): Client conversation session identifier. Required.
- `message` (`str`): Customer text message. Required.

### Schema in JSON format

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "title": "ChatRequest",
  "type": "object",
  "description": "Payload matching frontend ChatRequestPayload.",
  "properties": {
    "workspace_id": {
      "type": "string",
      "description": "Target tenant workspace ID"
    },
    "session_id": {
      "type": "string",
      "description": "Client session identifier"
    },
    "message": {
      "type": "string",
      "description": "Customer message text"
    }
  },
  "required": [
    "workspace_id",
    "session_id",
    "message"
  ],
  "additionalProperties": false
}
```

### Example payload

```json
{
  "workspace_id": "iron-viet-fitness",
  "session_id": "sess-user-9912",
  "message": "Tôi muốn hủy lịch tập ngày mai"
}
```

## Class specification: ChatResponse

`ChatResponse` defines the outbound JSON body returned to the client upon turn completion.

### Class attributes and fields

- `reply` (`str`): Agent customer-facing response text. Required.
- `timestamp` (`str`): ISO 8601 UTC timestamp marking completion of the turn. Required.
- `run_id` (`str`): Unique execution trace run identifier matching `run-{12-hex-chars}`. Required.
- `tool_calls_count` (`int`): Count of business API tools executed during the turn. Defaults to `0`.

### Schema in JSON format

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "title": "ChatResponse",
  "type": "object",
  "description": "Payload matching frontend ChatResponsePayload.",
  "properties": {
    "reply": {
      "type": "string",
      "description": "Agent response message"
    },
    "timestamp": {
      "type": "string",
      "description": "ISO 8601 UTC timestamp"
    },
    "run_id": {
      "type": "string",
      "description": "Execution trace or run identifier"
    },
    "tool_calls_count": {
      "type": "integer",
      "default": 0,
      "description": "Number of tool calls executed during turn"
    }
  },
  "required": [
    "reply",
    "timestamp",
    "run_id"
  ],
  "additionalProperties": false
}
```

### Example payload

```json
{
  "reply": "Dạ, em đã hủy lịch tập ngày mai của anh/chị thành công rồi ạ.",
  "timestamp": "2026-10-28T10:00:01.120000Z",
  "run_id": "run-a1b2c3d4e5f6",
  "tool_calls_count": 1
}
```

## Function specifications

### Function: get_agent

```python
def get_agent(workspace_id: str) -> UC03Agent:
    """Factory function for UC03Agent to allow lazy instantiation and test mocking."""
```

- Parameters:
  - `workspace_id` (`str`): Tenant workspace identifier.
- Return value:
  - `UC03Agent`: Initialized agent instance bound to the specified tenant.

### Function: send_chat_message

```python
@router.post("/chat/message", response_model=ChatResponse)
async def send_chat_message(payload: ChatRequest) -> ChatResponse:
    """Process incoming customer message through the UC-03 agent loop."""
```

- HTTP route: `POST /chat/message` (resolved to `/api/v1/chat/message` and `/api/chat/message`)
- Parameters:
  - `payload` (`ChatRequest`): Validated request body.
- Return value:
  - `ChatResponse`: Formatted response payload.
- Execution lifecycle:
  1. Generates execution run identifier: `run_id = f"run-{uuid.uuid4().hex[:12]}"`.
  2. Emits info log recording the target workspace, session ID, and run ID.
  3. Instantiates tenant agent via `get_agent(payload.workspace_id)`.
  4. Invokes synchronous agent loop: `agent.run(message=payload.message, session_id=payload.session_id, run_id=run_id)`. This call runs synchronously on the main event loop thread within the `async def` route handler.
  5. Extracts `reply` (falling back to default acknowledgment if empty) and `tool_calls_count`.
  6. Constructs and returns `ChatResponse`.
