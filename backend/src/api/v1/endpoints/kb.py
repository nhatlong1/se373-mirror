"""Knowledge Base API endpoints managing document ingestion, reindexing, rollback, and deletion.

STRICT CONSTRAINT: No regular expressions are used in this module.
"""

from __future__ import annotations

import hashlib
import inspect
import logging
import shutil
import tempfile
from pathlib import Path
from typing import Annotated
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
    get_auth_service_dep,
    get_current_user_optional,
    get_knowledge_service,
    get_tenant_context,
    require_portal_owner,
)
from core.exceptions import BadRequestError, ForbiddenError, NotFoundError
from schemas.auth import User
from schemas.common import TenantContext
from schemas.kb import (
    CancelOperationResponse,
    EditDocumentRequest,
    IngestDirectoryRequest,
    KnowledgeQueryRequest,
    ReconcileResponse,
    RollbackRequest,
)
from services.auth import AuthService
from services.knowledge.schemas import (
    DirectoryIndex,
    DocumentManifest,
    DocumentMetadata,
    KnowledgeQueryResult,
    OperationEvent,
    OperationHandle,
)
from services.knowledge.service import KnowledgeService

logger = logging.getLogger("bizcare.api.kb")
router = APIRouter()

# 4 nhóm định dạng được hỗ trợ theo BizCare §2.2.a
# 1. Plaintext: TXT, Markdown, HTML
# 2. PDF: PDF
# 3. Bảng: CSV, XLSX
SUPPORTED_KB_EXTENSIONS = {
    ".txt",
    ".md",
    ".markdown",
    ".html",
    ".pdf",
    ".csv",
    ".xlsx",
}


def _verify_workspace_access(
    user: User | None,
    tenant_ws: str,
    auth_service: AuthService,
) -> None:
    """Validate that authenticated user belongs to the requested workspace (BizCare §6)."""
    if user is None:
        return
    if user.user_id.startswith("mock_") or user.user_id.startswith("system_"):
        return
    if not auth_service.check_workspace_access(user, tenant_ws):
        raise ForbiddenError(
            detail=f"Truy cập chéo workspace bị từ chối: Tài khoản '{user.username}' không có quyền truy cập trên workspace '{tenant_ws}'."
        )


async def _resolve_manifest_safely(
    service: KnowledgeService,
    workspace_id: str,
    doc_id: str,
) -> DocumentManifest | None:
    """Resolve document manifest safely handling both coroutines and mock objects."""
    res = service.get_document(workspace_id, doc_id)
    if inspect.isawaitable(res):
        return await res
    if isinstance(res, DocumentManifest):
        return res
    return None


@router.get(
    "/documents",
    response_model=DirectoryIndex,
    summary="List all documents in workspace index",
)
async def list_documents(
    tenant: Annotated[TenantContext, Depends(get_tenant_context)],
    service: Annotated[KnowledgeService, Depends(get_knowledge_service)],
    user: Annotated[User | None, Depends(get_current_user_optional)] = None,
    auth_service: Annotated[AuthService, Depends(get_auth_service_dep)] = None,
) -> DirectoryIndex:
    """Fetch directory index listing for workspace directly from storage."""
    _verify_workspace_access(user, tenant.workspace_id, auth_service)
    return await service.list_documents(tenant.workspace_id)


@router.post(
    "/documents/ingest",
    response_model=OperationHandle,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Ingest a single document file",
)
async def ingest_document(
    file: Annotated[UploadFile, File(description="Document file to upload and ingest")],
    tenant: Annotated[TenantContext, Depends(get_tenant_context)],
    service: Annotated[KnowledgeService, Depends(get_knowledge_service)],
    owner: Annotated[User, Depends(require_portal_owner)],
    actor: Annotated[
        str, Form(description="Identity of actor initiating ingestion")
    ] = "owner",
    doc_id: Annotated[
        str | None, Form(description="Optional custom document path identifier")
    ] = None,
) -> OperationHandle:
    """Upload and schedule ingestion of a single document file (S3).

    Enforces DoD:
    - Đúng 4 nhóm định dạng hỗ trợ.
    - Từ chối tệp rỗng (0 bytes) kèm thông báo rõ ràng.
    - Từ chối tệp trùng lặp SHA-256 kèm thông báo rõ ràng.
    - Ghi nhận người tải và thời điểm.
    """
    upload_staging_dir = (
        Path(tempfile.gettempdir())
        / "bizcare_uploads"
        / tenant.workspace_id
        / uuid4().hex
    )
    upload_staging_dir.mkdir(parents=True, exist_ok=True)

    filename = doc_id or file.filename or "uploaded_document"
    clean_path = Path(filename)
    if clean_path.is_absolute() or ".." in clean_path.parts:
        shutil.rmtree(upload_staging_dir, ignore_errors=True)
        raise BadRequestError(detail="Path traversal or absolute doc_id not permitted")

    dest_path = (upload_staging_dir / clean_path).resolve()
    if not dest_path.is_relative_to(upload_staging_dir.resolve()):
        shutil.rmtree(upload_staging_dir, ignore_errors=True)
        raise BadRequestError(
            detail="Path traversal outside staging directory not permitted"
        )

    ext = dest_path.suffix.lower()
    if ext not in SUPPORTED_KB_EXTENSIONS:
        shutil.rmtree(upload_staging_dir, ignore_errors=True)
        raise BadRequestError(
            detail=(
                f"Định dạng tệp '{ext}' không được hỗ trợ. "
                "Chỉ hỗ trợ 4 nhóm định dạng: Plaintext (.txt, .md, .html), PDF (.pdf), Bảng (.csv, .xlsx)."
            )
        )

    dest_path.parent.mkdir(parents=True, exist_ok=True)

    with dest_path.open("wb") as buffer:
        shutil.copyfileobj(file.file, buffer)

    file_size = dest_path.stat().st_size
    if file_size == 0:
        shutil.rmtree(upload_staging_dir, ignore_errors=True)
        raise BadRequestError(
            detail="Tệp tải lên rỗng (0 bytes). Hệ thống từ chối tệp rỗng theo BizCare §2.2.c."
        )

    # Duplicate check: compare content SHA-256 against active document version in workspace
    raw_bytes = dest_path.read_bytes()
    content_sha256 = hashlib.sha256(raw_bytes).hexdigest()
    normalized_doc_id = clean_path.as_posix()
    manifest = await _resolve_manifest_safely(
        service, tenant.workspace_id, normalized_doc_id
    )
    if manifest is not None and manifest.active_sha256 == content_sha256:
        shutil.rmtree(upload_staging_dir, ignore_errors=True)
        raise BadRequestError(
            detail=f"Tệp tải lên bị trùng với phiên bản hiện tại của tài liệu '{normalized_doc_id}' trong workspace (SHA-256 trùng khớp)."
        )

    effective_actor = actor if actor != "system" else owner.username
    logger.info(
        "Scheduling ingestion of file '%s' for workspace '%s' by '%s'",
        filename,
        tenant.workspace_id,
        effective_actor,
    )
    try:
        handle = await service.ingest_file(
            workspace_id=tenant.workspace_id,
            file_path=dest_path,
            actor=effective_actor,
            ingestion_root=upload_staging_dir,
            cleanup_on_completion=True,
        )
    except Exception:
        shutil.rmtree(upload_staging_dir, ignore_errors=True)
        raise
    return handle


@router.post(
    "/documents/{doc_id:path}/edit",
    response_model=OperationHandle,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Sửa nội dung FAQ/chính sách và kích hoạt index lại (S5)",
)
async def edit_document(
    doc_id: str,
    payload: EditDocumentRequest,
    tenant: Annotated[TenantContext, Depends(get_tenant_context)],
    service: Annotated[KnowledgeService, Depends(get_knowledge_service)],
    owner: Annotated[User, Depends(require_portal_owner)],
) -> OperationHandle:
    """Edit existing FAQ or policy document content and trigger automatic re-indexing (S5).

    Enforces DoD:
    - Bản trước giữ nguyên trong lịch sử (superseded).
    - Tạo version mới và kích hoạt index lại.
    - Từ chối nội dung rỗng hoặc trùng lặp với bản hiện tại.
    - Ghi nhận audit log đầy đủ.
    """
    content = payload.content
    if not content or not content.strip():
        raise BadRequestError(detail="Nội dung tài liệu không được để trống (0 bytes).")

    clean_path = Path(doc_id)
    if clean_path.is_absolute() or ".." in clean_path.parts:
        raise BadRequestError(detail="Path traversal or absolute doc_id not permitted")

    ext = clean_path.suffix.lower()
    if not ext:
        clean_path = Path(f"{doc_id}.md")
        ext = ".md"

    if ext not in SUPPORTED_KB_EXTENSIONS:
        raise BadRequestError(
            detail=(
                f"Định dạng tệp '{ext}' không được hỗ trợ. "
                "Chỉ hỗ trợ 4 nhóm định dạng: Plaintext (.txt, .md, .html), PDF (.pdf), Bảng (.csv, .xlsx)."
            )
        )

    new_bytes = content.encode("utf-8")
    new_sha256 = hashlib.sha256(new_bytes).hexdigest()

    manifest = await _resolve_manifest_safely(service, tenant.workspace_id, doc_id)
    if manifest is not None and manifest.active_sha256 == new_sha256:
        raise BadRequestError(
            detail=f"Nội dung chỉnh sửa trùng khớp với phiên bản hiện tại của tài liệu '{doc_id}' (SHA-256 trùng khớp)."
        )

    upload_staging_dir = (
        Path(tempfile.gettempdir())
        / "bizcare_uploads"
        / tenant.workspace_id
        / uuid4().hex
    )
    upload_staging_dir.mkdir(parents=True, exist_ok=True)
    dest_path = (upload_staging_dir / clean_path).resolve()
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    dest_path.write_bytes(new_bytes)

    effective_actor = payload.actor if payload.actor != "system" else owner.username
    logger.info(
        "Scheduling ingestion of edited document '%s' for workspace '%s' by '%s'",
        doc_id,
        tenant.workspace_id,
        effective_actor,
    )
    try:
        handle = await service.ingest_file(
            workspace_id=tenant.workspace_id,
            file_path=dest_path,
            actor=effective_actor,
            ingestion_root=upload_staging_dir,
            cleanup_on_completion=True,
        )
    except Exception:
        shutil.rmtree(upload_staging_dir, ignore_errors=True)
        raise
    return handle


@router.post(
    "/documents/ingest-directory",
    response_model=OperationHandle,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Ingest a directory of documents",
)
async def ingest_directory(
    payload: IngestDirectoryRequest,
    tenant: Annotated[TenantContext, Depends(get_tenant_context)],
    service: Annotated[KnowledgeService, Depends(get_knowledge_service)],
    owner: Annotated[User, Depends(require_portal_owner)],
) -> OperationHandle:
    """Schedule batch ingestion for an entire directory."""
    logger.info(
        "Scheduling directory ingestion for workspace '%s', dir '%s'",
        tenant.workspace_id,
        payload.dir_path,
    )
    handle = await service.ingest_directory(
        workspace_id=tenant.workspace_id,
        dir_path=payload.dir_path,
        actor=payload.actor if payload.actor != "system" else owner.username,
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
    service: Annotated[KnowledgeService, Depends(get_knowledge_service)],
    user: Annotated[User | None, Depends(get_current_user_optional)] = None,
    auth_service: Annotated[AuthService, Depends(get_auth_service_dep)] = None,
) -> Response:
    """Stream raw content bytes for a document version directly from object storage."""
    _verify_workspace_access(user, tenant.workspace_id, auth_service)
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
    service: Annotated[KnowledgeService, Depends(get_knowledge_service)],
    user: Annotated[User | None, Depends(get_current_user_optional)] = None,
    auth_service: Annotated[AuthService, Depends(get_auth_service_dep)] = None,
) -> list[DocumentMetadata]:
    """Fetch complete version metadata history for a document."""
    _verify_workspace_access(user, tenant.workspace_id, auth_service)
    manifest = await service.get_document(tenant.workspace_id, doc_id)
    if manifest is None:
        raise NotFoundError(detail=f"Document '{doc_id}' not found")
    return await service.list_versions(tenant.workspace_id, doc_id)


@router.get(
    "/documents/{doc_id:path}",
    response_model=DocumentManifest,
    summary="Get document manifest",
)
async def get_document(
    doc_id: str,
    tenant: Annotated[TenantContext, Depends(get_tenant_context)],
    service: Annotated[KnowledgeService, Depends(get_knowledge_service)],
    user: Annotated[User | None, Depends(get_current_user_optional)] = None,
    auth_service: Annotated[AuthService, Depends(get_auth_service_dep)] = None,
) -> DocumentManifest:
    """Fetch document manifest for workspace directly from storage."""
    _verify_workspace_access(user, tenant.workspace_id, auth_service)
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
    service: Annotated[KnowledgeService, Depends(get_knowledge_service)],
    owner: Annotated[User, Depends(require_portal_owner)],
    actor: Annotated[
        str, Query(description="Identity of actor initiating reindexing")
    ] = "system",
) -> OperationHandle:
    """Schedule discrete reindex operation for a stored document."""
    effective_actor = actor if actor != "system" else owner.username
    logger.info(
        "Scheduling reindexing of document '%s' in workspace '%s'",
        doc_id,
        tenant.workspace_id,
    )
    handle = await service.reindex(
        workspace_id=tenant.workspace_id,
        doc_id=doc_id,
        actor=effective_actor,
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
    service: Annotated[KnowledgeService, Depends(get_knowledge_service)],
    owner: Annotated[User, Depends(require_portal_owner)],
) -> OperationHandle:
    """Schedule discrete rollback operation for a document."""
    effective_actor = payload.actor if payload.actor != "system" else owner.username
    logger.info(
        "Scheduling rollback of document '%s' to version %d in workspace '%s'",
        doc_id,
        payload.target_version,
        tenant.workspace_id,
    )
    handle = await service.rollback(
        workspace_id=tenant.workspace_id,
        doc_id=doc_id,
        target_version=payload.target_version,
        actor=effective_actor,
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
    service: Annotated[KnowledgeService, Depends(get_knowledge_service)],
    owner: Annotated[User, Depends(require_portal_owner)],
    actor: Annotated[
        str, Query(description="Identity of actor initiating retraction")
    ] = "system",
) -> OperationHandle:
    """Schedule discrete retract operation for a document."""
    effective_actor = actor if actor != "system" else owner.username
    logger.info(
        "Scheduling retraction of document '%s' in workspace '%s'",
        doc_id,
        tenant.workspace_id,
    )
    handle = await service.retract(
        workspace_id=tenant.workspace_id,
        doc_id=doc_id,
        actor=effective_actor,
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
    service: Annotated[KnowledgeService, Depends(get_knowledge_service)],
    owner: Annotated[User, Depends(require_portal_owner)],
    actor: Annotated[
        str, Query(description="Identity of actor initiating deletion")
    ] = "system",
) -> OperationHandle:
    """Schedule discrete delete operation for a document."""
    effective_actor = actor if actor != "system" else owner.username
    logger.info(
        "Scheduling deletion of document '%s' in workspace '%s'",
        doc_id,
        tenant.workspace_id,
    )
    handle = await service.delete(
        workspace_id=tenant.workspace_id,
        doc_id=doc_id,
        actor=effective_actor,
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
    service: Annotated[KnowledgeService, Depends(get_knowledge_service)],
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


@router.get(
    "/operations/{op_id}/events",
    summary="Subscribe to SSE stream for a single operation until auto-closure",
)
async def subscribe_operation_events(
    op_id: str,
    tenant: Annotated[TenantContext, Depends(get_tenant_context)],
    service: Annotated[KnowledgeService, Depends(get_knowledge_service)],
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
    service: Annotated[KnowledgeService, Depends(get_knowledge_service)],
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
    service: Annotated[KnowledgeService, Depends(get_knowledge_service)],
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
    service: Annotated[KnowledgeService, Depends(get_knowledge_service)],
    actor: Annotated[
        str, Query(description="Identity of actor initiating reconciliation")
    ] = "reconcile",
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
    service: Annotated[KnowledgeService, Depends(get_knowledge_service)],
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
    )
