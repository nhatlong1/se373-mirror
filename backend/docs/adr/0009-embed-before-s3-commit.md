# Embed before S3 version commitment

## Context

In the operating environment, the dense embedding service runs on 3 ARM CPU threads in Singapore, making embedding slow and brittle compared to local parsing and S3 object writes. Mutating pipelines (`ingest` and `rollback`) must order parsing, embedding, S3 persistence, and Qdrant indexing.

## Decision

Execute parsing, chunking, and dense and sparse embedding before committing the new version or rollback state to S3 (`ACCEPTED -> PARSED -> EMBEDDED -> STORED -> ACTIVE` in `src/services/knowledge/pipeline.py` and `src/services/knowledge/schemas.py`). Neither `document_store.store_document` nor `document_store.rollback` runs until embedding succeeds with valid vector counts and dimensions.

## Considered options

- Store-first ingestion (write uploaded bytes to S3 as `STORED` immediately, then parse, embed, and index): rejected because frequent embedding failures on the constrained 3-thread ARM host would strand unindexed `STORED` versions in S3, increasing development cleanup and reconciliation friction.

## Consequences

- Failed parses, zero-chunk files, and failed embedding requests leave zero S3 version churn and leave the existing `ACTIVE` document untouched, simplifying both development cleanup and runtime recovery.
- If an S3 write fails after `EMBEDDED`, completed embedding work is discarded.
- Rejected uploads are not preserved in S3 for later inspection, and decoupling upload storage from asynchronous embedding would require revising `STAGE_SEQUENCES` and operation contracts.
