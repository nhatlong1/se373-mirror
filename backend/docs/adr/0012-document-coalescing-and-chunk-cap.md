# Document coalescing and chunk cap in retrieval

## Context

Knowledge Service retrieval is evaluated against a mandatory `Recall@5` quality bar (`top_k=5`). Long policy documents frequently rank multiple chunks inside the top candidates, overcrowding the five slots and pushing out second documents needed for multi-document queries (`EV-POLICY-03`).

## Decision

Enable Document Coalescing by default in `KnowledgeRetriever.query` (`src/services/knowledge/retriever.py`):

- After reciprocal rank fusion, dense relevance gating (ADR-0004), and single-version pinning (`pin_single_version_per_doc`), group kept chunks by `doc_id` ordered by each document's best `fused_rank`.
- Keep at most `max_chunks_per_doc` chunks per document (default `2` in `retriever.py`; overridden to `3` in `src/agents/uc02_faq/agent.py`), discard excess chunks beyond the cap, sort each document's kept chunks by ascending `chunk_index` (reading order), and merge them into a single `RetrievedChunk` slot before truncating to `top_k`.
- Record merged indices on `RetrievedChunk.coalesced_chunk_indices` (ADR-0006), keeping the document's best `similarity` and best `fused_rank`.

## Considered options

- Increasing `top_k` past 5: rejected because `Recall@5` fixes the returned result count at 5.
- Capping chunks per document without merging: rejected as impractical at `top_k=5` because two separate slots for one document still consume 40% of the retrieval window and crowd out multi-document results.
- Maximal Marginal Relevance diversification: not considered when this mechanism was designed.

## Consequences

- `top_k=5` represents up to five distinct documents while still supplying multiple supporting chunks per document, mitigating single-document overcrowding under `Recall@5`.
- Chunks beyond `max_chunks_per_doc` for a document are dropped and never returned.
- Known defect: `coalesce_retrieved_chunks` currently overwrites `ChunkMetadata.page_content` on the primary chunk to inject LLM-facing seam headers (`=== CHUNK {idx} RELEVANCY SCORE {score:.2f} ===`), mixing presentation formatting into storage metadata instead of carrying structured sub-chunks on `RetrievedChunk`.
