"""Business API Contract v1: EVERY business implements this same set of endpoints.

The platform only stores each business's `workspace_url`. Agent tools are written ONCE and call
`{workspace_url}/<endpoint name>`: the endpoint name equals the tool name, the JSON body equals the tool parameters.
Translating internal data into this standard is the business's job.

    GET  /meta                  the business describes itself: labels, sample codes, services, custom fields
    POST /get_order             look up an order by code + phone
    POST /get_booking           look up a booking by code + phone
    POST /list_available_slots  time slots on a given day
    POST /check_stock           stock levels
    POST /list_products         product catalog with prices
    POST /create_booking        create a booking
    POST /reschedule_booking    reschedule a booking
    POST /cancel_booking        cancel a booking
    POST /create_request        record a refund / return / discount request

`/meta` is what lets the platform "understand" each business without custom code: labels and sample codes go
into the tool descriptions, `extra_fields` become extra parameters of create_booking, and if a business does not
declare `stock` (or `product`) the platform does not enable check_stock (or list_products).
Documentation for businesses: docs/business-api/README.md.

Writes have two layers: every write schema has an OPTIONAL `dry_run` (default `false`) used only to VALIDATE /
preview (nothing is written). BizCare uses it internally when preparing the confirmation question; the agent's
tools do NOT send `dry_run` when executing for real — the endpoint writes by default.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum
from typing import Annotated

from pydantic import BaseModel, Field

CONTRACT_VERSION = "1.0"
MAX_PRODUCT_ITEMS = 12  # list_products trả tối đa chừng này sản phẩm mỗi lần
Day = date  # trường tên "date" không được trùng tên với kiểu của nó


# ==============================================================================================
# Enum dùng chung: doanh nghiệp quy trạng thái nội bộ về các giá trị này, kèm *_label để hiển thị
# ==============================================================================================
class Endpoint(StrEnum):
    """Endpoint name = agent tool name."""

    META = "meta"
    GET_ORDER = "get_order"
    CREATE_ORDER = "create_order"
    GET_BOOKING = "get_booking"
    LIST_AVAILABLE_SLOTS = "list_available_slots"
    CHECK_STOCK = "check_stock"
    LIST_PRODUCTS = "list_products"
    CREATE_BOOKING = "create_booking"
    RESCHEDULE_BOOKING = "reschedule_booking"
    CANCEL_BOOKING = "cancel_booking"
    CREATE_REQUEST = "create_request"


class Capability(StrEnum):
    """Business operation group; the platform enables the tools of every group the business declares in /meta."""

    ORDER = "order"
    BOOKING = "booking"
    STOCK = "stock"
    PRODUCT = "product"
    REQUEST = "request"


class OrderStatus(StrEnum):
    PENDING = "pending"  # chờ xác nhận / chờ thanh toán
    CONFIRMED = "confirmed"  # đã xác nhận, chưa xử lý
    PROCESSING = "processing"  # đang chuẩn bị (cắm hoa, đóng gói...)
    DELIVERING = "delivering"  # đang giao
    COMPLETED = "completed"  # đã giao / đã nhận / đã dùng xong
    FAILED = "failed"  # giao không thành công
    ACTIVE = "active"  # gói / thẻ đang hiệu lực
    EXPIRED = "expired"  # gói / thẻ đã hết hạn
    CANCELLED = "cancelled"
    REFUNDED = "refunded"


class PaymentStatus(StrEnum):
    UNPAID = "unpaid"
    PARTIALLY_PAID = "partially_paid"
    PAID = "paid"
    REFUND_PENDING = "refund_pending"
    PARTIALLY_REFUNDED = "partially_refunded"
    REFUNDED = "refunded"


class FulfillmentType(StrEnum):
    DELIVERY = "delivery"  # giao tận nơi
    PICKUP = "pickup"  # khách tới lấy
    ON_SITE = "on_site"  # dùng dịch vụ tại cơ sở (gói tập, liệu trình...)


class BookingStatus(StrEnum):
    CONFIRMED = "confirmed"
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    NO_SHOW = "no_show"


class StockStatus(StrEnum):
    IN_STOCK = "in_stock"
    LOW_STOCK = "low_stock"
    OUT_OF_STOCK = "out_of_stock"


class RequestType(StrEnum):
    REFUND = "refund"
    EXCHANGE = "exchange"
    DISCOUNT = "discount"
    # Hai loại dưới do tiệm tự tạo khi huỷ / đổi lịch cần duyệt; create_request không nhận.
    CANCELLATION = "cancellation"
    RESCHEDULE = "reschedule"


class RequestStatus(StrEnum):
    PENDING_APPROVAL = "pending_approval"
    APPROVED = "approved"
    REJECTED = "rejected"
    COMPLETED = "completed"


class WriteOutcome(StrEnum):
    PREVIEW = "preview"  # dry_run=true: đã kiểm tra, CHƯA ghi gì
    DONE = "done"  # đã ghi
    PENDING_APPROVAL = "pending_approval"  # đã ghi nhận, chờ nhân viên duyệt (vd huỷ mất cọc)


class CustomerField(StrEnum):
    """Extra customer details (besides the phone number) needed to make a booking."""

    FULL_NAME = "full_name"
    MEMBER_CODE = "member_code"
    EMAIL = "email"


class FieldType(StrEnum):
    STRING = "string"
    INTEGER = "integer"
    DATE = "date"
    CHOICE = "choice"


class ErrorCode(StrEnum):
    INVALID_INPUT = "INVALID_INPUT"
    UNAUTHORIZED = "UNAUTHORIZED"
    NOT_FOUND_OR_MISMATCH = "NOT_FOUND_OR_MISMATCH"  # sai mã HOẶC sai SĐT: cùng một lỗi
    SLOT_UNAVAILABLE = "SLOT_UNAVAILABLE"  # khung đã kín: details.alternatives là khung gợi ý
    NOT_ALLOWED = "NOT_ALLOWED"  # chính sách không cho phép (quá hạn đổi, quá số lần...)
    INTERNAL_ERROR = "INTERNAL_ERROR"


ERROR_HTTP_STATUS: dict[ErrorCode, int] = {
    ErrorCode.INVALID_INPUT: 422,
    ErrorCode.UNAUTHORIZED: 401,
    ErrorCode.NOT_FOUND_OR_MISMATCH: 404,
    ErrorCode.SLOT_UNAVAILABLE: 409,
    ErrorCode.NOT_ALLOWED: 409,
    ErrorCode.INTERNAL_ERROR: 500,
}

Phone = Annotated[
    str,
    Field(
        pattern=r"^0\d{9}$",
        description="SĐT 10 số bắt đầu bằng 0 (platform đã chuẩn hoá trước khi gửi)",
        examples=["0912345678"],
    ),
]
Money = Annotated[int, Field(ge=0, description="Số tiền VND, số nguyên")]
MaskedPhone = Annotated[
    str,
    Field(
        description="SĐT người đặt đã che: 4 số đầu + ' xxx ' + 3 số cuối. Platform đối chiếu lại "
        "với SĐT khách đưa trước khi cho agent xem dữ liệu.",
        examples=["0912 xxx 678"],
    ),
]


# ==============================================================================================
# GET /meta: doanh nghiệp tự mô tả
# ==============================================================================================
class Location(BaseModel):
    id: str = Field(examples=["CN01"])
    name: str = Field(examples=["Chi nhánh Ninh Kiều"])
    address: str | None = None


class OrderCapability(BaseModel):
    label: str = Field(description="Tiệm gọi 'đơn' là gì với khách", examples=["đơn hoa"])
    code_example: str = Field(description="Một mã đơn mẫu đúng định dạng", examples=["MM10001"])
    code_hint: str | None = Field(None, description="Khách tìm mã ở đâu", examples=["trong tin nhắn xác nhận đơn"])


class BookingService(BaseModel):
    id: str = Field(description="Mã dịch vụ đặt lịch", examples=["studio"])
    label: str = Field(examples=["Tư vấn tại studio"])
    note: str | None = Field(None, description="Lưu ý: phí, giờ nhận, điều kiện...")


class ExtraField(BaseModel):
    """Business-specific booking fields; the platform adds them to the create_booking tool parameters."""

    name: str = Field(description="Khoá trong create_booking.extra", examples=["event_date"])
    label: str = Field(examples=["Ngày diễn ra sự kiện"])
    type: FieldType
    required: bool = False
    choices: list[str] | None = Field(None, description="Giá trị hợp lệ khi type=choice")
    description: str | None = Field(None, description="Giải thích cho agent cách hỏi / điền")


class BookingCapability(BaseModel):
    label: str = Field(description="Tiệm gọi 'lịch hẹn' là gì", examples=["lịch tư vấn hoa cưới"])
    code_example: str = Field(examples=["TV2001"])
    services: list[BookingService] = Field(min_length=1)
    customer_fields: list[CustomerField] = Field(
        default_factory=list,
        description="Ngoài SĐT, khi đặt lịch cần thêm thông tin khách nào",
    )
    extra_fields: list[ExtraField] = Field(default_factory=list)


class StockCapability(BaseModel):
    label: str = Field(description="Tiệm bán gì", examples=["hoa và quà tặng"])
    note: str | None = Field(None, description="Ý nghĩa của quantity, thời gian đặt trước...")


class ProductCategory(BaseModel):
    id: str = Field(description="Mã nhóm sản phẩm, dùng để lọc list_products", examples=["bo-hoa"])
    label: str = Field(examples=["Bó hoa"])


class ProductCapability(BaseModel):
    label: str = Field(description="Tiệm bán gì, theo cách nói với khách", examples=["hoa tươi, giỏ quà và kệ hoa"])
    note: str | None = Field(
        None, description="Lưu ý chung về giá: đã gồm VAT chưa, phí giao tính riêng, giá theo mùa..."
    )
    categories: list[ProductCategory] = Field(
        default_factory=list, description="Các nhóm sản phẩm; agent chỉ lọc theo các id này"
    )


class BusinessMeta(BaseModel):
    contract_version: str = CONTRACT_VERSION
    workspace_id: str = Field(examples=["demo-business"])
    name: str = Field(examples=["Demo Business"])
    industry: str = Field(examples=["Tiệm hoa"])
    timezone: str = "Asia/Ho_Chi_Minh"
    locations: list[Location] = Field(default_factory=list)
    max_failed_verifications: int = Field(
        3,
        ge=1,
        description="policy.yaml: sai mã / SĐT bao nhiêu lần trong một hội thoại thì khoá",
    )
    order: OrderCapability | None = Field(None, description="null = tiệm không có tra đơn")
    booking: BookingCapability | None = Field(None, description="null = tiệm không nhận đặt lịch")
    stock: StockCapability | None = Field(None, description="null = không có tra tồn kho")
    product: ProductCapability | None = Field(None, description="null = không có tra danh mục & giá sản phẩm")
    request_types: list[RequestType] = Field(
        default_factory=list, description="Loại yêu cầu tiệm nhận qua create_request"
    )


# ==============================================================================================
# Dữ liệu trả về
# ==============================================================================================
class CustomerOut(BaseModel):
    full_name: str | None = None
    phone_masked: MaskedPhone


class RequestSummary(BaseModel):
    code: str = Field(examples=["YC10001"])
    type: RequestType
    status: RequestStatus
    status_label: str | None = None
    amount_vnd: Money | None = None


class LineItem(BaseModel):
    name: str
    quantity: int = Field(ge=1)
    amount_vnd: int = Field(
        description="Số tiền dòng, VND (số nguyên). Dòng phí (giao hàng, hỏa tốc) và dòng "
        "giảm giá cũng nằm ở đây: phí dương, giảm giá âm, để tổng các dòng bằng đúng total_vnd."
    )


class Fulfillment(BaseModel):
    type: FulfillmentType
    scheduled_date: date | None = None
    window_label: str | None = Field(None, examples=["10:00–12:00"])
    address: str | None = None
    location_id: str | None = None
    completed_at: datetime | None = None


class Period(BaseModel):
    """Validity period of a package / card (subscription-type orders)."""

    start_date: date
    end_date: date


class TimelineEvent(BaseModel):
    at: datetime
    status: OrderStatus | None = None
    note: str | None = None


class Order(BaseModel):
    code: str = Field(examples=["MM10001"])
    status: OrderStatus
    status_label: str = Field(examples=["Đang giao"])
    customer: CustomerOut
    items: list[LineItem] = Field(default_factory=list)
    total_vnd: Money
    paid_vnd: Money = 0
    refunded_vnd: Money = 0
    amount_due_vnd: Money = 0
    payment_status: PaymentStatus | None = None
    payment_method_label: str | None = None
    fulfillment: Fulfillment | None = None
    period: Period | None = None
    timeline: list[TimelineEvent] = Field(default_factory=list)
    requests: list[RequestSummary] = Field(default_factory=list)
    note: str | None = None


class PolicyCheck(BaseModel):
    """Reschedule / cancel conditions computed from policy.yaml AT THE TIME of the lookup."""

    allowed: bool
    requires_approval: bool = False
    fee_vnd: Money = 0
    refund_vnd: Money | None = None
    reason: str = Field(description="Giải thích ngắn cho khách, kèm mã luật nếu có")


class Booking(BaseModel):
    code: str = Field(examples=["TV2001"])
    status: BookingStatus
    status_label: str
    customer: CustomerOut
    service_id: str
    service_label: str
    start_at: datetime
    end_at: datetime | None = None
    location_id: str | None = None
    resource_name: str | None = Field(None, description="HLV / tư vấn viên / kỹ thuật viên")
    fee_vnd: Money = 0
    deposit_vnd: Money = 0
    details: dict[str, str] = Field(
        default_factory=dict,
        description="Thông tin riêng của tiệm để hiển thị, nhãn -> giá trị",
        examples=[{"Ngày sự kiện": "28/10/2026", "Gói": "Gói Mộc"}],
    )
    reschedule: PolicyCheck | None = None
    cancel: PolicyCheck | None = None
    pending_request: RequestSummary | None = None


class Slot(BaseModel):
    slot_id: str = Field(
        description="Mã khung do tiệm đặt; platform truyền lại NGUYÊN VĂN khi đặt / đổi lịch",
        examples=["studio@2026-10-21T09:00"],
    )
    service_id: str
    service_label: str
    start_at: datetime
    end_at: datetime | None = None
    location_id: str | None = None
    resource_name: str | None = None
    capacity: int | None = None
    remaining: int | None = None
    available: bool
    reason: str | None = Field(None, description="Lý do không đặt được, khi available=false")
    label: str = Field(description="Mô tả ngắn để đọc cho khách")


class StockLevel(BaseModel):
    location_id: str
    status: StockStatus
    quantity: int | None = Field(None, ge=0)


class StockItem(BaseModel):
    sku: str
    name: str
    unit: str | None = None
    price_vnd: Money
    lead_time_hours: int = Field(0, ge=0, description="Cần đặt trước bao nhiêu giờ")
    note: str | None = None
    stock: list[StockLevel]


class Product(BaseModel):
    """One catalog entry: what it is and what it costs (stock per branch is check_stock's job)."""

    sku: str = Field(examples=["BH01"])
    name: str = Field(examples=["Bó Nắng Sớm"])
    category: str | None = Field(None, description="id nhóm trong meta.product.categories")
    price_vnd: Money
    unit: str | None = Field(None, examples=["bó"])
    description: str | None = Field(None, description="Thành phần, kích cỡ, dịp dùng, lưu ý theo mùa...")
    available: bool | None = Field(
        None, description="Còn bán / còn hàng ở ít nhất một chi nhánh; null = tiệm không báo"
    )


# ==============================================================================================
# Request / response của từng endpoint (request = tham số tool; dry_run tuỳ chọn chỉ để preview)
# ==============================================================================================
class GetOrderIn(BaseModel):
    order_code: str
    phone: Phone


class GetOrderOut(BaseModel):
    order: Order


class GetBookingIn(BaseModel):
    booking_code: str
    phone: Phone


class GetBookingOut(BaseModel):
    booking: Booking


class ListAvailableSlotsIn(BaseModel):
    date: Day
    service_id: str | None = Field(None, description="Lọc theo dịch vụ trong /meta")
    location_id: str | None = None
    resource_id: str | None = Field(None, description="Lọc theo HLV / tư vấn viên")


class ListAvailableSlotsOut(BaseModel):
    date: Day
    slots: list[Slot] = Field(description="Gồm cả khung đã kín (available=false, kèm reason)")


class CheckStockIn(BaseModel):
    query: str | None = Field(
        None,
        description="Từ khoá tên sản phẩm; tiệm so khớp không phân biệt dấu và hoa thường",
    )
    sku: str | None = None
    location_id: str | None = None


class CheckStockOut(BaseModel):
    items: list[StockItem]
    note: str | None = None


class ListProductsIn(BaseModel):
    """Every field is optional: an empty body lists the catalog (the first items, see ListProductsOut.total)."""

    query: str | None = Field(
        None,
        description="Từ khoá tên / thành phần sản phẩm; tiệm so khớp không phân biệt dấu và hoa thường",
    )
    category: str | None = Field(None, description="id nhóm trong meta.product.categories")
    sku: str | None = None
    min_price_vnd: Money | None = None
    max_price_vnd: Money | None = None


class ListProductsOut(BaseModel):
    items: list[Product] = Field(description=f"Tối đa {MAX_PRODUCT_ITEMS} sản phẩm khớp nhất")
    total: int = Field(ge=0, description="Tổng số sản phẩm khớp, có thể nhiều hơn số trong items")
    note: str | None = None


class CustomerIn(BaseModel):
    phone: Phone
    full_name: str | None = None
    member_code: str | None = None
    email: str | None = None


class OrderItemIn(BaseModel):
    sku: str = Field(description="Mã sản phẩm lấy từ list_products hoặc check_stock")
    quantity: int = Field(1, ge=1, le=100, description="Số lượng đặt")


class CreateOrderIn(BaseModel):
    items: list[OrderItemIn] = Field(min_length=1, description="Danh sách sản phẩm và số lượng cần đặt")
    customer: CustomerIn
    fulfillment: FulfillmentType = Field(
        FulfillmentType.PICKUP,
        description="delivery (giao tận nơi) hoặc pickup (khách tới nhận tại chi nhánh)",
    )
    location_id: str | None = Field(None, description="Mã chi nhánh nhận hàng / xuất hàng")
    delivery_address: str | None = Field(None, description="Địa chỉ giao hàng (bắt buộc khi fulfillment=delivery)")
    scheduled_date: Day | None = Field(None, description="Ngày nhận / giao mong muốn (YYYY-MM-DD)")
    window_label: str | None = Field(None, description="Khung giờ nhận / giao mong muốn, vd '09:00' hoặc '09:00–11:00'")
    note: str | None = None
    dry_run: bool = Field(
        False,
        description="Tuỳ chọn, chỉ để xem trước (preview): kiểm tra sản phẩm, tồn kho, tính tổng tiền "
        "nhưng không ghi đơn. Mặc định false = tạo đơn thật ở trạng thái chờ thanh toán (pending / unpaid).",
    )


class CreateBookingIn(BaseModel):
    slot_id: str = Field(description="Lấy từ list_available_slots")
    customer: CustomerIn
    extra: dict[str, str | int] = Field(default_factory=dict, description="Các trường trong meta.booking.extra_fields")
    note: str | None = None
    dry_run: bool = Field(
        False,
        description="Tuỳ chọn, chỉ để xem trước (preview): kiểm tra đủ mọi điều kiện nhưng không "
        "ghi gì. Mặc định false = ghi thật; BizCare không gửi trường này khi chạy tool thật.",
    )


class RescheduleBookingIn(BaseModel):
    booking_code: str
    phone: Phone
    new_slot_id: str = Field(description="Lấy từ list_available_slots")
    reason: str | None = None
    dry_run: bool = False


class CancelBookingIn(BaseModel):
    booking_code: str
    phone: Phone
    reason: str | None = None
    dry_run: bool = False


class CreateRequestIn(BaseModel):
    type: RequestType
    ref_code: str = Field(description="Mã đơn hoặc mã lịch liên quan")
    phone: Phone
    reason: str
    amount_vnd: Money | None = Field(None, description="Số tiền khách yêu cầu (hoàn tiền)")
    evidence_urls: list[str] = Field(default_factory=list, description="Ảnh / video bằng chứng")
    dry_run: bool = False


class WriteResult(BaseModel):
    """Common result of every write endpoint."""

    outcome: WriteOutcome
    summary: str = Field(
        description="Câu tóm tắt do tiệm viết. Với preview, agent đọc nguyên câu này để hỏi khách "
        "xác nhận, nên phải nêu đủ giờ, phí, mức hoàn, việc cần duyệt."
    )
    order: Order | None = None
    booking: Booking | None = None
    request: RequestSummary | None = None
    fee_vnd: Money = 0
    refund_vnd: Money | None = None
    requires_approval: bool = False
    approval_reason: str | None = None
    warnings: list[str] = Field(default_factory=list)


class ApiErrorBody(BaseModel):
    code: ErrorCode
    message: str = Field(description="Câu giải thích bằng tiếng Việt")
    details: dict | None = Field(
        None,
        description="SLOT_UNAVAILABLE: {'alternatives': [Slot, ...]} tối đa 5 khung gợi ý",
    )


class ErrorResponse(BaseModel):
    error: ApiErrorBody


# ==============================================================================================
# Bảng endpoint: platform, file OpenAPI và bộ test tuân chuẩn đều đọc từ đây
# ==============================================================================================
@dataclass(frozen=True)
class EndpointSpec:
    request: type[BaseModel]
    response: type[BaseModel]
    capability: Capability
    summary: str
    write: bool = False  # endpoint ghi: mặc định ghi thật; dry_run=true chỉ để xem trước
    identity: bool = False  # cần mã + SĐT khớp; sai thì 404 NOT_FOUND_OR_MISMATCH


ENDPOINTS: dict[Endpoint, EndpointSpec] = {
    Endpoint.GET_ORDER: EndpointSpec(
        GetOrderIn,
        GetOrderOut,
        Capability.ORDER,
        "Tra đơn theo mã đơn + SĐT",
        identity=True,
    ),
    Endpoint.CREATE_ORDER: EndpointSpec(
        CreateOrderIn,
        WriteResult,
        Capability.ORDER,
        "Đặt đơn hàng mới (trạng thái chờ xác nhận / thanh toán)",
        write=True,
    ),
    Endpoint.GET_BOOKING: EndpointSpec(
        GetBookingIn,
        GetBookingOut,
        Capability.BOOKING,
        "Tra lịch theo mã + SĐT",
        identity=True,
    ),
    Endpoint.LIST_AVAILABLE_SLOTS: EndpointSpec(
        ListAvailableSlotsIn,
        ListAvailableSlotsOut,
        Capability.BOOKING,
        "Khung giờ trong một ngày",
    ),
    Endpoint.CHECK_STOCK: EndpointSpec(
        CheckStockIn,
        CheckStockOut,
        Capability.STOCK,
        "Tồn kho theo từ khoá / mã sản phẩm",
    ),
    Endpoint.LIST_PRODUCTS: EndpointSpec(
        ListProductsIn,
        ListProductsOut,
        Capability.PRODUCT,
        "Danh mục và giá sản phẩm theo từ khoá / nhóm / khoảng giá",
    ),
    Endpoint.CREATE_BOOKING: EndpointSpec(CreateBookingIn, WriteResult, Capability.BOOKING, "Đặt lịch", write=True),
    Endpoint.RESCHEDULE_BOOKING: EndpointSpec(
        RescheduleBookingIn,
        WriteResult,
        Capability.BOOKING,
        "Đổi lịch sang khung khác",
        write=True,
        identity=True,
    ),
    Endpoint.CANCEL_BOOKING: EndpointSpec(
        CancelBookingIn,
        WriteResult,
        Capability.BOOKING,
        "Huỷ lịch",
        write=True,
        identity=True,
    ),
    Endpoint.CREATE_REQUEST: EndpointSpec(
        CreateRequestIn,
        WriteResult,
        Capability.REQUEST,
        "Ghi nhận yêu cầu hoàn tiền / đổi trả / mã giảm giá",
        write=True,
        identity=True,
    ),
}
