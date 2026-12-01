# Knowledge Base Deferred Tasks & Improvements

This document tracks identified review findings and verified architectural designs deferred for subsequent implementation cycles.

---

## Task 1: StructureAwareChunker Parsing & Chunking Philosophy (Issues 3 & 4)

* **Status:** Implemented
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
* **Target Enhancement:** In a follow-up refactor, investigate converting complex or multi-row Markdown tables into row-level tabular batches (where every chunk embeds the column header row, matching the tabular CSV chunking paradigm in AGENTS.md), while retaining atomic table blocks for small lookup tables.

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

### 4.1 UC-01 prompt is hardcoded to one tenant (Iron Việt Fitness) — ✅ Done

> Resolved: `prompt.py` now builds the system prompt from the per-tenant `/meta` (`tenant.py: TenantProfile`).

* **File:** `backend/src/agents/uc01_intent_extraction/prompt.py:2-3`
* **Problem:** `SYSTEM_PROMPT` opens with *"You are the intent-classification component for Iron Việt Fitness, a Vietnamese gym."* and bakes in gym concepts (MS/MB codes, gym domain). This makes UC-01 usable for only one workspace; Mộc Miên Florist (and future tenants) will get gym-flavoured classification.
* **Fix:** Pull business name, industry, code examples, and supported intents from per-tenant `/meta` (`BusinessMeta`) and build the system prompt dynamically per workspace — same pattern `tools/descriptions.py` already uses for UC-03 tools. Store the base template in code, inject tenant facts at runtime.

### 4.2 UC-01 tool base URL hardcoded to gym mock port — ✅ Done

> Resolved: `tools.py` uses the shared `BusinessApiClient` via `load_workspace` (`WORKSPACE_API_URLS`).

* **File:** `backend/src/agents/uc01_intent_extraction/tools.py:11`
* **Problem:** `GymAPI.base_url` falls back to `os.getenv("GYM_API_BASE_URL", "http://127.0.0.1:8001")`. The env var `GYM_API_BASE_URL` is NOT in `.env` / `operation.env.example`, so the default port `8001` is effectively always used and only works for the gym workspace. UC-03 already solved this generically via `WORKSPACE_API_URLS` (workspace_id→url map) + `BusinessApiClient`.
* **Fix:** Replace `GymAPI` with the shared `tools.api_client.BusinessApiClient` (or read `WORKSPACE_API_URLS`), so UC-01 lookups resolve the right mock/real API per workspace. Remove `GYM_API_BASE_URL`.

### 4.3 PII-Tracer endpoint default hardcoded to a specific host - CLOSED

> Not a bug: PII tracer is private, self-hosted service. Using external third party service for sensitive task such as PII masking is general counterproductive and exceptional.

* **File:** `backend/src/utils/pii_mask.py:27`
* **Problem:** `DEFAULT_ENDPOINT = os.getenv("PII_TRACER_URL", "http://oracle-vps-arm-1:8980")`. The fallback hostname `oracle-vps-arm-1` is a team VPS; anyone without that env var will silently fall back to an unreachable host and get the regex-degraded masker. The endpoint should have no magic default (require the env var, or read from `core.config.Settings`).
* **Fix:** Add `pii_tracer_url` to `core/config.Settings` (required, like `qdrant_url`), and have `pii_mask.py` read it via `get_settings()` instead of a module-level `os.getenv` with a baked-in host.

### 4.4 Eval default model names hardcoded — ✅ Done for backend/src

> Resolved in backend/src: one LLM factory `core/llm.py` and the `AgentConfig.llm_model` default in `core/config.py`; tracer / cost calculator read the configured model. `evals/` still has its own defaults.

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

### 4.6 Qdrant collection prefix `ws-` hardcoded in two places - CLOSED

> Not a bug: per-provider prefix choice converging on `ws` is coincidental. Do not centralise.

* **Files:** `backend/src/services/knowledge/document_store.py:159`, `backend/src/services/knowledge/vector_store.py:41`
* **Problem:** Both files independently define `f"ws-{valid_id}"`. Changing the prefix requires two edits; risk of drift.
* **Fix:** Single helper (e.g. `workspace_collection_name(id)` in a shared module) used by both the document store and the vector store.

### 4.7 Eval target thresholds hardcoded per suite

* **Files:** `evals/uc03/tool_selection.py:55` (`TARGET = 0.9`), `evals/uc01/intent_classification.py` (`TARGET = 0.85`)
* **Problem:** Pass/fail thresholds live in each runner. Acceptable for now, but for reporting consistency they should match the rubric in one place (e.g. `evals/targets.yaml` or a shared `evals/_targets.py`) so reviewers can see the targets without reading each runner.
* **Fix:** Centralise eval targets in one config the runners import; document the rubric mapping (UC-01 ≥85% primary_intent, UC-03 ≥90% tool selection, KB 100% grounded).

### 4.8 Mock-API default port 8010 hardcoded

* **File:** `mock_apis/__main__.py` (`--port default=8010`)
* **Problem:** Only a mild issue — the mock server defaults to port 8010, while `WORKSPACE_API_URLS` in `.env` lists `moc-mien-florist=http://127.0.0.1:8010` and `iron-viet-fitness=http://127.0.0.1:8001`. The gym workspace expects 8001 but the runner defaults to 8010, so two workspaces cannot run with the same default. Document or derive per-workspace default ports from a single source.
* **Fix:** Keep the CLI flag, but record the canonical per-workspace ports in `mock_apis/README.md` (and/or `mock_apis/data/*/meta.json`) so the `WORKSPACE_API_URLS` example and the runner agree.

---

## Task 5: Unified Tenant Context Extraction (Header and Body) & Middleware Refactor

* **Status:** Deferred
* **Affected Components:** `src/api/deps.py`, `src/api/v1/endpoints/chat.py`

### Scope & Description

* **Problem:** `src/api/deps.py` defines `get_tenant_context` for `X-Workspace-ID` header extraction, but conversational endpoints (such as `src/api/v1/endpoints/chat.py`) manually extract `workspace_id` from the `ChatRequest` JSON payload body. `deps.py` is currently unmounted across active route handlers.
* **Target Enhancement:**
  1. Expand tenant context resolution to accept `workspace_id` from either the `X-Workspace-ID` HTTP header or a request body key.
  2. Investigate implementing an idiomatic FastAPI middleware to handle workspace extraction globally and inject the resolved `TenantContext` into request state / route handlers if feasible natively and idiomatically in FastAPI.
  3. Refactor existing manual extraction code in `chat.py` (and any future endpoints) to use the unified dependency / middleware.

---

## Task 6: Align Workspace ID Format with SeaweedFS Invariants

* **Status:** Deferred
* **Affected Components:** `src/api/deps.py`, `src/services/knowledge/document_store.py`

### Scope & Description

* **Problem:** `src/api/deps.py` validates workspace IDs with regex `^[a-zA-Z0-9_\-]{1,64}$` (permitting uppercase characters and underscores). However, SeaweedFS S3 bucket naming and downstream storage adapters (`DocumentStore`, `VectorStore`) strictly require `^[a-z0-9][a-z0-9-]{1,58}[a-z0-9]$` (lowercase alphanumeric and hyphens only, 3–60 chars).
* **Target Enhancement:** Force all workspace IDs project-wide to take only lowercase alphanumeric characters and hyphens, harmonizing API validation with SeaweedFS bucket naming invariants.

---

## Task 7: Defect — Event Loop Blocking in Chat Endpoint (`send_chat_message`)

* **Status:** Open Defect
* **Affected Component:** `src/api/v1/endpoints/chat.py` (`send_chat_message`)

### Scope & Description

* **Problem:** `send_chat_message` is declared as an `async def` route handler, but invokes `agent.run()` synchronously. In FastAPI, calling synchronous, blocking code inside an async handler runs directly on the main event loop thread, blocking concurrent request handling across the application.
* **Target Fix:** Offload synchronous `agent.run()` execution to a worker thread via `fastapi.concurrency.run_in_threadpool` or `asyncio.to_thread`, or implement a native asynchronous execution interface (`arun()`) on `UC03Agent`.

---

## Task 8: Defect — Path Resolution Asymmetry in Trace Storage (`get_workspace_traces`)

* **Status:** Open Defect
* **Affected Component:** `src/observability/storage.py` (`get_workspace_traces`)

### Scope & Description

* **Problem:** `save_run_trace()` resolves relative storage paths via `get_trace_root()`, which searches `Path(__file__).resolve().parents[3] / p.name` (repository root). Conversely, `get_workspace_traces()` uses `Path(base_dir) if base_dir else Path(DEFAULT_TRACE_DIR)` directly, bypassing `get_trace_root()`.
* **Impact:** When running from different working directories without an explicit `base_dir`, `get_workspace_traces()` fails to locate trace files written by `save_run_trace()`.
* **Target Fix:** Update `get_workspace_traces()` to resolve its root path via `get_trace_root(base_dir)`.

---

## Task 9: Refactor Repo-Root 'vendor' Directory into Domain Services

* **Status:** Deferred
* **Affected Components:** `<repo>/vendor`, `src/utils/pii_mask.py`, `src/services/`

### Scope & Description

* **Problem:** PII tracer client (`vendor/pii_tracer_client`) is wrongfully placed at the repository root as vendored code and consumed by `src/utils/pii_mask.py` via dynamic `sys.path` injection (`Path(__file__).resolve().parents[3] / "vendor"`). However, the PII masking model client and postprocessor code are fully self-made implementations rather than an external third-party vendored package.
* **Target Enhancement:**
  1. Refactor and move the self-made PII masking model client, token classification heads, and postprocessor logic from `<repo>/vendor/pii_tracer_client` into the backend domain services layer (e.g., `src/services/pii/` or an integrated privacy/masking service).
  2. Eliminate dynamic `sys.path` manipulation in `src/utils/pii_mask.py`, converting all imports to canonical workspace package imports (`from services...`).
  4. Ensure model assets (`heads.safetensors`, `pii_head_config.json`, `tokenizer.json`) resolve deterministically through runtime configuration or standard asset directories rather than repository root traversal.

---

## Task 10: Deduplicate Breadcrumb Composition in StructureAwareChunker

* **Status:** Open Refactor
* **Affected Component:** `src/services/knowledge/chunker.py` (`StructureAwareChunker.chunk_markdown`)

### Scope & Description

* **Problem:** In `chunk_markdown()`, breadcrumb composition is duplicated across two decoupled paths: `current_section_path()` constructs `" > ".join(...)` for the string `location`, while `emit_chunk()` receives `sec_path` as a parameter but independently recomputes `heading_hierarchy` from the live `breadcrumb_stack`. Because `emit_chunk` inspects the mutable stack directly instead of deriving from the same atomic snapshot as `sec_path`, their values can conceptually diverge if block buffering or stack popping operations shift between chunk boundaries.
* **Target Enhancement:** Unify breadcrumb derivation to a single authoritative source: derive both the display string (`location`) and hierarchical list (`heading_path`) directly from the breadcrumb stack at the exact moment a chunk is assembled.

---

## Task 11: DocumentStore.check_ingest_candidate is not read-only

* **Type:** Refactor
* **Affected Component:** `src/services/knowledge/document_store.py` (`check_ingest_candidate`)

### Scope & Description

* **Problem:** `DocumentStore.check_ingest_candidate()` suggests a read-only operation. In reality, it may do index repair for the target workspace if all of these following are true: exists allocated version for document candidate, document candidate content is unchanged compared to active and latest version, allocated version does not exist in index or state does not match.c
* **Target Fix:**
  1. Remove all mutating calls (`ensure_bucket_exists`, `_upsert_index_entry`) from `check_ingest_candidate()`.
  2. Let `check_ingest_candidate` fail with clearer errors.
  3. Relocate directory index repair rebuild procedures (`rebuild_index`) or post-check step.

---

## Task 12: Defect — Unknown Workspace IDs Served with Platform Defaults

* **Status:** Mitigated (directory allowlist), open until a workspace registry exists
* **Affected Components:** `src/api/v1/endpoints/chat.py` (`get_orchestrator`), `src/core/config.py` (`load_agent_config`, `configured_workspaces`)

### Scope & Description

* **Problem:** Without a registration check, `POST /api/v1/chat/message` accepted any well-formed workspace ID. `load_agent_config()` returned platform defaults for an ID with no workspace directory, `load_policy()` returned `{}`, and `load_brand_voice()` returned `DEFAULT_BRAND_VOICE`. The request was therefore served, never validated, with fail-open semantics. Only the Messenger webhook consulted `configured_workspaces()`.
* **Mitigation:** `require_configured_workspace()` rejects IDs without a workspace directory, logs the rejection, and `get_orchestrator()` maps it to `ForbiddenError`. Directory presence is the only registration signal today, so a business that creates `<WORKSPACE_CONFIG_DIR>/<id>/` is accepted immediately and a removed directory revokes access on the next request.
* **Target Fix:** Replace the directory check with a workspace registry once self-serve onboarding exists. The registry must own creation, ownership, and config writes, and `require_configured_workspace()` is the single call site to switch.

---

## Task 13: Split Divergent Responsibilities in `core/config.py`

* **Status:** Deferred
* **Affected Component:** `src/core/config.py`

### Scope & Description

* **Problem:** `src/core/config.py` exhibits Divergent Change by combining unrelated responsibilities in a single module: platform `Settings`, per-workspace `AgentConfig`, YAML and Markdown file loaders (`load_policy`, `load_brand_voice`), secret unsealing (`_unseal`), and workspace registration checks (`configured_workspaces`, `require_configured_workspace`).
* **Target Enhancement:** Split `core/config.py` into focused modules with a single reason to change (e.g., platform settings, workspace agent config and asset loaders, secret unsealing, and workspace registration).