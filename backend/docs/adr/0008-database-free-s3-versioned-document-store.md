# Database-free S3 versioned document store

## Context

Knowledge Service requires durable storage for original document versions, lifecycle states, workspace document listings, and audit history. When Knowledge Service took shape, backend modules were developed in isolation with no shared backend core or database contract, and metadata volume per workspace remained modest.

## Decision

Persist all document metadata, version content bytes, workspace listings, and audit events directly as SeaweedFS S3 objects (`src/services/knowledge/document_store.py`, `src/services/knowledge/schemas.py`) without a relational or NoSQL database:

- **S3 object layout**: Each workspace bucket stores `index.json` (denormalized directory cache), `documents/{doc_key}/manifest.json` (mutable current state), `documents/{doc_key}/versions/{n:06d}/content` and `meta.json` (immutable version content and metadata written with `If-None-Match: *` via `IfNoneMatch="*"` as a cross-process guard), and `audit/{doc_key}/{utc_ts}-{event_id}.json` (append-only lifecycle audit trail).
- **Path-based `doc_id` and hashed `doc_key`**: Document identity is the Normalization Form C normalized relative POSIX path (`doc_id`). S3 keys hash `doc_id` with SHA-256 into `doc_key` to avoid long object paths and path enumeration in S3. Qdrant payloads keep readable `doc_id` directly for straightforward retrieval matching because read access to Qdrant already permits dumping all points.
- **State machine and tombstones**: Lifecycle transitions follow `NONE -> STORED -> ACTIVE -> RETRACTED -> DELETED`. Deletion requires passing through `RETRACTED` first because purging Qdrant points is a prerequisite step before deleting S3 content bytes. `DELETE` removes version content bytes while retaining `manifest.json`, `meta.json` (with `content_deleted_at`), and `audit/` tombstones as an accounting convention; re-ingesting a deleted path resurrects it at `latest_version + 1`.
- **In-place `rollback` with re-embedding**: `rollback` repoints `active_version` to `target_version` in place (without allocating version `N + 1`) and re-embeds from S3 content bytes.

## Considered options

- Relational or NoSQL database (such as PostgreSQL or SQLite): rejected for simplicity because adding a database requires another client library, an object-relational mapper or raw query layer, and schema management when no shared backend database existed.
- Keeping historical version vectors in Qdrant with query-time version filters: rejected to keep Qdrant collections lean on memory and avoid version filtering on every search.
- Allocating version `N + 1` on rollback: rejected to prevent redundant content copies and block accidental or intentional rollback loops from exhausting storage.

## Consequences

- Knowledge Service stays self-contained with zero additional database infrastructure.
- Single-object `index.json` lacks multi-process atomic transactions, requiring in-process `_WORKSPACE_INDEX_LOCKS` and `rebuild_index` reconciliation.
- Path-based `doc_id` means renaming or moving a file is treated as ingesting a new document plus retracting and deleting the old path.
- Retrospective trade-off: append-only `audit/` objects in S3 are cumbersome to query at scale and would fit better in a SQL database if a shared store is introduced later.
