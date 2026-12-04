"""Staff trace explorer (P3-T14 I5; BizCare §5.3, de_tai_03 §5.c).

The staff inbox shows the progress/result of every submitted UC. Employees may read traces of
their own workspace only; the same records power Portal S11 for the owner.

- GET /api/v1/staff/traces             : list runs (filter by conversation / use case / query)
- GET /api/v1/staff/traces/{run_id}    : full run detail (nodes, tools, UC-08 reviewer rounds, token cost)

STRICT CONSTRAINT: No regular expressions are used in this module.
"""

# ruff: noqa: B008
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query

from api.deps import require_staff
from api.v1.endpoints.staff_tickets import get_current_workspace_id
from core.exceptions import NotFoundError
from schemas.auth import User
from services import trace_explorer

router = APIRouter()

TRACE_LIST_MAX = 1000


@router.get("/staff/traces", summary="I5: danh sách run agent của workspace")
def list_staff_traces(
    conversation_id: str | None = Query(None, max_length=128),
    use_case: str | None = Query(None, max_length=8),
    q: str | None = Query(None, max_length=100),
    limit: int = Query(300, ge=1, le=TRACE_LIST_MAX),
    workspace_id: str = Depends(get_current_workspace_id),
    _staff: User = Depends(require_staff),
) -> dict[str, Any]:
    return trace_explorer.list_runs(
        workspace_id,
        conversation_id=conversation_id,
        use_case=use_case,
        query=q,
        limit=limit,
    )


@router.get("/staff/traces/{run_id}", summary="I5: chi tiết một run agent")
def get_staff_trace(
    run_id: str,
    workspace_id: str = Depends(get_current_workspace_id),
    _staff: User = Depends(require_staff),
) -> dict[str, Any]:
    detail = trace_explorer.run_detail(workspace_id, run_id)
    if detail is None:
        raise NotFoundError(detail=f"Không có run {run_id} trong workspace {workspace_id}")
    return detail
