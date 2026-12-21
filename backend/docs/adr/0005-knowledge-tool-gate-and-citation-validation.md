# Structured draft citation verification and footer rendering

## Context

Customer-facing policy and product answers must stay grounded in tenant documents while remaining readable inside compact support chatbox widgets and Messenger chatboxes, which are the primary integration surfaces. An earlier design proposed a `KnowledgeGate` middleware and inline `[Nguồn: {title} | Mục: {section}]` tags stripped post-hoc when ungrounded, but inline bracket annotations proved too clunky to read inside small chat widgets and Messenger threads.

## Decision

Adopt structured draft generation paired with deterministic citation verification and footer rendering in `CitationVerifier` (`src/services/knowledge/citation.py`, aliased as `CitationValidator`), owned by Knowledge Service and consumed by `FaqAgent` (`src/agents/uc02_faq/agent.py`) and `FaqAnswerer` (`src/agents/orchestrator/uc02.py`):

1. **Bounded agentic retrieval, prompt source formatting, and structured drafts**: `FaqAgent` runs a bounded tool-calling loop exposing three read-only primitives: `search_kb(query, doc_ids?)` (hybrid search with optional single- or multi-document scoping, capped at 3 retrieval rounds per turn with remaining rounds reported in its tool description and every response), `list_documents()` (on-demand deterministic active-document catalog loaded from `DocumentStore` metadata with zero LLM calls, cached per store and workspace with `index.updated_at` and version-fingerprint invalidation, and capped at 1 call per turn with repeated calls returning a budget-skipped notice), and `read_chunks(doc_id, start_chunk, limit)` (ordered, version-pinned reads bypassing dense similarity thresholding, capped at 10 source passages per turn). `FaqAgent` sanitizes retrieved chunk text (`sanitize_context`), deduplicates passages by constituent `(doc_id, chunk_index)` keys (including `coalesced_chunk_indices`), formats numbered prompt source blocks via `CitationVerifier.format_sources` (heading each block with source index, document `title`, and optional `section` before the sanitized text), and constrains the LLM to emit a `CitedAnswerDraft` (`answerable`, `answer`, and `citations` of `DraftCitation(source, quote)`).
2. **Deterministic verification (`CitationVerifier.verify_draft`)**:
   - `strip_cite_marks` removes any accidental `[1]` or `[1, 2]` markers emitted inside `answer`.
   - `check_citations` confirms each cited `source` exists and verifies `quote` verbatim (`match_quote`), falling back to line-level word and number overlap matching (`repair_quote`) when whitespace or minor phrasing differs.
   - `unsupported_numbers` confirms every numeric figure in `answer` appears in verified `cited_texts` or in the customer `question`, replacing commas with spaces on CSV chunks so adjacent numeric cells do not merge.
3. **Fail-closed repair loop and footer rendering**: Verification failure (`is_valid=False`) never ships a sanitized partial reply. `FaqAgent` feeds Vietnamese error reasons back for up to `max_repair_rounds` LLM retries and falls back to the `"chưa có thông tin"` reply (`NO_INFO_REPLY`) if validation still fails. When valid, `FaqAnswerer` appends a deduplicated numbered `Nguồn:` footer (`[1] {title} · {section}`, stripping redundant title prefixes via `display_section`) through `CitationVerifier.format_citations`.
4. **Offline deterministic grading**: Offline evaluation in `evals/harness/graders02.py` and `evals/harness/suites/uc02.py` grades `evals/uc02/cases.jsonl` using pure-Python deterministic checks (`citations_valid` delegating to `services.knowledge.citation.match_quote` and `faithful_numbers` enforcing the `>= 0.90` numeric faithfulness bar), with no external evaluation service or LLM-as-a-Judge dependency.

## Considered options

- Inline `[Nguồn: {title} | Mục: {section}]` tags with post-hoc stripping of ungrounded tags: rejected because inline bracket annotations clutter compact chatbox widgets and Messenger threads, and shipping a reply after stripping ungrounded tags risks leaking unsupported claims.

## Consequences

- Customer replies stay clean in narrow chat widgets and Messenger boxes while presenting readable document titles and sections in a compact footer instead of raw file paths (`doc_id`).
- Strict fail-closed validation trades occasional extra LLM repair latency or fallback to `NO_INFO_REPLY` for zero ungrounded numeric figures and zero broken citations.
- Evaluation datasets retain canonical `doc_id` paths independent of customer-facing title edits.
