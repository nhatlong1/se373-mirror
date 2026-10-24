"""LookupService: logic của 3 tool đọc get_order, get_booking, check_stock (UC-03).

get_order / get_booking đi qua cùng một hàm `_verified_lookup` (lớp 2 của xác minh danh tính):
    1. Hội thoại đã sai mã / SĐT quá số lần cho phép -> trả verification_locked, không gọi API.
    2. Gọi API với mã + SĐT (timeout 5 giây, retry tối đa 2 lần khi lỗi 5xx / timeout: api_client).
    3. API báo không khớp (404), hoặc SĐT đã che trong dữ liệu trả về lệch với SĐT khách đưa
       -> ghi một lần sai, trả not_found với câu cố định, KHÔNG kèm bất kỳ dữ liệu nào.
    4. Khớp -> ghi một lần đúng, trả bản dữ liệu đã rút gọn.
API lỗi hẳn (sau retry) không tính là sai danh tính: trả api_unavailable để agent xin lỗi khách.
check_stock là dữ liệu công khai (tồn kho, số chỗ lớp) nên không cần SĐT.
"""

from __future__ import annotations

from collections.abc import Callable

from pydantic import BaseModel

from tools.api_client import ApiResponse, BusinessApiClient
from tools.booking.confirmation import TurnContext, mask_phones
from tools.lookup.adapters import LookupAdapter
from tools.lookup.identity import IdentityGuard
from tools.result import ToolResult, tool_result

# Câu trả về khi không khớp luôn cố định, không lấy chữ từ API, để không lộ mã có tồn tại hay không.
NOT_VERIFIED = "Mã tra cứu và số điện thoại chưa khớp với dữ liệu của tiệm (còn {left} lần thử)."
LOCKED = (
    "Đã nhập sai mã hoặc số điện thoại {max} lần trong cuộc trò chuyện này nên tạm khoá tra cứu."
)

Fetch = Callable[[BusinessApiClient, BaseModel], tuple[ApiResponse, dict]]


class LookupService:
    def __init__(
        self, adapter: LookupAdapter, api: BusinessApiClient, guard: IdentityGuard
    ) -> None:
        self.adapter = adapter
        self.api = api
        self.guard = guard

    # ------------------------------------------------------------------ tra cứu cần xác minh
    def get_order(self, ctx: TurnContext, query: BaseModel) -> ToolResult:
        return self._verified_lookup(
            ctx, "get_order", query.order_code, query, self.adapter.get_order
        )

    def get_booking(self, ctx: TurnContext, query: BaseModel) -> ToolResult:
        return self._verified_lookup(
            ctx, "get_booking", query.booking_code, query, self.adapter.get_booking
        )

    def _verified_lookup(
        self, ctx: TurnContext, tool_name: str, code: str, query: BaseModel, fetch: Fetch
    ) -> ToolResult:
        if ctx.workspace_id != self.adapter.workspace_id:
            raise ValueError("TurnContext và LookupService thuộc hai workspace khác nhau.")
        if self.guard.attempts_left(ctx) == 0:
            return self._locked()

        resp, view = fetch(self.api, query)
        if resp.ok and self._phone_matches(resp.data, query.phone):
            self.guard.record(ctx, tool_name, code, verified=True)
            return tool_result("ok", f"Đã xác minh: mã {code} khớp số điện thoại.", data=view)
        if not resp.ok and resp.status_code != 404:
            return self._from_error(resp)  # API lỗi / dữ liệu không hợp lệ: không tính là sai

        left = self.guard.record(ctx, tool_name, code, verified=False)
        if left == 0:
            return self._locked()
        return tool_result(
            "not_found", NOT_VERIFIED.format(left=left), error_code="IDENTITY_NOT_VERIFIED"
        )

    def _phone_matches(self, data, phone: str) -> bool:
        """Đối chiếu lần hai phía tool: phòng khi API trả nhầm bản ghi của người khác."""
        shown = self.adapter.shown_phone(data)
        return shown is None or shown == mask_phones(phone)

    def _locked(self) -> ToolResult:
        return tool_result(
            "verification_locked",
            LOCKED.format(max=self.guard.max_failed),
            error_code="IDENTITY_LOCKED",
        )

    # ------------------------------------------------------------------ dữ liệu công khai
    def check_stock(self, query: BaseModel) -> ToolResult:
        resp, items = self.adapter.check_stock(self.api, query)
        if resp.status_code == 404:  # mã sản phẩm không có trong danh mục
            return tool_result("ok", "Tiệm không có sản phẩm này.", data={"items": []})
        if not resp.ok:
            return self._from_error(resp)
        if not items:
            return tool_result("ok", "Không tìm thấy kết quả phù hợp.", data={"items": []})
        data = {"items": items}
        if self.adapter.stock_note:
            data["note"] = self.adapter.stock_note
        return tool_result("ok", f"Tìm thấy {len(items)} kết quả.", data=data)

    # ------------------------------------------------------------------ hỗ trợ
    def _from_error(self, resp: ApiResponse) -> ToolResult:
        if resp.unavailable:
            return tool_result(
                "api_unavailable",
                f"Hệ thống của tiệm đang tạm lỗi (đã thử {resp.attempts} lần): {resp.message}",
                error_code=resp.error_code,
            )
        return tool_result(
            "not_allowed", "Yêu cầu tra cứu không hợp lệ.", error_code=resp.error_code
        )
