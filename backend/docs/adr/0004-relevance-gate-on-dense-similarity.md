# Relevance gate on dense similarity, not on the fused score

## Context

A Knowledge Query ranks candidates by reciprocal rank fusion (RRF) of a dense semantic prefetch and a sparse BM25 prefetch. A workspace's Relevance Threshold must detect when no indexed passage answers the query (Insufficient Knowledge). RRF scores depend only on rank: with Qdrant's default k = 2, the top fused candidate always scores 0.5, whatever its relevance. Distribution-Based Score Fusion (DBSF) normalizes scores within each query, so its scores are also relative and cannot detect an out-of-knowledge query. BM25 scores are unbounded and their scale shifts with query length and term rarity.

## Decision

RRF decides the order; a separate gate decides membership. For every fused candidate, the retriever computes the cosine similarity between the query dense vector and the candidate's stored dense vector, keeps candidates whose similarity is at least the Relevance Threshold, and preserves RRF order among the kept candidates. The Relevance Threshold is therefore a single bounded number in [0, 1], calibrated against the labeled evaluation dataset.

## Considered options

- Threshold on the RRF or DBSF fused score: rejected, because both scores are relative to the query.
- Dense gate with a bypass for verbatim identifier matches: rejected for now, because it adds a rule-based heuristic before measurement shows it is needed.
- Cross-encoder reranker score as the gate: deferred; it adds a model, CPU latency on the query path, and a tech-stack change.

## Consequences

- An exact-identifier match that BM25 ranks first can still be dropped if its semantic similarity is below the threshold. The `exact_identifier` category of the evaluation dataset measures this risk.
- Changing the dense embedding model invalidates the calibrated threshold, which must be recalibrated with the evaluation runner.
- Every fused candidate's dense vector is returned with the query response so that similarity is computed for sparse-only candidates too.
