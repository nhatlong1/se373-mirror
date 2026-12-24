"""ToolService: ONE processing path for every UC-03 tool of every business.

Each tool = an endpoint of the same name in the API standard. The standard's ENDPOINTS table says whether the
endpoint writes data (write) and whether it needs a matching code + phone (identity); the service branches on that:

    run()
     ├─ identity check and the conversation exceeded the allowed failures -> verification_locked, API not called
     ├─ read tool  -> _read():   call the API, validate the data against the standard, check the masked phone
     └─ write tool -> _gated_write(): preview with dry_run=true (ONLY to validate & ask the customer), then
                      stop at the confirmation gate. The tool never writes by itself.

    answer_pending() -> the customer's next message goes to the gate before the LLM runs; on clear agreement
                     the gate calls _run_confirmed_write(): a REAL write with exactly the parameters asked about,
                     WITHOUT dry_run (decided by confirmation.py, not by the LLM)

Every call has a timeout and bounded retries on 5xx errors / timeouts (api_client.py, limits in core/config.py).
"""

from __future__ import annotations

import logging
from typing import Any

from pydantic import BaseModel, ValidationError

from business_api.contract import (
    ENDPOINTS,
    Endpoint,
    ErrorCode,
    WriteOutcome,
    WriteResult,
)
from tools.api_client import ApiResponse
from tools.confirmation import (
    ConfirmationGate,
    PendingWrite,
    ReplyOutcome,
    TurnContext,
    canonical_args,
)
from tools.identity import IdentityGuard
from tools.result import ToolResult, tool_result
from tools.schemas import build_arg_models
from tools.workspace import Workspace
from utils.text import mask_phone

logger = logging.getLogger(__name__)

MAX_ALTERNATIVES = 5
# Phần preview giữ trong sổ tra cứu: các con số đã báo khách, không có thông tin của khách.
PREVIEW_AUDIT_FIELDS = {
    "outcome",
    "fee_vnd",
    "refund_vnd",
    "requires_approval",
    "approval_reason",
}
# Câu trả về khi không khớp luôn cố định, không lấy chữ từ API, để không lộ mã có tồn tại hay không.
NOT_VERIFIED = "Mã tra cứu và số điện thoại chưa khớp với dữ liệu của doanh nghiệp (còn {left} lần thử)."
LOCKED = "Đã nhập sai mã hoặc số điện thoại {max} lần trong cuộc trò chuyện này nên tạm khoá tra cứu."


def lookup_code(args: BaseModel) -> str:
    return getattr(args, "order_code", None) or getattr(args, "booking_code", "")


class ToolService:
    def __init__(self, workspace: Workspace, gate: ConfirmationGate, guard: IdentityGuard) -> None:
        self.workspace = workspace
        self.meta = workspace.meta
        self.gate = gate
        self.guard = guard
        self.arg_models = build_arg_models(workspace.meta)
        self.gate.bind_executor(self._run_confirmed_write)

    def _check_workspace(self, ctx: TurnContext) -> None:
        if ctx.workspace_id != self.workspace.workspace_id:
            raise ValueError("TurnContext và ToolService thuộc hai workspace khác nhau.")

    def answer_pending(self, ctx: TurnContext, *, callbacks: Any = None) -> ReplyOutcome | None:
        """Called at the start of every turn, before the LLM: is this message an answer to a pending write?"""
        self._check_workspace(ctx)
        return self.gate.answer(ctx, callbacks=callbacks)

    def run(
        self,
        ctx: TurnContext,
        endpoint: Endpoint,
        args: BaseModel,
        *,
        callbacks: Any = None,
    ) -> ToolResult:
        self._check_workspace(ctx)
        spec = ENDPOINTS[endpoint]
        if spec.identity and self._attempts_left(ctx) == 0:
            logger.warning(
                "Identity verification already locked: workspace_id=%s conversation_id=%s endpoint=%s",
                ctx.workspace_id,
                ctx.conversation_id,
                endpoint,
            )
            return self._locked()
        self._api_attempts = 0
        if spec.write:
            result = self._gated_write(ctx, endpoint, args, callbacks=callbacks)
        else:
            result = self._read(ctx, endpoint, args)
        return self._with_attempts(result)

    def _with_attempts(self, result: ToolResult) -> ToolResult:
        """Show retries in the trace: attempts is set only when the Business API had to be called again."""
        attempts = getattr(self, "_api_attempts", 0)
        if attempts > 1 and result.attempts is None:
            return result.model_copy(update={"attempts": attempts})
        return result

    # ------------------------------------------------------------------ gọi API
    def _call(self, endpoint: Endpoint, args: BaseModel, *, preview: bool = False):
        # Lời ghi thật KHÔNG có dry_run trong body; preview gửi dry_run=true.
        body = args.model_dump(mode="json", exclude_none=True, exclude={"dry_run"})
        if preview:  # lời xem trước: doanh nghiệp kiểm tra đủ điều kiện nhưng KHÔNG ghi
            body["dry_run"] = True
        ENDPOINTS[endpoint].request.model_validate(body)  # tham số tool phải khớp chuẩn
        # Lời ghi thật (endpoint ghi, không preview) không bao giờ gửi lại khi có thể đã tới
        # server: tránh ghi trùng. Lời đọc và preview (dry_run=true) thì gửi lại được.
        resp = self.workspace.api.post(f"/{endpoint}", body, idempotent=preview or not ENDPOINTS[endpoint].write)
        self._api_attempts = max(getattr(self, "_api_attempts", 0), getattr(resp, "attempts", 1) or 1)
        return resp

    def _parse(self, endpoint: Endpoint, resp: ApiResponse):
        """Data returned by the business must follow the standard.

        Otherwise treat it as an API error and do not pass it to the LLM.
        """
        try:
            return ENDPOINTS[endpoint].response.model_validate(resp.data), None
        except ValidationError as exc:
            logger.error(
                "Business API contract violation: workspace_id=%s endpoint=%s error_count=%d",
                self.workspace.workspace_id,
                endpoint,
                exc.error_count(),
            )
            return None, tool_result(
                "api_unavailable",
                "Hệ thống của doanh nghiệp trả dữ liệu không đúng chuẩn.",
                error_code="CONTRACT_VIOLATION",
            )

    # ------------------------------------------------------------------ tool đọc
    def _read(self, ctx: TurnContext, endpoint: Endpoint, args: BaseModel) -> ToolResult:
        resp = self._call(endpoint, args)
        if not resp.ok:
            return self._from_error(ctx, endpoint, args, resp)
        out, error = self._parse(endpoint, resp)
        if error:
            return error
        data = out.model_dump(mode="json", exclude_none=True)

        if endpoint in (Endpoint.GET_ORDER, Endpoint.GET_BOOKING):
            record = out.order if endpoint == Endpoint.GET_ORDER else out.booking
            # Đối chiếu lần hai phía platform: phòng khi API trả nhầm bản ghi của người khác.
            if record.customer.phone_masked != mask_phone(args.phone):
                return self._not_verified(ctx, endpoint, args)
            self._record(ctx, endpoint, args, verified=True)
            message = f"Đã xác minh: mã {record.code} khớp số điện thoại."
        elif endpoint == Endpoint.LIST_AVAILABLE_SLOTS:
            free = sum(slot.available for slot in out.slots)
            message = f"{len(out.slots)} khung giờ, {free} khung còn đặt được."
        elif endpoint == Endpoint.LIST_PRODUCTS:
            if isinstance(data.get("items"), list):
                data["items"] = sorted(
                    data["items"],
                    key=lambda item: -(item.get("price_vnd") or 0) if isinstance(item, dict) else 0,
                )
            message = (
                f"Tìm thấy {out.total} sản phẩm, trả về {len(out.items)}."
                if out.items
                else "Không có sản phẩm nào khớp."
            )
        else:
            # Hide exact internal inventory counts for in_stock branches so the assistant
            # reports availability status without leaking internal stock levels to customers.
            for item in data.get("items") or []:
                if isinstance(item, dict) and isinstance(item.get("stock"), list):
                    for level in item["stock"]:
                        if isinstance(level, dict) and level.get("status") == "in_stock":
                            level.pop("quantity", None)
            message = f"Tìm thấy {len(out.items)} sản phẩm." if out.items else "Không tìm thấy."
        return tool_result("ok", message, data=data)

    # ------------------------------------------------------------------ tool ghi
    def _gated_write(
        self,
        ctx: TurnContext,
        endpoint: Endpoint,
        args: BaseModel,
        *,
        callbacks: Any = None,
    ) -> ToolResult:
        """When the LLM calls a write tool it only creates a proposal.

        The real write sits behind the gate's stop point.
        """
        tool = str(endpoint)
        request = canonical_args(args)
        done = self.gate.finished_this_turn(ctx, tool, request)
        if done is not None:  # LLM gọi lặp ngay sau khi vừa ghi: trả lại kết quả cũ
            return done
        pending = self.gate.pending(ctx, callbacks=callbacks)
        if pending is not None and pending.matches(tool, request):
            return self._ask(pending)  # đang chờ đúng đề xuất này: không xem trước lại

        preview = self._call(endpoint, args, preview=True)
        if not preview.ok:
            return self._from_error(ctx, endpoint, args, preview)
        result, error = self._parse(endpoint, preview)
        if error:
            return error
        if ENDPOINTS[endpoint].identity:
            self._record(ctx, endpoint, args, verified=True)
        summary = " ".join([result.summary, *(f"Lưu ý: {w}" for w in result.warnings)])
        audit = result.model_dump(mode="json", exclude_none=True, include=PREVIEW_AUDIT_FIELDS)
        return self._ask(self.gate.propose(ctx, tool, request, summary, audit, callbacks=callbacks))

    def _run_confirmed_write(self, ctx: TurnContext, tool_name: str, raw_args: dict) -> ToolResult:
        """Called by the gate once the customer has agreed.

        A REAL write with exactly the parameters the customer was asked about.
        """
        endpoint = Endpoint(tool_name)
        try:
            args = self.arg_models[endpoint].model_validate(raw_args)
        except (KeyError, ValidationError):  # /meta đổi trong lúc chờ: không ghi bừa
            return tool_result(
                "invalid_args",
                "Yêu cầu không còn hợp lệ với cấu hình hiện tại của doanh nghiệp.",
            )
        self._api_attempts = 0
        resp = self._call(endpoint, args)
        if not resp.ok:
            return self._with_attempts(self._from_error(ctx, endpoint, args, resp))
        written, error = self._parse(endpoint, resp)
        return self._with_attempts(error or self._written(written))

    def _written(self, written: WriteResult) -> ToolResult:
        data = written.model_dump(mode="json", exclude_none=True)
        if written.outcome == WriteOutcome.PENDING_APPROVAL:
            return tool_result("pending_approval", written.summary, data=data)
        return tool_result("done", written.summary, data=data)

    def _ask(self, pending: PendingWrite) -> ToolResult:
        action = pending.action
        return tool_result(
            "confirmation_required",
            pending.summary,
            data={"tool": action.tool_name, "args": action.args},
            confirmation=action.trace_info(),
        )

    # ------------------------------------------------------------------ lỗi + xác minh
    def _from_error(self, ctx: TurnContext, endpoint: Endpoint, args: BaseModel, resp: ApiResponse) -> ToolResult:
        if resp.unavailable:
            return tool_result(
                "api_unavailable",
                f"Hệ thống của doanh nghiệp đang tạm lỗi (đã thử {resp.attempts} lần): {resp.message}",
                error_code=resp.error_code,
            )
        code = resp.error_code
        if code == ErrorCode.NOT_FOUND_OR_MISMATCH and ENDPOINTS[endpoint].identity:
            return self._not_verified(ctx, endpoint, args)
        if code == ErrorCode.SLOT_UNAVAILABLE:
            alternatives = (resp.details or {}).get("alternatives", [])[:MAX_ALTERNATIVES]
            return tool_result(
                "slot_unavailable",
                resp.message,
                alternatives=alternatives,
                error_code=code,
            )
        if code == ErrorCode.INVALID_INPUT:
            return tool_result("invalid_args", resp.message, error_code=code)
        if code == ErrorCode.NOT_ALLOWED:
            return tool_result("not_allowed", resp.message, error_code=code)
        return tool_result(  # UNAUTHORIZED hoặc lỗi lạ: cấu hình kết nối có vấn đề
            "api_unavailable",
            "Kết nối tới hệ thống của doanh nghiệp đang có vấn đề.",
            error_code=code,
        )

    def _attempts_left(self, ctx: TurnContext) -> int:
        return self.guard.attempts_left(ctx, self.meta.max_failed_verifications)

    def _record(self, ctx: TurnContext, endpoint: Endpoint, args: BaseModel, *, verified: bool):
        return self.guard.record(
            ctx,
            str(endpoint),
            lookup_code(args),
            verified=verified,
            limit=self.meta.max_failed_verifications,
        )

    def _not_verified(self, ctx: TurnContext, endpoint: Endpoint, args: BaseModel) -> ToolResult:
        left = self._record(ctx, endpoint, args, verified=False)
        if left == 0:
            logger.warning(
                "Identity verification locked after %d failed attempts: workspace_id=%s conversation_id=%s endpoint=%s",
                self.meta.max_failed_verifications,
                ctx.workspace_id,
                ctx.conversation_id,
                endpoint,
            )
            return self._locked()
        logger.warning(
            "Identity verification mismatch: workspace_id=%s conversation_id=%s endpoint=%s attempts_left=%d",
            ctx.workspace_id,
            ctx.conversation_id,
            endpoint,
            left,
        )
        return tool_result(
            "not_found",
            NOT_VERIFIED.format(left=left),
            error_code="IDENTITY_NOT_VERIFIED",
        )

    def _locked(self) -> ToolResult:
        return tool_result(
            "verification_locked",
            LOCKED.format(max=self.meta.max_failed_verifications),
            error_code="IDENTITY_LOCKED",
        )
