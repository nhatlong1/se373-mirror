"""Tool parameter schemas for the LLM, built from the API standard + each business's /meta.

No schema is written for a specific business. What differs between businesses comes from /meta:
    - labels and sample codes -> descriptions of the order_code / booking_code fields
    - services, locations     -> enums for service_id, location_id (the LLM can only pick real values)
    - customer_fields         -> create_booking also asks for full name / member code / email
    - extra_fields            -> business-specific fields in create_booking.extra (enum, date, number...)
    - product.categories      -> enum for list_products.category
The parameters the LLM fills equal the body of the endpoint of the same name; real writes carry no dry_run (the
platform itself uses dry_run=true internally when previewing for the customer).
"""

from __future__ import annotations

import operator
from datetime import date
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, BaseModel, Field, create_model, model_validator

from business_api.contract import (
    BusinessMeta,
    CustomerField,
    Endpoint,
    ExtraField,
    FieldType,
    Location,
    ProductCategory,
)
from schemas.ticket import (
    CATEGORY_HINTS,
    CATEGORY_TIE_BREAK,
    PRIORITY_HINTS,
    Category,
    Priority,
    TicketStatus,
)
from tools.ticket_rules import SUMMARY_MAX_CHARS
from utils.text import normalize_code, normalize_phone

PhoneArg = Annotated[str, AfterValidator(normalize_phone)]
CodeArg = Annotated[str, AfterValidator(normalize_code)]
FIELD_TYPES = {FieldType.STRING: str, FieldType.INTEGER: int, FieldType.DATE: date}
CUSTOMER_FIELD_LABELS = {
    CustomerField.FULL_NAME: "Họ tên người đặt",
    CustomerField.MEMBER_CODE: "Mã hội viên (khách đọc trên thẻ / ứng dụng)",
    CustomerField.EMAIL: "Email người đặt",
}


def choice(values: list[str]) -> Any:
    """Enum built from data: Literal['studio', 'online', 'onsite']."""
    return operator.getitem(Literal, tuple(values))


def _phone(whose: str) -> tuple[Any, Any]:
    return (PhoneArg, Field(description=f"SĐT {whose} đúng như khách cung cấp"))


def _location_field(locations: list[Location]) -> tuple[Any, Any]:
    if not locations:
        return (str | None, Field(None, description="Mã chi nhánh"))
    names = "; ".join(f"{loc.id}: {loc.name}" for loc in locations)
    return (
        choice([loc.id for loc in locations]) | None,
        Field(None, description=f"Chi nhánh ({names}); chỉ điền khi khách nói rõ, bỏ trống = tất cả"),
    )


def _extra_field(field: ExtraField) -> tuple[Any, Any]:
    kind = choice(field.choices or []) if field.type == FieldType.CHOICE else FIELD_TYPES[field.type]
    note = f"{field.label}. {field.description}" if field.description else field.label
    if field.required:
        return (kind, Field(description=note))
    return (kind | None, Field(None, description=note))


class _NeedQueryOrSku(BaseModel):
    query: str | None = None
    sku: str | None = None

    @model_validator(mode="after")
    def _need_one(self):
        if not (self.query or self.sku):
            raise ValueError("Cần query (tên sản phẩm) hoặc sku. Hỏi khách muốn tìm gì.")
        return self


class _NeedAddressWhenDelivery(BaseModel):
    fulfillment: Literal["delivery", "pickup"] = "pickup"
    delivery_address: str | None = None

    @model_validator(mode="after")
    def _check_delivery(self):
        if self.fulfillment == "delivery" and not (self.delivery_address or "").strip():
            raise ValueError("Khi giao tận nơi (delivery) cần có delivery_address. Hỏi khách địa chỉ giao hàng.")
        return self


class OrderItemArgs(BaseModel):
    sku: CodeArg = Field(description="Mã sản phẩm (SKU) lấy từ list_products hoặc check_stock")
    quantity: int = Field(1, ge=1, le=100, description="Số lượng đặt")


class OrderCustomerArgs(BaseModel):
    phone: PhoneArg = Field(description="SĐT người đặt đúng như khách cung cấp")
    full_name: str = Field(min_length=1, description="Họ tên người đặt")


def _category_field(categories: list[ProductCategory]) -> tuple[Any, Any]:
    if not categories:
        return (str | None, Field(None, description="Nhóm sản phẩm"))
    names = "; ".join(f"{c.id}: {c.label}" for c in categories)
    return (
        choice([c.id for c in categories]) | None,
        Field(None, description=f"Nhóm sản phẩm ({names}); chỉ điền khi khách hỏi đúng một nhóm"),
    )


def _price_field(edge: str) -> tuple[Any, Any]:
    return (
        int | None,
        Field(None, ge=0, description=f"Giá {edge} (VND, số nguyên) khi khách nêu khoảng giá, vd 'dưới 500k': 500000"),
    )


def build_arg_models(meta: BusinessMeta) -> dict[Endpoint, type[BaseModel]]:
    """Parameter schemas for every tool the business supports; groups not declared in /meta get none."""
    models: dict[Endpoint, type[BaseModel]] = {}

    if meta.order:
        order_code = (
            CodeArg,
            Field(description=f"Mã {meta.order.label} khách cung cấp, dạng {meta.order.code_example}"),
        )
        models[Endpoint.GET_ORDER] = create_model(
            "GetOrderArgs",
            order_code=order_code,
            phone=_phone("người ĐẶT (không phải SĐT người nhận)"),
        )
        models[Endpoint.CREATE_ORDER] = create_model(
            "CreateOrderArgs",
            __base__=_NeedAddressWhenDelivery,
            items=(list[OrderItemArgs], Field(min_length=1, description="Danh sách sản phẩm (sku + quantity)")),
            customer=(OrderCustomerArgs, Field(description="Thông tin người đặt (SĐT 10 số + họ tên)")),
            fulfillment=(
                Literal["delivery", "pickup"],
                Field(
                    "pickup",
                    description="delivery (giao tận nơi, cần delivery_address) hoặc pickup (nhận tại chi nhánh)",
                ),
            ),
            location_id=_location_field(meta.locations),
            delivery_address=(
                str | None,
                Field(
                    None,
                    description=(
                        "Địa chỉ giao hàng nguyên văn đúng như khách cung cấp (bắt buộc khi fulfillment='delivery'); "
                        "TUYỆT ĐỐI KHÔNG tự thêm hay suy đoán phường, quận, thành phố từ kiến thức bên ngoài"
                    ),
                ),
            ),
            scheduled_date=(
                date | None,
                Field(None, description="Ngày nhận / giao mong muốn (YYYY-MM-DD), không chọn ngày quá khứ"),
            ),
            window_label=(
                str | None,
                Field(None, description="Giờ hoặc khung giờ nhận / giao, vd '09:00' hoặc '09:00–11:00'"),
            ),
            note=(str | None, Field(None, description="Ghi chú đơn hàng nếu khách nêu (lời chúc, thiệp...)")),
        )

    if meta.booking:
        b = meta.booking
        booking_code = (
            CodeArg,
            Field(description=f"Mã {b.label} khách cung cấp, dạng {b.code_example}"),
        )
        reason = (str | None, Field(None, description="Lý do (nếu khách nói)"))
        services = "; ".join(f"{s.id}: {s.label}" + (f" ({s.note})" if s.note else "") for s in b.services)
        models[Endpoint.GET_BOOKING] = create_model(
            "GetBookingArgs", booking_code=booking_code, phone=_phone("người đặt")
        )
        service_id_field: tuple[Any, Any] = (
            choice([s.id for s in b.services]) | None,
            Field(None, description=f"Loại dịch vụ ({services}); bỏ trống = tất cả"),
        )
        models[Endpoint.LIST_AVAILABLE_SLOTS] = create_model(
            "ListAvailableSlotsArgs",
            date=(
                date,
                Field(description="Ngày cần xem (YYYY-MM-DD); khách chưa nói ngày thì hỏi lại"),
            ),
            service_id=service_id_field,
            location_id=_location_field(meta.locations),
            resource_id=(
                str | None,
                Field(None, description="Mã HLV / tư vấn viên nếu khách nói, vd PT002"),
            ),
        )
        customer_fields: dict[str, Any] = {
            "phone": _phone("người đặt"),
            **{str(f): (str, Field(description=CUSTOMER_FIELD_LABELS[f])) for f in b.customer_fields},
        }
        customer = create_model("CustomerArgs", **customer_fields)
        create_fields: dict[str, Any] = {
            "slot_id": (
                str,
                Field(description="slot_id lấy từ kết quả list_available_slots"),
            ),
            "customer": (customer, Field(description="Thông tin người đặt")),
        }
        if b.extra_fields:
            extra_fields: dict[str, Any] = {f.name: _extra_field(f) for f in b.extra_fields}
            extra = create_model("ExtraArgs", **extra_fields)
            create_fields["extra"] = (
                extra,
                Field(description=f"Thông tin riêng khi đặt {b.label}"),
            )
        create_fields["note"] = (
            str | None,
            Field(None, description="Ghi chú thêm của khách"),
        )
        models[Endpoint.CREATE_BOOKING] = create_model("CreateBookingArgs", **create_fields)
        models[Endpoint.RESCHEDULE_BOOKING] = create_model(
            "RescheduleBookingArgs",
            booking_code=booking_code,
            phone=_phone("người đặt"),
            new_slot_id=(
                str,
                Field(description="slot_id mới lấy từ list_available_slots"),
            ),
            reason=reason,
        )
        models[Endpoint.CANCEL_BOOKING] = create_model(
            "CancelBookingArgs",
            booking_code=booking_code,
            phone=_phone("người đặt"),
            reason=reason,
        )

    if meta.stock:
        models[Endpoint.CHECK_STOCK] = create_model(
            "CheckStockArgs",
            __base__=_NeedQueryOrSku,
            query=(
                str | None,
                Field(
                    None,
                    description=(
                        "Tên sản phẩm / loại hàng khách hỏi, vd 'tulip', 'hồng'; không kèm mã "
                        "sản phẩm, vì mọi từ phải khớp tên sản phẩm"
                    ),
                ),
            ),
            sku=(
                str | None,
                Field(None, description="Mã sản phẩm nếu khách nói; có mã thì để trống query"),
            ),
            location_id=_location_field(meta.locations),
        )

    if meta.product:
        models[Endpoint.LIST_PRODUCTS] = create_model(
            "ListProductsArgs",
            query=(
                str | None,
                Field(
                    None,
                    description=(
                        "Từ khoá tên / loại / thành phần sản phẩm khách hỏi, vd 'hồng đỏ', 'whey'; không kèm chữ "
                        "'giá', 'mẫu'; bỏ trống khi khách chỉ hỏi chung"
                    ),
                ),
            ),
            category=_category_field(meta.product.categories),
            sku=(
                str | None,
                Field(None, description="Mã sản phẩm nếu khách nói; có mã thì để trống query"),
            ),
            min_price_vnd=_price_field("thấp nhất"),
            max_price_vnd=_price_field("cao nhất"),
        )
    return models


# ---------------------------------------------------------------------------------- UC-04 tickets
# The four ticket tools are the same for every business (tickets belong to BizCare), so their
# argument models are static. Agent-facing texts are in English; the agent still answers in Vietnamese.
TicketIdArg = CodeArg  # "tk 123456" -> "TK123456"
TICKET_PHONE = Field(description="Customer phone exactly as the customer gave it (the ticket's customer key)")
TICKET_ID = Field(description="Ticket id given by the customer, like TK123456")


def _options(hints: dict) -> str:
    return "; ".join(f"{value}: {hint}" for value, hint in hints.items())


class CreateTicketArgs(BaseModel):
    phone: PhoneArg = TICKET_PHONE
    category: Category = Field(description=f"Kind of problem. {_options(CATEGORY_HINTS)}. {CATEGORY_TIE_BREAK}")
    priority: Priority = Field(description=f"Urgency. {_options(PRIORITY_HINTS)}")
    priority_reason: str = Field(description="One sentence: why this priority")
    summary: str = Field(
        description=(
            f"Summary for staff, AT MOST {SUMMARY_MAX_CHARS} characters, complete enough that staff can act "
            "without rereading the chat: what the problem is, the order / booking code if any, what the "
            "customer wants. No phone number."
        )
    )
    details: str = Field(
        description="Details the customer gave: when, which product / service, what happened, what they tried"
    )
    related_order_or_booking: CodeArg | None = Field(
        None,
        description="Related order / booking code if the customer gave one; otherwise leave empty",
    )
    customer_name: str | None = Field(
        None,
        description="Customer's full name if mentioned in chat (for staff contact); otherwise leave empty",
    )
    customer_email: str | None = Field(
        None,
        description="Customer's email if mentioned in chat (for staff contact); otherwise leave empty",
    )


class GetTicketArgs(BaseModel):
    ticket_id: TicketIdArg = TICKET_ID
    phone: PhoneArg = TICKET_PHONE


class ListTicketsArgs(BaseModel):
    phone: PhoneArg = TICKET_PHONE
    status: TicketStatus | None = Field(None, description="Only tickets in this status; empty = all")
    related_order_or_booking: CodeArg | None = Field(
        None, description="Only tickets linked to this order / booking code"
    )


class UpdateTicketArgs(BaseModel):
    ticket_id: TicketIdArg = TICKET_ID
    phone: PhoneArg = TICKET_PHONE
    note: str | None = Field(None, description="What the customer just added, written briefly for staff")
    status: TicketStatus | None = Field(
        None,
        description=(
            "Only in_progress, and only when the ticket is waiting_customer and the customer sent what was asked"
        ),
    )
    customer_name: str | None = Field(
        None,
        description="Customer's full name if the customer just provided or corrected it",
    )
    customer_email: str | None = Field(
        None,
        description="Customer's email address if the customer just provided or corrected it",
    )


TICKET_ARG_MODELS: dict[str, type[BaseModel]] = {
    "create_ticket": CreateTicketArgs,
    "get_ticket": GetTicketArgs,
    "list_tickets": ListTicketsArgs,
    "update_ticket": UpdateTicketArgs,
}
