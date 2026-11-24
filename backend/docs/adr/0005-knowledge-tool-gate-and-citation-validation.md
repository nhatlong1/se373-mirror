# Knowledge Tool Gate and Dual Citation Validation Architecture

## Context and Decision

The customer service agent needs to answer customer inquiries grounded in tenant policies and catalogue documents while preserving strict multi-tenant isolation, customer-facing readability, and factual accuracy. 

We decided to introduce a **Knowledge Gate** sitting between `KnowledgeRetriever` and the Agent loop at runtime, combined with a **Dual Citation Validation** model:

1. **Inference Gate Transformation**: Raw retrieval results (`KnowledgeQueryResult`) contain internal storage paths (`doc_id`), raw dense embeddings, and chunk indices. The Gate intercepts this payload and emits a safe `ToolResult` DTO to the LLM:
   - Formats customer-friendly document titles (`[Tài liệu: {title}]`) rather than internal storage filenames (`doc_id`).
   - Retains per-chunk AST section location breadcrumbs inside seam delimiters (`=== CHUNK {idx} RELEVANCY SCORE {score} ===\n{location}\n\n{content}`).
   - Prepends an isolated guidance block (`=== HƯỚNG DẪN XỬ LÝ ===`) instructing the model to verify passage substance and apply the "chưa có thông tin" fallback even when retrieval similarity is high.
   - Registers retrieved candidate titles into the turn context.
2. **Dual Citation Validation Strategy**:
   - **Deterministic Provenance Gate / Validator**: Structural syntax and grounding verifier in `src/services/knowledge/citation.py` (`CitationVerifier` / `CitationValidator`), owned by Knowledge Service and consumed via contract interface by downstream agents, enforcing inline citations `[Nguồn: {title} | Mục: {section}]` (or `[Nguồn: {title}]` when section breadcrumbs are absent). At inference, it sanitizes ungrounded citations to maintain production chat resilience. In offline evaluation, it resolves `{title}` $\leftrightarrow$ `{doc_id}` against `cases.jsonl` ground truth.
   - **Semantic LLM-as-a-Judge**: Evaluates answer faithfulness ($\ge 90\%$) against cited passages using `DualModelFactory` and structured `FaithfulnessVerdict` schemas in `evals/judge.py`, operating strictly locally without external SaaS evaluation dependencies or remote CI runners.

## Consequences

- End users never see internal repository file paths (e.g. `02-chi-nhanh-gio-mo-cua.md`); they see polished document titles (e.g. `Chi nhánh, giờ mở cửa và lịch nghỉ lễ`).
- The evaluation dataset retains canonical relative POSIX paths (`doc_id`) without requiring manual synchronization whenever document titles change.
- In-domain negative queries with high vocabulary overlap (0.68–0.76 cosine similarity) are caught reliably by the second-layer semantic exit without hallucinating.
