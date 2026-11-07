"""
Business (tenant) profile for UC-01, built entirely from the `GET /meta` endpoint of the Business API standard.

UC-01 contains no business-specific hardcoded logic. The business name, industry, labels such as "order" or "appointment", sample codes, branches, and business operation categories are all retrieved from `/meta` (`business_api/contract.py: BusinessMeta`).
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field

from business_api.contract import BusinessMeta
from tools.workspace import load_workspace

from .schemas import Intent


@dataclass(frozen=True)
class TenantProfile:
    workspace_id: str
    name: str
    industry: str
    order_label: str | None = None
    order_example: str | None = None
    booking_label: str | None = None
    booking_example: str | None = None
    locations: tuple[tuple[str, str], ...] = ()  # (id, tên)
    has_stock: bool = False
    request_types: tuple[str, ...] = ()
    extra: dict = field(default_factory=dict, compare=False)

    @classmethod
    def from_meta(cls, meta: BusinessMeta) -> TenantProfile:
        return cls(
            workspace_id=meta.workspace_id,
            name=meta.name,
            industry=meta.industry,
            order_label=meta.order.label if meta.order else None,
            order_example=meta.order.code_example if meta.order else None,
            booking_label=meta.booking.label if meta.booking else None,
            booking_example=meta.booking.code_example if meta.booking else None,
            locations=tuple((loc.id, loc.name) for loc in meta.locations),
            has_stock=meta.stock is not None,
            request_types=tuple(str(t.value) for t in meta.request_types),
        )

    # ---- khả năng của tiệm ----------------------------------------------------------------
    @property
    def has_order(self) -> bool:
        return self.order_example is not None

    @property
    def has_booking(self) -> bool:
        return self.booking_example is not None

    def supports(self, intent: Intent) -> bool:
        """Tiệm có nghiệp vụ tương ứng để xử lý ý định này không."""
        if intent == Intent.ORDER_STATUS:
            return self.has_order
        if intent in (Intent.BOOKING, Intent.RESCHEDULE_CANCEL):
            return self.has_booking
        if intent == Intent.REFUND_RETURN:
            return "refund" in self.request_types or "exchange" in self.request_types
        if intent == Intent.DISCOUNT_REQUEST:
            return "discount" in self.request_types
        return True

    # ---- định dạng mã: suy ra từ mã mẫu trong /meta ------------------------------------------
    def code_pattern(self, kind: str) -> re.Pattern[str] | None:
        """Mã đơn/lịch hợp lệ = cùng tiền tố chữ (2 ký tự đầu của mã mẫu) + 2-12 chữ/số.

        Ví dụ mã mẫu MM10001 -> ^MM[A-Z0-9]{2,12}$; BKS001 -> ^BK[A-Z0-9]{2,12}$ (nhận BK/BKS/BKF).
        Không suy được thì trả None (không kiểm, để API quyết định).
        """
        example = self.order_example if kind == "order" else self.booking_example
        if not example:
            return None
        letters = re.match(r"[A-Za-z]+", example)
        if not letters:
            return None
        prefix = letters.group().upper()[:2]
        return re.compile(rf"^{re.escape(prefix)}[A-Z0-9]{{2,12}}$")

    # ---- nhãn để hỏi lại khách ---------------------------------------------------------------
    def field_label(self, name: str) -> str:
        if name == "order_id":
            label = self.order_label or "đơn"
            ex = f" (ví dụ {self.order_example})" if self.order_example else ""
            return f"mã {label}{ex}"
        if name == "booking_id":
            label = self.booking_label or "lịch hẹn"
            ex = f" (ví dụ {self.booking_example})" if self.booking_example else ""
            return f"mã {label}{ex}"
        if name == "phone":
            return "số điện thoại đã dùng khi đặt (10 số)"
        if name == "date_time":
            return "ngày giờ bạn muốn"
        if name == "branch":
            names = ", ".join(n for _, n in self.locations)
            return f"chi nhánh ({names})" if names else "chi nhánh"
        if name == "email":
            return "địa chỉ email"
        if name == "product":
            return "sản phẩm/dịch vụ"
        if name == "size":
            return "kích cỡ"
        return name


ProfileLoader = Callable[[str], TenantProfile]


def load_profile(workspace_id: str) -> TenantProfile:
    """Mặc định: đọc /meta của doanh nghiệp (cache trong tools.workspace)."""
    return TenantProfile.from_meta(load_workspace(workspace_id).meta)
