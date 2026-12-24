# ruff: noqa: E402  (import đặt sau sys.path bootstrap phía dưới)
"""FastAPI app of one simulated business: the 10 standard endpoints + /_admin/* for tests and evals.

The standard endpoints use the request / response models from business_api.contract directly, so the mock always
returns exactly the format the platform's tools expect.
"""

from __future__ import annotations

import asyncio
import sys
from datetime import date
from pathlib import Path
from typing import Annotated

# Cho phép import utils (backend/src) khi chạy `python -m mock_apis` từ gốc repo.
_SRC = Path(__file__).resolve().parents[1] / "backend" / "src"
if _SRC.is_dir() and str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from fastapi import Body, FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from business_api.contract import (
    CONTRACT_VERSION,
    MAX_PRODUCT_ITEMS,
    Booking,
    BookingStatus,
    BusinessMeta,
    CancelBookingIn,
    Capability,
    CheckStockIn,
    CheckStockOut,
    CreateBookingIn,
    CreateOrderIn,
    CreateRequestIn,
    CustomerField,
    CustomerIn,
    ErrorCode,
    ErrorResponse,
    FieldType,
    Fulfillment,
    FulfillmentType,
    GetBookingIn,
    GetBookingOut,
    GetOrderIn,
    GetOrderOut,
    LineItem,
    ListAvailableSlotsIn,
    ListAvailableSlotsOut,
    ListProductsIn,
    ListProductsOut,
    Order,
    OrderStatus,
    PaymentStatus,
    Product,
    RequestStatus,
    RequestSummary,
    RequestType,
    RescheduleBookingIn,
    StockItem,
    StockLevel,
    StockStatus,
    TimelineEvent,
    WriteOutcome,
    WriteResult,
)
from mock_apis import rules
from mock_apis.rules import ContractError, mask, vnd, when
from mock_apis.store import BookingRecord, Customer, Fault, OrderRecord, RequestRecord, Store
from utils.text import fold, words  # noqa: E402  (đặt sau sys.path trên)

MISMATCH_MESSAGE = "Không tìm thấy thông tin khớp với mã và số điện thoại đã cung cấp."
REQUEST_TYPE_VI = {
    RequestType.REFUND: "hoàn tiền",
    RequestType.EXCHANGE: "đổi trả",
    RequestType.DISCOUNT: "mã giảm giá",
    RequestType.CANCELLATION: "huỷ lịch",
    RequestType.RESCHEDULE: "đổi lịch",
}
MAX_STOCK_ITEMS = 10


class Decision(BaseModel):
    decision: RequestStatus  # approved | rejected
    note: str | None = None


def _error(status: int, code: ErrorCode, message: str, details: dict | None = None):
    body = ErrorResponse(error={"code": code, "message": message, "details": details})
    return JSONResponse(status_code=status, content=body.model_dump(mode="json", exclude_none=True))


def _mismatch():
    raise ContractError(ErrorCode.NOT_FOUND_OR_MISMATCH, MISMATCH_MESSAGE)


def drop_capabilities(meta: BusinessMeta, groups: list[str]) -> BusinessMeta:
    """/meta without some groups, to show a business that does not implement them (`--without product,stock`)."""
    update: dict = {}
    for group in groups:
        cap = Capability(group)
        if cap == Capability.REQUEST:
            update["request_types"] = []
        else:  # order / booking / stock / product: trường cùng tên trong BusinessMeta
            update[cap.value] = None
    return meta.model_copy(update=update)


def create_app(
    workspace: str,
    store: Store | None = None,
    *,
    workspace_id_override: str | None = None,
) -> FastAPI:
    store = store or Store(workspace)
    served_meta = (
        store.meta.model_copy(update={"workspace_id": workspace_id_override}) if workspace_id_override else store.meta
    )
    app = FastAPI(title=f"Mock API: {served_meta.name}", version=CONTRACT_VERSION)
    app.state.store = store
    label = store.meta.booking.label if store.meta.booking else "lịch hẹn"
    location_names = {loc.id: loc.name for loc in store.meta.locations}

    # ------------------------------------------------------------ lỗi và sự cố giả lập
    @app.exception_handler(ContractError)
    async def contract_error(request: Request, exc: ContractError):
        return _error(exc.status, exc.code, exc.message, exc.details)

    @app.exception_handler(RequestValidationError)
    async def invalid_input(request: Request, exc: RequestValidationError):
        reasons = "; ".join(f"{'.'.join(str(p) for p in err['loc'][1:])}: {err['msg']}" for err in exc.errors())
        return _error(422, ErrorCode.INVALID_INPUT, f"Dữ liệu gửi lên không hợp lệ: {reasons}")

    @app.middleware("http")
    async def simulated_faults(request: Request, call_next):
        endpoint = request.url.path.strip("/")
        fault = store.faults.get(endpoint)
        if fault:
            fault.times -= 1
            if fault.times <= 0:
                store.faults.pop(endpoint)
            await asyncio.sleep(fault.delay_seconds)
            if fault.status:
                return _error(fault.status, ErrorCode.INTERNAL_ERROR, "Lỗi giả lập phía tiệm.")
        return await call_next(request)

    # ------------------------------------------------------------ chuyển bản ghi nội bộ ra chuẩn
    def public_customer(c: Customer) -> dict:
        return {"full_name": c.full_name, "phone_masked": mask(c.phone)}

    def public_booking(b: BookingRecord) -> Booking:
        pending = next(
            (r for r in store.all("requests") if r.ref_code == b.code and r.status == RequestStatus.PENDING_APPROVAL),
            None,
        )
        return Booking.model_validate(
            {
                **b.model_dump(exclude={"schedule_id", "extra", "reschedule_count"}),
                "customer": public_customer(b.customer),
                "reschedule": rules.reschedule_check(store, b),
                "cancel": rules.cancel_check(store, b),
                "pending_request": pending and RequestSummary.model_validate(pending.model_dump()),
            }
        )

    def new_request(kind: RequestType, ref_code: str, phone: str, *, needs_approval: bool, **extra) -> RequestRecord:
        """Create a request; return any existing pending request of the same type instead of duplicating."""
        for r in store.all("requests"):
            same = r.ref_code == ref_code and r.type == kind
            if same and r.status == RequestStatus.PENDING_APPROVAL:
                return r
        status = RequestStatus.PENDING_APPROVAL if needs_approval else RequestStatus.APPROVED
        record = RequestRecord(
            code=store.next_code(store.policy.request_code_prefix, "requests"),
            type=kind,
            status=status,
            status_label=store.policy.request_status_labels[status],
            ref_code=ref_code,
            phone=phone,
            created_at=store.now,
            **extra,
        )
        store.save("requests", record)
        return record

    def summary_of(r: RequestRecord) -> RequestSummary:
        return RequestSummary.model_validate(r.model_dump())

    def move(b: BookingRecord, slot_id: str) -> None:
        entry, slot = rules.find_slot(store, slot_id, exclude=b.code)
        rules.require_available(store, slot, exclude=b.code)
        b.schedule_id, b.start_at, b.end_at = entry.id, slot.start_at, slot.end_at
        b.location_id, b.resource_name = entry.location_id, entry.resource_name
        b.reschedule_count += 1
        store.save("bookings", b)

    def cancel(b: BookingRecord, fee: int) -> None:
        b.status = BookingStatus.CANCELLED
        b.status_label = store.policy.booking_status_labels[BookingStatus.CANCELLED]
        b.fee_vnd = fee
        store.save("bookings", b)

    def check_customer(customer: CustomerIn, *, for_booking: bool = True) -> Customer:
        required = (
            store.meta.booking.customer_fields if for_booking and store.meta.booking else [CustomerField.FULL_NAME]
        )
        for field in required:
            if not getattr(customer, field):
                raise ContractError(ErrorCode.INVALID_INPUT, f"Thiếu thông tin khách: {field}.")
        known = store.customer(customer.phone)
        if CustomerField.MEMBER_CODE in required:
            if not known or known.member_code != customer.member_code.strip().upper():
                raise ContractError(
                    ErrorCode.INVALID_INPUT,
                    "Không xác minh được hội viên với mã hội viên và SĐT đã cung cấp.",
                )
        name = customer.full_name or (known.full_name if known else None)
        return Customer(phone=customer.phone, full_name=name, member_code=customer.member_code)

    def check_extra(extra: dict) -> dict[str, str]:
        """Validate extra against meta.booking.extra_fields; returns a display table of label -> value."""
        fields = {f.name: f for f in store.meta.booking.extra_fields}
        unknown = set(extra) - set(fields)
        if unknown:
            raise ContractError(ErrorCode.INVALID_INPUT, f"Trường không có trong /meta: {unknown}.")
        details = {}
        for f in fields.values():
            value = extra.get(f.name)
            if value in (None, ""):
                if f.required:
                    raise ContractError(ErrorCode.INVALID_INPUT, f"Thiếu {f.label} ({f.name}).")
                continue
            try:
                if f.type == FieldType.CHOICE and value not in f.choices:
                    raise ValueError(f"chỉ nhận {f.choices}")
                if f.type == FieldType.DATE:
                    value = f"{date.fromisoformat(str(value)):%d/%m/%Y}"
                if f.type == FieldType.INTEGER:
                    value = int(value)
            except ValueError as exc:
                raise ContractError(ErrorCode.INVALID_INPUT, f"{f.label} sai: {exc}.") from exc
            details[f.label] = str(value)
        return details

    # ------------------------------------------------------------ endpoint chuẩn
    @app.get("/meta", response_model=BusinessMeta, response_model_exclude_none=True)
    def meta():
        return served_meta

    def get_order(body: GetOrderIn):
        order = store.order(body.order_code, body.phone) or _mismatch()
        public = {**order.model_dump(), "customer": public_customer(order.customer)}
        return GetOrderOut(order=Order.model_validate(public))

    if store.meta.order:
        app.post("/get_order", response_model=GetOrderOut, response_model_exclude_none=True)(get_order)

    def get_booking(body: GetBookingIn):
        booking = store.booking(body.booking_code, body.phone) or _mismatch()
        return GetBookingOut(booking=public_booking(booking))

    def list_available_slots(body: ListAvailableSlotsIn):
        if body.date < store.now.date():
            raise ContractError(
                ErrorCode.INVALID_INPUT,
                f"Ngày {body.date:%d/%m/%Y} đã qua, vui lòng chọn từ hôm nay ({store.now:%d/%m/%Y}) trở đi.",
            )
        slots = rules.slots_for_day(store, body.date, body.service_id, body.location_id, body.resource_id)
        return ListAvailableSlotsOut(date=body.date, slots=slots)

    if store.meta.booking:
        app.post("/get_booking", response_model=GetBookingOut, response_model_exclude_none=True)(get_booking)
        app.post(
            "/list_available_slots",
            response_model=ListAvailableSlotsOut,
            response_model_exclude_none=True,
        )(list_available_slots)

    def check_stock(body: CheckStockIn):
        if not (body.query or body.sku):
            raise ContractError(ErrorCode.INVALID_INPUT, "Cần query hoặc sku.")
        words = fold(body.query or "").split()
        found = []
        for p in store.all("products"):
            if body.sku and p.sku != body.sku.strip().upper():
                continue
            if words and not set(words) <= set(fold(f"{p.name} {p.search_terms}").split()):
                continue
            levels = [
                StockLevel(location_id=loc, status=_stock_status(store, qty), quantity=qty)
                for loc, qty in p.stock.items()
                if body.location_id in (None, loc)
            ]
            found.append(StockItem(**p.model_dump(exclude={"stock", "search_terms"}), stock=levels))
        return CheckStockOut(items=found[:MAX_STOCK_ITEMS], note=store.meta.stock.note)

    if store.meta.stock:  # tiệm không khai báo nhóm "stock" trong /meta thì không có endpoint này
        app.post("/check_stock", response_model=CheckStockOut, response_model_exclude_none=True)(check_stock)

    def list_products(body: ListProductsIn):
        """Catalog search: every query word must match (name, description, group); if no product has them all,
        rank by the number of matching words."""
        groups = {c.id: c.label for c in store.meta.product.categories}
        wanted = set(words(fold(body.query or "")))
        sku = body.sku.strip().upper() if body.sku else None
        scored = []
        for p in store.all("products"):
            if sku and p.sku != sku:
                continue
            if body.category and p.category != body.category:
                continue
            if body.min_price_vnd is not None and p.price_vnd < body.min_price_vnd:
                continue
            if body.max_price_vnd is not None and p.price_vnd > body.max_price_vnd:
                continue
            text = f"{p.name} {p.search_terms} {p.description or ''} {groups.get(p.category, '')}"
            scored.append((len(wanted & set(words(fold(text)))), p))
        if wanted:
            exact = [item for item in scored if item[0] == len(wanted)]
            scored = exact or [item for item in scored if item[0] > 0]
        if body.min_price_vnd is not None or body.max_price_vnd is not None:
            scored.sort(key=lambda item: (-item[0], -item[1].price_vnd))  # lọc theo giá: ưu tiên giá cao → thấp
        else:
            scored.sort(key=lambda item: -item[0])  # sort ổn định: cùng điểm thì giữ thứ tự trong danh mục
        items = [
            Product(
                sku=p.sku,
                name=p.name,
                category=p.category,
                price_vnd=p.price_vnd,
                unit=p.unit,
                description=p.description,
                available=sum(p.stock.values()) > 0,
            )
            for _, p in scored[:MAX_PRODUCT_ITEMS]
        ]
        return ListProductsOut(items=items, total=len(scored), note=store.meta.product.note)

    if store.meta.product:  # tương tự: không khai báo "product" thì không có danh mục sản phẩm
        app.post("/list_products", response_model=ListProductsOut, response_model_exclude_none=True)(list_products)

    def create_order(body: CreateOrderIn):
        with store.lock:
            customer = check_customer(body.customer, for_booking=False)
            if body.fulfillment == FulfillmentType.DELIVERY and not (body.delivery_address or "").strip():
                raise ContractError(ErrorCode.INVALID_INPUT, "Cần có địa chỉ giao hàng khi chọn giao tận nơi.")
            if body.scheduled_date is not None and body.scheduled_date < store.now.date():
                raise ContractError(ErrorCode.INVALID_INPUT, "Ngày giao / nhận không được ở quá khứ.")

            by_sku = {p.sku.upper(): p for p in store.all("products")}
            line_items: list[LineItem] = []
            parts_desc: list[str] = []
            warnings: list[str] = []
            total_vnd = 0
            max_lead_hours = 0

            for req_item in body.items:
                sku = req_item.sku.strip().upper()
                prod = by_sku.get(sku)
                if prod is None:
                    raise ContractError(ErrorCode.INVALID_INPUT, f"Không tìm thấy sản phẩm mã '{sku}'.")
                if body.location_id:
                    avail = prod.stock.get(body.location_id, 0)
                    if avail < req_item.quantity:
                        raise ContractError(
                            ErrorCode.NOT_ALLOWED,
                            f"Sản phẩm {prod.name} ({sku}) tại chi nhánh {body.location_id} chỉ còn {avail}.",
                        )
                else:
                    avail = sum(prod.stock.values())
                    if avail < req_item.quantity:
                        raise ContractError(
                            ErrorCode.NOT_ALLOWED,
                            f"Sản phẩm {prod.name} ({sku}) hiện chỉ còn tổng cộng {avail}.",
                        )
                line_amt = prod.price_vnd * req_item.quantity
                total_vnd += line_amt
                max_lead_hours = max(max_lead_hours, prod.lead_time_hours or 0)
                line_items.append(LineItem(name=prod.name, quantity=req_item.quantity, amount_vnd=line_amt))
                parts_desc.append(f"{req_item.quantity}x {prod.name} ({sku})")

            if max_lead_hours > 0:
                warnings.append(f"Sản phẩm cần đặt trước tối thiểu {max_lead_hours} giờ.")

            who = customer.full_name or "khách"
            if body.fulfillment == FulfillmentType.DELIVERY:
                fulfill_text = f"giao tận nơi ({body.delivery_address.strip()})"
            else:
                loc_label = location_names.get(body.location_id, body.location_id) if body.location_id else "chi nhánh"
                fulfill_text = f"nhận tại {loc_label}"
            when_parts = []
            if body.scheduled_date:
                when_parts.append(body.scheduled_date.strftime("%d/%m/%Y"))
            if body.window_label:
                when_parts.append(body.window_label.strip())
            when_text = f", thời gian {' '.join(when_parts)}" if when_parts else ""
            order_label = store.meta.order.label if store.meta.order else "đơn hàng"
            summary = (
                f"Đặt {order_label}: {', '.join(parts_desc)} — Tổng {vnd(total_vnd)}, "
                f"{fulfill_text}{when_text} cho {who} (SĐT {mask(customer.phone)}). "
                "Đơn tạo ở trạng thái chờ xác nhận & thanh toán trực tiếp với tiệm."
            )
            if body.dry_run:
                return WriteResult(outcome=WriteOutcome.PREVIEW, summary=summary, warnings=warnings)

            code_example = store.meta.order.code_example if store.meta.order else "ORD1001"
            prefix = "".join(ch for ch in code_example if ch.isalpha()).upper() or "ORD"
            record = OrderRecord(
                code=store.next_code(prefix, "orders"),
                status=OrderStatus.PENDING,
                status_label="Chờ xác nhận / thanh toán",
                customer=customer,
                items=line_items,
                total_vnd=total_vnd,
                paid_vnd=0,
                amount_due_vnd=total_vnd,
                payment_status=PaymentStatus.UNPAID,
                fulfillment=Fulfillment(
                    type=body.fulfillment,
                    scheduled_date=body.scheduled_date,
                    window_label=body.window_label,
                    address=body.delivery_address,
                    location_id=body.location_id,
                ),
                timeline=[
                    TimelineEvent(
                        at=store.now,
                        status=OrderStatus.PENDING,
                        note="Đơn được tạo qua trợ lý AI (chờ doanh nghiệp xác nhận & thanh toán)",
                    )
                ],
                note=body.note,
            )
            store.save("orders", record)
            # Giảm tồn kho tương ứng để dashboard quản lý kho cập nhật theo thời gian thực
            for req_item in body.items:
                prod = by_sku[req_item.sku.strip().upper()]
                if body.location_id and body.location_id in prod.stock:
                    prod.stock[body.location_id] = max(0, prod.stock[body.location_id] - req_item.quantity)
                else:
                    remaining = req_item.quantity
                    for loc_id in list(prod.stock):
                        take = min(prod.stock[loc_id], remaining)
                        prod.stock[loc_id] -= take
                        remaining -= take
                        if remaining <= 0:
                            break
                store.save("products", prod)
            return WriteResult(
                outcome=WriteOutcome.DONE,
                summary=(
                    f"Đã tạo {order_label} {record.code} ({', '.join(parts_desc)}, tổng {vnd(total_vnd)}, "
                    f"{fulfill_text}{when_text}). Trạng thái hiện tại: Chờ xác nhận / chưa thanh toán — "
                    "nhân viên sẽ liên hệ hướng dẫn thanh toán ạ."
                ),
                order=Order.model_validate({**record.model_dump(), "customer": public_customer(record.customer)}),
                warnings=warnings,
            )

    if store.meta.order:
        app.post("/create_order", response_model=WriteResult, response_model_exclude_none=True)(create_order)

    def create_booking(body: CreateBookingIn):
        with store.lock:
            entry, slot = rules.find_slot(store, body.slot_id)
            customer = check_customer(body.customer)
            details = check_extra(body.extra)
            if any(b.customer.phone == customer.phone for b in store.booked(entry, slot.start_at)):
                raise ContractError(ErrorCode.NOT_ALLOWED, "Khách đã có lịch ở khung giờ này.")
            rules.require_available(store, slot)
            place = slot.label.split(" (")[0]
            who = customer.full_name or "khách"
            extra_text = "".join(f"; {k.lower()}: {v}" for k, v in details.items())
            fee_text = f" Phí {vnd(entry.fee_vnd)}." if entry.fee_vnd else " Miễn phí."
            summary = f"Đặt {label}: {place} cho {who} (SĐT {mask(customer.phone)}){extra_text}."
            if body.dry_run:
                return WriteResult(outcome=WriteOutcome.PREVIEW, summary=summary + fee_text, fee_vnd=entry.fee_vnd)
            record = BookingRecord(
                code=store.next_code(store.policy.booking_code_prefix, "bookings"),
                status=BookingStatus.CONFIRMED,
                status_label=store.policy.booking_status_labels[BookingStatus.CONFIRMED],
                customer=customer,
                service_id=entry.service_id,
                service_label=slot.service_label,
                start_at=slot.start_at,
                end_at=slot.end_at,
                location_id=entry.location_id,
                resource_name=entry.resource_name,
                fee_vnd=entry.fee_vnd,
                details=details,
                schedule_id=entry.id,
                extra=body.extra,
            )
            store.save("bookings", record)
            return WriteResult(
                outcome=WriteOutcome.DONE,
                summary=f"Đã đặt lịch {record.code}: {place}.{fee_text}",
                booking=public_booking(record),
                fee_vnd=entry.fee_vnd,
            )

    def reschedule_booking(body: RescheduleBookingIn, response: Response):
        with store.lock:
            booking = store.booking(body.booking_code, body.phone) or _mismatch()
            check = rules.reschedule_check(store, booking)
            if not check.allowed:
                raise ContractError(ErrorCode.NOT_ALLOWED, check.reason)
            entry, slot = rules.find_slot(store, body.new_slot_id, exclude=booking.code)
            if entry.service_id != booking.service_id:
                raise ContractError(
                    ErrorCode.NOT_ALLOWED,
                    f"Chỉ đổi sang khung cùng loại dịch vụ ({booking.service_label}).",
                )
            rules.require_available(store, slot, exclude=booking.code)
            target = slot.label.split(" (")[0]
            summary = f"Đổi lịch {booking.code} từ {when(booking.start_at)} sang {target}."
            approval = check.reason if check.requires_approval else None
            if approval:
                summary += f" {approval}"
            if body.dry_run:
                return WriteResult(
                    outcome=WriteOutcome.PREVIEW,
                    summary=summary,
                    booking=public_booking(booking),
                    requires_approval=check.requires_approval,
                    approval_reason=approval,
                )
            if approval:
                request = new_request(
                    RequestType.RESCHEDULE,
                    booking.code,
                    booking.customer.phone,
                    needs_approval=True,
                    reason=body.reason,
                    change={"slot_id": body.new_slot_id},
                )
                response.status_code = 202
                return WriteResult(
                    outcome=WriteOutcome.PENDING_APPROVAL,
                    summary=(
                        f"Đã gửi yêu cầu đổi lịch {booking.code} ({request.code}), "
                        "lịch giữ nguyên cho tới khi nhân viên duyệt."
                    ),
                    request=summary_of(request),
                    requires_approval=True,
                    approval_reason=approval,
                )
            move(booking, body.new_slot_id)
            return WriteResult(
                outcome=WriteOutcome.DONE,
                summary=f"Đã đổi lịch {booking.code} sang {target}.",
                booking=public_booking(booking),
            )

    def cancel_booking(body: CancelBookingIn, response: Response):
        with store.lock:
            booking = store.booking(body.booking_code, body.phone) or _mismatch()
            check = rules.cancel_check(store, booking)
            if not check.allowed:
                raise ContractError(ErrorCode.NOT_ALLOWED, check.reason)
            summary = f"Huỷ {label} {booking.code} ({when(booking.start_at)}). {check.reason}"
            money = {"fee_vnd": check.fee_vnd, "refund_vnd": check.refund_vnd}
            approval = check.reason if check.requires_approval else None
            if body.dry_run:
                return WriteResult(
                    outcome=WriteOutcome.PREVIEW,
                    summary=summary,
                    requires_approval=check.requires_approval,
                    approval_reason=approval,
                    **money,
                )
            if approval:
                request = new_request(
                    RequestType.CANCELLATION,
                    booking.code,
                    booking.customer.phone,
                    needs_approval=True,
                    reason=body.reason,
                    amount_vnd=check.refund_vnd,
                    change=money,
                )
                response.status_code = 202
                return WriteResult(
                    outcome=WriteOutcome.PENDING_APPROVAL,
                    summary=(
                        f"Đã gửi yêu cầu huỷ {booking.code} ({request.code}), "
                        "lịch giữ nguyên cho tới khi nhân viên duyệt."
                    ),
                    request=summary_of(request),
                    requires_approval=True,
                    approval_reason=approval,
                    **money,
                )
            cancel(booking, check.fee_vnd)
            return WriteResult(
                outcome=WriteOutcome.DONE,
                summary=f"Đã huỷ {booking.code}.",
                booking=public_booking(booking),
                **money,
            )

    if store.meta.booking:
        app.post("/create_booking", response_model=WriteResult, response_model_exclude_none=True)(create_booking)
        app.post("/reschedule_booking", response_model=WriteResult, response_model_exclude_none=True)(
            reschedule_booking
        )
        app.post("/cancel_booking", response_model=WriteResult, response_model_exclude_none=True)(cancel_booking)

    @app.post("/create_request", response_model=WriteResult, response_model_exclude_none=True)
    def create_request(body: CreateRequestIn, response: Response):
        with store.lock:
            if body.type not in store.meta.request_types:
                raise ContractError(ErrorCode.INVALID_INPUT, f"Tiệm không nhận yêu cầu {body.type}.")
            ref = store.order(body.ref_code, body.phone) or store.booking(body.ref_code, body.phone)
            if ref is None:
                _mismatch()
            needs = rules.request_needs_approval(store, body.type, body.amount_vnd)
            amount = f" {vnd(body.amount_vnd)}" if body.amount_vnd else ""
            summary = f"Ghi nhận yêu cầu {REQUEST_TYPE_VI[body.type]}{amount} cho {ref.code}" + (
                ", cần nhân viên duyệt." if needs else ", được duyệt tự động theo chính sách."
            )
            if body.dry_run:
                return WriteResult(outcome=WriteOutcome.PREVIEW, summary=summary, requires_approval=needs)
            request = new_request(
                body.type,
                ref.code,
                body.phone,
                needs_approval=needs,
                reason=body.reason,
                amount_vnd=body.amount_vnd,
            )
            if needs:
                response.status_code = 202
            return WriteResult(
                outcome=WriteOutcome.PENDING_APPROVAL if needs else WriteOutcome.DONE,
                summary=f"Đã ghi nhận yêu cầu {request.code}: {summary}",
                request=summary_of(request),
                requires_approval=needs,
            )

    # ------------------------------------------------------------ admin: test, eval, nhân viên
    @app.post("/_admin/reset", tags=["admin"])
    def admin_reset():
        """Go back to exactly the data in data.json and clear simulated faults."""
        store.reset()
        return {"now": store.now}

    @app.post("/_admin/load", tags=["admin"])
    def admin_load(patch: Annotated[dict, Body()]):
        """Load a scenario: {"now": ..., "bookings": [...], ...}; records with the same code are replaced."""
        return {"loaded": store.load(patch), "now": store.now}

    @app.get("/_admin/state", tags=["admin"])
    def admin_state():
        return store.snapshot()

    @app.post("/_admin/faults", tags=["admin"])
    def admin_fault(fault: Fault):
        store.faults[fault.endpoint.strip("/")] = fault
        return {"faults": list(store.faults)}

    @app.delete("/_admin/faults", tags=["admin"])
    def admin_clear_faults():
        store.faults.clear()
        return {"faults": []}

    @app.post("/_admin/requests/{code}/decision", tags=["admin"])
    def admin_decide(code: str, body: Decision):
        """Staff approve / reject a request; approving a cancellation / reschedule carries it out immediately."""
        with store.lock:
            request = store.request(code)
            if request is None or request.status != RequestStatus.PENDING_APPROVAL:
                raise ContractError(ErrorCode.NOT_ALLOWED, f"Không có yêu cầu {code} đang chờ.")
            if body.decision == RequestStatus.APPROVED:
                booking = store.booking(request.ref_code)
                if request.type == RequestType.CANCELLATION:
                    cancel(booking, request.change.get("fee_vnd", 0))
                elif request.type == RequestType.RESCHEDULE:
                    move(booking, request.change["slot_id"])
            elif body.decision != RequestStatus.REJECTED:
                raise ContractError(ErrorCode.INVALID_INPUT, "decision chỉ nhận approved/rejected.")
            request.status = body.decision
            request.status_label = store.policy.request_status_labels[body.decision]
            store.save("requests", request)
            return summary_of(request)

    return app


def _stock_status(store: Store, quantity: int) -> StockStatus:
    if quantity <= 0:
        return StockStatus.OUT_OF_STOCK
    return StockStatus.LOW_STOCK if quantity <= store.policy.low_stock_at else StockStatus.IN_STOCK
