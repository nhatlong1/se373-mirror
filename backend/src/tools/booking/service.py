"""BookingService: logic của 4 tool lịch hẹn (list_available_slots + 3 tool ghi).

Mỗi tool ghi đi qua cùng một hàm `_gated_write`:
    1. Hỏi ConfirmationGate xem lượt này đã có xác nhận hợp lệ chưa.
    2. Chưa có -> gọi API với dry_run=true để XEM TRƯỚC (kiểm tra slot, phí huỷ, cần duyệt...),
       lưu đề xuất và trả status="confirmation_required" để agent hỏi khách. Không ghi gì.
    3. Có xác nhận -> gọi API thật với đúng tham số khách đã đồng ý, ghi kết quả vào lịch sử.
Khung giờ đã kín (lúc xem trước hay lúc chạy thật) -> tự gọi list_available_slots để gợi ý giờ khác.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel

from tools.api_client import ApiResponse, BusinessApiClient
from tools.booking.adapters import BookingAdapter
from tools.booking.confirmation import (
    ConfirmationGate,
    PendingAction,
    TurnContext,
    canonical_args,
    mask_args,
)

MAX_ALTERNATIVES = 5

ToolStatus = Literal[
    "ok",  # tool đọc chạy xong
    "confirmation_required",  # đã xem trước, đang chờ khách xác nhận
    "done",  # tool ghi đã chạy thật
    "pending_approval",  # tiệm đã ghi nhận nhưng cần nhân viên duyệt (vd huỷ mất cọc)
    "declined",  # khách từ chối đề xuất
    "slot_unavailable",  # khung giờ đã kín, kèm alternatives
    "not_found",  # sai mã hoặc sai SĐT: không tiết lộ gì thêm
    "not_allowed",  # chính sách không cho phép / dữ liệu không hợp lệ
    "api_unavailable",  # API lỗi hoặc timeout sau khi đã retry
]

NEXT_STEP = {
    "confirmation_required": (
        "CHƯA thực hiện gì. Đọc phần message cho khách và hỏi khách có đồng ý không. Nếu ở tin "
        "nhắn kế tiếp khách đồng ý rõ ràng, gọi lại đúng tool này với đúng các tham số cũ."
    ),
    "done": "Báo khách kết quả theo message, không thêm thông tin ngoài kết quả tool.",
    "pending_approval": (
        "Báo khách yêu cầu đã được ghi nhận và đang chờ nhân viên duyệt. Không hứa kết quả, "
        "không nói là đã huỷ/đổi xong."
    ),
    "declined": "Khách không đồng ý nên không thực hiện. Hỏi khách cần hỗ trợ gì thêm.",
    "slot_unavailable": (
        "Báo khách khung giờ này đã kín và gợi ý các khung trong alternatives. Khi khách chọn "
        "khung mới thì gọi lại tool với giờ mới."
    ),
    "not_found": (
        "Thông tin chưa khớp. Không tiết lộ lịch có tồn tại hay không; nhờ khách kiểm tra lại "
        "mã và số điện thoại người đặt."
    ),
    "not_allowed": "Giải thích cho khách lý do trong message và gợi ý cách khác nếu có.",
    "api_unavailable": (
        "Xin lỗi khách vì hệ thống đang lỗi. Không bịa trạng thái lịch; đề nghị tạo ticket hoặc "
        "chuyển nhân viên hỗ trợ."
    ),
}


class ToolResult(BaseModel):
    status: ToolStatus
    message: str
    data: Any = None
    alternatives: list[dict] | None = None
    confirmation: dict | None = None
    error_code: str | None = None
    next_step: str | None = None

    def dump(self) -> dict[str, Any]:
        return self.model_dump(mode="json", exclude_none=True)


def _result(status: ToolStatus, message: str, **extra: Any) -> ToolResult:
    return ToolResult(status=status, message=message, next_step=NEXT_STEP.get(status), **extra)


class BookingService:
    def __init__(
        self, adapter: BookingAdapter, api: BusinessApiClient, gate: ConfirmationGate
    ) -> None:
        self.adapter = adapter
        self.api = api
        self.gate = gate

    # ------------------------------------------------------------------ tool đọc
    def list_available_slots(self, query: BaseModel) -> ToolResult:
        resp, free = self.adapter.list_slots(self.api, query)
        if not resp.ok:
            return self._from_error("list_available_slots", query, resp)
        if not free:
            return _result("ok", "Ngày này không còn khung giờ trống.", data={"available": []})
        return _result("ok", f"Còn {len(free)} khung giờ trống.", data={"available": free})

    # ------------------------------------------------------------------ 3 tool ghi
    def create_booking(self, ctx: TurnContext, args: BaseModel) -> ToolResult:
        return self._gated_write(ctx, "create_booking", args, self.adapter.create)

    def reschedule_booking(self, ctx: TurnContext, args: BaseModel) -> ToolResult:
        return self._gated_write(ctx, "reschedule_booking", args, self.adapter.reschedule)

    def cancel_booking(self, ctx: TurnContext, args: BaseModel) -> ToolResult:
        return self._gated_write(ctx, "cancel_booking", args, self.adapter.cancel)

    def _gated_write(self, ctx: TurnContext, tool_name: str, args: BaseModel, call) -> ToolResult:
        if ctx.workspace_id != self.adapter.workspace_id:
            raise ValueError("TurnContext và BookingService thuộc hai workspace khác nhau.")
        decision = self.gate.check(ctx, tool_name, canonical_args(args))

        if decision is None:  # chưa có xác nhận hợp lệ -> xem trước rồi hỏi khách
            preview = call(self.api, args, dry_run=True)
            if not preview.ok:
                return self._from_error(tool_name, args, preview)
            summary = self.adapter.describe(tool_name, args, preview.data)
            action = self.gate.propose(ctx, tool_name, canonical_args(args), summary, preview.data)
            return self._ask(action)

        action = decision.action
        if decision.kind == "ask_again":
            return self._ask(action)
        if decision.kind == "already_done":  # LLM gọi lặp trong cùng lượt: trả lại kết quả cũ
            return ToolResult.model_validate({**action.result, "confirmation": action.trace_info()})
        if decision.kind == "declined":
            return _result(
                "declined",
                "Khách đã không đồng ý nên không thực hiện.",
                confirmation=action.trace_info(),
            )

        # decision.kind == "execute": chạy thật với đúng tham số khách đã đồng ý.
        confirmed_args = type(args).model_validate(action.args)
        resp = call(self.api, confirmed_args, dry_run=False)
        if resp.ok and self.adapter.is_pending_approval(resp):
            result = _result("pending_approval", resp.data.get("message", ""), data=resp.data)
        elif resp.ok:
            result = _result("done", resp.data.get("message", "Đã thực hiện xong."), data=resp.data)
        else:
            result = self._from_error(tool_name, confirmed_args, resp)
        self.gate.record_result(action, executed=resp.ok, result=result.dump())
        result.confirmation = action.trace_info()
        return result

    # ------------------------------------------------------------------ hỗ trợ
    def _ask(self, action: PendingAction) -> ToolResult:
        return _result(
            "confirmation_required",
            action.summary,
            data={"tool": action.tool_name, "args": mask_args(action.args)},
            confirmation=action.trace_info(),
        )

    def _from_error(self, tool_name: str, args: BaseModel, resp: ApiResponse) -> ToolResult:
        common = {"error_code": resp.error_code}
        if resp.unavailable:
            return _result(
                "api_unavailable",
                f"Hệ thống của tiệm đang tạm lỗi (đã thử {resp.attempts} lần): {resp.message}",
                **common,
            )
        if resp.error_code in self.adapter.slot_unavailable_codes:
            return _result(
                "slot_unavailable",
                resp.message or "Khung giờ này đã kín.",
                alternatives=self.suggest_alternatives(tool_name, args),
                **common,
            )
        if resp.status_code == 404:
            return _result("not_found", resp.message or "Thông tin chưa khớp.", **common)
        return _result(
            "not_allowed",
            resp.message or "Yêu cầu không thực hiện được.",
            data=resp.details,
            **common,
        )

    def suggest_alternatives(self, tool_name: str, args: BaseModel) -> list[dict]:
        """Chủ động gọi list_available_slots (ngày khách chọn + 2 ngày sau) để gợi ý giờ khác,
        ưu tiên các khung gần giờ khách muốn nhất."""
        wanted = self.adapter.requested_start(tool_name, args).replace(tzinfo=None)
        found: list[dict] = []
        for query in self.adapter.alternative_queries(self.api, tool_name, args):
            result = self.list_available_slots(query)
            if result.status == "ok":
                found.extend(result.data["available"])
        found.sort(key=lambda s: abs(datetime.fromisoformat(s["start_at"]) - wanted))
        return found[:MAX_ALTERNATIVES]
