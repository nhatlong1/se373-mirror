"""
Business (tenant) profile for UC-01, built entirely from the `GET /meta` endpoint of the Business API standard.

UC-01 contains no business-specific hardcoded logic. The business name, industry, labels such as "order" or
"appointment", sample codes, branches, and business operation categories are all retrieved from `/meta`
(`business_api/contract.py: BusinessMeta`).
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, field

from business_api.contract import BusinessMeta
from tools.workspace import load_workspace
from utils.clock import DEFAULT_TIMEZONE

from .schemas import Intent

logger = logging.getLogger(__name__)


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
    has_product: bool = False
    product_label: str | None = None
    product_categories: tuple[tuple[str, str], ...] = ()  # (id, label)
    request_types: tuple[str, ...] = ()
    # /meta could not be read this turn (API down): the profile is a minimal stand-in, so a missing group means
    # "temporarily unavailable", not "the business does not offer it".
    meta_unavailable: bool = False
    timezone: str = DEFAULT_TIMEZONE  # /meta timezone: "today" and dates follow the business's calendar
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
            has_product=meta.product is not None,
            product_label=meta.product.label if meta.product else None,
            product_categories=(
                tuple((cat.id, cat.label) for cat in meta.product.categories)
                if meta.product and meta.product.categories
                else ()
            ),
            request_types=tuple(str(t.value) for t in meta.request_types),
            timezone=meta.timezone,
        )

    # ---- khả năng của tiệm ----------------------------------------------------------------
    @property
    def has_order(self) -> bool:
        return self.order_example is not None

    @property
    def has_booking(self) -> bool:
        return self.booking_example is not None

    def supports(self, intent: Intent) -> bool:
        """Whether the business has the operations needed to handle this intent."""
        if intent in (Intent.ORDER_STATUS, Intent.ORDER_CREATE):
            return self.has_order
        if intent in (Intent.BOOKING, Intent.RESCHEDULE_CANCEL):
            return self.has_booking
        # Hoàn tiền / giảm giá luôn đi nhánh ticket (BizCare §1.4.3): ticket thuộc BizCare, nhân viên
        # của tiệm quyết định, nên không phụ thuộc request_types trong /meta.
        return True

    # ---- định dạng mã: suy ra từ mã mẫu trong /meta ------------------------------------------
    def code_pattern(self, kind: str) -> re.Pattern[str] | None:
        """A valid order/booking code = the same letter prefix (first 2 characters of the sample code)
        + 2-12 letters/digits.

        E.g. sample code MM10001 -> ^MM[A-Z0-9]{2,12}$; BKS001 -> ^BK[A-Z0-9]{2,12}$ (accepts BK/BKS/BKF).
        If nothing can be inferred, return None (no check; let the API decide).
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
    """Default: read the business's /meta (cached in tools.workspace)."""
    profile = TenantProfile.from_meta(load_workspace(workspace_id).meta)
    logger.debug(
        "Loaded tenant profile workspace_id=%s has_order=%s has_booking=%s has_stock=%s",
        workspace_id,
        profile.has_order,
        profile.has_booking,
        profile.has_stock,
    )
    return profile
