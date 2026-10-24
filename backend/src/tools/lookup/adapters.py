"""Adapter tra cứu cho từng tiệm: schema tham số (lớp 1 của xác minh), mô tả tool, cách gọi API và
chọn trường trả về cho LLM.

LLM TỰ chọn tool và điền tham số (graph không ép tool_choice), chỉ dựa vào mô tả của tool và của
từng trường. Vì vậy mỗi mô tả nói rõ: dùng khi nào, KHÔNG dùng khi nào (thì dùng tool nào), cần
hỏi khách thông tin gì, mã có dạng thế nào.

Chỉ trả các trường cần để trả lời khách (tối thiểu hoá dữ liệu): không trả lời nhắn trên thiệp,
SĐT người nhận, thông tin nội bộ của tiệm.
"""

from __future__ import annotations

import re
import unicodedata
from abc import ABC, abstractmethod
from collections.abc import Callable
from datetime import date, datetime
from typing import Annotated, Any, ClassVar, Literal

from pydantic import AfterValidator, BaseModel, Field, model_validator

from tools.api_client import ApiResponse, BusinessApiClient
from tools.booking.adapters import normalize_phone, time_label, vnd

MAX_STOCK_ITEMS = 8  # số sản phẩm / lớp tối đa trả về một lần, cho gọn ngữ cảnh của LLM
Day = date  # trường tên "date" không được trùng tên với kiểu của nó


def code_checker(
    pattern: str, label: str, example: str, wrong_tool_hints: dict[str, str]
) -> Callable[[str], str]:
    """Kiểm tra định dạng mã tra cứu (chỉ dựa vào định dạng, không tra dữ liệu nên không lộ gì).

    Mã đúng định dạng của tool KHÁC (vd mã lịch TV2003 đưa vào get_order) thì báo LLM đổi tool.
    """
    regex = re.compile(pattern)

    def check(raw: str) -> str:
        code = re.sub(r"[\s\-]", "", raw).upper()
        if regex.fullmatch(code):
            return code
        for other_pattern, hint in wrong_tool_hints.items():
            if re.fullmatch(other_pattern, code):
                raise ValueError(hint)
        raise ValueError(f"{label} có dạng {example}. Hỏi lại khách mã chính xác, không tự đoán.")

    return check


def fold(text: str) -> str:
    """Chữ thường, bỏ dấu: 'Hồng Đỏ' -> 'hong do' (để so từ khoá khách gõ có dấu hay không dấu)."""
    text = text.lower().replace("đ", "d")
    return "".join(c for c in unicodedata.normalize("NFD", text) if unicodedata.category(c) != "Mn")


def drop_none(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: drop_none(v) for k, v in value.items() if v is not None}
    if isinstance(value, list):
        return [drop_none(v) for v in value]
    return value


def pick(record: dict, *keys: str) -> dict:
    return {k: record.get(k) for k in keys}


class LookupAdapter(ABC):
    workspace_id: ClassVar[str]
    OrderQuery: ClassVar[type[BaseModel]]
    BookingQuery: ClassVar[type[BaseModel]]
    StockQuery: ClassVar[type[BaseModel]]
    descriptions: ClassVar[dict[str, str]]  # tên tool -> mô tả cho LLM
    stock_note: ClassVar[str | None] = None

    @abstractmethod
    def get_order(self, api: BusinessApiClient, query: BaseModel) -> tuple[ApiResponse, dict]:
        """Gọi API tra đơn (mã + SĐT); trả (phản hồi gốc, bản rút gọn cho LLM hoặc {} nếu lỗi)."""

    @abstractmethod
    def get_booking(self, api: BusinessApiClient, query: BaseModel) -> tuple[ApiResponse, dict]:
        """Gọi API tra lịch (mã + SĐT); trả (phản hồi gốc, bản rút gọn cho LLM hoặc {} nếu lỗi)."""

    @abstractmethod
    def check_stock(
        self, api: BusinessApiClient, query: BaseModel
    ) -> tuple[ApiResponse, list[dict]]:
        """Gọi API tồn kho / số chỗ; trả (phản hồi gốc, danh sách kết quả đã rút gọn)."""

    def shown_phone(self, data: Any) -> str | None:
        """SĐT đã che (vd '0912 xxx 678') mà API trả kèm dữ liệu, để tool đối chiếu thêm một lần
        với SĐT khách đưa. API không trả SĐT thì None (chỉ dựa vào kiểm tra phía API)."""
        return None


# ==============================================================================================
# Mộc Miên Florist: đơn hoa, lịch tư vấn hoa cưới / sự kiện, tồn kho hoa
# ==============================================================================================
MM_ORDER, MM_CONSULT, MM_SUBSCRIPTION = r"MM\d{5,}", r"TV\d{4,}", r"GD\d{4,}"
MM_BRANCHES = {"CN01": "Ninh Kiều", "CN02": "Cái Răng"}

MocMienOrderCode = Annotated[
    str,
    AfterValidator(
        code_checker(
            MM_ORDER,
            "Mã đơn hoa",
            "MM + 5 chữ số, vd MM10001",
            {
                MM_CONSULT: "Mã TV... là mã lịch tư vấn, không phải đơn hoa: dùng get_booking.",
                MM_SUBSCRIPTION: "Mã GD... là gói hoa định kỳ, chưa có tool tra cứu: đề nghị "
                "chuyển nhân viên.",
            },
        )
    ),
]
MocMienConsultCode = Annotated[
    str,
    AfterValidator(
        code_checker(
            MM_CONSULT,
            "Mã lịch tư vấn",
            "TV + 4 chữ số, vd TV2001",
            {MM_ORDER: "Mã MM... là mã đơn hoa, không phải lịch tư vấn: dùng get_order."},
        )
    ),
]


class MocMienOrderQuery(BaseModel):
    order_code: MocMienOrderCode = Field(
        description="Mã đơn hoa khách cung cấp, dạng MM10001 (có trong tin nhắn xác nhận đơn)"
    )
    phone: Annotated[str, AfterValidator(normalize_phone)] = Field(
        description="SĐT người ĐẶT đơn đúng như khách cung cấp (không phải SĐT người nhận hoa)"
    )


class MocMienBookingQuery(BaseModel):
    booking_code: MocMienConsultCode = Field(
        description="Mã lịch tư vấn hoa cưới / sự kiện khách cung cấp, dạng TV2001"
    )
    phone: Annotated[str, AfterValidator(normalize_phone)] = Field(
        description="SĐT người đặt lịch tư vấn đúng như khách cung cấp"
    )


class MocMienStockQuery(BaseModel):
    keyword: str | None = Field(
        None,
        description="MỘT từ khoá chính là tên loài hoa hoặc tên sản phẩm khách hỏi, "
        "vd 'tulip', 'hồng', 'lan hồ điệp', 'gấu bông'. Dùng khi khách không nói mã sản phẩm.",
    )
    sku: str | None = Field(None, description="Mã sản phẩm nếu khách nói, vd BH02")
    branch_id: Literal["CN01", "CN02"] | None = Field(
        None, description="CN01: chi nhánh Ninh Kiều; CN02: chi nhánh Cái Răng; bỏ trống = cả hai"
    )

    @model_validator(mode="after")
    def _need_keyword_or_sku(self):
        if not (self.keyword or self.sku):
            raise ValueError("Cần keyword (tên hoa / sản phẩm) hoặc sku. Hỏi khách muốn tìm gì.")
        return self


class MocMienLookup(LookupAdapter):
    workspace_id = "moc-mien-florist"
    OrderQuery = MocMienOrderQuery
    BookingQuery = MocMienBookingQuery
    StockQuery = MocMienStockQuery
    stock_note = (
        "Sản phẩm cắm sẵn (bó, giỏ, kệ...): quantity là số suất còn nhận trong ngày; hoa lẻ và "
        "phụ kiện: quantity là số lượng thực tế."
    )
    descriptions = {
        "get_order": (
            "Tra cứu MỘT ĐƠN HOA khách đã đặt (mua / giao hoa): trạng thái đơn, ngày và khung giờ "
            "giao, sản phẩm, số tiền, thanh toán, yêu cầu hoàn tiền. Dùng khi khách hỏi kiểu "
            "'đơn của tôi giao chưa', 'đơn MM10001 tới đâu rồi', 'tôi đã trả bao nhiêu'. Bắt buộc "
            "có CẢ mã đơn (dạng MM10001) VÀ số điện thoại người đặt đơn: thiếu thứ nào thì hỏi "
            "khách đúng thứ đó, không tự đoán, không dùng SĐT người nhận hoa. Không dùng cho lịch "
            "tư vấn hoa cưới / sự kiện (mã TV...): dùng get_booking. Kết quả not_found nghĩa là "
            "chưa xác minh được: không nói gì về đơn."
        ),
        "get_booking": (
            "Tra cứu MỘT LỊCH TƯ VẤN hoa cưới / sự kiện đã đặt (mã dạng TV2001): trạng thái, giờ "
            "hẹn, hình thức tư vấn, ngày sự kiện, hợp đồng, tiền cọc, điều kiện đổi / huỷ hiện "
            "tại. Bắt buộc có CẢ mã lịch VÀ số điện thoại người đặt: thiếu thứ nào thì hỏi khách "
            "thứ đó, không tự đoán. Chỉ đọc: khách muốn đổi hay huỷ thì dùng reschedule_booking / "
            "cancel_booking. Không dùng cho đơn hoa (mã MM...): dùng get_order."
        ),
        "check_stock": (
            "Kiểm tra một loại hoa / sản phẩm CÒN HÀNG không ở từng chi nhánh, kèm giá và số giờ "
            "cần đặt trước. Dùng khi khách hỏi kiểu 'còn tulip không', 'bó BH02 còn không', "
            "'Cái Răng còn lan hồ điệp không'. Không cần SĐT, không cần mã đơn. Không dùng để xem "
            "giờ trống của lịch tư vấn: dùng list_available_slots."
        ),
    }

    def get_order(self, api, query):
        resp = api.get(f"/orders/{query.order_code}", {"phone": query.phone})
        if not resp.ok:
            return resp, {}
        o = resp.data["order"]
        view = {
            **pick(o, "code", "status", "status_label"),
            "fulfillment": o["fulfillment_label"],
            "branch": o["branch"]["name"],
            "delivery": pick(
                o["delivery"],
                "date_label",
                "window",
                "is_express",
                "zone_name",
                "recipient_name",
                "address",
                "delivered_at",
            ),
            "items": [pick(i, "product_name", "quantity", "line_total") for i in o["items"]],
            "pricing": pick(
                o["pricing"],
                "subtotal",
                "shipping_fee",
                "express_fee",
                "discount_amount",
                "total",
                "total_label",
            ),
            "payment": {
                "method": o["payment"]["method_label"],
                **pick(
                    o["payment"], "status_label", "paid_amount", "refunded_amount", "amount_due"
                ),
            },
            "timeline": [
                {"at": e["created_at"], "status": e["to_status"], "detail": e["detail"]}
                for e in o["timeline"][-5:]
            ],
            "requests": [
                pick(r, "code", "type_label", "status_label", "amount_label") for r in o["requests"]
            ],
            "cancel_reason": o.get("cancel_reason"),
        }
        return resp, drop_none(view)

    def get_booking(self, api, query):
        resp = api.get(f"/consultations/{query.booking_code}", {"phone": query.phone})
        if not resp.ok:
            return resp, {}
        c = resp.data["consultation"]
        view = {
            **pick(c, "code", "status", "status_label"),
            "event_type": c["event_type_label"],
            "mode": c["mode_label"],
            "appointment": pick(c["appointment"], "date_label", "time", "duration_minutes"),
            **pick(
                c,
                "event_date_label",
                "venue",
                "guest_count",
                "consultant",
                "onsite_fee",
                "package_name",
                "contract_value",
                "deposit_amount",
                "deposit_status_label",
                "reschedule_count",
                "cancel_reason",
            ),
            "requests": [
                pick(r, "code", "type_label", "status_label", "amount_label") for r in c["requests"]
            ],
            # Điều kiện đổi / huỷ tính theo policy.yaml tại thời điểm tra cứu (do API tính).
            "policy_notes": {
                action: pick(info, "allowed", "requires_approval", "reason")
                for action, info in c["allowed_actions"].items()
            },
        }
        return resp, drop_none(view)

    def check_stock(self, api, query):
        # API tìm từ khoá có dấu theo cả tên lẫn loài hoa chính, nhưng so chuỗi con có dấu: "hong"
        # (khách gõ không dấu) khớp nhầm "phong lan". Khi đó tool tự lọc theo nguyên từ đã bỏ dấu.
        params = {"sku": query.sku, "branch_id": query.branch_id}
        accented = bool(query.keyword) and fold(query.keyword) != query.keyword.lower()
        resp = api.get("/inventory", {**params, "q": query.keyword if accented else None})
        if not resp.ok:
            return resp, []
        items = resp.data["items"]
        if query.keyword and not (accented and items):
            if accented:  # lần gọi trên đã lọc theo q mà không ra: lấy lại toàn bộ để tự lọc
                resp = api.get("/inventory", params)
                if not resp.ok:
                    return resp, []
            word = re.compile(rf"\b{re.escape(fold(query.keyword))}\b")
            items = [i for i in resp.data["items"] if word.search(fold(i["name"]))]
        products: dict[str, dict] = {}
        for item in items:
            product = products.setdefault(
                item["sku"],
                {
                    **pick(item, "sku", "name", "unit", "price"),
                    "price_label": f"{vnd(item['price'])}/{item['unit']}",
                    "order_ahead_hours": item["lead_time_hours"],
                    "season_note": item["season_note"],
                    "stock": {},
                },
            )
            branch = MM_BRANCHES.get(item["branch_id"], item["branch_id"])
            product["stock"][branch] = pick(item, "status_label", "quantity")
        return resp, drop_none(list(products.values())[:MAX_STOCK_ITEMS])

    def shown_phone(self, data):
        record = data.get("order") or data.get("consultation") or {}
        return record.get("customer", {}).get("phone_masked")


# ==============================================================================================
# Iron Việt Fitness: đăng ký gói tập, lịch lớp nhóm / PT, số chỗ còn của lớp
# ==============================================================================================
GYM_MEMBERSHIP, GYM_BOOKING, GYM_MEMBER = r"MS[A-Z0-9]{4,}", r"BK[A-Z0-9]{3,}", r"MB\d{4}"
MEMBERSHIP_STATUS = {
    "active": "Đang hoạt động",
    "pending_payment": "Chờ thanh toán",
    "expired": "Đã hết hạn",
    "cancelled": "Đã huỷ",
}
BOOKING_STATUS = {"confirmed": "Đã xác nhận", "cancelled": "Đã huỷ"}

GymMembershipCode = Annotated[
    str,
    AfterValidator(
        code_checker(
            GYM_MEMBERSHIP,
            "Mã đăng ký gói tập",
            "MS + số, vd MS0001",
            {
                GYM_BOOKING: "Mã BK... là mã lịch tập lớp / PT: dùng get_booking.",
                GYM_MEMBER: "Mã MB... là mã hội viên, không thay được mã đăng ký gói (MS...). "
                "Hỏi khách mã đăng ký.",
            },
        )
    ),
]
GymBookingCode = Annotated[
    str,
    AfterValidator(
        code_checker(
            GYM_BOOKING,
            "Mã lịch tập",
            "BK + chữ/số, vd BKS001 hoặc BK0001",
            {
                GYM_MEMBERSHIP: "Mã MS... là mã đăng ký gói tập: dùng get_order.",
                GYM_MEMBER: "Mã MB... là mã hội viên, không phải mã lịch (BK...). Hỏi khách mã "
                "lịch tập.",
            },
        )
    ),
]


class IronVietOrderQuery(BaseModel):
    order_code: GymMembershipCode = Field(
        description="Mã đăng ký gói tập / thẻ hội viên khách cung cấp, dạng MS0001"
    )
    phone: Annotated[str, AfterValidator(normalize_phone)] = Field(
        description="SĐT hội viên đúng như khách cung cấp"
    )


class IronVietBookingQuery(BaseModel):
    booking_code: GymBookingCode = Field(
        description="Mã lịch tập lớp nhóm / buổi PT khách cung cấp, dạng BKS001 hoặc BK0001"
    )
    phone: Annotated[str, AfterValidator(normalize_phone)] = Field(
        description="SĐT hội viên đúng như khách cung cấp"
    )


class IronVietStockQuery(BaseModel):
    date: Day = Field(
        description="Ngày của buổi tập (YYYY-MM-DD); khách chưa nói ngày thì hỏi lại, không đoán"
    )
    activity_id: str | None = Field(
        None, description="Mã lớp nếu khách nói hoặc đã thấy trong kết quả trước, vd ZUMBA01"
    )
    keyword: str | None = Field(
        None, description="Tên lớp khách hỏi khi không có mã lớp, vd 'zumba', 'yoga', 'boxing'"
    )
    branch: Literal["quan-7", "quan-4"] | None = Field(
        None, description="Chi nhánh Quận 7 hoặc Quận 4; bỏ trống = cả hai"
    )


class IronVietLookup(LookupAdapter):
    workspace_id = "iron-viet-fitness"
    OrderQuery = IronVietOrderQuery
    BookingQuery = IronVietBookingQuery
    StockQuery = IronVietStockQuery
    descriptions = {
        "get_order": (
            "Tra cứu MỘT ĐĂNG KÝ GÓI TẬP / THẺ HỘI VIÊN (mã đăng ký dạng MS0001): tên gói, ngày "
            "bắt đầu và hết hạn, trạng thái, số tiền đã trả, tự gia hạn. Dùng khi hội viên hỏi "
            "kiểu 'gói tập của tôi khi nào hết hạn', 'đăng ký MS0012 kích hoạt chưa'. Bắt buộc có "
            "CẢ mã đăng ký VÀ số điện thoại hội viên: thiếu thứ nào thì hỏi khách thứ đó, không tự "
            "đoán. Mã hội viên (MB...) không thay được mã đăng ký. Không dùng cho lịch lớp / PT "
            "(mã BK...): dùng get_booking. Kết quả not_found nghĩa là chưa xác minh được: không "
            "nói gì về đăng ký."
        ),
        "get_booking": (
            "Tra cứu MỘT LỊCH TẬP lớp nhóm hoặc buổi PT đã đặt (mã dạng BKS001, BK0001): lớp / "
            "HLV, giờ bắt đầu, chi nhánh, trạng thái, phí, yêu cầu huỷ đang chờ duyệt. Bắt buộc có "
            "CẢ mã lịch VÀ số điện thoại hội viên: thiếu thứ nào thì hỏi khách thứ đó, không tự "
            "đoán. Chỉ đọc: muốn đổi hay huỷ thì dùng reschedule_booking / cancel_booking."
        ),
        "check_stock": (
            "Kiểm tra lớp tập nhóm trong MỘT NGÀY CÒN BAO NHIÊU CHỖ (kể cả lớp đã kín), theo mã "
            "hoặc tên lớp. Dùng khi khách hỏi kiểu 'lớp Zumba tối thứ Hai còn chỗ không', 'yoga "
            "sáng mai còn mấy chỗ'. Không cần SĐT. Muốn tìm các khung giờ còn trống để đặt lịch "
            "(lớp hoặc PT) thì dùng list_available_slots."
        ),
    }

    def get_order(self, api, query):
        resp = api.get(f"/orders/{query.order_code}", {"phone": query.phone})
        if not resp.ok:
            return resp, {}
        m = resp.data
        view = {
            **pick(m, "code", "member_id", "plan_id", "plan_name", "status"),
            "status_label": MEMBERSHIP_STATUS.get(m["status"], m["status"]),
            **pick(m, "start_date", "end_date"),
            "paid_label": vnd(m["paid_vnd"]),
            "auto_renew": bool(m["auto_renew"]),
        }
        return resp, drop_none(view)

    def get_booking(self, api, query):
        resp = api.get(f"/consultations/{query.booking_code}", {"phone": query.phone})
        if not resp.ok:
            return resp, {}
        b = resp.data
        view = {
            **pick(b, "code", "member_id", "activity_type", "activity_id", "activity_name"),
            **pick(b, "coach_name", "branch", "start_at"),
            "start_label": time_label(datetime.fromisoformat(b["start_at"])),
            "status": b["status"],
            "status_label": BOOKING_STATUS.get(b["status"], b["status"]),
            "fee_label": vnd(b["fee_vnd"]),
            "pending_cancel_request": b.get("pending_cancel_request"),
        }
        return resp, drop_none(view)

    def check_stock(self, api, query):
        resp = api.get(
            "/consultations/availability",
            {"date": query.date.isoformat(), "activity_type": "class", "branch": query.branch},
        )
        if not resp.ok:
            return resp, []
        slots = resp.data["slots"]
        if query.activity_id:
            slots = [s for s in slots if s["activity_id"] == query.activity_id.strip().upper()]
        elif query.keyword:
            slots = [s for s in slots if fold(query.keyword) in fold(s["name"])]
        classes = [
            {
                **pick(s, "activity_id", "name", "branch", "coach_name", "start_at"),
                "start_label": time_label(datetime.fromisoformat(s["start_at"])),
                **pick(s, "capacity", "remaining", "available", "reason"),
            }
            for s in slots
        ]
        return resp, drop_none(classes[:MAX_STOCK_ITEMS])
