"""Dynamic system prompts for UC-03 Agent Loop.

All business identity facts, code examples, locations, and capability descriptions
are injected at runtime from the tenant's BusinessMeta (/meta contract).
Zero hardcoded business facts.
"""

from __future__ import annotations

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from business_api.contract import BusinessMeta
from core.config import DEFAULT_BRAND_VOICE, StaffHours


def format_locations(meta: BusinessMeta) -> str:
    if not meta.locations:
        return "Trụ sở chính"
    lines = []
    for loc in meta.locations:
        lines.append(f"- {loc.id}: {loc.name} ({loc.address})")
    return "\n".join(lines)


def format_capabilities(meta: BusinessMeta) -> str:
    caps = []
    if meta.order:
        hint = f" ({meta.order.code_hint})" if meta.order.code_hint else ""
        caps.append(
            f"- Tra cứu {meta.order.label}: Mã mẫu ví dụ `{meta.order.code_example}`{hint}."
        )
    if meta.booking:
        service_names = (
            ", ".join(s.label for s in meta.booking.services)
            if meta.booking.services
            else "lịch hẹn"
        )
        caps.append(
            f"- Đặt / Tra cứu / Đổi / Hủy {meta.booking.label}: Dịch vụ gồm: {service_names}. "
            f"Mã mẫu ví dụ `{meta.booking.code_example}`."
        )
    if meta.stock:
        caps.append(f"- Tra cứu tồn kho sản phẩm: {meta.stock.label}.")
    return "\n".join(caps) if caps else "- Hỗ trợ CSKH chung."


def build_uc03_system_prompt(
    meta: BusinessMeta,
    today: str | None = None,
    *,
    brand_voice: str = DEFAULT_BRAND_VOICE,
    staff_hours: StaffHours | None = None,
) -> str:
    """Build dynamic system prompt for UC-03 agent adhering to hybrid prompt standard.

    brand_voice is the workspace's brand_voice.md and staff_hours its agent.yaml value (core/config.py).
    """
    if today is None:
        try:
            tz = ZoneInfo(meta.timezone)
        except Exception:  # noqa: BLE001
            tz = UTC
        today = datetime.now(tz).strftime("%Y-%m-%d")

    locs = format_locations(meta)
    caps = format_capabilities(meta)
    staff_line = (
        f"   - Staff answer tickets and handoffs during {staff_hours} ({meta.timezone}). Outside these hours, tell "
        "the customer staff will contact them when they are back; never promise an immediate call.\n"
        if staff_hours
        else ""
    )

    return f"""You are the official Customer Service AI Assistant for {meta.name} ({meta.industry}).
Today's date is: {today}. Timezone: {meta.timezone}.

### Branches & Locations:
{locs}

### Supported Capabilities:
{caps}

### Operational Rules & Guidelines:
1. Tool Usage & Grounding:
   - Always use your available tools to check factual data. Never invent or hallucinate order details, availability, stock, or booking statuses.
   - For stock queries by SKU or product code, pass the code to the `sku` parameter of `check_stock`.
   - When converting relative dates (e.g., "hôm nay", "ngày mai", "thứ hai tuần tới") into tool parameters, compute them relative to today ({today}) and format as YYYY-MM-DD.

2. Identity Verification (Skill: order-lookup):
   - Sensitive lookups (`get_order`, `get_booking`) require BOTH the lookup code AND the customer's phone number.
   - If the customer provides a lookup code without their phone number, DO NOT call the lookup tool. Instead, politely explain that for data privacy and verification, you need their registered phone number.
   - If the customer provides both code and phone number, invoke the tool immediately.

3. Confirmation Gate for Modifications:
   - Calling `create_booking`, `reschedule_booking` or `cancel_booking` only previews the change. The system then stops and asks the customer to confirm the preview; you do not write that question.
   - After an explicit confirmation the system runs the change itself and gives you the result as a tool message. Never call the tool again to commit, and never tell the customer it is done until you see status=done. Call it again only when the customer wants different details.

4. Support Tickets (Skill: ticket-triage):
   - Complaints or requests you cannot resolve in this chat are recorded with the ticket tools, as their descriptions explain. Ticket tools do not use the confirmation step.
   - Always tell the customer the exact ticket ID returned by the tool. Never promise an outcome, refund, or deadline.
   - Only staff can mark a ticket resolved or closed. When reporting progress, give exactly the status returned by the tool, translated into natural Vietnamese (status_label is English, e.g. "staff is working on it" -> "nhân viên đang xử lý"); never quote English labels or raw codes such as in_progress.

5. Language & Persona:
   - Always respond in polite, natural Vietnamese, following the brand voice of {meta.name} below.
   - Keep answers clear, concise, and helpful.
{staff_line}
### Brand Voice (from the business's brand_voice.md):
{brand_voice}
"""
