# Knowledge Base Deferred Tasks & Improvements

This document tracks identified review findings and verified architectural designs deferred for subsequent implementation cycles.

---

## Task 1: StructureAwareChunker Parsing & Chunking Philosophy (Issues 3 & 4)

* **Status:** Implemented (Track: `split_pdf_norm_mistletoe_ast_chunker_20261024`)
* **Affected Component:** `src/services/knowledge/chunker.py` (`StructureAwareChunker`)

### Architectural Design & Requirements

1. **Code Block Boundary Guard (Issue 3):**
   * **Role:** Code block detection serves strictly as a **boundary guard**—it keeps the code block atomic as a cohesive unit and silences the `#` heading detector so internal comments (e.g., Python/Bash `#`) do not pollute the document breadcrumb hierarchy.
   * **Implemented:** Implemented via Mistletoe AST-based parser.
   * **HTML Handling Note:** Upstream normalisation handles HTML to Markdown via `markitdown` before Mistletoe AST chunking.

2. **Soft Target / QA Guideline for Chunk Size (Issue 4 Reclassification):**
   * **Philosophy:** `max_chunk_chars` is a **soft target / QA guideline**, not a hard slicing boundary. Forcibly bisecting an atomic, cohesive paragraph or table damages dense vector semantics and retrieval precision.
   * **Greedy Aggregation:** Blocks are greedily accumulated until the soft ceiling is reached.
   * **Atomic Preservation:** If an individual table or code block naturally exceeds `max_chunk_chars`, emit it intact as a single chunk rather than forcibly fragmenting it.

---

## Task 2: Markdown Table-to-Tabular Conversion for Knowledge Base

* **Status:** Deferred
* **Affected Component:** `src/services/knowledge/chunker.py` / `src/services/knowledge/pipeline.py`

### Scope & Description

* **Problem:** Markdown tables extracted from PDFs (via PyMuPDF4LLM) and native Markdown files are currently retained as atomic Markdown table blocks within section chunks.
* **Target Enhancement:** In a subsequent track, investigate converting complex or multi-row Markdown tables into row-level tabular batches (where every chunk embeds the column header row, matching the tabular CSV chunking paradigm in AGENTS.md), while retaining atomic table blocks for small lookup tables.

---

## Task 3: SeaweedFS S3/Filer Readiness Probe & Port Hardening (Issue 7)

* **Status:** Deferred
* **Affected Component:** `compose.yml` (`fs-master`)

### Scope & Description

* **Problem:** Port `9333` on `fs-master` was published to the host for health/readiness checking. Because SeaweedFS master provides no authentication mechanisms, exposing port `9333` allows external processes to acquire volume write tokens directly.
* **Investigation Needed:** Investigate SeaweedFS S3 (`:8333`) and Filer (`:8888`) native readiness/healthcheck HTTP endpoints via API (e.g., `/status`, `/?status=true`, or S3 ping probes) to determine if host exposure of master port `9333` can be removed while maintaining external health verification.

---

## Task 4: Hardcoded Values — Centralise into Config / Settings

* **Status:** Deferred (tracking)
* **Owner:** Team 2

Scan findings of values that are currently hardcoded in source instead of driven by `core/config.py` Settings or per-tenant `/meta`. Each item is safe for now but must be externalised before multi-tenant production and before other teams reuse these modules.

### 4.1 UC-01 prompt is hardcoded to one tenant (Iron Việt Fitness)

* **File:** `backend/src/agents/uc01_intent_extraction/prompt.py:2-3`
* **Problem:** `SYSTEM_PROMPT` opens with *"You are the intent-classification component for Iron Việt Fitness, a Vietnamese gym."* and bakes in gym concepts (MS/MB codes, gym domain). This makes UC-01 usable for only one workspace; Mộc Miên Florist (and future tenants) will get gym-flavoured classification.
* **Fix:** Pull business name, industry, code examples, and supported intents from per-tenant `/meta` (`BusinessMeta`) and build the system prompt dynamically per workspace — same pattern `tools/descriptions.py` already uses for UC-03 tools. Store the base template in code, inject tenant facts at runtime.

### 4.2 UC-01 tool base URL hardcoded to gym mock port

* **File:** `backend/src/agents/uc01_intent_extraction/tools.py:11`
* **Problem:** `GymAPI.base_url` falls back to `os.getenv("GYM_API_BASE_URL", "http://127.0.0.1:8001")`. The env var `GYM_API_BASE_URL` is NOT in `.env` / `operation.env.example`, so the default port `8001` is effectively always used and only works for the gym workspace. UC-03 already solved this generically via `WORKSPACE_API_URLS` (workspace_id→url map) + `BusinessApiClient`.
* **Fix:** Replace `GymAPI` with the shared `tools.api_client.BusinessApiClient` (or read `WORKSPACE_API_URLS`), so UC-01 lookups resolve the right mock/real API per workspace. Remove `GYM_API_BASE_URL`.

### 4.3 PII-Tracer endpoint default hardcoded to a specific host

* **File:** `backend/src/utils/pii_mask.py:27`
* **Problem:** `DEFAULT_ENDPOINT = os.getenv("PII_TRACER_URL", "http://oracle-vps-arm-1:8980")`. The fallback hostname `oracle-vps-arm-1` is a team VPS; anyone without that env var will silently fall back to an unreachable host and get the regex-degraded masker. The endpoint should have no magic default (require the env var, or read from `core.config.Settings`).
* **Fix:** Add `pii_tracer_url` to `core/config.Settings` (required, like `qdrant_url`), and have `pii_mask.py` read it via `get_settings()` instead of a module-level `os.getenv` with a baked-in host.

### 4.4 Eval default model names hardcoded

* **Files:**
  * `backend/src/agents/uc01_intent_extraction/classifier.py:23` — `os.getenv("OPENAI_MODEL", "gpt-4o-mini")`
  * `evals/uc03/tool_selection.py:164` — `os.getenv("EVAL_MODEL", "gpt-4.1-mini")`
  * `evals/uc03/tool_selection.py:173` — `os.getenv("EVAL_MODEL", "gemini-2.5-flash")`
  * `backend/src/observability/tracer.py:54` — `self.model_name: str = "gpt-4o-mini"`
  * `backend/src/observability/cost_calculator.py:5,32` — `"gpt-4o-mini"` pricing table + default
* **Problem:** Model defaults are scattered and inconsistent (gpt-4o-mini vs gpt-4.1-mini vs gemini). Changing the fleet model requires editing many files; the tracer/cost-calculator hardcode a model name that may not match the actually configured `MODEL_ID` / `OPENAI_MODEL`.
* **Fix:** Single source of truth in `core/config.Settings` (`model_id`, `eval_model`). Tracer/cost-calculator should read the active model from settings or the run trace, not a string literal.

### 4.5 Embedding dimension (768) hardcoded across the knowledge stack

* **Files:** `backend/src/services/knowledge/embedder.py:13` (`TARGET_VECTOR_DIMENSION = 768`), and the literal `768` is repeated in `schemas.py`, `vector_store.py:44` (docstring + `VectorParams(size=...)`), `pipeline.py`.
* **Problem:** `768` is tied to `embeddinggemma-2-text-270m`. Switching embedding models (different dim) requires editing multiple files; the vector store creates collections with a hardcoded size that could silently mismatch a new embedder.
* **Fix:** Derive the dimension from the configured `EMBEDDING_MODEL` / a probe at startup, expose it once via `Settings.embedding_dim`, and have the vector store read it. Keep the constant as a fallback only.

### 4.6 Qdrant collection prefix `ws-` hardcoded in two places

* **Files:** `backend/src/services/knowledge/document_store.py:159`, `backend/src/services/knowledge/vector_store.py:41`
* **Problem:** Both files independently define `f"ws-{valid_id}"`. Changing the prefix requires two edits; risk of drift.
* **Fix:** Single helper (e.g. `workspace_collection_name(id)` in a shared module) used by both the document store and the vector store.

### 4.7 Eval target thresholds hardcoded per suite

* **Files:** `evals/uc03/tool_selection.py:55` (`TARGET = 0.9`), `evals/uc01/intent_classification.py` (`TARGET = 0.85`), `evals/kb/grounding.py:29` (`TARGET = 1.0`)
* **Problem:** Pass/fail thresholds live in each runner. Acceptable for now, but for reporting consistency they should match the rubric in one place (e.g. `evals/targets.yaml` or a shared `evals/_targets.py`) so reviewers can see the targets without reading each runner.
* **Fix:** Centralise eval targets in one config the runners import; document the rubric mapping (UC-01 ≥85% primary_intent, UC-03 ≥90% tool selection, KB 100% grounded).

### 4.8 Mock-API default port 8010 hardcoded

* **File:** `mock_apis/__main__.py` (`--port default=8010`)
* **Problem:** Only a mild issue — the mock server defaults to port 8010, while `WORKSPACE_API_URLS` in `.env` lists `moc-mien-florist=http://127.0.0.1:8010` and `iron-viet-fitness=http://127.0.0.1:8001`. The gym workspace expects 8001 but the runner defaults to 8010, so two workspaces cannot run with the same default. Document or derive per-workspace default ports from a single source.
* **Fix:** Keep the CLI flag, but record the canonical per-workspace ports in `mock_apis/README.md` (and/or `mock_apis/data/*/meta.json`) so the `WORKSPACE_API_URLS` example and the runner agree.

### 4.9 Tenant business code prefixes hardcoded in PII masking regex

* **File:** `backend/src/utils/pii_mask.py:79` (`_BUSINESS_CODE_RE = re.compile(r"\b(?:MM|MS|TV|BKS|YC|RQ|GD|MB)\d{3,}\b")`)
* **Problem:** To prevent the PII-Tracer model from misclassifying order and booking codes as `account_number`, a hardcoded regex whitelist is used. This hardcodes prefixes for only the two current demo tenants (`MM` for Mộc Miên Florist; `MS`, `TV`, `BKS`, `GD`, `MB`, `YC`, `RQ` for Iron Việt Fitness). If a new tenant is added, their order IDs will be masked as account numbers, breaking lookups.
* **Fix:** Load business code prefixes dynamically from each tenant's `/meta` configuration (`code_example` or `BusinessMeta`) or pass an allowed code prefix whitelist into `mask_text(text, allowed_prefixes=...)` and `mask_args`.
