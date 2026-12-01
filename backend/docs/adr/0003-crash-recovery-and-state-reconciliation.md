# Crash Recovery and State Reconciliation

## Context
Process crashes during document mutation carry asymmetric risks across different pipeline stages:

- **Benign Early Failures:** Crashing before S3 manifest commitment (during parsing, embedding, or writing version blobs) causes only minor storage inflation from unreferenced S3 files. The existing `ACTIVE` document version and Qdrant points remain completely consistent and continue serving queries without disruption.
- **Critical Post-Storage Failures:** Once S3 commits a new version to `STORED`, real data inconsistency risks concentrate in four specific scenarios during Qdrant synchronization:
  1. **Crash during staged upsert:** Only a subset of batches for the new version or generation reached Qdrant. Because new points use disjoint version- and generation-scoped point IDs with `is_staging=True`, the previous active version remains 100% intact and servable while partial staging points stay hidden from queries. Recovery re-runs indexing with a fresh `index_generation` and purges the orphaned staging points.
  2. **Crash between the pre-flip purge and the flip:** The previous active version may already have been removed, while the new generation remains staged and invisible. The document is dark. Recovery must not flip a staged generation unless it can prove the generation is complete. Otherwise it reindexes from S3, and the new cutover's pre-flip purge removes the hanging generation once ownership is proven.
  3. **Crash after the flip but before manifest update:** Qdrant has the new generation active, but the process is interrupted before writing `manifest.json` (`indexed_version = active_version`, `state = ACTIVE`) and `meta.json` (`indexed_at`, `chunk_count`). Recovery reindexes, or completes the state transition only when durable cutover state proves the generation is complete. Reindexing is safe because point identities are generation-disjoint.
  4. **Crash after the flip but before stale-point cleanup:** The new generation is active and old versions were already purged before the flip. Staging points from other writers may remain. Recovery may remove them only when ownership, lease, or age proves the writer is gone.

## Decision

1. **Configurable Startup Reconcile**: Controlled via `KNOWLEDGE_RECONCILE_ON_STARTUP: bool = True`. During application lifespan initialization, the Knowledge Service scans active workspaces, recovers documents stranded in `STORED` through reindex, completes unfinished state transitions only when durable cutover state proves the generation is complete, rebuilds `index.json` from manifests, and executes a completeness check.

2. **Version- and Generation-Disjoint Deterministic Point Identity & Staged Cutover**:
   - Vector point UUIDs are derived deterministically from version- and generation-scoped chunk identifiers (`make_chunk_id(doc_key, index, content_sha256=..., index_generation=...)` -> `uuid5(NAMESPACE_DNS, chunk_id)`), so upserting a new version, rolling back, or running a same-content `reindex` never overwrites active points in place.
   - `IngestionPipeline._index_and_activate` executes staged `upsert_chunks(..., staging=True)` -> pre-flip purge -> `activate_document_chunks(..., index_generation=...)` (`set_payload(is_staging=False, wait=True)`) -> `document_store.record_indexed`.
   - The pre-flip purge removes old active versions and older generations. It retains the complete new staged generation and any staging owned by another live writer. If ownership cannot be proven, the staging points are retained and cleanup is deferred to recovery.
   - `VectorStore` query methods (`dense_query`, `sparse_query`, `hybrid_query` including hybrid `Prefetch` branches) exclude `is_staging == True` via a `must_not` filter so legacy points lacking `is_staging` remain queryable without backfill.
   - The cutover guarantees that a query never sees two versions of the same document at the same time. A short dark window equal to the flip call is accepted. Retriever-side single-version pinning remains as defense for interrupted purges, legacy dual-active states, and external data.

3. **Completeness Check and Stranded Point Cleanup (`count_points` and `reconcile`)**:
   - `VectorStore.count_points` excludes `is_staging=True` points by default (`include_staging=False`) so `ACTIVE` document completeness checks (`pt_count == meta.json.chunk_count` for `doc_id` and `active_sha256`) never mistake unactivated staging remnants for active indexed chunks.
   - If active point counts diverge (missing chunks or duplicate active generations), `reconcile` idempotently triggers `reindex` under `AdmissionGate`.
   - If active point counts match, `reconcile` may purge outdated versions and stranded staging. It must not delete staging owned by another live process. Ownership, lease, or age rules decide whether a staged generation is stranded.
   - Recovery defaults to reindexing from S3. Exact in-place resume is allowed only when durable cutover state identifies the staged generation, the expected chunk count, and the cutover phase, and the staged count matches the expected count. Without that proof, recovery must not flip a staged generation.
   - The active generation identity must be explicit in the cutover state before in-place resume is allowed. The optional generation contract for the destructive purge is a separate API decision and must be resolved before implementing resume.

4. **On-Demand Maintenance API**: Expose `POST /api/v1/kb/reconcile` to allow operators to trigger this idempotent reconciliation without requiring a process reboot.

## Consequences
- No dual-version visibility during cutover. A short dark window equal to the flip call is accepted.
- A crash between the pre-flip purge and the flip can leave a document dark until startup recovery or reconcile reindexes it. Recovery latency is bounded by the reindex path.
- Multi-process safety requires storage-side ownership, lease, or age rules. `AdmissionGate` is in-process only and is not a cross-process lock.
- Reindex-first recovery avoids partial activation at the cost of re-embedding.
- Operators retain an explicit HTTP trigger to heal drift.

## Follow-up
- The destructive purge's optional generation argument is tracked as a divergence. Until it is resolved, recovery must not assume that a staged generation is complete.
- Knowledge subsystem docs will be updated after the cutover and recovery tickets are implemented, so they describe the final contract rather than an intermediate state.