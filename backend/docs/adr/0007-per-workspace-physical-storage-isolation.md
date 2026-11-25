# Per-workspace physical storage isolation

## Context

Multi-tenant Knowledge Service stores tenant documents in SeaweedFS (S3-compatible object storage) and vector indices in Qdrant. Both storage engines support single shared multi-tenant containers with logical partitioning as well as physically separated containers per tenant.

## Decision

Provision one dedicated SeaweedFS bucket (`ws-{workspace_id}`) and one dedicated Qdrant collection (`ws-{workspace_id}`) per workspace (`src/services/knowledge/document_store.py`, `src/services/knowledge/vector_store.py`). Mirroring standard per-tenant S3 buckets with matching per-tenant Qdrant collections keeps storage layout and operations simple. `validate_workspace_id` enforces `^[a-z0-9][a-z0-9-]{1,58}[a-z0-9]$` (`src/core/config.py`) so every workspace identifier maps injectively to a valid SeaweedFS bucket and Qdrant collection name.

## Considered options

- Single shared Qdrant collection with service-enforced tenant payload filtering and one S3 bucket with workspace key prefixes: rejected purely for simplicity. Qdrant supports efficient and accurate multi-tenancy on a single collection, so per-workspace collections reflect a simplicity preference rather than a capability limit in Qdrant.

## Consequences

- Tenant onboarding, deletion, and blast-radius isolation stay straightforward at the bucket and collection boundary.
- `workspace_id` inherits SeaweedFS S3 bucket naming restrictions (3 to 60 lowercase alphanumeric characters and hyphens, with no uppercase characters or underscores).
- Qdrant BM25 inverse document frequency (`Modifier.IDF`) computes per workspace corpus as a consequence of separate collections.
- Consolidating into a shared Qdrant collection later if workspace counts grow large requires migrating existing per-workspace collections.
