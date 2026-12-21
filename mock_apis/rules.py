"""Business rules of the simulated business. Every number is read from policy.json; nothing is business-specific.

slots_for_day      time slots on one day, from the weekly working schedule (schedule)
find_slot          parse a slot_id issued by this API: "<schedule id>@<YYYY-MM-DDTHH:MM>"
reschedule_check   whether it can be rescheduled, and whether approval is needed
cancel_check       cancellation fee, deposit refund, and whether approval is needed
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

from business_api.contract import (
    ERROR_HTTP_STATUS,
    BookingStatus,
    ErrorCode,
    PolicyCheck,
    RequestType,
    Slot,
)

from mock_apis.store import BookingRecord, LateChange, ScheduleEntry, Store

WEEKDAYS_VI = ["Thứ Hai", "Thứ Ba", "Thứ Tư", "Thứ Năm", "Thứ Sáu", "Thứ Bảy", "Chủ Nhật"]
MAX_ALTERNATIVES = 5
ALTERNATIVE_DAYS = 3  # gợi ý trong ngày khách chọn và 2 ngày sau


class ContractError(Exception):
    """Errors returned per the standard: {"error": {"code", "message", "details"}}."""

    def __init__(self, code: ErrorCode, message: str, details: dict | None = None) -> None:
        super().__init__(message)
        self.code, self.message, self.details = code, message, details
        self.status = ERROR_HTTP_STATUS[code]


def vnd(amount: int) -> str:
    return f"{amount:,}đ".replace(",", ".")


def mask(phone: str) -> str:
    return f"{phone[:4]} xxx {phone[-3:]}"


def when(dt: datetime) -> str:
    return f"{dt:%H:%M} {WEEKDAYS_VI[dt.weekday()]} {dt:%d/%m/%Y}"


def hours_until(store: Store, dt: datetime) -> float:
    return (dt - store.now).total_seconds() / 3600


# ---------------------------------------------------------------- khung giờ
def _slot(store: Store, entry: ScheduleEntry, start: datetime, exclude: str | None) -> Slot:
    rule = store.rule(entry.service_id)
    remaining = entry.capacity - len(store.booked(entry, start, exclude))
    hours = hours_until(store, start)
    reason = None
    if hours <= 0:
        reason = "Khung giờ này đã qua."
    elif hours < rule.min_hours_ahead:
        reason = f"Cần đặt trước tối thiểu {rule.min_hours_ahead:g} giờ."
    elif hours > rule.max_days_ahead * 24:
        reason = f"Chỉ nhận đặt trước tối đa {rule.max_days_ahead} ngày."
    elif remaining <= 0:
        reason = "Đã kín chỗ."
    place = store.location_name(entry.location_id)
    label = f"{entry.label} {when(start)}" + (f" tại {place}" if place else "")
    if reason:
        label += f" ({reason.rstrip('.').lower()})"
    elif entry.capacity > 1:
        label += f" (còn {remaining} chỗ)"
    return Slot(
        slot_id=f"{entry.id}@{start:%Y-%m-%dT%H:%M}",
        service_id=entry.service_id,
        service_label=_service_label(store, entry.service_id),
        start_at=start,
        end_at=start + timedelta(minutes=entry.duration_minutes),
        location_id=entry.location_id,
        resource_name=entry.resource_name,
        capacity=entry.capacity,
        remaining=max(remaining, 0),
        available=reason is None,
        reason=reason,
        label=label,
    )


def _service_label(store: Store, service_id: str) -> str:
    services = store.meta.booking.services if store.meta.booking else []
    return next((s.label for s in services if s.id == service_id), service_id)


def _start(store: Store, day: date, hhmm: str) -> datetime:
    return datetime.fromisoformat(f"{day.isoformat()}T{hhmm}").replace(tzinfo=store.now.tzinfo)


def slots_for_day(
    store: Store,
    day: date,
    service_id: str | None = None,
    location_id: str | None = None,
    resource_id: str | None = None,
    exclude: str | None = None,
) -> list[Slot]:
    slots = [
        _slot(store, entry, _start(store, day, hhmm), exclude)
        for entry in store.all("schedule")
        if day.weekday() in entry.weekdays
        and service_id in (None, entry.service_id)
        and location_id in (None, entry.location_id)
        and resource_id in (None, entry.resource_id)
        for hhmm in entry.times
    ]
    return sorted(slots, key=lambda s: (s.start_at, s.slot_id))


def find_slot(store: Store, slot_id: str, exclude: str | None = None) -> tuple[ScheduleEntry, Slot]:
    entry_id, _, start_text = slot_id.partition("@")
    entry = store.schedule_entry(entry_id)
    try:
        start = datetime.fromisoformat(start_text).replace(tzinfo=store.now.tzinfo)
    except ValueError:
        start = None
    if entry is None or start is None or start.weekday() not in entry.weekdays:
        raise ContractError(ErrorCode.INVALID_INPUT, f"Không có khung giờ {slot_id}.")
    if f"{start:%H:%M}" not in entry.times:
        raise ContractError(ErrorCode.INVALID_INPUT, f"Không có khung giờ {slot_id}.")
    return entry, _slot(store, entry, start, exclude)


def require_available(store: Store, slot: Slot, exclude: str | None = None) -> None:
    """Slot cannot be booked: 409 SLOT_UNAVAILABLE with up to 5 of the nearest free slots."""
    if slot.available:
        return
    nearby = [
        s
        for offset in range(ALTERNATIVE_DAYS)
        for s in slots_for_day(
            store,
            slot.start_at.date() + timedelta(days=offset),
            service_id=slot.service_id,
            exclude=exclude,
        )
        if s.available
    ]
    nearby.sort(key=lambda s: abs(s.start_at - slot.start_at))
    raise ContractError(
        ErrorCode.SLOT_UNAVAILABLE,
        f"{slot.label.split(' (')[0]}: {slot.reason.rstrip('.').lower()}.",
        {"alternatives": [s.model_dump(mode="json", exclude_none=True) for s in nearby[:MAX_ALTERNATIVES]]},
    )


# ---------------------------------------------------------------- đổi / huỷ
def reschedule_check(store: Store, booking: BookingRecord) -> PolicyCheck:
    rule = store.rule(booking.service_id)
    hours = hours_until(store, booking.start_at)
    if booking.status != BookingStatus.CONFIRMED:
        return PolicyCheck(allowed=False, reason="Chỉ đổi được lịch đang ở trạng thái đã xác nhận.")
    if hours <= 0:
        return PolicyCheck(allowed=False, reason="Lịch này đã diễn ra, không đổi được.")
    if rule.max_reschedules is not None and booking.reschedule_count >= rule.max_reschedules:
        return PolicyCheck(allowed=False, reason=f"Lịch này đã đổi tối đa {rule.max_reschedules} lần.")
    if hours >= rule.reschedule_min_hours:
        return PolicyCheck(allowed=True, reason=f"Còn {hours:.0f} giờ nên đổi được, miễn phí.")
    if rule.late_reschedule == LateChange.APPROVAL:
        return PolicyCheck(
            allowed=True,
            requires_approval=True,
            reason=(
                f"Còn {hours:.0f} giờ (dưới {rule.reschedule_min_hours:g} giờ) "
                "nên yêu cầu đổi lịch phải chờ nhân viên duyệt."
            ),
        )
    return PolicyCheck(
        allowed=False,
        reason=f"Cần đổi lịch trước ít nhất {rule.reschedule_min_hours:g} giờ (hiện còn {hours:.0f} giờ).",
    )


def cancel_check(store: Store, booking: BookingRecord) -> PolicyCheck:
    if booking.status != BookingStatus.CONFIRMED:
        return PolicyCheck(allowed=False, reason="Chỉ huỷ được lịch đang ở trạng thái đã xác nhận.")
    deposit = store.policy.deposit_refund
    if booking.deposit_vnd and deposit:  # lịch đã đặt cọc: hoàn cọc theo số ngày tới sự kiện
        event_day = date.fromisoformat(str(booking.extra[deposit.date_field]))
        days = (event_day - store.now.date()).days
        tier = next((t for t in deposit.tiers if days >= t.min_days), deposit.tiers[-1])
        refund = booking.deposit_vnd * tier.refund_percent // 100
        rule_note = f" ({deposit.rule_id})" if deposit.rule_id else ""
        return PolicyCheck(
            allowed=True,
            requires_approval=deposit.requires_approval,
            refund_vnd=refund,
            reason=f"Còn {days} ngày tới sự kiện nên hoàn {tier.refund_percent}% tiền cọc "
            f"{vnd(booking.deposit_vnd)} = {vnd(refund)}{rule_note}."
            + (" Yêu cầu huỷ phải chờ quản lý duyệt." if deposit.requires_approval else ""),
        )
    hours = hours_until(store, booking.start_at)
    if hours <= 0:
        return PolicyCheck(allowed=False, reason="Lịch này đã diễn ra, không huỷ được.")
    rule = store.rule(booking.service_id)
    if hours >= rule.cancel_free_hours:
        return PolicyCheck(allowed=True, reason=f"Còn {hours:.0f} giờ nên huỷ miễn phí.")
    fee = rule.late_cancel_fee_vnd or booking.fee_vnd * rule.late_cancel_fee_percent // 100
    return PolicyCheck(
        allowed=True,
        requires_approval=fee > 0 and rule.late_cancel_requires_approval,
        fee_vnd=fee,
        reason=f"Còn {hours:.1f} giờ (dưới {rule.cancel_free_hours:g} giờ) nên phí huỷ là {vnd(fee)}."
        + (" Yêu cầu huỷ phải chờ nhân viên duyệt." if fee else ""),
    )


def request_needs_approval(store: Store, kind: RequestType, amount: int | None) -> bool:
    rule = store.policy.request_rules.get(kind)
    if rule is None or rule.auto_approve_max_vnd is None:
        return True
    return (amount or 0) > rule.auto_approve_max_vnd
