"""Knowledge Base API endpoints managing document ingestion, reindexing, rollback, and deletion."""

from __future__ import annotations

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
    UploadFile,
    status,
)

from api.deps import get_knowledge_service, get_tenant_context
from schemas.common import TenantContext
from schemas.kb import IngestDirectoryRequest, RollbackRequest
from services.knowledge.schemas import OperationHandle
from services.knowledge.service import KnowledgeService

logger = logging.getLogger("bizcare.api.kb")
router = APIRouter()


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
    actor: Annotated[str, Form(description="Identity of actor initiating ingestion")] = "system",
    doc_id: Annotated[str | None, Form(description="Optional custom document path identifier")] = None,
) -> OperationHandle:
    """Upload and schedule ingestion of a single document file."""
    upload_staging_dir = Path(tempfile.gettempdir()) / "bizcare_uploads" / tenant.workspace_id / uuid4().hex
    upload_staging_dir.mkdir(parents=True, exist_ok=True)

    filename = doc_id or file.filename or "uploaded_document"
    dest_path = upload_staging_dir / filename
    dest_path.parent.mkdir(parents=True, exist_ok=True)

    with dest_path.open("wb") as buffer:
        shutil.copyfileobj(file.file, buffer)

    logger.info(
        "Scheduling ingestion of file '%s' for workspace '%s'",
        filename,
        tenant.workspace_id,
    )
    handle = await service.ingest_file(
        workspace_id=tenant.workspace_id,
        file_path=dest_path,
        actor=actor,
        ingestion_root=upload_staging_dir,
    )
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
        actor=payload.actor,
        recursive=payload.recursive,
    )
    return handle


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
    actor: Annotated[str, Query(description="Identity of actor initiating reindexing")] = "system",
) -> OperationHandle:
    """Schedule discrete reindex operation for a stored document."""
    logger.info(
        "Scheduling reindexing of document '%s' in workspace '%s'",
        doc_id,
        tenant.workspace_id,
    )
    handle = await service.reindex(
        workspace_id=tenant.workspace_id,
        doc_id=doc_id,
        actor=actor,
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
) -> OperationHandle:
    """Schedule discrete rollback operation for a document."""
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
        actor=payload.actor,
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
    actor: Annotated[str, Query(description="Identity of actor initiating retraction")] = "system",
) -> OperationHandle:
    """Schedule discrete retract operation for a document."""
    logger.info(
        "Scheduling retraction of document '%s' in workspace '%s'",
        doc_id,
        tenant.workspace_id,
    )
    handle = await service.retract(
        workspace_id=tenant.workspace_id,
        doc_id=doc_id,
        actor=actor,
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
    actor: Annotated[str, Query(description="Identity of actor initiating deletion")] = "system",
) -> OperationHandle:
    """Schedule discrete delete operation for a document."""
    logger.info(
        "Scheduling deletion of document '%s' in workspace '%s'",
        doc_id,
        tenant.workspace_id,
    )
    handle = await service.delete(
        workspace_id=tenant.workspace_id,
        doc_id=doc_id,
        actor=actor,
    )
    return handle
