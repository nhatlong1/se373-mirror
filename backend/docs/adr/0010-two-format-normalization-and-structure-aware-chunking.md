# Two-format normalization and structure-aware AST chunking

## Context

Tenant documents arrive in Markdown, HTML, PDF, CSV, XLSX, and plain text. A custom recursive Markdown parser was attempted earlier and abandoned because edge-case decisions ballooned past project schedule and team capacity. Meanwhile, naive fixed-size splitting corrupts policy clauses, tables, and BM25 lexical matching at chunk boundaries.

## Decision

Normalize structured documents into two canonical intermediate formats and split them structurally (`src/services/knowledge/normalizer.py`, `src/services/knowledge/chunker.py`, `src/services/knowledge/frontmatter.py`, `src/services/knowledge/pipeline.py`):

- **Two canonical formats**: Prose documents normalize to Markdown (`.md` directly, `.html` via `MarkItDown`, and `.pdf` via `pymupdf4llm` with `use_ocr=False`) because common business formats express cleanly in Markdown. Tabular documents normalize to comma CSV (`.csv` via standard-library `csv.Sniffer`, and `.xlsx` per sheet via `openpyxl` with `data_only=True`) as a compact plaintext representation.
- **Explicit format exclusions**: PDF optical character recognition (OCR) is disabled (`use_ocr=False`) because running OCR exceeds available compute resources. Plain text (`.txt`) skips normalization and chunking completely and embeds as a single whole chunk; guessing structure on unstructured text creates unpredictable splits for both users and the application, so oversized `.txt` files fail at embedding to prompt editing or conversion to a structured format.
- **Mistletoe AST chunking with soft size budget**: Markdown splits on heading hierarchy via Mistletoe abstract syntax tree (AST) parsing with zero chunk overlap and a soft `max_chunk_chars=4000` ceiling calibrated to the embedding model context window and compute budget. Atomic blocks (paragraphs, tables, and fenced code blocks) never split mid-block, preserving semantic boundaries and avoiding BM25 edge-of-chunk term loss.
- **Header-repeated tabular batching**: CSV and XLSX chunks embed the complete header row in every chunk, bounded primarily by the soft `max_chunk_chars=4000` context guard with `table_batch_rows=1000` as a high row cap so compact tables (tens of rows) stay consolidated in a single chunk while large or wide sheets still split cleanly at row boundaries without cutting mid-row.
- **Breadcrumb injection and minimal frontmatter**: Section breadcrumbs (`location`, derived from headings, filename, or XLSX sheet title) prepend to `ProcessedChunk.text` before dense and sparse embedding to supply semantic context (especially for tables that carry little prose context), while `ChunkMetadata.page_content` stores clean un-prefixed text. Markdown YAML frontmatter (`yaml.BaseLoader`) is stripped and retains only `title` because users never query Qdrant metadata directly.

## Considered options

- Hand-written recursive Markdown parser: attempted and abandoned because edge-case complexity outstripped schedule and staffing.
- Fixed-token or overlapping sliding-window splitting: rejected because mid-block cuts corrupt policy clauses and tables and degrade BM25 matching across chunk edges.
- PDF OCR and heuristic `.txt` splitting: rejected due to compute limits for OCR and risk of surprising structural guesses on unstructured plaintext.
- Indexing arbitrary YAML frontmatter fields as Qdrant payload filters: rejected because no retrieval path filters by frontmatter fields.

## Consequences

- Policy clauses, tables, and section citations stay intact in retrieval.
- Merged or composite rows and columns in spreadsheets and tables remain unresolved by flat CSV normalization.
- Oversized atomic blocks or long `.txt` files can exceed the embedding model context window and fail ingestion.
- Changing chunking rules or breadcrumb formatting invalidates Qdrant indices and `chunk_index` ground truth in evaluation datasets, requiring full re-indexing.
