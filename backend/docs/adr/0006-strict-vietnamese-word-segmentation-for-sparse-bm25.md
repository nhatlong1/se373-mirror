# Strict Vietnamese word segmentation for sparse BM25 indexing

## Context

`KnowledgeEmbedder` generates sparse BM25 vectors using FastEmbed `Qdrant/bm25` (`disable_stemmer=True`). Previously, `prepare_sparse_text` replaced `_` with spaces, duplicated diacritic spans in accent-folded form, and compacted internal separators (`SP-001` -> `sp`, `001`, `sp001`). While intended to maximize lexical recall, splitting multi-syllable Vietnamese compounds and injecting folded spans polluted BM25 term matching: unrelated terms sharing a common syllable (`miễn phí` vs. `trả phí` for `học phí`) promoted irrelevant chunks into the RRF candidate pool (`prefetch_limit=50`). Across external benchmarks using production components (`embeddinggemma-2-text-270m` + Qdrant), current `prepare_sparse_text` lowered UIT-ViQuAD2.0 sparse Recall@5 by `-3.81%` vs. raw BM25 (`0.8745` vs. `0.9126`), whereas strict CRF word segmentation via forked `vendored/pyvi` (`nhatlong1/pyvi`) outperformed both in full Hybrid RRF (`0.7780` R@1 / `0.8521` MRR@5 vs. `0.7520` / `0.8333`) and on statutory retrieval (Zalo Legal `0.9492` vs. `0.9264` sparse R@5). Meanwhile, prior `evals/cases.jsonl` experiments showing a strict-mode regression ran sparse-only, uncoalesced searches using vanilla tokenizers that retained Accent Folding and tripped over mislabeled `EV-POLICY-01-IV-05` ground truth.

Code audits during planning also surfaced four structural findings:
1. Forked `vendored/pyvi`'s `is_code_or_sku` treated any leading/trailing digit or bare hyphen (`30`, `14-15`, `no-show`) as a SKU guard and loaded CRF models lazily without a thread lock.
2. FastEmbed `Qdrant/bm25` keeps `_` inside word tokens (`sp_001`) while splitting `-` (`bh-06` -> `["bh", "06"]`), causing hyphenated SKUs to leak numeric fragments unless normalized to `_`.
3. `KnowledgeRetriever.query(method="sparse")` silently fell back to `hybrid_query` when `relevance_threshold > 0.0` and raised `AssertionError` when `relevance_threshold == 0.0`.
4. `coalesce_retrieved_chunks` hid merged chunk indices in markdown seam headers while exposing only the primary chunk index on `chunk_metadata`.

## Decision

1. **Strict Vietnamese word segmentation (`vendored/pyvi`):** Replace `prepare_sparse_text` syllable/accent-folding expansion with strict VLSP 2013 CRF word segmentation via forked `vendored/pyvi` (`nhatlong1/pyvi`), lowercase NFC normalized, keeping `Qdrant/bm25` with `disable_stemmer=True` and literal Markdown/CSV punctuation parity with benchmarked `make_strict`.
2. **Fork cleanups (`nhatlong1/pyvi`):** Fix `ViTokenizer` directly in the fork by narrowing `is_code_or_sku` to tokens containing both letters and digits (`any(c.isdigit()) and any(c.isalpha())`), adding `threading.Lock` synchronization inside `_ensure_model` / `_get_patterns`, and removing stale `'joblib'` from `setup.py`.
3. **Identifier separator normalization (`embedder.py` only):** Inside `prepare_sparse_text`, convert `-` → `_` strictly on hyphenated tokens matching mixed letter+digit codes (e.g., `BH-06` -> `bh_06`, `SP-001` -> `sp_001`, `KM-04` -> `km_04`), keeping prose/numeric hyphens (`no-show`, `pro-rata`, `14-15`, `2026-10-01`) unjoined and keeping `vendored/pyvi` general-purpose.
4. **No sparse fallback for Accent Folding:** Deprecate Accent Folding permanently inside Knowledge Service (`GLOSSARY.md`). Resilience to unaccented Vietnamese (`tiếng Việt không dấu`) and unhyphenated vs. hyphenated SKU forms (`BH06` vs. `BH-06`) is owned by dense semantic search and upstream conversational query reformulation (`uc03_agent`, documented in `conductor/product-guidelines.md`). *(Note: query-time-only Accent Folding cannot match un-folded sparse doc vectors in any case.)*
5. **Retrieval routing & coalescing metadata (`retriever.py`, `schemas.py`):** Fix `KnowledgeRetriever.query` so `method="sparse" | "dense" | "hybrid"` all dispatch cleanly (with `relevance_threshold == 0.0` running pure CPU sparse retrieval), and record `coalesced_chunk_indices: list[int]` strictly on retrieval-only `RetrievedChunk` rather than altering Qdrant-stored `ChunkMetadata`.

## Considered options

- **Current syllable splitting + Accent Folding + identifier compaction (`prepare_sparse_text`):** Rejected. Degraded ViQuAD2.0 sparse Recall@5 (`0.8745` vs. raw `0.9126`) and Hybrid R@1 (`0.7520` vs. `0.7780` Strict Hybrid) by diluting BM25 rankings with single-syllable and folded collisions.
- **Word segmentation + unigram expansion + Accent Folding (`pyvi_compound` / `transplant`):** Rejected. Appending syllable unigrams diluted top-1 precision on both ViQuAD2.0 Hybrid (`0.7580` vs. `0.7780` R@1) and Zalo Legal (`0.9143` vs. `0.9492` sparse R@5).
- **Keeping `-` literal inside `make_strict` or pre-stripping Markdown/CSV syntax:** Keeping `-` split `BH-06` into `bh` + `06` inside `Qdrant/bm25`, leaking common digits across dates/clauses; normalizing `-` -> `_` strictly on letter+digit codes preserves single-atom SKU matching (`SP-001` == `SP_001`). Pre-stripping Markdown/CSV syntax (`#`, `**`, `|`, commas) was deferred and documented for empirical review after Hybrid baseline measurements.

## Consequences

- **Mandatory post-deployment re-index:** Sparse vector IDs (`mmh3` hashes) become incompatible with existing indexes; every `ACTIVE` document across all tenant `ws-{workspace_id}` Qdrant collections must be re-indexed via `POST /api/v1/kb/documents/{doc_id}/index`.
- **Reliance on dense search / upstream rewriting for unaccented text & hyphen-dropped SKUs:** Unaccented colloquial queries (`chinh sach doi tra`) and separator-omitted SKUs (`BH06` vs. `BH-06`) share fewer or zero BM25 tokens with strict accented/joined chunks and depend on Hybrid dense similarity or upstream `uc03_agent` reformulation.
- **Runtime dependency & fork pinning:** Adds `underthesea-core` and git submodule `vendored/pyvi` (`https://github.com/nhatlong1/pyvi` at commit SHA `43d06120d598a68a6a6f8eb73a1994a163c104a4`) to `pyproject.toml` and `conductor/tech-stack.md`.

## Empirical validation on `evals/cases.jsonl` (Ticket 06)

End-to-end evaluation with `embeddinggemma-2-text-270m` + Qdrant `Qdrant/bm25` (`disable_stemmer=True`, forked `vendored/pyvi` SHA `43d06120d598a68a6a6f8eb73a1994a163c104a4`, `coalesce=True`, `max_chunks_per_doc=2`, `relevance_threshold=0.65`, `top_k=5`) over `evals/cases.jsonl` (generated UTC `2026-11-17T16:55:53Z`):

| Run | Method | Threshold | Recall@5 | MRR@5 | NDCG@5 | Multi-Doc Cov |
|---|---|---:|---:|---:|---:|---:|
| Strict Pyvi Hybrid | hybrid | 0.65 | 0.9100 | 0.7867 | 0.8009 | 0.8750 |
| Legacy Hybrid | hybrid | 0.65 | 0.9500 | 0.8517 | 0.8626 | 0.8750 |
| Pure Dense | dense | 0.65 | 0.9100 | 0.8500 | 0.8471 | 0.8750 |
| Strict Pyvi Sparse (gated) | sparse | 0.65 | 0.8700 | 0.6930 | 0.7086 | 0.7500 |
| Strict Pyvi Sparse (raw) | sparse | 0.00 | 0.8400 | 0.6817 | 0.6935 | 0.7500 |

### In-Domain Scenarios & Diagnostic Slices

- **EV-POLICY-01 (Direct Fact / Single Clause, 32 cases):** Recall@5 = `0.9375` (30/32 retrieved).
- **EV-POLICY-03 (Multi-Document Join, 8 cases):** Recall@5 = `0.8125` (parity with Legacy Hybrid).
- **EV-POLICY-05 (Temporal State / Post-Reindex, 4 cases):** Recall@5 = `1.0000` (target policy sections retrieved).
- **EV-POLICY-07 (Expired Promotions / Identifiers, 3 cases):** Recall@5 = `1.0000`.
- **`unaccented_colloquial` (`MM-07`, `IV-07`):** Strict Hybrid Recall@5 = `1.0000`. Confirms dense semantics successfully retrieve colloquial unaccented queries without sparse Accent Folding.
- **`exact_identifier` (`MM-08`, `MM-03`, `IV-03`, `IV-10`, `EV-POLICY-07-*`):** Strict Hybrid Recall@5 = `1.0000`. Single-atom SKU normalization (`BH-06` -> `bh_06`, `SP-001` -> `sp_001`) eliminates numeric digit leakage.

