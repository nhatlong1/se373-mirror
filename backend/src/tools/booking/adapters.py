"""Adapter cho từng doanh nghiệp: dịch tham số chung của tool sang API giả lập của tiệm đó.

Ba tool ghi dùng chung tên (create_booking, reschedule_booking, cancel_booking) cho mọi workspace,
nhưng "lịch hẹn" của mỗi tiệm khác nhau nên mỗi adapter có schema tham số riêng:
- moc-mien-florist: lịch tư vấn hoa cưới / sự kiện  -> /consultations của API Mộc Miên
- iron-viet-fitness: lịch lớp nhóm / buổi PT        -> /consultations của API Iron Việt
Mô tả (description) của từng trường là thứ LLM đọc để biết phải điền gì, nên viết rõ ràng.
"""

from __future__ import annotations

import re
from abc import ABC, abstractmethod
from datetime import date, datetime, timedelta
from typing import Annotated, Any, ClassVar, Literal

from pydantic import AfterValidator, BaseModel, Field, model_validator

from tools.api_client import ApiResponse, BusinessApiClient
from tools.booking.confirmation import mask_phones

WEEKDAYS_VI = ["Thứ Hai", "Thứ Ba", "Thứ Tư", "Thứ Năm", "Thứ Sáu", "Thứ Bảy", "Chủ Nhật"]
ALTERNATIVE_DAYS = 3  # gợi ý giờ trống trong ngày khách chọn và 2 ngày kế tiếp
Day = date  # tên khác của kiểu date, vì trường tên "date" không được trùng tên với kiểu của nó


def normalize_phone(raw: str) -> str:
    """'0912 345 678', '+84912345678' -> '0912345678'; sai định dạng thì báo lỗi cho LLM."""
    digits = re.sub(r"\D", "", raw)
    if digits.startswith("84") and len(digits) == 11:
        digits = "0" + digits[2:]
    if not re.fullmatch(r"0\d{9}", digits):
        raise ValueError("Số điện thoại phải gồm 10 số và bắt đầu bằng 0.")
    return digits


def _code(raw: str) -> str:
    return raw.strip().upper()


Phone = Annotated[str, AfterValidator(normalize_phone), Field(description="SĐT người đặt (10 số)")]
BookingCode = Annotated[str, AfterValidator(_code)]


def vnd(amount: int | float | None) -> str:
    return f"{int(amount or 0):,}đ".replace(",", ".")


def day_label(d: date) -> str:
    return f"{WEEKDAYS_VI[d.weekday()]} {d:%d/%m/%Y}"


def time_label(dt: datetime) -> str:
    return f"{dt:%H:%M} {day_label(dt.date())}"


class BookingAdapter(ABC):
    workspace_id: ClassVar[str]
    booking_label: ClassVar[str]  # tên gọi "lịch hẹn" của tiệm, dùng trong mô tả tool
    slot_unavailable_codes: ClassVar[frozenset[str]]
    SlotQuery: ClassVar[type[BaseModel]]
    CreateArgs: ClassVar[type[BaseModel]]
    RescheduleArgs: ClassVar[type[BaseModel]]
    CancelArgs: ClassVar[type[BaseModel]]

    @abstractmethod
    def list_slots(
        self, api: BusinessApiClient, query: BaseModel
    ) -> tuple[ApiResponse, list[dict]]:
        """Gọi API xem giờ trống; trả về (phản hồi gốc, danh sách khung CÒN TRỐNG đã kèm label)."""

    @abstractmethod
    def create(self, api: BusinessApiClient, args: BaseModel, *, dry_run: bool) -> ApiResponse: ...

    @abstractmethod
    def reschedule(
        self, api: BusinessApiClient, args: BaseModel, *, dry_run: bool
    ) -> ApiResponse: ...

    @abstractmethod
    def cancel(self, api: BusinessApiClient, args: BaseModel, *, dry_run: bool) -> ApiResponse: ...

    @abstractmethod
    def describe(self, tool_name: str, args: BaseModel, preview: Any) -> str:
        """Câu tóm tắt để hỏi khách xác nhận; số liệu lấy từ kết quả xem trước (dry_run) của API."""

    @abstractmethod
    def alternative_queries(
        self, api: BusinessApiClient, tool_name: str, args: BaseModel
    ) -> list[BaseModel]:
        """Các truy vấn list_available_slots để tìm giờ khác khi khung khách chọn đã kín."""

    @abstractmethod
    def requested_start(self, tool_name: str, args: BaseModel) -> datetime:
        """Giờ khách muốn, để xếp các khung gợi ý theo độ gần với giờ đó."""

    @staticmethod
    def is_pending_approval(resp: ApiResponse) -> bool:
        return resp.status_code == 202 or (
            isinstance(resp.data, dict) and resp.data.get("result") == "pending_approval"
        )


# ==============================================================================================
# Mộc Miên Florist: lịch tư vấn hoa cưới / sự kiện
# ==============================================================================================
ConsultTime = Literal["09:00", "10:30", "14:00", "15:30"]
ConsultMode = Literal["studio", "online", "onsite"]
EVENT_LABELS = {
    "wedding": "tiệc cưới",
    "opening": "khai trương",
    "conference": "hội nghị",
    "party": "tiệc",
}
MODE_LABELS = {"studio": "tại studio", "online": "online qua Zalo", "onsite": "khảo sát tận nơi"}


class MocMienSlotQuery(BaseModel):
    date: Day = Field(description="Ngày muốn xem lịch tư vấn (YYYY-MM-DD). Studio nghỉ Thứ Hai.")
    mode: ConsultMode = Field(
        "studio",
        description="studio: tư vấn tại studio; online: gọi video Zalo; "
        "onsite: khảo sát tận nơi (chỉ 09:00 và 14:00, phí 300.000đ)",
    )


class MocMienCreateArgs(BaseModel):
    full_name: str = Field(min_length=2, description="Họ tên người đặt lịch")
    phone: Phone
    event_type: Literal["wedding", "opening", "conference", "party"] = Field(
        description="wedding: tiệc cưới; opening: khai trương; conference: hội nghị; party: tiệc"
    )
    appointment_date: date = Field(description="Ngày hẹn tư vấn (YYYY-MM-DD)")
    appointment_time: ConsultTime = Field(description="Giờ hẹn tư vấn")
    event_date: date = Field(description="Ngày diễn ra sự kiện (YYYY-MM-DD)")
    mode: ConsultMode = Field("studio", description="Hình thức tư vấn")
    venue: str | None = Field(None, description="Địa chỉ tổ chức, bắt buộc khi mode=onsite")
    zone_id: str | None = Field(None, description="Khu vực Z1-Z3, bắt buộc khi mode=onsite")
    guest_count: int | None = Field(None, ge=1, description="Số khách dự kiến")
    note: str | None = Field(None, description="Ghi chú thêm của khách")


class MocMienRescheduleArgs(BaseModel):
    booking_code: BookingCode = Field(description="Mã lịch tư vấn, vd TV2003")
    phone: Phone
    new_date: date = Field(description="Ngày hẹn mới (YYYY-MM-DD)")
    new_time: ConsultTime = Field(description="Giờ hẹn mới")
    reason: str | None = Field(None, description="Lý do đổi lịch (nếu khách nói)")


class MocMienCancelArgs(BaseModel):
    booking_code: BookingCode = Field(description="Mã lịch tư vấn, vd TV2002")
    phone: Phone
    reason: str | None = Field(None, description="Lý do huỷ (nếu khách nói)")


class MocMienAdapter(BookingAdapter):
    workspace_id = "moc-mien-florist"
    booking_label = "lịch tư vấn hoa cưới / sự kiện"
    slot_unavailable_codes = frozenset({"CONSULT_SLOT_UNAVAILABLE"})
    SlotQuery = MocMienSlotQuery
    CreateArgs = MocMienCreateArgs
    RescheduleArgs = MocMienRescheduleArgs
    CancelArgs = MocMienCancelArgs

    def list_slots(self, api, query):
        resp = api.get(
            "/consultations/availability",
            {"date": query.date.isoformat(), "mode": query.mode},
        )
        if not resp.ok:
            return resp, []
        free = [
            {
                "date": query.date.isoformat(),
                "time": s["time"],
                "mode": query.mode,
                "start_at": f"{query.date.isoformat()}T{s['time']}:00",
                "label": f"{s['time']} {day_label(query.date)} ({MODE_LABELS[query.mode]})",
            }
            for s in resp.data["slots"]
            if s["available"]
        ]
        return resp, free

    def create(self, api, args, *, dry_run):
        body = {
            "customer": {"full_name": args.full_name, "phone": args.phone},
            **args.model_dump(mode="json", exclude={"full_name", "phone"}, exclude_none=True),
            "dry_run": dry_run,
        }
        return api.post("/consultations", body, idempotent=dry_run)

    def reschedule(self, api, args, *, dry_run):
        body = args.model_dump(mode="json", exclude={"booking_code"}, exclude_none=True)
        return api.post(
            f"/consultations/{args.booking_code}/reschedule",
            {**body, "dry_run": dry_run},
            idempotent=dry_run,
        )

    def cancel(self, api, args, *, dry_run):
        body = args.model_dump(mode="json", exclude={"booking_code"}, exclude_none=True)
        return api.post(
            f"/consultations/{args.booking_code}/cancel",
            {**body, "dry_run": dry_run},
            idempotent=dry_run,
        )

    def describe(self, tool_name, args, preview):
        if tool_name == "create_booking":
            text = (
                f"Đặt lịch tư vấn {EVENT_LABELS[args.event_type]} {MODE_LABELS[args.mode]} "
                f"lúc {args.appointment_time} {day_label(args.appointment_date)} "
                f"cho {args.full_name} (SĐT {mask_phones(args.phone)}); "
                f"ngày sự kiện {day_label(args.event_date)}."
            )
            if preview.get("onsite_fee"):
                text += (
                    f" Phí khảo sát tận nơi {vnd(preview['onsite_fee'])}, trừ vào hợp đồng nếu ký."
                )
            for warning in preview.get("warnings", []):
                text += f" Lưu ý: {warning}"
            return text
        if tool_name == "reschedule_booking":
            check = preview["policy_check"]
            new_slot = f"{args.new_time} {day_label(args.new_date)}"
            text = f"Đổi lịch tư vấn {args.booking_code} sang {new_slot}."
            if check["requires_approval"]:
                text += f" {check['reason']} Vì vậy yêu cầu đổi lịch sẽ phải chờ quản lý duyệt."
            return text
        p = preview["preview"]
        text = f"Huỷ lịch tư vấn {args.booking_code}. {p['reason']}"
        if p.get("requires_approval"):
            text += " Yêu cầu huỷ sẽ được gửi quản lý duyệt, chưa huỷ ngay."
        return text

    def alternative_queries(self, api, tool_name, args):
        if tool_name == "create_booking":
            start, mode = args.appointment_date, args.mode
        else:
            start, mode = args.new_date, "studio"
            found = api.get(f"/consultations/{args.booking_code}", {"phone": args.phone})
            if found.ok:
                mode = found.data["consultation"]["mode"]
        return [
            MocMienSlotQuery(date=start + timedelta(days=i), mode=mode)
            for i in range(ALTERNATIVE_DAYS)
        ]

    def requested_start(self, tool_name, args):
        if tool_name == "create_booking":
            return datetime.fromisoformat(f"{args.appointment_date}T{args.appointment_time}")
        return datetime.fromisoformat(f"{args.new_date}T{args.new_time}")


# ==============================================================================================
# Iron Việt Fitness: lịch lớp nhóm / buổi PT
# ==============================================================================================
Branch = Literal["quan-7", "quan-4"]


class IronVietSlotQuery(BaseModel):
    date: Day = Field(description="Ngày muốn xem lịch tập (YYYY-MM-DD)")
    activity_type: Literal["class", "pt"] = Field(
        "class", description="class: lớp tập nhóm; pt: buổi tập 1 kèm 1 với huấn luyện viên"
    )
    branch: Branch | None = Field(None, description="Chi nhánh; bỏ trống để xem cả hai")
    coach_id: str | None = Field(None, description="Mã HLV (vd PT002), chỉ dùng khi xem lịch PT")


class IronVietCreateArgs(BaseModel):
    member_id: BookingCode = Field(description="Mã hội viên, vd MB0005")
    phone: Phone
    activity_type: Literal["class", "pt"] = Field(description="class: lớp nhóm; pt: buổi PT")
    start_at: datetime = Field(
        description="Giờ bắt đầu, lấy đúng start_at từ list_available_slots, vd 2026-10-26T19:30:00"
    )
    activity_id: BookingCode | None = Field(
        None, description="Mã lớp (vd ZUMBA01), bắt buộc khi activity_type=class"
    )
    coach_id: BookingCode | None = Field(
        None, description="Mã HLV (vd PT002), bắt buộc khi activity_type=pt"
    )

    @model_validator(mode="after")
    def _need_class_or_coach(self):
        if self.activity_type == "class" and not self.activity_id:
            raise ValueError("Đặt lớp nhóm cần activity_id (mã lớp).")
        if self.activity_type == "pt" and not self.coach_id:
            raise ValueError("Đặt PT cần coach_id (mã HLV).")
        return self


class IronVietRescheduleArgs(BaseModel):
    booking_code: BookingCode = Field(description="Mã lịch tập, vd BKS001")
    phone: Phone
    new_start_at: datetime = Field(
        description="Giờ bắt đầu mới, lấy đúng start_at từ list_available_slots"
    )
    new_activity_id: BookingCode | None = Field(
        None, description="Mã lớp mới nếu khách đổi sang lớp khác; bỏ trống = giữ lớp cũ"
    )
    new_coach_id: BookingCode | None = Field(
        None, description="Mã HLV mới nếu khách đổi HLV cho buổi PT; bỏ trống = giữ HLV cũ"
    )
    reason: str | None = Field(None, description="Lý do đổi lịch (nếu khách nói)")


class IronVietCancelArgs(BaseModel):
    booking_code: BookingCode = Field(description="Mã lịch tập, vd BKS002")
    phone: Phone
    reason: str | None = Field(None, description="Lý do huỷ (nếu khách nói)")


class IronVietAdapter(BookingAdapter):
    workspace_id = "iron-viet-fitness"
    booking_label = "lịch tập lớp nhóm / buổi PT"
    slot_unavailable_codes = frozenset({"SLOT_FULL"})
    SlotQuery = IronVietSlotQuery
    CreateArgs = IronVietCreateArgs
    RescheduleArgs = IronVietRescheduleArgs
    CancelArgs = IronVietCancelArgs

    def list_slots(self, api, query):
        resp = api.get("/consultations/availability", query.model_dump(mode="json"))
        if not resp.ok:
            return resp, []
        free = []
        for s in resp.data["slots"]:
            if not s["available"]:
                continue
            start = datetime.fromisoformat(s["start_at"])
            if s["activity_type"] == "class":
                label = (
                    f"{s['activity_id']} {s['name']} lúc {time_label(start)} tại {s['branch']} "
                    f"(HLV {s['coach_name']}, còn {s['remaining']} chỗ)"
                )
            else:
                label = f"PT với HLV {s['coach_name']} ({s['coach_id']}) lúc {time_label(start)}"
            free.append({**s, "label": label})
        return resp, free

    def create(self, api, args, *, dry_run):
        body = {**args.model_dump(mode="json", exclude_none=True), "dry_run": dry_run}
        return api.post("/consultations", body, idempotent=dry_run)

    def reschedule(self, api, args, *, dry_run):
        body = args.model_dump(mode="json", exclude={"booking_code"}, exclude_none=True)
        return api.post(
            f"/consultations/{args.booking_code}/reschedule",
            {**body, "dry_run": dry_run},
            idempotent=dry_run,
        )

    def cancel(self, api, args, *, dry_run):
        body = args.model_dump(mode="json", exclude={"booking_code"}, exclude_none=True)
        return api.post(
            f"/consultations/{args.booking_code}/cancel",
            {**body, "dry_run": dry_run},
            idempotent=dry_run,
        )

    def describe(self, tool_name, args, preview):
        if tool_name == "create_booking":
            b = preview["booking"]
            what = (
                f"lớp {b['activity_id']}"
                if b["activity_type"] == "class"
                else f"buổi PT với HLV {b['coach_id']}"
            )
            text = (
                f"Đặt {what} lúc {time_label(datetime.fromisoformat(b['start_at']))} tại "
                f"{b['branch']} cho hội viên {b['member_id']}."
            )
            if b.get("fee_vnd"):
                text += f" Phí buổi PT {vnd(b['fee_vnd'])}."
            return text
        if tool_name == "reschedule_booking":
            cur, new, check = preview["current"], preview["new"], preview["policy_check"]
            return (
                f"Đổi lịch {cur['code']} ({cur['activity_name']} lúc "
                f"{time_label(datetime.fromisoformat(cur['start_at']))}) sang {new['activity_id']} "
                f"lúc {time_label(datetime.fromisoformat(new['start_at']))} tại {new['branch']}. "
                f"Đây là lần đổi lịch thứ {check['reschedules_used_this_month'] + 1}/"
                f"{check['max_per_month']} trong tháng."
            )
        p = preview["preview"]
        text = f"Huỷ lịch {args.booking_code}. {p['reason']}"
        if p.get("requires_approval"):
            text += (
                " Yêu cầu huỷ sẽ được gửi quản lý duyệt, lịch vẫn giữ cho tới khi có quyết định."
            )
        return text

    def alternative_queries(self, api, tool_name, args):
        if tool_name == "create_booking":
            start, kind = args.start_at.date(), args.activity_type
            coach, class_id = args.coach_id, args.activity_id
        else:
            found = api.get(f"/consultations/{args.booking_code}", {"phone": args.phone})
            kind = found.data["activity_type"] if found.ok else "class"
            start = args.new_start_at.date()
            coach = args.new_coach_id or (found.data.get("coach_id") if found.ok else None)
            class_id = args.new_activity_id or (found.data.get("activity_id") if found.ok else None)
        branch = None
        if kind == "class" and class_id:
            cls = api.get(f"/products/{class_id}")  # lấy chi nhánh của lớp để gợi ý cùng chi nhánh
            branch = cls.data.get("branch") if cls.ok else None
        return [
            IronVietSlotQuery(
                date=start + timedelta(days=i),
                activity_type=kind,
                branch=branch,
                coach_id=coach if kind == "pt" else None,
            )
            for i in range(ALTERNATIVE_DAYS)
        ]

    def requested_start(self, tool_name, args):
        return args.start_at if tool_name == "create_booking" else args.new_start_at
