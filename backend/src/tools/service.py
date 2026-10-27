"""ToolService: MỘT đường xử lý cho mọi tool UC-03 của mọi doanh nghiệp.

Mỗi tool = một endpoint cùng tên trong chuẩn API. Bảng ENDPOINTS của chuẩn cho biết endpoint đó
có ghi dữ liệu không (write) và có cần mã + SĐT khớp không (identity); service rẽ nhánh theo đó:

    run()
     ├─ identity và hội thoại đã sai quá số lần cho phép -> verification_locked, không gọi API
     ├─ tool đọc  -> _read():   gọi API, kiểm tra dữ liệu đúng chuẩn, đối chiếu SĐT đã che
     └─ tool ghi  -> _gated_write(): xem trước bằng dry_run=true (CHỈ để kiểm tra & hỏi khách),
                     lượt sau khách đồng ý rõ ràng thì gọi lại THẬT với đúng tham số cũ,
                     KHÔNG gửi dry_run (confirmation.py quyết định, không phải LLM)

Mọi lời gọi có timeout 5 giây và retry tối đa 2 lần khi lỗi 5xx / timeout (api_client.py).
"""

from __future__ import annotations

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
    PendingAction,
    TurnContext,
    canonical_args,
)
from tools.identity import IdentityGuard
from tools.result import ToolResult, tool_result
from tools.schemas import build_arg_models
from tools.workspace import Workspace
from utils.pii_mask import mask_args
from utils.text import mask_phone

MAX_ALTERNATIVES = 5
# Câu trả về khi không khớp luôn cố định, không lấy chữ từ API, để không lộ mã có tồn tại hay không.
NOT_VERIFIED = (
    "Mã tra cứu và số điện thoại chưa khớp với dữ liệu của tiệm (còn {left} lần thử)."
)
LOCKED = "Đã nhập sai mã hoặc số điện thoại {max} lần trong cuộc trò chuyện này nên tạm khoá tra cứu."


def lookup_code(args: BaseModel) -> str:
    return getattr(args, "order_code", None) or getattr(args, "booking_code", "")


class ToolService:
    def __init__(
        self, workspace: Workspace, gate: ConfirmationGate, guard: IdentityGuard
    ) -> None:
        self.workspace = workspace
        self.meta = workspace.meta
        self.gate = gate
        self.guard = guard
        self.arg_models = build_arg_models(workspace.meta)

    def run(self, ctx: TurnContext, endpoint: Endpoint, args: BaseModel) -> ToolResult:
        if ctx.workspace_id != self.workspace.workspace_id:
            raise ValueError(
                "TurnContext và ToolService thuộc hai workspace khác nhau."
            )
        spec = ENDPOINTS[endpoint]
        if spec.identity and self._attempts_left(ctx) == 0:
            return self._locked()
        if spec.write:
            return self._gated_write(ctx, endpoint, args)
        return self._read(ctx, endpoint, args)

    # ------------------------------------------------------------------ gọi API
    def _call(self, endpoint: Endpoint, args: BaseModel, *, preview: bool = False):
        # Lời ghi thật KHÔNG có dry_run trong body; preview gửi dry_run=true.
        body = args.model_dump(mode="json", exclude_none=True, exclude={"dry_run"})
        if preview:  # lời xem trước: doanh nghiệp kiểm tra đủ điều kiện nhưng KHÔNG ghi
            body["dry_run"] = True
        ENDPOINTS[endpoint].request.model_validate(body)  # tham số tool phải khớp chuẩn
        # Lời ghi thật (endpoint ghi, không preview) không bao giờ gửi lại khi có thể đã tới
        # server: tránh ghi trùng. Lời đọc và preview (dry_run=true) thì gửi lại được.
        return self.workspace.api.post(
            f"/{endpoint}", body, idempotent=preview or not ENDPOINTS[endpoint].write
        )

    def _parse(self, endpoint: Endpoint, resp: ApiResponse):
        """Dữ liệu tiệm trả về phải đúng chuẩn; sai thì coi như API lỗi, không đưa cho LLM."""
        try:
            return ENDPOINTS[endpoint].response.model_validate(resp.data), None
        except ValidationError:
            return None, tool_result(
                "api_unavailable",
                "Hệ thống của tiệm trả dữ liệu không đúng chuẩn.",
                error_code="CONTRACT_VIOLATION",
            )

    # ------------------------------------------------------------------ tool đọc
    def _read(
        self, ctx: TurnContext, endpoint: Endpoint, args: BaseModel
    ) -> ToolResult:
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
        else:
            message = (
                f"Tìm thấy {len(out.items)} sản phẩm."
                if out.items
                else "Không tìm thấy."
            )
        return tool_result("ok", message, data=data)

    # ------------------------------------------------------------------ tool ghi
    def _gated_write(
        self, ctx: TurnContext, endpoint: Endpoint, args: BaseModel
    ) -> ToolResult:
        tool = str(endpoint)
        decision = self.gate.check(ctx, tool, canonical_args(args))

        if (
            decision is None
        ):  # chưa có xác nhận hợp lệ -> xem trước (dry_run=true) rồi hỏi khách
            preview = self._call(endpoint, args, preview=True)
            if not preview.ok:
                return self._from_error(ctx, endpoint, args, preview)
            result, error = self._parse(endpoint, preview)
            if error:
                return error
            if ENDPOINTS[endpoint].identity:
                self._record(ctx, endpoint, args, verified=True)
            summary = " ".join(
                [result.summary, *(f"Lưu ý: {w}" for w in result.warnings)]
            )
            preview_data = result.model_dump(mode="json", exclude_none=True)
            action = self.gate.propose(
                ctx, tool, canonical_args(args), summary, preview_data
            )
            return self._ask(action)

        action = decision.action
        if decision.kind == "ask_again":
            return self._ask(action)
        if (
            decision.kind == "already_done"
        ):  # LLM gọi lặp trong cùng lượt: trả lại kết quả cũ
            return ToolResult.model_validate(
                {**action.result, "confirmation": action.trace_info()}
            )
        if decision.kind == "declined":
            return tool_result(
                "declined",
                "Khách đã không đồng ý nên không thực hiện.",
                confirmation=action.trace_info(),
            )

        # decision.kind == "execute": chạy THẬT với ĐÚNG tham số khách đã đồng ý ở lượt đề xuất
        # (lấy bản THÔ từ bộ nhớ đệm của store; bản trong store đã che để trace sạch PII).
        # Sau restart server, bộ nhớ đệm mất -> chỉ còn bản đã che, không thể tái tạo tham số
        # thật (không chạy ghi với '[SĐT]'!). Đúng luật của gate: đề xuất phải hỏi lại khách.
        raw = self.gate.store.raw_args(action)
        if raw is action.args:  # không còn bản thô (restart): coi như đề xuất hết hạn
            self.gate.expire(action, ctx)
            return self._ask(action)
        try:
            confirmed = type(args).model_validate(raw)
        except ValidationError:
            self.gate.expire(action, ctx)
            return self._ask(action)
        resp = self._call(endpoint, confirmed)
        if resp.ok:
            written, error = self._parse(endpoint, resp)
            result = error or self._written(written)
        else:
            result = self._from_error(ctx, endpoint, confirmed, resp)
        self.gate.record_result(action, executed=resp.ok, result=result.dump())
        result.confirmation = action.trace_info()
        return result

    def _written(self, written: WriteResult) -> ToolResult:
        data = written.model_dump(mode="json", exclude_none=True)
        if written.outcome == WriteOutcome.PENDING_APPROVAL:
            return tool_result("pending_approval", written.summary, data=data)
        return tool_result("done", written.summary, data=data)

    def _ask(self, action: PendingAction) -> ToolResult:
        return tool_result(
            "confirmation_required",
            action.summary,
            data={"tool": action.tool_name, "args": mask_args(action.args)},
            confirmation=action.trace_info(),
        )

    # ------------------------------------------------------------------ lỗi + xác minh
    def _from_error(
        self, ctx: TurnContext, endpoint: Endpoint, args: BaseModel, resp: ApiResponse
    ) -> ToolResult:
        if resp.unavailable:
            return tool_result(
                "api_unavailable",
                f"Hệ thống của tiệm đang tạm lỗi (đã thử {resp.attempts} lần): {resp.message}",
                error_code=resp.error_code,
            )
        code = resp.error_code
        if code == ErrorCode.NOT_FOUND_OR_MISMATCH and ENDPOINTS[endpoint].identity:
            return self._not_verified(ctx, endpoint, args)
        if code == ErrorCode.SLOT_UNAVAILABLE:
            alternatives = (resp.details or {}).get("alternatives", [])[
                :MAX_ALTERNATIVES
            ]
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
            "Kết nối tới hệ thống của tiệm đang có vấn đề.",
            error_code=code,
        )

    def _attempts_left(self, ctx: TurnContext) -> int:
        return self.guard.attempts_left(ctx, self.meta.max_failed_verifications)

    def _record(
        self, ctx: TurnContext, endpoint: Endpoint, args: BaseModel, *, verified: bool
    ):
        return self.guard.record(
            ctx,
            str(endpoint),
            lookup_code(args),
            verified=verified,
            limit=self.meta.max_failed_verifications,
        )

    def _not_verified(
        self, ctx: TurnContext, endpoint: Endpoint, args: BaseModel
    ) -> ToolResult:
        left = self._record(ctx, endpoint, args, verified=False)
        if left == 0:
            return self._locked()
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
