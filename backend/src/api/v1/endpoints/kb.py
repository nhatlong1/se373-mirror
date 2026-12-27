"""Knowledge Base API endpoints managing document ingestion, reindexing, rollback, and deletion."""

from __future__ import annotations

import asyncio
import io
import logging
import shutil
import tempfile
from pathlib import Path
from typing import Annotated, BinaryIO
from uuid import uuid4

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    Query,
    Response,
    UploadFile,
    status,
)
from fastapi.responses import StreamingResponse

from api.deps import (
    get_knowledge_service,
    get_tenant_context,
    require_portal_owner,
)
from api.v1.ports import KnowledgeServiceProtocol
from core.exceptions import BadRequestError, NotFoundError, PayloadTooLargeError
from schemas.auth import User
from schemas.common import TenantContext
from schemas.kb import (
    CancelOperationResponse,
    DocumentErrorsBatchRequest,
    DocumentErrorsBatchResponse,
    EditDocumentRequest,
    IngestDirectoryRequest,
    KnowledgeQueryRequest,
    OperationsStatusBatchRequest,
    OperationsStatusBatchResponse,
    ReconcileResponse,
    RollbackRequest,
    UpdateDocumentMetadataRequest,
)
from services.knowledge.document_store import (
    DEFAULT_AUDIT_EVENTS_LIMIT,
    MAX_AUDIT_EVENTS_LIMIT,
    normalize_doc_id,
)
from services.knowledge.path_guard import resolve_workspace_directory
from services.knowledge.pipeline import SUPPORTED_EXTENSIONS
from services.knowledge.schemas import (
    AuditEvent,
    DirectoryIndex,
    DocType,
    DocumentManifest,
    DocumentMetadata,
    DocumentState,
    KnowledgeQueryResult,
    OperationEvent,
    OperationHandle,
    normalize_source_url,
)

logger = logging.getLogger(__name__)
# Enforce workspace-owner RBAC and X-Workspace-ID validation on every route in this router.
# Mutating routes still inject `owner` to read `owner.username` from FastAPI's per-request dependency cache.
router = APIRouter(dependencies=[Depends(require_portal_owner)])

EDITABLE_TEXT_DOC_TYPES: frozenset[DocType] = frozenset({DocType.TXT, DocType.MARKDOWN, DocType.HTML})
EDITABLE_TEXT_EXTENSIONS: frozenset[str] = frozenset(
    ext for ext, doc_type in SUPPORTED_EXTENSIONS.items() if doc_type in EDITABLE_TEXT_DOC_TYPES
)
UNSUPPORTED_FORMAT_MESSAGE_TEMPLATE = (
    "Định dạng tệp '{ext}' không được hỗ trợ. "
    "Chỉ hỗ trợ 4 nhóm định dạng: Plaintext (.txt, .md, .markdown, .html), "
    "PDF (.pdf), CSV (.csv), XLSX (.xlsx)."
)
NON_EDITABLE_FORMAT_MESSAGE_TEMPLATE = (
    "Định dạng tệp '{ext}' không hỗ trợ chỉnh sửa trực tiếp. "
    "Chỉ hỗ trợ chỉnh sửa nội dung cho định dạng văn bản thuần "
    "(.txt, .md, .markdown, .html)."
)
_STAGE_COPY_CHUNK_BYTES = 64 * 1024
MAX_UPLOAD_SIZE_BYTES = 50 * 1024 * 1024  # 50 MiB


async def _stage_and_ingest(
    *,
    service: KnowledgeServiceProtocol,
    workspace_id: str,
    doc_id: str,
    actor: str,
    action_label: str,
    file_stream: BinaryIO,
    empty_error_detail: str = "Tệp tải lên rỗng (0 bytes). Hệ thống từ chối tệp rỗng theo BizCare §2.2.c.",
    source_url: str | None = None,
    show_quote: bool | None = None,
) -> OperationHandle:
    """Stage upload or edit content into a temporary directory and schedule ingestion."""
    upload_staging_dir = Path(tempfile.gettempdir()) / "bizcare_uploads" / workspace_id / uuid4().hex

    def _stage_to_disk() -> Path:
        first_chunk = file_stream.read(_STAGE_COPY_CHUNK_BYTES)
        if not first_chunk:
            raise BadRequestError(detail=empty_error_detail)
        if len(first_chunk) > MAX_UPLOAD_SIZE_BYTES:
            raise PayloadTooLargeError(
                detail=f"Kích thước tệp vượt quá giới hạn tối đa ({MAX_UPLOAD_SIZE_BYTES} bytes)."
            )

        upload_staging_dir.mkdir(parents=True, exist_ok=True)
        staging_root = upload_staging_dir.resolve()
        dest_path = (staging_root / Path(doc_id)).resolve()
        if not dest_path.is_relative_to(staging_root):
            raise BadRequestError(detail="Path traversal outside staging directory not permitted")

        dest_path.parent.mkdir(parents=True, exist_ok=True)
        total_bytes = len(first_chunk)
        with dest_path.open("wb") as buffer:
            buffer.write(first_chunk)
            while True:
                chunk = file_stream.read(_STAGE_COPY_CHUNK_BYTES)
                if not chunk:
                    break
                total_bytes += len(chunk)
                if total_bytes > MAX_UPLOAD_SIZE_BYTES:
                    raise PayloadTooLargeError(
                        detail=f"Kích thước tệp vượt quá giới hạn tối đa ({MAX_UPLOAD_SIZE_BYTES} bytes)."
                    )
                buffer.write(chunk)

        return dest_path

    try:
        dest_path = await asyncio.to_thread(_stage_to_disk)

        logger.info(
            "Scheduling ingestion of %s '%s' for workspace '%s' by '%s'",
            action_label,
            doc_id,
            workspace_id,
            actor,
        )
        return await service.ingest_file(
            workspace_id=workspace_id,
            file_path=dest_path,
            actor=actor,
            ingestion_root=upload_staging_dir,
            cleanup_on_completion=True,
            source_url=source_url,
            show_quote=show_quote,
        )
    except Exception:
        await asyncio.to_thread(shutil.rmtree, upload_staging_dir, ignore_errors=True)
        raise


@router.get(
    "/documents",
    response_model=DirectoryIndex,
    summary="List all documents in workspace index",
)
async def list_documents(
    tenant: Annotated[TenantContext, Depends(get_tenant_context)],
    service: Annotated[KnowledgeServiceProtocol, Depends(get_knowledge_service)],
) -> DirectoryIndex:
    """Fetch workspace directory index from S3."""
    return await service.list_documents(tenant.workspace_id)


@router.post(
    "/documents/errors",
    response_model=DocumentErrorsBatchResponse,
    summary="Batch-fetch persisted last_error projections for documents",
)
async def get_document_errors(
    payload: DocumentErrorsBatchRequest,
    tenant: Annotated[TenantContext, Depends(get_tenant_context)],
    service: Annotated[KnowledgeServiceProtocol, Depends(get_knowledge_service)],
) -> DocumentErrorsBatchResponse:
    """Fetch persisted last_error projections for a bounded batch of documents."""
    errors = await service.get_document_errors(tenant.workspace_id, payload.doc_ids)
    return DocumentErrorsBatchResponse(errors=errors)


@router.post(
    "/documents/ingest",
    response_model=OperationHandle,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Ingest a single document file",
)
async def ingest_document(
    file: Annotated[UploadFile, File(description="Document file to upload and ingest")],
    tenant: Annotated[TenantContext, Depends(get_tenant_context)],
    service: Annotated[KnowledgeServiceProtocol, Depends(get_knowledge_service)],
    owner: Annotated[User, Depends(require_portal_owner)],
    actor: Annotated[
        str | None,
        Form(
            deprecated=True,
            description="Deprecated ignored client actor; authenticated owner username is always used.",
        ),
    ] = None,
    doc_id: Annotated[str | None, Form(description="Optional custom document path identifier")] = None,
    source_url: Annotated[
        str | None,
        Form(description="Optional public business URL (http/https) for clickable citations."),
    ] = None,
    show_quote: Annotated[
        bool | None,
        Form(description="Optional toggle controlling whether verbatim citation excerpts are shown to customers."),
    ] = None,
) -> OperationHandle:
    """Upload and schedule ingestion of a single document through KnowledgeService and AdmissionGate."""
    raw_doc_id = doc_id or file.filename or "uploaded_document"
    normalized_doc_id = normalize_doc_id(raw_doc_id)
    ext = Path(normalized_doc_id).suffix.lower()
    if ext not in SUPPORTED_EXTENSIONS:
        raise BadRequestError(detail=UNSUPPORTED_FORMAT_MESSAGE_TEMPLATE.format(ext=ext))

    try:
        normalized_url = normalize_source_url(source_url) if source_url is not None else None
    except ValueError as exc:
        raise BadRequestError(detail=str(exc)) from exc

    return await _stage_and_ingest(
        service=service,
        workspace_id=tenant.workspace_id,
        doc_id=normalized_doc_id,
        actor=owner.username,
        action_label="file",
        file_stream=file.file,
        source_url=normalized_url if source_url is not None else None,
        show_quote=show_quote,
    )


@router.post(
    "/documents/{doc_id:path}/edit",
    response_model=OperationHandle,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Edit FAQ or policy content and trigger re-indexing (S5)",
)
async def edit_document(
    doc_id: str,
    payload: EditDocumentRequest,
    tenant: Annotated[TenantContext, Depends(get_tenant_context)],
    service: Annotated[KnowledgeServiceProtocol, Depends(get_knowledge_service)],
    owner: Annotated[User, Depends(require_portal_owner)],
) -> OperationHandle:
    """Edit an existing plaintext FAQ or policy document and schedule re-indexing."""
    content = payload.content
    normalized_doc_id = normalize_doc_id(doc_id)
    manifest = await service.get_document(tenant.workspace_id, normalized_doc_id)
    if manifest is None or manifest.state == DocumentState.DELETED:
        raise NotFoundError(detail=f"Document '{normalized_doc_id}' not found")

    ext = Path(normalized_doc_id).suffix.lower()
    if ext not in EDITABLE_TEXT_EXTENSIONS or manifest.doc_type not in EDITABLE_TEXT_DOC_TYPES:
        raise BadRequestError(detail=NON_EDITABLE_FORMAT_MESSAGE_TEMPLATE.format(ext=ext))

    new_bytes = content.encode("utf-8")

    return await _stage_and_ingest(
        service=service,
        workspace_id=tenant.workspace_id,
        doc_id=normalized_doc_id,
        actor=owner.username,
        action_label="edited document",
        file_stream=io.BytesIO(new_bytes),
        empty_error_detail="Nội dung tài liệu không được để trống (0 bytes).",
    )


@router.post(
    "/documents/ingest-directory",
    response_model=OperationHandle,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Ingest a directory of documents",
)
async def ingest_directory(
    payload: IngestDirectoryRequest,
    tenant: Annotated[TenantContext, Depends(get_tenant_context)],
    service: Annotated[KnowledgeServiceProtocol, Depends(get_knowledge_service)],
    owner: Annotated[User, Depends(require_portal_owner)],
) -> OperationHandle:
    """Schedule batch ingestion for a directory confined to the workspace ingestion root."""
    allowed_root, resolved_dir = resolve_workspace_directory(
        tenant.workspace_id,
        payload.dir_path,
        require_relative=True,
    )
    normalized_rel_path = resolved_dir.relative_to(allowed_root).as_posix()
    logger.info(
        "Scheduling directory ingestion for workspace '%s', dir '%s' by '%s'",
        tenant.workspace_id,
        normalized_rel_path,
        owner.username,
    )
    handle = await service.ingest_directory(
        workspace_id=tenant.workspace_id,
        dir_path=normalized_rel_path,
        actor=owner.username,
        recursive=payload.recursive,
    )
    return handle


@router.get(
    "/documents/{doc_id:path}/versions/{v}/content",
    summary="Stream raw content bytes for a specific document version",
)
async def read_version_content(
    doc_id: str,
    v: int,
    tenant: Annotated[TenantContext, Depends(get_tenant_context)],
    service: Annotated[KnowledgeServiceProtocol, Depends(get_knowledge_service)],
) -> Response:
    """Stream raw content bytes for a document version directly from object storage."""
    content = await service.read_version(tenant.workspace_id, doc_id, v)
    if content is None:
        raise NotFoundError(detail=f"Version {v} of document '{doc_id}' not found")
    return Response(content=content, media_type="application/octet-stream")


@router.get(
    "/documents/{doc_id:path}/versions",
    response_model=list[DocumentMetadata],
    summary="List all version metadata for a document",
)
async def list_document_versions(
    doc_id: str,
    tenant: Annotated[TenantContext, Depends(get_tenant_context)],
    service: Annotated[KnowledgeServiceProtocol, Depends(get_knowledge_service)],
) -> list[DocumentMetadata]:
    """Fetch complete version metadata history for a document."""
    manifest = await service.get_document(tenant.workspace_id, doc_id)
    if manifest is None:
        raise NotFoundError(detail=f"Document '{doc_id}' not found")
    return await service.list_versions(tenant.workspace_id, doc_id, manifest=manifest)


@router.get(
    "/documents/{doc_id:path}/audit",
    response_model=list[AuditEvent],
    summary="List recent append-only audit trail events for a document",
)
async def list_document_audit(
    doc_id: str,
    tenant: Annotated[TenantContext, Depends(get_tenant_context)],
    service: Annotated[KnowledgeServiceProtocol, Depends(get_knowledge_service)],
    limit: Annotated[
        int,
        Query(
            ge=1,
            le=MAX_AUDIT_EVENTS_LIMIT,
            description="Maximum number of recent audit events to return.",
        ),
    ] = DEFAULT_AUDIT_EVENTS_LIMIT,
) -> list[AuditEvent]:
    """Fetch bounded recent audit log events for a document from S3 object storage."""
    manifest = await service.get_document(tenant.workspace_id, doc_id)
    if manifest is None:
        raise NotFoundError(detail=f"Document '{doc_id}' not found")
    return await service.list_audit_events(tenant.workspace_id, doc_id, limit=limit)


@router.patch(
    "/documents/{doc_id:path}/metadata",
    response_model=DocumentManifest,
    summary="Update mutable document metadata (e.g. source_url) without re-indexing",
)
async def update_document_metadata(
    doc_id: str,
    payload: UpdateDocumentMetadataRequest,
    tenant: Annotated[TenantContext, Depends(get_tenant_context)],
    service: Annotated[KnowledgeServiceProtocol, Depends(get_knowledge_service)],
    owner: Annotated[User, Depends(require_portal_owner)],
) -> DocumentManifest:
    """Update business-configured metadata such as source_url for an existing document."""
    normalized_doc_id = normalize_doc_id(doc_id)
    has_source_url = "source_url" in payload.model_fields_set
    manifest = await service.update_document_metadata(
        tenant.workspace_id,
        normalized_doc_id,
        source_url=payload.source_url,
        update_source_url=has_source_url,
        show_quote=payload.show_quote,
        actor=owner.username,
    )
    if manifest is None:
        raise NotFoundError(detail=f"Document '{normalized_doc_id}' not found")
    return manifest


@router.get(
    "/documents/{doc_id:path}",
    response_model=DocumentManifest,
    summary="Get document manifest",
)
async def get_document(
    doc_id: str,
    tenant: Annotated[TenantContext, Depends(get_tenant_context)],
    service: Annotated[KnowledgeServiceProtocol, Depends(get_knowledge_service)],
) -> DocumentManifest:
    """Fetch document manifest from S3 for workspace."""
    manifest = await service.get_document(tenant.workspace_id, doc_id)
    if manifest is None:
        raise NotFoundError(detail=f"Document '{doc_id}' not found")
    return manifest


@router.post(
    "/documents/{doc_id:path}/index",
    response_model=OperationHandle,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Reindex a stored document",
)
async def reindex_document(
    doc_id: str,
    tenant: Annotated[TenantContext, Depends(get_tenant_context)],
    service: Annotated[KnowledgeServiceProtocol, Depends(get_knowledge_service)],
    owner: Annotated[User, Depends(require_portal_owner)],
    actor: Annotated[
        str | None,
        Query(
            deprecated=True,
            description="Deprecated ignored client actor; authenticated owner username is always used.",
        ),
    ] = None,
) -> OperationHandle:
    """Schedule discrete reindex operation for a stored document."""
    logger.info(
        "Scheduling reindexing of document '%s' in workspace '%s' by '%s'",
        doc_id,
        tenant.workspace_id,
        owner.username,
    )
    handle = await service.reindex(
        workspace_id=tenant.workspace_id,
        doc_id=doc_id,
        actor=owner.username,
    )
    return handle


@router.post(
    "/documents/{doc_id:path}/rollback",
    response_model=OperationHandle,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Rollback a document to a previous version",
)
async def rollback_document(
    doc_id: str,
    payload: RollbackRequest,
    tenant: Annotated[TenantContext, Depends(get_tenant_context)],
    service: Annotated[KnowledgeServiceProtocol, Depends(get_knowledge_service)],
    owner: Annotated[User, Depends(require_portal_owner)],
) -> OperationHandle:
    """Schedule discrete rollback operation for a document."""
    logger.info(
        "Scheduling rollback of document '%s' to version %d in workspace '%s' by '%s'",
        doc_id,
        payload.target_version,
        tenant.workspace_id,
        owner.username,
    )
    handle = await service.rollback(
        workspace_id=tenant.workspace_id,
        doc_id=doc_id,
        target_version=payload.target_version,
        actor=owner.username,
    )
    return handle


@router.post(
    "/documents/{doc_id:path}/retract",
    response_model=OperationHandle,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Retract document vectors from search index",
)
async def retract_document(
    doc_id: str,
    tenant: Annotated[TenantContext, Depends(get_tenant_context)],
    service: Annotated[KnowledgeServiceProtocol, Depends(get_knowledge_service)],
    owner: Annotated[User, Depends(require_portal_owner)],
    actor: Annotated[
        str | None,
        Query(
            deprecated=True,
            description="Deprecated ignored client actor; authenticated owner username is always used.",
        ),
    ] = None,
) -> OperationHandle:
    """Schedule discrete retract operation for a document."""
    logger.info(
        "Scheduling retraction of document '%s' in workspace '%s' by '%s'",
        doc_id,
        tenant.workspace_id,
        owner.username,
    )
    handle = await service.retract(
        workspace_id=tenant.workspace_id,
        doc_id=doc_id,
        actor=owner.username,
    )
    return handle


@router.delete(
    "/documents/{doc_id:path}",
    response_model=OperationHandle,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Delete a retracted document",
)
@router.post(
    "/documents/{doc_id:path}/delete",
    response_model=OperationHandle,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Delete a retracted document (POST alias)",
    include_in_schema=False,
)
async def delete_document(
    doc_id: str,
    tenant: Annotated[TenantContext, Depends(get_tenant_context)],
    service: Annotated[KnowledgeServiceProtocol, Depends(get_knowledge_service)],
    owner: Annotated[User, Depends(require_portal_owner)],
    actor: Annotated[
        str | None,
        Query(
            deprecated=True,
            description="Deprecated ignored client actor; authenticated owner username is always used.",
        ),
    ] = None,
) -> OperationHandle:
    """Schedule discrete delete operation for a document."""
    logger.info(
        "Scheduling deletion of document '%s' in workspace '%s' by '%s'",
        doc_id,
        tenant.workspace_id,
        owner.username,
    )
    handle = await service.delete(
        workspace_id=tenant.workspace_id,
        doc_id=doc_id,
        actor=owner.username,
    )
    return handle


# -----------------------------------------------------------------------------
# Observability, Event Streaming & Administration
# -----------------------------------------------------------------------------


@router.get(
    "/operations/events",
    summary="Persistent workspace-wide Server-Sent Events stream",
)
async def subscribe_workspace_events(
    tenant: Annotated[TenantContext, Depends(get_tenant_context)],
    service: Annotated[KnowledgeServiceProtocol, Depends(get_knowledge_service)],
) -> StreamingResponse:
    """Subscribe to persistent workspace-wide operation event stream with keepalive pings."""
    return StreamingResponse(
        service.subscribe_workspace(tenant.workspace_id),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.post(
    "/operations/status",
    response_model=OperationsStatusBatchResponse,
    summary="Batch-fetch operation event snapshots",
)
async def get_operations_status_batch(
    payload: OperationsStatusBatchRequest,
    tenant: Annotated[TenantContext, Depends(get_tenant_context)],
    service: Annotated[KnowledgeServiceProtocol, Depends(get_knowledge_service)],
) -> OperationsStatusBatchResponse:
    """Fetch latest status snapshots for a bounded batch of operations within the caller's workspace."""
    operations: dict[str, OperationEvent] = {}
    missing_op_ids: list[str] = []

    for op_id in dict.fromkeys(payload.op_ids):
        op = service.get_operation(op_id)
        if op is None or op.workspace_id != tenant.workspace_id:
            missing_op_ids.append(op_id)
            continue
        operations[op_id] = op

    return OperationsStatusBatchResponse(
        operations=operations,
        missing_op_ids=missing_op_ids,
    )


@router.get(
    "/operations/{op_id}/events",
    summary="Subscribe to SSE stream for a single operation until auto-closure",
)
async def subscribe_operation_events(
    op_id: str,
    tenant: Annotated[TenantContext, Depends(get_tenant_context)],
    service: Annotated[KnowledgeServiceProtocol, Depends(get_knowledge_service)],
) -> StreamingResponse:
    """Subscribe to SSE stream for a single operation until terminal event is emitted."""
    op = service.get_operation(op_id)
    if op is None or op.workspace_id != tenant.workspace_id:
        raise NotFoundError(detail=f"Operation '{op_id}' not found")

    return StreamingResponse(
        service.subscribe(op_id),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.post(
    "/operations/{op_id}/cancel",
    response_model=CancelOperationResponse,
    summary="Cancel a directory batch operation",
)
async def cancel_operation(
    op_id: str,
    tenant: Annotated[TenantContext, Depends(get_tenant_context)],
    service: Annotated[KnowledgeServiceProtocol, Depends(get_knowledge_service)],
) -> CancelOperationResponse:
    """Signal cooperative cancellation for a running directory task."""
    op = service.get_operation(op_id)
    if op is None or op.workspace_id != tenant.workspace_id:
        raise NotFoundError(detail=f"Operation '{op_id}' not found")

    cancelled = await service.cancel(op_id)
    return CancelOperationResponse(op_id=op_id, cancelled=cancelled)


@router.get(
    "/operations/{op_id}",
    response_model=OperationEvent,
    summary="Get operation event snapshot",
)
async def get_operation_snapshot(
    op_id: str,
    tenant: Annotated[TenantContext, Depends(get_tenant_context)],
    service: Annotated[KnowledgeServiceProtocol, Depends(get_knowledge_service)],
) -> OperationEvent:
    """Fetch the latest status snapshot of an operation."""
    op = service.get_operation(op_id)
    if op is None or op.workspace_id != tenant.workspace_id:
        raise NotFoundError(detail=f"Operation '{op_id}' not found")
    return op


@router.post(
    "/reconcile",
    response_model=ReconcileResponse,
    summary="Trigger administrative state reconciliation for workspace",
)
async def reconcile_workspace(
    tenant: Annotated[TenantContext, Depends(get_tenant_context)],
    service: Annotated[KnowledgeServiceProtocol, Depends(get_knowledge_service)],
    actor: Annotated[str, Query(description="Identity of actor initiating reconciliation")] = "reconcile",
) -> ReconcileResponse:
    """Trigger administrative crash recovery and state reconciliation pass."""
    stats = await service.reconcile(workspace_id=tenant.workspace_id, actor=actor)
    return ReconcileResponse(workspace_id=tenant.workspace_id, actor=actor, stats=stats)


# -----------------------------------------------------------------------------
# Knowledge Query & Retrieval
# -----------------------------------------------------------------------------


@router.post(
    "/query",
    response_model=KnowledgeQueryResult,
    status_code=status.HTTP_200_OK,
    summary="Query workspace knowledge base using hybrid search and relevance gate",
)
async def query_knowledge_base(
    payload: KnowledgeQueryRequest,
    tenant: Annotated[TenantContext, Depends(get_tenant_context)],
    service: Annotated[KnowledgeServiceProtocol, Depends(get_knowledge_service)],
) -> KnowledgeQueryResult:
    """Execute knowledge retrieval query using hybrid search and relevance gate."""
    return await service.query(
        workspace_id=tenant.workspace_id,
        query_text=payload.query_text,
        top_k=payload.top_k,
        relevance_threshold=payload.relevance_threshold,
        prefetch_limit=payload.prefetch_limit,
        method=payload.method,
        task=payload.task,
        coalesce=payload.coalesce,
        max_chunks_per_doc=payload.max_chunks_per_doc,
    )
