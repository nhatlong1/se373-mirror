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
