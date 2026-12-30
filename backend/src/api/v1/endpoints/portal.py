"""Portal — configuration & connection block (P3-T11).

S6  GET/PUT  /portal/assistant            assistant name, greeting (must say AI), brand voice, staff hours
S7  GET/PUT  /portal/business             business info + relevance / retention / approval thresholds
    GET/PUT  /portal/business-api         base address + API key (write-only, sealed) of the Business API
    POST     /portal/business-api/check   call /meta, validate it, and sync it as meta.json
S8  GET/PUT  /portal/widget               public key + domain allowlist; POST /portal/widget/rotate-key
S9  GET/PUT/DELETE /portal/fanpage        fanpage id + page token (write-only, sealed server-side)
    POST /portal/fanpage/check | /subscribe | /webhook-self-test
S10 GET      /portal/dashboard            stats from the workspace's traces + tickets
S11 GET      /portal/traces, /portal/traces/{run_id}      trace explorer

Every route needs a Bearer token of an owner who belongs to the X-Workspace-ID workspace
(api.deps.require_portal_owner): 401 without login, 403 for staff/customer and for another workspace
(de_tai_03 §4.4: "chủ workspace chỉ xem được trace của workspace mình").

STRICT CONSTRAINT: No regular expressions are used in this module.
"""

from __future__ import annotations

import logging
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, status
from fastapi.responses import StreamingResponse

from api.deps import (
    get_auth_service_dep,
    get_tenant_context,
    require_portal_owner,
)
from core.exceptions import NotFoundError
from observability.storage import iter_workspace_traces_jsonl
from schemas.auth import (
    StaffCreateRequest,
    StaffDeleteResponse,
    StaffListResponse,
    StaffMember,
    StaffUpdateRequest,
    User,
)
from schemas.common import TenantContext
from schemas.portal_config import (
    AssistantConfig,
    AssistantConfigView,
    BusinessApiCheckResult,
    BusinessApiUpdate,
    BusinessApiView,
    BusinessConfig,
    BusinessConfigView,
    ConnectionCheck,
    FanpageCheckResult,
    FanpageUpdate,
    FanpageView,
    WidgetConfigUpdate,
    WidgetConfigView,
)
from services import fanpage, portal_settings, trace_explorer
from services.auth import AuthService
from tools.ticket_service import default_ticket_service

logger = logging.getLogger(__name__)
router = APIRouter()

Owner = Annotated[User, Depends(require_portal_owner)]
Tenant = Annotated[TenantContext, Depends(get_tenant_context)]
AuthSvc = Annotated[AuthService, Depends(get_auth_service_dep)]
DASHBOARD_MAX_DAYS = 90
DASHBOARD_TICKET_LIMIT = 1000
TRACE_LIST_MAX = 1000


# ---------------------------------------------------------------------------------------------- S6
@router.get("/assistant", response_model=AssistantConfigView, summary="S6: cấu hình trợ lý")
def get_assistant(owner: Owner, tenant: Tenant) -> AssistantConfigView:
    return portal_settings.get_assistant_config(tenant.workspace_id)


@router.put("/assistant", response_model=AssistantConfigView, summary="S6: lưu cấu hình trợ lý")
def put_assistant(payload: AssistantConfig, owner: Owner, tenant: Tenant) -> AssistantConfigView:
    saved = portal_settings.save_assistant_config(tenant.workspace_id, payload)
    logger.info("Assistant config of %s updated by %s", tenant.workspace_id, owner.username)
    return saved


# ---------------------------------------------------------------------------------------------- S7
@router.get("/business", response_model=BusinessConfigView, summary="S7: cấu hình doanh nghiệp")
def get_business(owner: Owner, tenant: Tenant) -> BusinessConfigView:
    return portal_settings.get_business_config(tenant.workspace_id)


@router.put(
    "/business",
    response_model=BusinessConfigView,
    summary="S7: lưu cấu hình doanh nghiệp",
)
def put_business(payload: BusinessConfig, owner: Owner, tenant: Tenant) -> BusinessConfigView:
    saved = portal_settings.save_business_config(tenant.workspace_id, payload)
    logger.info("Business config of %s updated by %s", tenant.workspace_id, owner.username)
    return saved


@router.get(
    "/business-api",
    response_model=BusinessApiView,
    summary="S7: trạng thái kết nối Business API của doanh nghiệp",
)
def get_business_api(owner: Owner, tenant: Tenant) -> BusinessApiView:
    return portal_settings.get_business_api_config(tenant.workspace_id)


@router.put(
    "/business-api",
    response_model=BusinessApiView,
    summary="S7: lưu địa chỉ + khoá Business API (khoá được mã hoá phía server)",
)
def put_business_api(payload: BusinessApiUpdate, owner: Owner, tenant: Tenant) -> BusinessApiView:
    saved = portal_settings.save_business_api_config(tenant.workspace_id, payload)
    # Only the workspace, the owner and the connection state: never the key, never the address.
    logger.info(
        "Business API of %s saved by %s (connected=%s, token_saved=%s)",
        tenant.workspace_id,
        owner.username,
        saved.connected,
        saved.token_saved,
    )
    return saved


@router.post(
    "/business-api/check",
    response_model=BusinessApiCheckResult,
    summary="S7: kiểm tra /meta của doanh nghiệp và đồng bộ",
)
def check_business_api(owner: Owner, tenant: Tenant) -> BusinessApiCheckResult:
    result = portal_settings.check_and_sync_business_api(tenant.workspace_id)
    logger.info(
        "Business API check of %s by %s: ok=%s",
        tenant.workspace_id,
        owner.username,
        result.ok,
    )
    return result


# ---------------------------------------------------------------------------------------------- S8
@router.get(
    "/widget",
    response_model=WidgetConfigView,
    summary="S8: public key + allowlist domain",
)
def get_widget(owner: Owner, tenant: Tenant) -> WidgetConfigView:
    return portal_settings.get_widget_config(tenant.workspace_id)


@router.put("/widget", response_model=WidgetConfigView, summary="S8: lưu allowlist domain")
def put_widget(payload: WidgetConfigUpdate, owner: Owner, tenant: Tenant) -> WidgetConfigView:
    saved = portal_settings.save_widget_config(tenant.workspace_id, payload)
    logger.info(
        "Widget allowlist of %s set to %s by %s",
        tenant.workspace_id,
        saved.allowed_domains,
        owner.username,
    )
    return saved


@router.post("/widget/rotate-key", response_model=WidgetConfigView, summary="S8: đổi public key")
def rotate_widget_key(owner: Owner, tenant: Tenant) -> WidgetConfigView:
    saved = portal_settings.rotate_public_key(tenant.workspace_id)
    logger.info("Widget public key of %s rotated by %s", tenant.workspace_id, owner.username)
    return saved


# ---------------------------------------------------------------------------------------------- S9
@router.get("/fanpage", response_model=FanpageView, summary="S9: trạng thái kết nối fanpage")
def get_fanpage(owner: Owner, tenant: Tenant) -> FanpageView:
    return fanpage.get_view(tenant.workspace_id)


@router.put(
    "/fanpage",
    response_model=FanpageView,
    summary="S9: lưu fanpage + token (mã hoá phía server)",
)
def put_fanpage(payload: FanpageUpdate, owner: Owner, tenant: Tenant) -> FanpageView:
    return fanpage.save(tenant.workspace_id, payload)


@router.delete("/fanpage", response_model=FanpageView, summary="S9: gỡ kết nối fanpage")
def delete_fanpage(owner: Owner, tenant: Tenant) -> FanpageView:
    return fanpage.disconnect(tenant.workspace_id)


@router.post("/fanpage/check", response_model=FanpageCheckResult, summary="S9: kiểm tra kết nối")
def check_fanpage(owner: Owner, tenant: Tenant) -> FanpageCheckResult:
    return fanpage.check_connection(tenant.workspace_id)


@router.post(
    "/fanpage/subscribe",
    response_model=FanpageCheckResult,
    summary="S9: đăng ký nhận tin nhắn",
)
def subscribe_fanpage(owner: Owner, tenant: Tenant) -> FanpageCheckResult:
    return fanpage.subscribe_page(tenant.workspace_id)


@router.post(
    "/fanpage/webhook-self-test",
    response_model=ConnectionCheck,
    summary="S9: thử đường dẫn webhook",
)
def self_test_webhook(owner: Owner, tenant: Tenant) -> ConnectionCheck:
    return fanpage.self_test_webhook(workspace_id=tenant.workspace_id)


# ---------------------------------------------------------------------------------------------- S10
@router.get("/dashboard", summary="S10: dashboard thống kê")
def get_dashboard(
    owner: Owner,
    tenant: Tenant,
    days: Annotated[int, Query(ge=1, le=DASHBOARD_MAX_DAYS)] = 14,
) -> dict[str, Any]:
    ticket_counts = default_ticket_service().store.count_by_status_and_priority(tenant.workspace_id)
    return trace_explorer.dashboard(tenant.workspace_id, days, ticket_counts=ticket_counts)


# ---------------------------------------------------------------------------------------------- S11
@router.get("/traces", summary="S11: danh sách run của workspace")
def get_traces(
    owner: Owner,
    tenant: Tenant,
    conversation_id: Annotated[str | None, Query(max_length=128)] = None,
    use_case: Annotated[str | None, Query(max_length=8)] = None,
    q: Annotated[str | None, Query(max_length=100)] = None,
    limit: Annotated[int, Query(ge=1, le=TRACE_LIST_MAX)] = 300,
) -> dict[str, Any]:
    return trace_explorer.list_runs(
        tenant.workspace_id,
        conversation_id=conversation_id,
        use_case=use_case,
        query=q,
        limit=limit,
    )


@router.get("/traces/export", summary="S11: xuất trace của workspace dạng JSONL")
def export_traces(
    owner: Owner,
    tenant: Tenant,
    since: Annotated[str | None, Query(max_length=64)] = None,
    until: Annotated[str | None, Query(max_length=64)] = None,
    limit: Annotated[int, Query(ge=0, le=50_000)] = 0,
) -> StreamingResponse:
    stream = iter_workspace_traces_jsonl(
        requester_workspace_id=tenant.workspace_id,
        target_workspace_id=tenant.workspace_id,
        since=since,
        until=until,
        limit=limit,
    )
    filename = f"{tenant.workspace_id}-traces.jsonl"
    return StreamingResponse(
        stream,
        media_type="application/x-ndjson",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/traces/{run_id}", summary="S11: chi tiết trace một run")
def get_trace(run_id: str, owner: Owner, tenant: Tenant) -> dict[str, Any]:
    detail = trace_explorer.run_detail(tenant.workspace_id, run_id)
    if detail is None:
        raise NotFoundError(detail=f"Không có run {run_id} trong workspace {tenant.workspace_id}")
    return detail


# --------------------------------------------------------------------------------- Staff Management
@router.get(
    "/staff",
    response_model=StaffListResponse,
    summary="Liệt kê tài khoản nhân viên thuộc workspace hiện tại",
)
def list_portal_staff(
    owner: Owner,
    tenant: Tenant,
    auth_service: AuthSvc,
) -> StaffListResponse:
    members = auth_service.list_workspace_staff(tenant.workspace_id)
    return StaffListResponse(workspace_id=tenant.workspace_id, staff=members)


@router.post(
    "/staff",
    response_model=StaffMember,
    status_code=status.HTTP_201_CREATED,
    summary="Owner tạo tài khoản nhân viên mới gán trực tiếp vào workspace của mình",
)
def create_portal_staff(
    payload: StaffCreateRequest,
    owner: Owner,
    tenant: Tenant,
    auth_service: AuthSvc,
) -> StaffMember:
    return auth_service.create_workspace_staff(
        tenant.workspace_id,
        username=payload.username,
        email=payload.email,
        password=payload.password,
        full_name=payload.full_name,
    )


@router.patch(
    "/staff/{user_id}",
    response_model=StaffMember,
    summary="Khóa/mở khóa, đổi tên hoặc đặt lại mật khẩu tạm cho nhân viên của workspace",
)
def update_portal_staff(
    user_id: str,
    payload: StaffUpdateRequest,
    owner: Owner,
    tenant: Tenant,
    auth_service: AuthSvc,
) -> StaffMember:
    return auth_service.update_workspace_staff(
        tenant.workspace_id,
        user_id,
        is_active=payload.is_active,
        password=payload.password,
        full_name=payload.full_name,
    )


@router.delete(
    "/staff/{user_id}",
    response_model=StaffDeleteResponse,
    summary="Gỡ tài khoản nhân viên khỏi workspace của owner",
)
def remove_portal_staff(
    user_id: str,
    owner: Owner,
    tenant: Tenant,
    auth_service: AuthSvc,
) -> StaffDeleteResponse:
    auth_service.remove_workspace_staff(tenant.workspace_id, user_id)
    return StaffDeleteResponse(
        status="removed",
        user_id=user_id,
        workspace_id=tenant.workspace_id,
    )
