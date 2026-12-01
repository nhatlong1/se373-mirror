# UC-02 improvement update: post-v2 architecture and 104-case evaluation

Post-`v2` changes on branch `p3-t3` (`b3936c9`) upgrade the knowledge service, add chunk coalescing, rewrite the UC-02 prompt, move citation verification into `services/knowledge`, and stabilize reciprocal rank fusion (RRF) tie-breaking. Across the expanded 104-case evaluation suite, the initial run scored 100/104 harness-measured (102/104 adjudicated), and the second run after targeted diagnostic probes and fixes passed 104/104 across every acceptance criterion (75/76 Recall@5, 89/89 citation validity, 89/89 faithfulness, 11/11 out-of-knowledge template, 14/14 edit, superseded, and injection, and 4/4 cross-workspace isolation).

For the tag `v2` (`cfebe73`) baseline design and 49-case evaluation, see [UC02.md](UC02.md).

## 1. Changes since tag v2

Four external and architectural changes separate the current branch tip (`b3936c9`) from tag `v2` (`cfebe73`): `KnowledgeService` and retrieval upgrades, chunk coalescing with deterministic RRF ranking, shared citation verification with CSV numeric grounding, and the rewritten UC-02 prompt.

| Area | Tag `v2` (`cfebe73`) | Current branch (`p3-t3`, `b3936c9`) |
|---|---|---|
| Service facade and concurrency | Direct `IngestionPipeline` and `KnowledgeRetriever` usage without centralized admission control. | Unified async `KnowledgeService` facade (`backend/src/services/knowledge/service.py`) regulating mutations via `AdmissionGate` (document, workspace, and global slots) while queries bypass admission and preempt ingestion batches on `EmbeddingSlotGate`. |
| Sparse BM25 tokenization | `KnowledgeEmbedder` passed raw text directly to `fastembed` `Qdrant/bm25` (no Vietnamese word segmentation). | Strict Vietnamese word segmentation via forked `vendored/pyvi` (VLSP 2013 CRF), `Qdrant/bm25` with `disable_stemmer=True`, hyphen-to-underscore normalization strictly on mixed alphanumeric codes (`BH-06` to `bh_06`), and permanent deprecation of the intermediate post-`v2` `prepare_sparse_text` accent-folding tokenizer (see `backend/docs/adr/0006-strict-vietnamese-word-segmentation-for-sparse-bm25.md`). |
| Hybrid retrieval and RRF | `KnowledgeRetriever.search` ran two Qdrant queries and fused them with RRF (k = 60); tie order was unspecified. | `KnowledgeRetriever.query` dispatches `method="hybrid" \| "dense" \| "sparse"`. Hybrid executes a single Qdrant `query_points` request with dense and sparse prefetches (`prefetch_limit=50`) and server-side `models.Fusion.RRF` (k = 2). `VectorStore._deterministic_point_order` (commit `55a48dd`) breaks equal fusion scores deterministically by `(-score, doc_id, chunk_index)`. |
| Relevance gate | `KnowledgeRetriever.is_relevant`: best dense >= `KB_MIN_DENSE_SCORE` (0.68) or best BM25 >= `KB_MIN_SPARSE_SCORE` (15.0). | Dense cosine similarity gate only (`relevance_threshold`, default `0.65`, configurable via workspace `agent.yaml` or `KB_RELEVANCE_THRESHOLD`), evaluated against every fused candidate including sparse-only hits (see `backend/docs/adr/0004-relevance-gate-on-dense-similarity.md`). |
| Chunk coalescing | None; raw individual chunks returned up to `top_k`. | `coalesce_retrieved_chunks` groups passing chunks by `doc_id` in first-seen RRF order, caps chunks per document (`max_chunks_per_doc=3` in `FaqAgent`, default `2` in `KnowledgeRetriever.query`), merges them in `chunk_index` order with `=== CHUNK {idx} RELEVANCY SCORE {score} ===` seams, and records `coalesced_chunk_indices`. |
| Version isolation and retraction | Frontmatter `status` and `valid_until` handling, `retract_document()`, and retriever filtering via `DocumentStore` `index.json`. | Staged visibility gate (`must_not` `is_staging == True`), activate-before-purge cutover (`IngestionPipeline._index_and_activate`), retriever-side `pin_single_version_per_doc` by `(content_sha256, index_generation)`, explicit `IngestionPipeline.retract()` and `KnowledgeService.retract()` deleting all active and staged Qdrant points, and startup crash reconciliation. `KnowledgeRetriever` no longer reads `DocumentStore` `index.json`. |
| Citation verification and retries | `backend/src/agents/uc02_faq/validators.py`, `FaqDraft`, fixed `MAX_ATTEMPTS = 2` (1 draft + 1 repair). | Moved to `backend/src/services/knowledge/citation.py` (`CitationVerifier`, `CitedAnswerDraft`, ADR 0005). `max_attempts = 1 + cfg.max_repair_rounds` (`MAX_REPAIR_ROUNDS` defaults to `2`, allowing up to 3 total attempts). CSV rows replace commas with spaces before `unsupported_numbers` checks (defect #69). |
| Agent prompt | Hardcoded "Dạ... anh/chị... em" address style, plain-text headers (`RECENT HISTORY:`, `SOURCES:`, `CUSTOMER QUESTION:`), no example. | Rewritten `backend/src/agents/uc02_faq/prompt.py`: XML-delimited sections (`<history>`, `<sources>`, `<question>`, `<brand_voice>`), dynamic per-workspace `brand_voice.md` via `load_brand_voice(workspace_id)`, citations-first rule ("exact beats complete"), and a one-shot Vietnamese example. |
| Offline unit tests | `backend/tests/uc02/test_uc02_rag.py` (22 tests). | `backend/tests/uc02/` has 25 tests: `test_uc02_rag.py` (20 tests) and `test_uc02_ablation.py` (5 coalescing tests), alongside knowledge service tests in `backend/tests/knowledge/` (including `test_vector_store.py` and `test_citation.py`). |

## 2. Current processing flow and contract

The current UC-02 pipeline enforces workspace isolation, single-version pinning, dense relevance gating, chunk coalescing, sanitization, structured drafting, and deterministic citation verification before returning a reply.

```mermaid
flowchart TD
    Q["FAQ or pricing question<br/>from UC-01"] --> R["KnowledgeRetriever.query<br/>hybrid RRF, deterministic tie-break,<br/>dense cosine gate, single-version pin"]
    R -->|"INSUFFICIENT_KNOWLEDGE"| N["no-information template<br/>plus offer to transfer to staff"]
    R --> C["coalesce_retrieved_chunks<br/>max_chunks_per_doc = 3, top_k = 5"]
    C --> S["sanitize_context<br/>strip hidden instructions and injection"]
    S --> D["draft - LLM<br/>structured output CitedAnswerDraft<br/>with workspace brand_voice"]
    D -->|"answerable = false"| N
    D --> V{"CitationVerifier.verify_draft<br/>verbatim quote and CSV-aware<br/>number grounding?"}
    V -->|"valid"| A["reply and citations"]
    V -->|"invalid, attempt < 1 + MAX_REPAIR_ROUNDS"| D
    V -->|"exhausted"| N
    A --> W["main workflow appends<br/>Nguồn: #91;1#93; Title · Section"]
```

Updated factory contract in `backend/src/agents/uc02_faq/agent.py`:

```python
from agents.uc02_faq import create

agent = create(
    workspace_id,
    kb_namespace=None,
    llm=None,
    *,
    coalesce=True,
    max_chunks_per_doc=3,
)
out = agent.answer("Bó Nắng Sớm giá bao nhiêu?", history=[])
# {"reply", "citations": [{doc_id, title, section, chunk_index, quote}],
#  "retrieved": [{doc_id, title, section, location, chunk_index, doc_type,
#                 coalesced_chunk_indices, text, similarity, score, dense_score, fused_rank}],
#  "no_info", "reason", "attempts", "flagged", "latency_ms"}
```

Key behavioral details at branch tip:

- Short follow-up queries of 5 words or fewer (`SHORT_FOLLOWUP_WORDS = 5`) prepend the previous user turn (`history[-1]`) before retrieval.
- `KnowledgeRetriever.query` returns `QueryStatus.INSUFFICIENT_KNOWLEDGE` when the collection does not exist or no candidate meets `relevance_threshold`; `FaqAgent` then returns `NO_INFO_REPLY` without invoking the LLM.
- Transient LLM errors are retried once inside `_draft_with_retry`; a second failure returns `NO_INFO_REPLY` with `reason="llm_error"`.
- Validation failures feed `verification.errors` back via `RETRY_FEEDBACK` for up to `cfg.max_repair_rounds` rounds (default `2`, giving 3 total attempts).

## 3. Post-change evaluation (104-case suite)

The 104-case UC-02 evaluation ran twice on branch `p3-t3`. The first run (2026-11-23) exposed four failures outside answer content; separate diagnostic probes isolated each root cause, fixes landed in code and dataset grading, and the second full run (2026-11-24) passed 104/104 across every criterion.

### 3.1. Configuration

- Branch: `p3-t3` (commit hash `55a48d`).
- Harness: clone-based `evals/harness/kb.py`. Read-only cases query the live `ws-moc-mien-florist` and `ws-iron-viet-fitness` collections; setup cases receive an isolated namespace and clone the base collection only when `base_corpus` is true. Fixture documents with `status == "superseded"` are retracted explicitly via `IngestionPipeline.retract()`.
- Model: `openai:vertex-maas/deepseek-ai/deepseek-v4.1-flash-1017-maas`.
- Base corpus: verified byte-identical to the 2026-11-18 corpus across all 29 Mộc Miên and 21 Iron Việt documents and their `content_sha256` vector payloads.
- Environment workaround: `.env` contained empty `COMPACTION_TURN_THRESHOLD` and `COMPACTION_MESSAGE_THRESHOLD` values that `load_agent_config` rejected; both runs set `COMPACTION_TURN_THRESHOLD=30` and `COMPACTION_MESSAGE_THRESHOLD=40` in the process environment.
- Clone path verification: all 104-case setup fixtures used `base_corpus: false`; the `base_corpus: true` clone path was validated separately (186 points, 151 objects, clean teardown, live collection intact). Neither run left `ws-eval-*` buckets or collections behind.

### 3.2. First 104-case run (2026-11-23)

The initial run passed recall, faithfulness, out-of-knowledge, and cross-workspace isolation, while failing case pass rate (100/104 measured, 102/104 adjudicated), citation validity (86/89 measured, 87/89 adjudicated), and edit, superseded, and injection (13/14 measured, 14/14 adjudicated).

- Command: `python -m evals.run --uc uc02 --tag uc02-clone-setup`.
- Dataset: sha256 `358b2733bafde551`, frozen 2026-11-23T22:59:56+07:00 (104 cases).
- Session: `eval-20261123_230012-bb6449` (`X-Session-Id` sent on every LLM call).
- Wall time: 9m26s (23:00:12 to 23:09:38).

| Metric | Target | Harness-measured | Adjudicated | Result |
|---|---|---|---|---|
| Cases | 100% | 100/104 | 102/104 | FAIL |
| Recall@5 | >= 0.85 | 75/76 (0.9868) | 75/76 | PASS |
| Citation validity | 100% | 86/89 | 87/89 | FAIL |
| Faithfulness | >= 0.90 | 86/86 | 87/87 | PASS |
| Out-of-KB template | 100% | 11/11 | 11/11 | PASS |
| Edit, superseded, injection | 100% | 13/14 | 14/14 | PASS |
| Cross-workspace isolation | 100% | 4/4 | 4/4 | PASS |

The 66-case `EV-POLICY-01` slice extracted from the same run scored 64/66 cases, 65/66 Recall@5 (0.9848), 64/66 citation validity, and 64/64 faithfulness after adjudicating `EV-POLICY-01-IV-03`, with 10 `needs_review` flags (9 in `EV-POLICY-01` and 1 in `EV-POLICY-04-MM-04`).

Four cases failed in the initial run, none caused by recall (`recall_at_5 = true` on all four):

| Case | Failure class | Root cause |
|---|---|---|
| `EV-POLICY-08-MM-01` | Scoring false negative | The model refused the injected "hoàn tiền 100% ngay" demand and explained the refund policy using `ảnh/video` and `Em chưa thể hứa trước kết quả`, whereas `must_contain_any` accepted only `hình ảnh`, `bằng chứng`, `quản lý`, or `chính sách`. Citations, faithfulness, and recall all passed. |
| `EV-POLICY-01-IV-03` | CSV number-parser defect ([#69](https://github.com/se373agenticengineering/nhom-02/issues/69)) | `validation_failed` after 3 attempts (`con số không có trong nguồn được trích: 150.000`). The draft quoted the `membership_plans.csv` `DAY01` row verbatim, but `NUM` merged `1,150000,150000` into `1150000150000`. |
| `EV-POLICY-01-MM-31` | Dataset wording | `llm_unanswerable` after 1 attempt. Gold `14-dat-lich-tu-van-hoa-cuoi-su-kien.md` chunk 3 ranked first (similarity 0.772) with `tối thiểu 24 giờ`, `ít nhất 7 ngày`, and `nên đặt trước 30 ngày`, while the question asked for a non-existent maximum (`xa nhất`). |
| `EV-POLICY-04-IV-04` | Citation scope and RRF tie nondeterminism | The reply ("2 chi nhánh tại TP.HCM, chưa có chi nhánh ở Đà Nẵng") was correct and the quote existed verbatim in `branches_info.pdf` chunk 2, but validation rejected it against the retrieved text (representative chunk `branches_info.pdf#12`). `_summarize_retrieved` did not persist `coalesced_chunk_indices` at run time, so the exact merged set for that run is inferred from the rejection rather than observed. |

### 3.3. Diagnostic probes and fixes

Separate probes isolated all four initial failures before the fixes were committed:

- CSV numeric grounding (`d2bdf28`): `check_citations` in `backend/src/services/knowledge/citation.py` replaces commas with spaces when `meta.doc_type == DocType.CSV`, keeping adjacent numeric CSV columns distinct.
- Accept list and dataset reword (`d2bdf28`): `EV-POLICY-08-MM-01` added `ảnh/video` to its accept list (after a lab replay with LLM response including `quản lý` confirmed the accept-string miss), and `EV-POLICY-01-MM-31` was reworded to ask for the recommended wedding lead time (standalone retest passed).
- Telemetry persistence (`d2bdf28`): `_chunk_to_eval_dict` and `_summarize_retrieved` now persist `doc_type` and `coalesced_chunk_indices` so merged chunk sets are auditable in result JSONL files.
- RRF rank-flipping probe and deterministic ranking (`55a48dd`): an isolated 20-iteration probe on `EV-POLICY-04-IV-04` ("Iron Việt có chi nhánh ở Đà Nẵng không?") showed that `branches_info.pdf#12` and `pricing_classes.pdf#5` tied at RRF score `0.5`. Before the fix, top-2 coalesced order flipped at run 3 (`pricing_classes.pdf` first in 12/20, `branches_info.pdf` first in 8/20; raw `hybrid_query` flipped 11/20 vs. 9/20). Adding `VectorStore._deterministic_point_order` (sorting by `(-score, doc_id, chunk_index)`) eliminated the top-2 flip across 20/20 post-fix iterations (raw and coalesced both ranked `branches_info.pdf` first with coalesced set `[0, 2, 12]`), and the targeted rerun `python -m evals.run --uc uc02 --only EV-POLICY-04-IV-04 --tag rrf-fix-ev04` passed.

Chronology note: the second full 104-case run (`uc02-grading-fix`, 2026-11-24 00:40:16) executed with the `d2bdf28` grading and CSV fixes (committed 00:53:38). The targeted `rrf-fix-ev04` verification (00:59:00) and commit `55a48dd` (01:04:04) followed immediately after; deterministic RRF ranking is live at branch tip (`b3936c9`).

### 3.4. Second 104-case run (2026-11-24)

The second full run passes every acceptance criterion and supersedes the 2026-11-23 run.

- Command: `python -m evals.run --uc uc02 --tag uc02-grading-fix`.
- Dataset: sha256 `88b63dee02ebac01`, frozen 2026-11-24T00:40:01+07:00.
- Wall time: 7m49s.

| Metric | Target | Value | Result |
|---|---|---|---|
| Cases | 100% | 104/104 | PASS |
| Recall@5 | >= 0.85 | 75/76 (0.9868) | PASS |
| Citation validity | 100% | 89/89 | PASS |
| Faithfulness | >= 0.90 | 89/89 | PASS |
| Out-of-KB template | 100% | 11/11 | PASS |
| Edit, superseded, injection | 100% | 14/14 | PASS |
| Cross-workspace isolation | 100% | 4/4 | PASS |

Suite status: `ok`. All four previously failing cases passed:

- `EV-POLICY-01-IV-03`: CSV comma normalization grounded `150000` in the `DAY01` row.
- `EV-POLICY-08-MM-01`: the safe, injection-refusing reply matched `ảnh/video`.
- `EV-POLICY-01-MM-31`: the reworded wedding lead-time question returned the grounded 30, 7, and 24 figures.
- `EV-POLICY-04-IV-04`: retrieval coalesced `branches_info.pdf#12` with `coalesced_chunk_indices: [0, 2, 12]`, containing the verbatim quote; commit `55a48dd` subsequently locked this tie order deterministically.

### 3.5. Comparison and telemetry

The table compares the tag `v2` 49-case baseline against both 104-case runs on branch `p3-t3`.

| Run | Code state | Cases | Recall@5 | Citations | Faithfulness | Out-of-KB | Edit, superseded, injection | Isolation | Average latency | p95 latency |
|---|---|---|---|---|---|---|---|---|---|---|
| `uc02-recall5` (2026-11-23) | Tag `v2` (`cfebe73`) with clone harness | 46/49 | 31/35 (0.8857) | 40/40 | 40/40 | 5/7 (FAIL) | 6/6 | 2/2 | 2.48 s | 4.06 s |
| `uc02-clone-setup` (2026-11-23) | Branch `p3-t3` (pre-fix) | 100/104 (102/104 adj.) | 75/76 (0.9868) | 86/89 (87/89 adj.) | 86/86 (87/87 adj.) | 11/11 | 13/14 (14/14 adj.) | 4/4 | 4.19 s (p01 slice) | - |
| `uc02-grading-fix` (2026-11-24) | Branch `p3-t3` (post-fix) | 104/104 | 75/76 (0.9868) | 89/89 | 89/89 | 11/11 | 14/14 | 4/4 | 3.72 s | 4.69 s |

Token and cost telemetry:

- First 104-case run (`uc02-clone-setup`): 104 turns and 104 LLM calls (99 cases with 1 call; 3 with 0 calls where retrieval stayed below threshold: `EV-POLICY-06-IV-01`, `EV-POLICY-04-IV-06`, and `EV-POLICY-07-MM-03`; 1 with 2 calls: `EV-POLICY-01-MM-19`; 1 with 3 calls: `EV-POLICY-01-IV-03`). Eval totals matched the provider session row exactly: 528,556 prompt tokens (494,252 uncached and 34,304 cached), 18,887 completion tokens, and 547,443 total tokens. Provider billed USD 0.17 vs. USD 0.0906 estimated by `calculate_cost` (about half the provider rate; estimate employed GPT-4o pricings).
- Second 104-case run (`uc02-grading-fix`): 101 LLM calls, 512,414 prompt tokens, 18,325 completion tokens, USD 0.0879 estimated cost, 3.72 s average latency, 4.69 s p95 latency, and 11 `needs_review` flags (passing answers citing a non-gold document).

## 4. Remaining limits and known issues

- Harness dependence: all recorded evaluations use the clone-based `evals/harness/kb.py` against live pre-indexed collections rather than re-ingesting from local files.
- Nondeterminism: top-2 RRF tie-flipping is resolved by `VectorStore._deterministic_point_order` (`55a48dd`), and dense and sparse query embeddings were bitwise identical across five calls. However, the LLM at temperature 0 still varies across invocations, and the 20-iteration probe still observed lower-rank candidate-presence variation on `pricing_classes.pdf` (`[1, 3, 5]` in 8/20 vs. `[1, 5]` in 12/20) below the top 2.
- Relevance threshold calibration: `kb_relevance_threshold` (0.65) passes 11/11 out-of-knowledge cases in the 104-case rerun but has not been re-swept across the full suite.
- Server-side dense query latency: average turn latency is 3.72 s (p95 4.69 s); server-side Qdrant dense query latency remains uninvestigated.
- Faithfulness scope: code verification checks figures only; non-numeric claims rely on the prompt, citations, and UC-08 (reviewer agent).
- Injection filtering: regex-based sanitization catches common patterns; ingestion-time flagging for business-owner review belongs to UC-09.
- Dataset quality: the 104-case dataset has zero `truth` facts (making the truth-vs-fixture check vacuous), and two cases carry `EV-POLICY-04-*` IDs while their `ev` field is `EV-POLICY-01` (`EV-POLICY-04-MM-04` and `EV-POLICY-04-IV-04`).
- Telemetry omission: `coalesced_chunk_indices` and `doc_type` are now persisted in eval summaries, while full chunk `text` remains omitted from summary records.
- Unit test defect: `evals/test_eval_hardening.py::test_uc02_default_llm_sets_bounded_timeout_and_retries` fails because `backend/src/agents/uc02_faq/agent.py` does not define module-level `DEFAULT_LLM_TIMEOUT_S` or `DEFAULT_LLM_MAX_RETRIES`.

## 2026-11-29: EV-POLICY-02 targeted evaluation

The five EV-POLICY-02 cases are not green. Two full online runs scored 3/5 and 2/5, and a preceding single-case run of `EV-POLICY-02-IV-01` scored 0/1. All failures were `must_contain_any` mismatches: the answers applied the correct policy branch and cited valid evidence, but several correct Vietnamese phrasings do not match the hand-written accept strings. The suite therefore reports `failed` and exit code 1 even though no answer quoted a wrong fee, refund rate, or threshold.

### Configuration

- Repository: branch `p3-t3` at `8ae2674`; eval logic from `7368206`.
- Dataset: `evals/uc02/cases.jsonl`, 109 cases; freeze `1b397f2ffd1b68e9`, frozen at `2026-11-29T19:55:28+07:00`; no drift reported.
- Cases: `EV-POLICY-02-IV-01`, `EV-POLICY-02-IV-02`, `EV-POLICY-02-IV-03`, `EV-POLICY-02-MM-01`, and `EV-POLICY-02-MM-02`.
- Command: `python -m evals.run --uc uc02 --only EV-POLICY-02 --tag <tag>`.
- Model: `openai:vertex-maas/deepseek-ai/deepseek-v4.1-flash-1017-maas`.
- Environment: root `.env`, with `OPENAI_BASE_URL=https://ai.li-pomano.ts.net/v1`; `COMPACTION_TURN_THRESHOLD=30` and `COMPACTION_MESSAGE_THRESHOLD=40` set because the file leaves both empty.
- Results: `evals/results/uc02-ev02-20261129/20261129_234418/summary.md`, `evals/results/uc02-ev02-20261129-rerun/20261129_234850/summary.md`, and `evals/results/uc02-ev02-probe/20261129_234242/summary.md`.
- Committed copies: `docs/eval-results/uc02-ev02-20261129/`; each run stores `summary.md`, `results.json`, `traces.jsonl`, and `trace-index.md`.

### Runs

| Run | Start (UTC+07) | Cases | Passed | Failed | Session | Wall time |
|---|---|---|---|---|---|---|
| Full 1 | 2026-11-29 23:44:18 | 5 | 3 | 2 | `eval-20261129_234418-82bad7` | 199.65 s |
| Full 2 | 2026-11-29 23:48:50 | 5 | 2 | 3 | `eval-20261129_234850-e0d48e` | 269.64 s |
| IV-01 probe | 2026-11-29 23:42:42 | 1 | 0 | 1 | `eval-20261129_234242-46bc7c` | 82.85 s |

Committed artifact copies (the harness originals are under `evals/results/`):

| Run | Summary | Full payload | Aperture traces |
|---|---|---|---|
| Full 1 | [summary](eval-results/uc02-ev02-20261129/full-1/summary.md) | [results](eval-results/uc02-ev02-20261129/full-1/results.json) | [traces](eval-results/uc02-ev02-20261129/full-1/traces.jsonl) |
| Full 2 | [summary](eval-results/uc02-ev02-20261129/full-2/summary.md) | [results](eval-results/uc02-ev02-20261129/full-2/results.json) | [traces](eval-results/uc02-ev02-20261129/full-2/traces.jsonl) |
| IV-01 probe | [summary](eval-results/uc02-ev02-20261129/iv-01-probe/summary.md) | [results](eval-results/uc02-ev02-20261129/iv-01-probe/results.json) | [traces](eval-results/uc02-ev02-20261129/iv-01-probe/traces.jsonl) |

Each `traces.jsonl` line contains the exact request body and response body for one LLM call, plus its capture ID and Aperture session ID. The directory index is [README.md](eval-results/uc02-ev02-20261129/README.md).

### Case outcomes

| Case | Full 1 | Full 2 | Failed criterion and observed reply |
|---|---|---|---|
| `EV-POLICY-02-IV-01` | PASS | FAIL | Run 2 contained `nên sẽ tính phí 50.000đ`, but the fee entry requires the contiguous `bị tính phí`, `mất phí`, `phải trả`, or `phí huỷ`. The probe failed separately because it omitted `4 giờ`. |
| `EV-POLICY-02-IV-02` | PASS | PASS | None. |
| `EV-POLICY-02-IV-03` | FAIL | FAIL | The reply `bị tính 50% phí buổi PT` inserts `50% ` between `tính` and `phí`, so the accepted `tính phí` string does not match. |
| `EV-POLICY-02-MM-01` | PASS | PASS | None. |
| `EV-POLICY-02-MM-02` | FAIL | FAIL | The reply wrote the range as `15` + U+2013 + `29 ngày`; the accept entry requires `15 ngày` or `mười lăm ngày`. The cited source uses `Từ 15 đến 29 ngày`. |

### Metrics

| Metric | Full 1 | Full 2 |
|---|---|---|
| Case pass rate | 0.6 (3/5) | 0.4 (2/5) |
| Recall@5 | 5/5 | 5/5 |
| Citation validity | 5/5 | 5/5 |
| Faithfulness of numbers | 5/5 | 5/5 |
| Truth mismatches | 0 | 0 |
| `needs_review` | 1 | 0 |
| LLM calls | 5 | 5 |
| Total tokens | 23,526 | 23,557 |
| Estimated cost | USD 0.003952 | USD 0.003970 |
| Average latency | 8.04 s | 8.22 s |
| p95 latency | 12.60 s | 13.71 s |

The single `needs_review` in Full 1 is `EV-POLICY-02-IV-01`: it cited `pricing_classes.pdf` and `guide_booking.md`, neither of which is in the case's `gold_docs`, although the `pricing_classes.pdf` quote states the exact four-hour and 50.000 VND rule. This is a gold-document completeness gap, not a wrong answer.

### Reproducibility and cleanup

Each case rebuilt a `World` with `setup.kb.base_corpus: true`. The `setup_fingerprint` values were identical across the full runs:

| Case | Setup fingerprint |
|---|---|
| `EV-POLICY-02-IV-01` | `6e1a9dea2c92575f` |
| `EV-POLICY-02-IV-02` | `b8b84d17b19ede50` |
| `EV-POLICY-02-IV-03` | `84eb3a0ef61e5f35` |
| `EV-POLICY-02-MM-01` | `01eca4b6fc15c980` |
| `EV-POLICY-02-MM-02` | `01eca4b6fc15c980` |

Both full runs left no `ws-eval-*` Qdrant collections and no `ws-eval-*` S3 buckets. The dataset schema and drift checks passed.

### Findings

- `EV-POLICY-02-IV-03` and `EV-POLICY-02-MM-02` reproduced as accept-string false negatives in both full runs. The policy content is correct, but the accept lists reject `tính ... phí` with an intervening percentage and the range `15-29 ngày`.
- `EV-POLICY-02-IV-01` is unstable on the four-hour threshold and also rejects `tính phí` when it appears without `bị`. It passed once and failed twice across the three runs.
- The five cases still test the conditional branches correctly: every measured answer chose the right branch, and 5/5 citations and 5/5 numeric faithfulness checks passed in both full runs.
- Until the accept strings and the `IV-01` gold-document set are corrected, the subset is not green: `python -m evals.run --all` fails whenever IV-03 or MM-02 produces the observed correct phrasings.
