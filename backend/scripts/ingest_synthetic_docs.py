"""CLI ingestion runner for business documents into multi-tenant knowledge base.

Ingests knowledge documents into the BizCare knowledge base
"""

import argparse
import re
import sys
from pathlib import Path

# Add src/ to python path to resolve modules
ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR / "src"))

import httpx
from langchain_openai import OpenAIEmbeddings

from services.knowledge.embedder import KnowledgeEmbedder
from services.knowledge.pipeline import SUPPORTED_EXTENSIONS, IngestionPipeline
from services.knowledge.schemas import IngestionReport, IngestionStatus

WORKSPACE_ID_REGEX = re.compile(r"^[a-zA-Z0-9_\-]{1,64}$")


def create_patched_embedder(batch_size: int) -> KnowledgeEmbedder:
    """Create KnowledgeEmbedder with custom httpx transport (disabled keepalive & extended timeout)."""
    http_client = httpx.Client(
        transport=httpx.HTTPTransport(retries=3),
        timeout=httpx.Timeout(180.0, connect=15.0),
        limits=httpx.Limits(max_keepalive_connections=0, max_connections=10),
    )
    embedder = KnowledgeEmbedder(batch_size=batch_size)
    embedder._client = OpenAIEmbeddings(
        base_url=embedder.endpoint_url,
        api_key=embedder.api_key,
        model=embedder.model_name,
        http_client=http_client,
        check_embedding_ctx_length=False,
    )
    return embedder


def ingest_workspace(
    pipeline: IngestionPipeline,
    ws_name: str,
    ws_dir: Path,
    actor: str,
    exclude: list[str] | None = None,
    extensions: list[str] | None = None,
) -> IngestionReport:
    """Ingest documents from directory for a workspace, respecting exclude filters and extension filters."""
    exclude_set = set(exclude or [])
    allowed_exts = (
        {
            ext.lower() if ext.startswith(".") else f".{ext.lower()}"
            for ext in extensions
        }
        if extensions
        else set(SUPPORTED_EXTENSIONS.keys())
    )

    candidate_files = sorted(
        [
            f
            for f in ws_dir.rglob("*")
            if f.is_file()
            and f.name not in exclude_set
            and f.suffix.lower() in allowed_exts
            and f.stat().st_size > 0
        ]
    )

    report = IngestionReport(workspace_id=ws_name)
    report.total_documents = len(candidate_files)

    for f in candidate_files:
        doc_status = pipeline.ingest_file(f, workspace_id=ws_name, actor=actor, ingestion_root=ws_dir)
        print(f"Processed {f}. {doc_status.status}")
        # if doc_status.status not in (IngestionStatus.STORED, IngestionStatus.ACTIVE):
        #     print("\tError:", doc_status.error)
        report.documents.append(doc_status)
        if doc_status.status == IngestionStatus.ACTIVE:
            report.succeeded_documents += 1
            report.total_chunks += doc_status.chunks_count
        else:
            report.failed_documents += 1

    return report


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Ingest business documents into BizCare multi-tenant knowledge base."
    )
    parser.add_argument(
        "--workspaces",
        nargs="+",
        type=str,
        required=True,
        help="List of unique workspace identifiers (e.g. moc-mien-florist iron-viet-fitness).",
    )
    parser.add_argument(
        "--workspace-dirs",
        nargs="+",
        type=Path,
        required=True,
        help="List of corresponding workspace document directories.",
    )
    parser.add_argument(
        "--actor",
        type=str,
        default="one-off-ingestion",
        help="Actor identifier recorded in document audit logs.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Execute normalisation and chunking offline without calling external services.",
    )

    parser.add_argument(
        "--exclude",
        nargs="+",
        default=[],
        help="List of filenames or patterns to exclude from ingestion.",
    )
    parser.add_argument(
        "--extensions",
        nargs="+",
        default=None,
        help="List of file extensions to include (e.g. .md .pdf). Defaults to all supported formats.",
    )

    parser.add_argument(
        "--batch-size",
        type=int,
        default=4,
        help="Batch size for vector embedding generation (default: 4).",
    )

    args = parser.parse_args()

    # 1. Length MUST match
    if len(args.workspaces) != len(args.workspace_dirs):
        parser.error(
            f"Argument count mismatch: --workspaces has {len(args.workspaces)} items, "
            f"but --workspace-dirs has {len(args.workspace_dirs)} items. Lengths must match exactly."
        )

    # 2. Workspace names MUST be unique
    seen_workspaces = set()
    duplicate_names = []
    for name in args.workspaces:
        if name in seen_workspaces:
            duplicate_names.append(name)
        seen_workspaces.add(name)

    if duplicate_names:
        parser.error(
            f"Duplicate workspace identifiers found in --workspaces: {list(set(duplicate_names))}. "
            "All workspace names must be unique."
        )

    # 3. Validate workspace name format
    for name in args.workspaces:
        if not WORKSPACE_ID_REGEX.match(name):
            parser.error(
                f"Invalid workspace identifier '{name}'. Must be 1-64 alphanumeric, dash, or underscore characters."
            )

    # 4. All workspace dirs MUST exist
    missing_dirs = [
        str(d) for d in args.workspace_dirs if not d.exists() or not d.is_dir()
    ]
    if missing_dirs:
        parser.error(
            f"The following workspace directories do not exist or are not directories: {missing_dirs}"
        )

    # 5. Pair workspace at index with dir at that index (Workspace dir MAY NOT be unique)
    workspace_pairs = list(zip(args.workspaces, args.workspace_dirs))

    print(f"=== Knowledge Base Ingestion (Dry-run: {args.dry_run}) ===")

    embedder = create_patched_embedder(args.batch_size) if not args.dry_run else None
    pipeline = IngestionPipeline(dry_run=args.dry_run, embedder=embedder)
    total_docs = 0
    total_chunks = 0
    total_failed = 0

    for ws_name, ws_dir in workspace_pairs:
        print(f"\n--- Ingesting workspace: {ws_name} ---")
        print(f"Source Directory: {ws_dir.resolve()}")

        report = ingest_workspace(
            pipeline, ws_name, ws_dir, args.actor, args.exclude, args.extensions
        )

        for doc in report.documents:
            mark = (
                "[OK]"
                if doc.status in (IngestionStatus.ACTIVE, IngestionStatus.STORED)
                else "[FAIL]"
            )
            err_msg = f" ({doc.error})" if doc.error else ""
            print(f"  {mark} {doc.uri:<60} -> {doc.chunks_count} chunks{err_msg}")

        print(f"\nWorkspace '{ws_name}' Summary:")
        print(f"  Total Documents : {report.total_documents}")
        print(f"  Succeeded       : {report.succeeded_documents}")
        print(f"  Failed          : {report.failed_documents}")
        print(f"  Total Chunks    : {report.total_chunks}")

        total_docs += report.total_documents
        total_chunks += report.total_chunks
        total_failed += report.failed_documents

    print("\n==========================================")
    print(
        f"Final Report: {total_docs} docs processed, {total_chunks} chunks, {total_failed} failures."
    )

    if total_failed > 0:
        sys.exit(1)


if __name__ == "__main__":
    main()
