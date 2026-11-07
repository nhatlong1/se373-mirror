# Knowledge base schemas module specification

This document specifies the request and response data validation models used by the knowledge base application programming interface (API) routes. The implementation resides in [src/schemas/kb.py](../../../src/schemas/kb.py).

## Module overview

The `schemas.kb` module defines structured payload schemas for batch directory ingestion, document version rollback, operation cancellation, and administrative state reconciliation. All models inherit from `BaseSchema`, enforcing whitespace stripping, alias population, and strict rejection of undocumented fields.

- Source path: [src/schemas/kb.py](../../../src/schemas/kb.py)
- Dependencies: `typing.Any`, `pydantic.Field`, [src/schemas/base.py](../../../src/schemas/base.py)

## Class specification: IngestDirectoryRequest

`IngestDirectoryRequest` defines the inbound JSON payload submitted to schedule recursive or flat batch document ingestion across a server-accessible filesystem directory.

### Class attributes and fields

- `dir_path` (`str`): Absolute or relative filesystem directory path on the server containing documents to ingest. Required.
- `recursive` (`bool`): Flag controlling whether to traverse nested subdirectories. Defaults to `True`.
- `actor` (`str`): Identity of the user, service, or automation trigger initiating the ingestion batch. Defaults to `"system"`.

### Schema in JSON format

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "title": "IngestDirectoryRequest",
  "type": "object",
  "description": "Payload for directory batch ingestion.",
  "properties": {
    "dir_path": {
      "type": "string",
      "description": "Absolute or relative path to directory on server."
    },
    "recursive": {
      "type": "boolean",
      "default": true,
      "description": "Whether to scan subdirectories recursively."
    },
    "actor": {
      "type": "string",
      "default": "system",
      "description": "Identity of actor initiating ingestion."
    }
  },
  "required": [
    "dir_path"
  ],
  "additionalProperties": false
}
```

### Example payload

```json
{
  "dir_path": "/var/data/policies",
  "recursive": true,
  "actor": "admin-portal"
}
```

## Class specification: RollbackRequest

`RollbackRequest` defines the inbound JSON payload submitted to restore an earlier indexed version of a document.

### Class attributes and fields

- `target_version` (`int`): Target historical version sequence number to restore. Constrained with `ge=1`. Required.
- `actor` (`str`): Identity of the user or system initiating the version rollback. Defaults to `"system"`.

### Schema in JSON format

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "title": "RollbackRequest",
  "type": "object",
  "description": "Payload for document version rollback.",
  "properties": {
    "target_version": {
      "type": "integer",
      "minimum": 1,
      "description": "Target version number to rollback to."
    },
    "actor": {
      "type": "string",
      "default": "system",
      "description": "Identity of actor initiating rollback."
    }
  },
  "required": [
    "target_version"
  ],
  "additionalProperties": false
}
```

### Example payload

```json
{
  "target_version": 2,
  "actor": "policy-manager"
}
```

## Class specification: CancelOperationResponse

`CancelOperationResponse` defines the outbound response payload returned when signaling cooperative cancellation for an active batch operation.

### Class attributes and fields

- `op_id` (`str`): Unique operation tracking identifier. Required.
- `cancelled` (`bool`): Boolean flag indicating whether the cooperative cancellation signal was accepted by the operations registry. Required.

### Schema in JSON format

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "title": "CancelOperationResponse",
  "type": "object",
  "description": "Response for operation cancellation.",
  "properties": {
    "op_id": {
      "type": "string",
      "description": "Operation identifier."
    },
    "cancelled": {
      "type": "boolean",
      "description": "Whether cancellation flag was successfully set."
    }
  },
  "required": [
    "op_id",
    "cancelled"
  ],
  "additionalProperties": false
}
```

### Example payload

```json
{
  "op_id": "op-c7a91f3e2b4d",
  "cancelled": true
}
```

## Class specification: ReconcileResponse

`ReconcileResponse` defines the outbound response payload returned following an administrative crash recovery and manifest reconciliation pass.

### Class attributes and fields

- `workspace_id` (`str | None`): Reconciled tenant workspace identifier, or `None` if reconciliation encompassed all workspaces. Defaults to `None`.
- `actor` (`str`): Identity of the initiator who triggered the reconciliation. Defaults to `"reconcile"`.
- `stats` (`dict[str, Any]`): Summary dictionary of reconciliation statistics including inspected documents, recovered operations, and state corrections. Defaults to an empty dictionary `{}`.

### Schema in JSON format

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "title": "ReconcileResponse",
  "type": "object",
  "description": "Response for administrative workspace reconciliation.",
  "properties": {
    "workspace_id": {
      "type": [
        "string",
        "null"
      ],
      "default": null,
      "description": "Reconciled workspace identifier."
    },
    "actor": {
      "type": "string",
      "default": "reconcile",
      "description": "Actor who initiated reconciliation."
    },
    "stats": {
      "type": "object",
      "additionalProperties": true,
      "description": "Reconciliation summary statistics."
    }
  },
  "required": [],
  "additionalProperties": false
}
```

### Example payload

```json
{
  "workspace_id": "iron-viet-fitness",
  "actor": "admin-cli",
  "stats": {
    "scanned": 12,
    "active": 10,
    "retracted": 2,
    "orphaned_cleaned": 0
  }
}
```
