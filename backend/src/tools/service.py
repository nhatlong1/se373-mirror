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

import asyncio
import inspect
import logging
from collections.abc import Mapping
from typing import Any

from langchain_core.runnables import RunnableConfig
from pydantic import BaseModel, ValidationError

from business_api.contract import (
    ENDPOINTS,
    Endpoint,
    ErrorCode,
    WriteOutcome,
    WriteResult,
)
from observability.middleware import supports_kwarg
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

    def answer_pending(
        self,
        ctx: TurnContext,
        *,
        callbacks: Any = None,
        config: RunnableConfig | Mapping[str, Any] | None = None,
    ) -> ReplyOutcome | None:
        """Called at the start of every turn, before the LLM: is this message an answer to a pending write?"""
        self._check_workspace(ctx)
        if config is not None and supports_kwarg(self.gate.answer, "config"):
            return self.gate.answer(ctx, callbacks=callbacks, config=config)
        return self.gate.answer(ctx, callbacks=callbacks)

    async def aanswer_pending(
        self,
        ctx: TurnContext,
        *,
        callbacks: Any = None,
        config: RunnableConfig | Mapping[str, Any] | None = None,
    ) -> ReplyOutcome | None:
        """Async non-blocking wrapper for answer_pending (offloads SQLite gate operations)."""
        return await asyncio.to_thread(self.answer_pending, ctx, callbacks=callbacks, config=config)

    def run(
        self,
        ctx: TurnContext,
        endpoint: Endpoint,
        args: BaseModel,
        *,
        callbacks: Any = None,
        config: RunnableConfig | Mapping[str, Any] | None = None,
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
        if spec.write:
            return self._gated_write(ctx, endpoint, args, callbacks=callbacks, config=config)
        return self._read(ctx, endpoint, args)

    async def arun(
        self,
        ctx: TurnContext,
        endpoint: Endpoint,
        args: BaseModel,
        *,
        callbacks: Any = None,
        config: RunnableConfig | Mapping[str, Any] | None = None,
    ) -> ToolResult:
        """Async tool execution using non-blocking BusinessApiClient.apost and offloaded SQLite guards."""
        self._check_workspace(ctx)
        spec = ENDPOINTS[endpoint]
        if spec.identity and await self._aattempts_left(ctx) == 0:
            logger.warning(
                "Identity verification already locked: workspace_id=%s conversation_id=%s endpoint=%s",
                ctx.workspace_id,
                ctx.conversation_id,
                endpoint,
            )
            return self._locked()
        if spec.write:
            return await self._agated_write(ctx, endpoint, args, callbacks=callbacks, config=config)
        return await self._aread(ctx, endpoint, args)

    @staticmethod
    def _with_attempts(result: ToolResult, attempts: int) -> ToolResult:
        """Show retries in the trace: attempts is set only when the Business API had to be called again."""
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
        return self.workspace.api.post(f"/{endpoint}", body, idempotent=preview or not ENDPOINTS[endpoint].write)

    async def _acall(self, endpoint: Endpoint, args: BaseModel, *, preview: bool = False) -> ApiResponse:
        body = args.model_dump(mode="json", exclude_none=True, exclude={"dry_run"})
        if preview:
            body["dry_run"] = True
        ENDPOINTS[endpoint].request.model_validate(body)
        idempotent = preview or not ENDPOINTS[endpoint].write
        apost = getattr(self.workspace.api, "apost", None)
        if inspect.iscoroutinefunction(apost):
            return await apost(f"/{endpoint}", body, idempotent=idempotent)
        return await asyncio.to_thread(self.workspace.api.post, f"/{endpoint}", body, idempotent=idempotent)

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

    @staticmethod
    def _format_non_identity_read(endpoint: Endpoint, out: Any, data: dict[str, Any]) -> str:
        if endpoint == Endpoint.LIST_AVAILABLE_SLOTS:
            free = sum(slot.available for slot in out.slots)
            return f"{len(out.slots)} khung giờ, {free} khung còn đặt được."
        if endpoint == Endpoint.LIST_PRODUCTS:
            if isinstance(data.get("items"), list):
                data["items"] = sorted(
                    data["items"],
                    key=lambda item: -(item.get("price_vnd") or 0) if isinstance(item, dict) else 0,
                )
            return (
                f"Tìm thấy {out.total} sản phẩm, trả về {len(out.items)}."
                if out.items
                else "Không có sản phẩm nào khớp."
            )
        # Hide exact internal inventory counts for in_stock branches so the assistant
        # reports availability status without leaking internal stock levels to customers.
        for item in data.get("items") or []:
            if isinstance(item, dict) and isinstance(item.get("stock"), list):
                for level in item["stock"]:
                    if isinstance(level, dict) and level.get("status") == "in_stock":
                        level.pop("quantity", None)
        return f"Tìm thấy {len(out.items)} sản phẩm." if out.items else "Không tìm thấy."

    # ------------------------------------------------------------------ tool đọc
    def _read(self, ctx: TurnContext, endpoint: Endpoint, args: BaseModel) -> ToolResult:
        resp = self._call(endpoint, args)
        attempts = getattr(resp, "attempts", 1) or 1
        if not resp.ok:
            return self._with_attempts(self._from_error(ctx, endpoint, args, resp), attempts)
        out, error = self._parse(endpoint, resp)
        if error:
            return self._with_attempts(error, attempts)
        data = out.model_dump(mode="json", exclude_none=True)

        if endpoint in (Endpoint.GET_ORDER, Endpoint.GET_BOOKING):
            record = out.order if endpoint == Endpoint.GET_ORDER else out.booking
            # Đối chiếu lần hai phía platform: phòng khi API trả nhầm bản ghi của người khác.
            if record.customer.phone_masked != mask_phone(args.phone):
                return self._with_attempts(self._not_verified(ctx, endpoint, args), attempts)
            self._record(ctx, endpoint, args, verified=True)
            message = f"Đã xác minh: mã {record.code} khớp số điện thoại."
        else:
            message = self._format_non_identity_read(endpoint, out, data)
        return self._with_attempts(tool_result("ok", message, data=data), attempts)

    async def _aread(self, ctx: TurnContext, endpoint: Endpoint, args: BaseModel) -> ToolResult:
        resp = await self._acall(endpoint, args)
        attempts = getattr(resp, "attempts", 1) or 1
        if not resp.ok:
            return self._with_attempts(await self._afrom_error(ctx, endpoint, args, resp), attempts)
        out, error = self._parse(endpoint, resp)
        if error:
            return self._with_attempts(error, attempts)
        data = out.model_dump(mode="json", exclude_none=True)

        if endpoint in (Endpoint.GET_ORDER, Endpoint.GET_BOOKING):
            record = out.order if endpoint == Endpoint.GET_ORDER else out.booking
            if record.customer.phone_masked != mask_phone(getattr(args, "phone", "")):
                return self._with_attempts(await self._anot_verified(ctx, endpoint, args), attempts)
            await self._arecord(ctx, endpoint, args, verified=True)
            message = f"Đã xác minh: mã {record.code} khớp số điện thoại."
        else:
            message = self._format_non_identity_read(endpoint, out, data)
        return self._with_attempts(tool_result("ok", message, data=data), attempts)

    # ------------------------------------------------------------------ tool ghi
    def _gated_write(
        self,
        ctx: TurnContext,
        endpoint: Endpoint,
        args: BaseModel,
        *,
        callbacks: Any = None,
        config: RunnableConfig | Mapping[str, Any] | None = None,
    ) -> ToolResult:
        """When the LLM calls a write tool it only creates a proposal.

        The real write sits behind the gate's stop point.
        """
        tool = str(endpoint)
        request = canonical_args(args)
        done = self.gate.finished_this_turn(ctx, tool, request)
        if done is not None:  # LLM gọi lặp ngay sau khi vừa ghi: trả lại kết quả cũ
            return done
        if config is not None and supports_kwarg(self.gate.pending, "config"):
            pending = self.gate.pending(ctx, callbacks=callbacks, config=config)
        else:
            pending = self.gate.pending(ctx, callbacks=callbacks)
        if pending is not None and pending.matches(tool, request):
            return self._ask(pending)  # đang chờ đúng đề xuất này: không xem trước lại

        preview = self._call(endpoint, args, preview=True)
        attempts = getattr(preview, "attempts", 1) or 1
        if not preview.ok:
            return self._with_attempts(self._from_error(ctx, endpoint, args, preview), attempts)
        result, error = self._parse(endpoint, preview)
        if error:
            return self._with_attempts(error, attempts)
        if ENDPOINTS[endpoint].identity:
            self._record(ctx, endpoint, args, verified=True)
        summary = " ".join([result.summary, *(f"Lưu ý: {w}" for w in result.warnings)])
        audit = result.model_dump(mode="json", exclude_none=True, include=PREVIEW_AUDIT_FIELDS)
        if config is not None and supports_kwarg(self.gate.propose, "config"):
            proposed = self.gate.propose(ctx, tool, request, summary, audit, callbacks=callbacks, config=config)
        else:
            proposed = self.gate.propose(ctx, tool, request, summary, audit, callbacks=callbacks)
        return self._with_attempts(
            self._ask(proposed),
            attempts,
        )

    async def _agated_write(
        self,
        ctx: TurnContext,
        endpoint: Endpoint,
        args: BaseModel,
        *,
        callbacks: Any = None,
        config: RunnableConfig | Mapping[str, Any] | None = None,
    ) -> ToolResult:
        """Async write proposal path: non-blocking dry_run preview + offloaded ConfirmationGate checkpointer."""
        tool = str(endpoint)
        request = canonical_args(args)
        done = await asyncio.to_thread(self.gate.finished_this_turn, ctx, tool, request)
        if done is not None:
            return done
        if config is not None and supports_kwarg(self.gate.pending, "config"):
            pending = await asyncio.to_thread(self.gate.pending, ctx, callbacks=callbacks, config=config)
        else:
            pending = await asyncio.to_thread(self.gate.pending, ctx, callbacks=callbacks)
        if pending is not None and pending.matches(tool, request):
            return self._ask(pending)

        preview = await self._acall(endpoint, args, preview=True)
        attempts = getattr(preview, "attempts", 1) or 1
        if not preview.ok:
            return self._with_attempts(await self._afrom_error(ctx, endpoint, args, preview), attempts)
        result, error = self._parse(endpoint, preview)
        if error:
            return self._with_attempts(error, attempts)
        if ENDPOINTS[endpoint].identity:
            await self._arecord(ctx, endpoint, args, verified=True)
        summary = " ".join([result.summary, *(f"Lưu ý: {w}" for w in result.warnings)])
        audit = result.model_dump(mode="json", exclude_none=True, include=PREVIEW_AUDIT_FIELDS)
        if config is not None and supports_kwarg(self.gate.propose, "config"):
            proposed = await asyncio.to_thread(
                self.gate.propose, ctx, tool, request, summary, audit, callbacks=callbacks, config=config
            )
        else:
            proposed = await asyncio.to_thread(
                self.gate.propose, ctx, tool, request, summary, audit, callbacks=callbacks
            )
        return self._with_attempts(
            self._ask(proposed),
            attempts,
        )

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
        resp = self._call(endpoint, args)
        attempts = getattr(resp, "attempts", 1) or 1
        if not resp.ok:
            return self._with_attempts(self._from_error(ctx, endpoint, args, resp), attempts)
        written, error = self._parse(endpoint, resp)
        return self._with_attempts(error or self._written(written), attempts)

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
            logger.error(
                "ToolService Business API unavailable: workspace_id=%s conversation_id=%s endpoint=%s "
                "status_code=%s error_code=%s attempts=%d",
                ctx.workspace_id,
                ctx.conversation_id,
                endpoint,
                resp.status_code,
                resp.error_code,
                resp.attempts,
                extra={
                    "conversation_id": ctx.conversation_id,
                    "endpoint": str(endpoint),
                    "status_code": resp.status_code,
                    "error_code": resp.error_code,
                    "attempts": resp.attempts,
                },
            )
            return tool_result(
                "api_unavailable",
                f"Hệ thống của doanh nghiệp đang tạm lỗi (đã thử {resp.attempts} lần): {resp.message}",
                error_code=resp.error_code,
            )
        code = resp.error_code
        if code == ErrorCode.NOT_FOUND_OR_MISMATCH and ENDPOINTS[endpoint].identity:
            return self._not_verified(ctx, endpoint, args)
        if code == ErrorCode.SLOT_UNAVAILABLE:
            logger.warning(
                "ToolService Business API 4xx (slot_unavailable): workspace_id=%s conversation_id=%s endpoint=%s "
                "status_code=%s error_code=%s",
                ctx.workspace_id,
                ctx.conversation_id,
                endpoint,
                resp.status_code,
                code,
                extra={
                    "conversation_id": ctx.conversation_id,
                    "endpoint": str(endpoint),
                    "status_code": resp.status_code,
                    "error_code": code,
                },
            )
            alternatives = (resp.details or {}).get("alternatives", [])[:MAX_ALTERNATIVES]
            return tool_result(
                "slot_unavailable",
                resp.message,
                alternatives=alternatives,
                error_code=code,
            )
        if code == ErrorCode.INVALID_INPUT:
            logger.warning(
                "ToolService Business API 4xx (invalid_args): workspace_id=%s conversation_id=%s endpoint=%s "
                "status_code=%s error_code=%s",
                ctx.workspace_id,
                ctx.conversation_id,
                endpoint,
                resp.status_code,
                code,
                extra={
                    "conversation_id": ctx.conversation_id,
                    "endpoint": str(endpoint),
                    "status_code": resp.status_code,
                    "error_code": code,
                },
            )
            return tool_result("invalid_args", resp.message, error_code=code)
        if code == ErrorCode.NOT_ALLOWED:
            logger.warning(
                "ToolService Business API 4xx (not_allowed): workspace_id=%s conversation_id=%s endpoint=%s "
                "status_code=%s error_code=%s",
                ctx.workspace_id,
                ctx.conversation_id,
                endpoint,
                resp.status_code,
                code,
                extra={
                    "conversation_id": ctx.conversation_id,
                    "endpoint": str(endpoint),
                    "status_code": resp.status_code,
                    "error_code": code,
                },
            )
            return tool_result("not_allowed", resp.message, error_code=code)
        logger.error(
            "ToolService Business API unauthorized or unmapped error: workspace_id=%s conversation_id=%s endpoint=%s "
            "status_code=%s error_code=%s",
            ctx.workspace_id,
            ctx.conversation_id,
            endpoint,
            resp.status_code,
            code,
            extra={
                "conversation_id": ctx.conversation_id,
                "endpoint": str(endpoint),
                "status_code": resp.status_code,
                "error_code": code,
            },
        )
        return tool_result(  # UNAUTHORIZED hoặc lỗi lạ: cấu hình kết nối có vấn đề
            "api_unavailable",
            "Kết nối tới hệ thống của doanh nghiệp đang có vấn đề.",
            error_code=code,
        )

    def _attempts_left(self, ctx: TurnContext) -> int:
        return self.guard.attempts_left(ctx, self.meta.max_failed_verifications)

    async def _aattempts_left(self, ctx: TurnContext) -> int:
        fn = getattr(self.guard, "aattempts_left", None)
        if inspect.iscoroutinefunction(fn):
            return await fn(ctx, self.meta.max_failed_verifications)
        return await asyncio.to_thread(self.guard.attempts_left, ctx, self.meta.max_failed_verifications)

    def _record(self, ctx: TurnContext, endpoint: Endpoint, args: BaseModel, *, verified: bool):
        return self.guard.record(
            ctx,
            str(endpoint),
            lookup_code(args),
            verified=verified,
            limit=self.meta.max_failed_verifications,
        )

    async def _arecord(self, ctx: TurnContext, endpoint: Endpoint, args: BaseModel, *, verified: bool) -> int:
        fn = getattr(self.guard, "arecord", None)
        if inspect.iscoroutinefunction(fn):
            return await fn(
                ctx,
                str(endpoint),
                lookup_code(args),
                verified=verified,
                limit=self.meta.max_failed_verifications,
            )
        return await asyncio.to_thread(
            self.guard.record,
            ctx,
            str(endpoint),
            lookup_code(args),
            verified=verified,
            limit=self.meta.max_failed_verifications,
        )

    async def _afrom_error(
        self, ctx: TurnContext, endpoint: Endpoint, args: BaseModel, resp: ApiResponse
    ) -> ToolResult:
        if not resp.unavailable and resp.error_code == ErrorCode.NOT_FOUND_OR_MISMATCH and ENDPOINTS[endpoint].identity:
            return await self._anot_verified(ctx, endpoint, args)
        return self._from_error(ctx, endpoint, args, resp)

    async def _anot_verified(self, ctx: TurnContext, endpoint: Endpoint, args: BaseModel) -> ToolResult:
        left = await self._arecord(ctx, endpoint, args, verified=False)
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
