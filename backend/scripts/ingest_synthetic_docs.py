"""CLI ingestion runner for business documents into multi-tenant knowledge base.

Ingests knowledge documents into the BizCare knowledge base using AdmissionGate
for admission control, concurrency regulation, and parallelized execution across
services and tenant workspaces.
"""

import argparse
import asyncio
import re
import sys
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from services.knowledge.vector_store import VectorStore

# Add src/ to python path to resolve modules
ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR / "src"))

import httpx
from langchain_openai import OpenAIEmbeddings

from services.knowledge.admission import AdmissionGate
from services.knowledge.document_store import DocumentStore, normalize_doc_id
from services.knowledge.embedder import KnowledgeEmbedder
from services.knowledge.pipeline import SUPPORTED_EXTENSIONS, IngestionPipeline
from services.knowledge.schemas import (
    DocumentIngestionStatus,
    IngestionReport,
    IngestionStatus,
)

WORKSPACE_ID_REGEX = re.compile(r"^[a-zA-Z0-9_\-]{1,64}$")


def create_patched_embedder(
    batch_size: int, max_connections: int = 10
) -> KnowledgeEmbedder:
    """Create KnowledgeEmbedder with custom httpx transport (disabled keepalive & extended timeout)."""
    http_client = httpx.Client(
        transport=httpx.HTTPTransport(retries=3),
        timeout=httpx.Timeout(180.0, connect=30.0),
        limits=httpx.Limits(
            max_keepalive_connections=0,
            max_connections=max_connections,
        ),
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


async def ingest_workspace_async(
    gate: AdmissionGate,
    pipeline: IngestionPipeline,
    executor: ThreadPoolExecutor,
    ws_name: str,
    ws_dir: Path,
    actor: str,
    exclude: list[str] | None = None,
    extensions: list[str] | None = None,
) -> IngestionReport:
    """Ingest documents from directory for a workspace with admission gating and concurrency bounds."""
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

    if not candidate_files:
        return report

    parent_id = f"dir-{ws_name}-{uuid.uuid4().hex[:8]}"

    async with gate.admit_directory(
        workspace_id=ws_name, parent_id=parent_id
    ) as session:
        loop = asyncio.get_running_loop()

        async def process_file(
            idx: int, total: int, file_path: Path
        ) -> DocumentIngestionStatus:
            try:
                rel_path = file_path.resolve().relative_to(ws_dir.resolve()).as_posix()
                norm_doc_id = normalize_doc_id(rel_path)
            except Exception:
                norm_doc_id = file_path.name

            try:
                async with session.admit_child(norm_doc_id):
                    doc_status = await loop.run_in_executor(
                        executor,
                        pipeline.ingest,
                        file_path,
                        ws_name,
                        actor,
                        ws_dir,
                    )
            except Exception as exc:
                doc_status = DocumentIngestionStatus(
                    doc_id=norm_doc_id,
                    uri=norm_doc_id,
                    chunks_count=0,
                    status=IngestionStatus.FAILED,
                    error=str(exc),
                )

            print(
                f"[{idx + 1}/{total}] [{ws_name}] Processed {file_path}. {doc_status.status}"
            )
            return doc_status

        child_tasks = [
            asyncio.create_task(process_file(i, len(candidate_files), f))
            for i, f in enumerate(candidate_files)
        ]
        doc_statuses = await asyncio.gather(*child_tasks)

    for doc_status in doc_statuses:
        report.documents.append(doc_status)
        if doc_status.status in (IngestionStatus.ACTIVE, IngestionStatus.STORED):
            report.succeeded_documents += 1
            report.total_chunks += doc_status.chunks_count
        elif doc_status.status == IngestionStatus.UNCHANGED:
            report.unchanged_documents += 1
        elif doc_status.status == IngestionStatus.SKIPPED:
            report.skipped_documents += 1
        else:
            report.failed_documents += 1

    return report


def ingest_workspace(
    pipeline: IngestionPipeline,
    ws_name: str,
    ws_dir: Path,
    actor: str,
    exclude: list[str] | None = None,
    extensions: list[str] | None = None,
    gate: AdmissionGate | None = None,
    executor: ThreadPoolExecutor | None = None,
) -> IngestionReport:
    """Synchronous entry point for workspace ingestion with admission gate."""
    local_gate = gate or AdmissionGate()
    local_executor = executor or ThreadPoolExecutor(max_workers=local_gate.global_limit)
    try:
        return asyncio.run(
            ingest_workspace_async(
                gate=local_gate,
                pipeline=pipeline,
                executor=local_executor,
                ws_name=ws_name,
                ws_dir=ws_dir,
                actor=actor,
                exclude=exclude,
                extensions=extensions,
            )
        )
    finally:
        if executor is None:
            local_executor.shutdown(wait=False)


async def async_main(args: argparse.Namespace) -> int:
    """Asynchronous runner coordinating parallel ingestion across workspaces and files."""
    workspace_pairs = list(zip(args.workspaces, args.workspace_dirs))

    print(f"=== Knowledge Base Ingestion (Dry-run: {args.dry_run}) ===")
    max_workers = args.max_workers or max(args.global_limit, 4)
    print(
        f"Concurrency settings: Global limit (G)={args.global_limit}, "
        f"Workspace limit (W)={args.ws_limit}, Queue limit (Q)={args.queue_limit}, "
        f"Embed limit (E)={args.embed_limit}, Max workers={max_workers}"
    )

    gate = AdmissionGate(
        global_limit=args.global_limit,
        ws_limit=args.ws_limit,
        queue_limit=args.queue_limit,
        embed_limit=args.embed_limit,
    )

    embedder = (
        create_patched_embedder(
            batch_size=args.batch_size,
            max_connections=max(args.embed_limit * 2, 10),
        )
        if not args.dry_run
        else None
    )
    doc_store = (
        DocumentStore(max_pool_connections=max(args.global_limit, 10))
        if not args.dry_run
        else None
    )
    pipeline = IngestionPipeline(
        dry_run=args.dry_run,
        embedder=embedder,
        document_store=doc_store,
        vector_store=VectorStore(timeout=120),
        embedding_limit=args.embed_limit,
    )

    for ws_name, ws_dir in workspace_pairs:
        print(f"\n--- Queued workspace: {ws_name} ---")
        print(f"Source Directory: {ws_dir.resolve()}")

    with ThreadPoolExecutor(
        max_workers=max_workers, thread_name_prefix="ingest-worker"
    ) as executor:
        workspace_tasks = [
            asyncio.create_task(
                ingest_workspace_async(
                    gate=gate,
                    pipeline=pipeline,
                    executor=executor,
                    ws_name=ws_name,
                    ws_dir=ws_dir,
                    actor=args.actor,
                    exclude=args.exclude,
                    extensions=args.extensions,
                )
            )
            for ws_name, ws_dir in workspace_pairs
        ]

        reports = await asyncio.gather(*workspace_tasks)

    total_docs = 0
    total_chunks = 0
    total_failed = 0
    total_unchanged = 0
    total_skipped = 0

    # 1. Print detailed document results per workspace
    for ws_name, report in zip(args.workspaces, reports):
        print(f"\nWorkspace '{ws_name}' Results:")
        for doc in report.documents:
            mark = (
                "[OK]"
                if doc.status in (IngestionStatus.ACTIVE, IngestionStatus.STORED)
                else "[UNCHANGED]"
                if doc.status == IngestionStatus.UNCHANGED
                else "[SKIPPED]"
                if doc.status == IngestionStatus.SKIPPED
                else "[FAIL]"
            )
            err_msg = f" ({doc.error})" if doc.error else ""
            print(f"  {mark} {doc.uri:<60} -> {doc.chunks_count} chunks{err_msg}")

    # 2. Collect and display all workspace summaries together at the end
    print("\n==========================================")
    print("Ingestion Summaries by Workspace:")
    print("------------------------------------------")
    for ws_name, report in zip(args.workspaces, reports):
        print(f"Workspace '{ws_name}' Summary:")
        print(f"  Total Documents : {report.total_documents}")
        print(f"  Succeeded       : {report.succeeded_documents}")
        print(f"  Unchanged       : {report.unchanged_documents}")
        print(f"  Skipped         : {report.skipped_documents}")
        print(f"  Failed          : {report.failed_documents}")
        print(f"  Total Chunks    : {report.total_chunks}")
        print()

        total_docs += report.total_documents
        total_chunks += report.total_chunks
        total_failed += report.failed_documents
        total_unchanged += report.unchanged_documents
        total_skipped += report.skipped_documents

    print("==========================================")
    print(
        f"Final Report: {total_docs} docs processed, {total_chunks} chunks, "
        f"{total_unchanged} unchanged, {total_skipped} skipped, {total_failed} failures."
    )

    return total_failed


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
        default=32,
        help="Batch size for vector embedding generation (default: 4).",
    )

    parser.add_argument(
        "--global-limit",
        "-G",
        type=int,
        default=10,
        help="Maximum concurrent operations permitted across all workspaces (default: 10).",
    )
    parser.add_argument(
        "--ws-limit",
        "-W",
        type=int,
        default=5,
        help="Maximum concurrent operations permitted per workspace (default: 5).",
    )
    parser.add_argument(
        "--queue-limit",
        "-Q",
        type=int,
        default=2,
        help="Maximum waiting operations per document key (default: 2).",
    )
    parser.add_argument(
        "--embed-limit",
        "-E",
        type=int,
        default=2,
        help="Maximum concurrent embedding requests permitted (default: 2).",
    )
    parser.add_argument(
        "--max-workers",
        type=int,
        default=None,
        help="Thread pool worker count for CPU parsing and I/O (default: max(G, 4)).",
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

    # 5. Validate concurrency limits
    if args.global_limit <= 0:
        parser.error("--global-limit must be greater than 0.")
    if args.ws_limit <= 0:
        parser.error("--ws-limit must be greater than 0.")
    if args.queue_limit <= 0:
        parser.error("--queue-limit must be greater than 0.")
    if args.embed_limit <= 0:
        parser.error("--embed-limit must be greater than 0.")
    if args.max_workers is not None and args.max_workers <= 0:
        parser.error("--max-workers must be greater than 0.")

    total_failed = asyncio.run(async_main(args))
    if total_failed > 0:
        sys.exit(1)


if __name__ == "__main__":
    main()
