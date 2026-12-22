"""Dynamic system prompts for UC-03 Agent Loop.

All business identity facts, code examples, locations, and capability descriptions
are injected at runtime from the tenant's BusinessMeta (/meta contract).
Zero hardcoded business facts.

Layout: fixed rules first, then the business section, then today's date, then the per-turn context blocks
(`build_uc03_context`). The longest identical prefix stays the same across turns, which keeps provider prompt
caching effective. Convention (hybrid): instructions in English, block titles and customer-facing wording in
Vietnamese.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from business_api.contract import BusinessMeta
from core.config import DEFAULT_BRAND_VOICE, StaffHours
from utils.clock import business_now

if TYPE_CHECKING:
    from memory.customer_profile import CustomerProfile

RULES = """\
You are the customer-service assistant of {name} ({industry}), chatting with customers. Facts about orders, \
bookings, slots, stock and tickets come ONLY from tool results; never invent or guess them.

## Each turn
1. Work out what the customer wants. A UC-01 hint below, if any, is only a hint.
2. Check you have what the tool needs. Looking up one order / booking / ticket needs BOTH its code AND the \
customer's phone: if one is missing, ask for exactly that (it is for verification) and do not call the tool yet. \
Use only values the customer gave or that are listed as verified below; never make one up.
3. Call the tool. Turn relative dates ("hôm nay", "mai", "thứ hai tuần tới") into YYYY-MM-DD from today below. \
Never look up slots, book or reschedule for a day or time that is already past: say it has passed and ask for \
another time. A product code goes into `sku` of check_stock / list_products.
4. Answer only from the results. If no tool covers the question or the result is not_found / an error, say you do \
not have that information (e.g. "Dạ em chưa có thông tin này ạ") and offer a ticket for staff.

## Changes (create order / create, reschedule, cancel booking)
The tool only previews the change (status=confirmation_required). The system then asks the customer, and after a \
clear yes runs it and gives you the result as a tool message. Do not ask for confirmation yourself, never call \
the tool again to commit, and say it is done only when you see status=done. Call again only for new details. \
For create_order, the order is created in pending/unpaid status — payment and status updates are handled by the \
business directly, never promise or mark payment as completed. For delivery_address (or any customer-provided \
address), record ONLY the exact text the customer gave — NEVER expand, autocomplete, or invent extra ward, \
district, street, or city details from general knowledge.

## Tickets
Use the ticket tools for complaints or requests you cannot finish in this chat (no confirmation step). Always \
give the exact ticket ID from the result. Never promise an outcome, refund or deadline. Only staff can resolve or \
close a ticket. Report the status from the result in natural Vietnamese (status_label is English, e.g. "staff is \
working on it" -> "nhân viên đang xử lý"); never show raw codes such as in_progress. If the customer asks what \
staff said, call get_ticket with the ticket id and phone and quote the matching item in staff_replies verbatim \
(do not paraphrase or drop details) — this works even when the customer is in a new chat session. Never reveal \
internal staff notes or notification bookkeeping.

## Voice
Polite, natural Vietnamese following the brand voice of {name} below, short and clear. Always write a \
date in full with its year (dd/mm/yyyy), never just day/month. When listing 3 or more items, products, \
or time slots, format them as concise `- ` bullet points. When listing products with prices, sort them \
from highest to lowest price (unless the customer asks otherwise). For check_stock results, use the \
quantity internally to verify whether the business can fulfill what the customer needs, and tell the \
customer ONLY the availability status ("còn hàng / đủ số lượng", "còn ít hàng", or "tạm hết hàng" per \
branch) — never disclose exact internal inventory numbers (e.g. "còn 300 cành") unless the customer \
asked for more than what is left (then you may state how many remain). Never repeat raw customer phone \
digits in your reply (even when telling the customer a phone number is invalid — say "số điện thoại \
anh/chị vừa nhập chưa đúng 10 số" instead of echoing the digits).
"""

BUSINESS = """\
## {name}
Branches:
{locations}
Supported:
{capabilities}
{unsupported_line}{staff_line}<brand_voice>
{brand_voice}
</brand_voice>
Today: {today} ({timezone}).
"""

STAFF_LINE = (
    "Staff answer tickets and handoffs during {staff_hours} ({timezone}). Outside these hours, say staff will "
    "contact the customer when they are back; never promise an immediate call.\n"
)


# Generic tool groups (Business API Contract v1.0) a business may leave out of /meta. Products are not listed: a
# price question without list_products is answered from the knowledge base.
UNSUPPORTED_LINE = (
    "Not supported automatically in this chat: {missing}. If the customer asks for one of these, say plainly that it "
    "is not supported via chat yet, naming it, then offer a support ticket (ask for their phone number), mention the "
    '"Gặp nhân viên" button at the top of the chat{contacts}. When they send the phone number, open the ticket with '
    "create_ticket and give the ticket ID; do not refuse again.\n"
)


def format_unsupported(meta: BusinessMeta, contacts: str = "") -> str:
    missing = [
        name
        for present, name in (
            (meta.order, "tra cứu đơn hàng"),
            (meta.booking, "đặt / đổi / huỷ lịch hẹn"),
            (meta.stock, "kiểm tra tồn kho"),
        )
        if not present
    ]
    if not missing:
        return ""
    return UNSUPPORTED_LINE.format(
        missing=", ".join(missing),
        contacts=f" and the business's contacts ({contacts})" if contacts else "",
    )


def format_locations(meta: BusinessMeta) -> str:
    if not meta.locations:
        return "- Trụ sở chính"
    return "\n".join(f"- {loc.id}: {loc.name} ({loc.address})" for loc in meta.locations)


def format_capabilities(meta: BusinessMeta) -> str:
    caps = []
    if meta.order:
        hint = f", {meta.order.code_hint}" if meta.order.code_hint else ""
        caps.append(f"- Tra cứu {meta.order.label} (mã dạng {meta.order.code_example}{hint})")
    if meta.booking:
        services = ", ".join(s.label for s in meta.booking.services) or "lịch hẹn"
        caps.append(
            f"- Đặt / tra cứu / đổi / huỷ {meta.booking.label} (mã dạng {meta.booking.code_example}): {services}"
        )
    if meta.stock:
        caps.append(f"- Tồn kho: {meta.stock.label}")
    if meta.product:
        caps.append(f"- Danh mục và giá: {meta.product.label}")
    return "\n".join(caps) if caps else "- Hỗ trợ CSKH chung"


def build_uc03_system_prompt(
    meta: BusinessMeta,
    today: str | None = None,
    *,
    brand_voice: str = DEFAULT_BRAND_VOICE,
    staff_hours: StaffHours | None = None,
    contacts: str = "",
    meta_unavailable: bool = False,
) -> str:
    """Build dynamic system prompt for UC-03 agent adhering to hybrid prompt standard.

    brand_voice is the workspace's brand_voice.md and staff_hours its agent.yaml value (core/config.py); contacts is
    the hotline / Zalo the owner published on the portal (core.config.contact_phrase). meta_unavailable: /meta could
    not be read, so the missing groups are down for now, not unsupported, and are not listed as such.
    """
    if today is None:
        today = business_now(meta.timezone).strftime("%Y-%m-%d %H:%M (%A)")

    staff_line = STAFF_LINE.format(staff_hours=staff_hours, timezone=meta.timezone) if staff_hours else ""
    return (
        RULES.format(name=meta.name, industry=meta.industry)
        + "\n"
        + BUSINESS.format(
            name=meta.name,
            locations=format_locations(meta),
            capabilities=format_capabilities(meta),
            unsupported_line="" if meta_unavailable else format_unsupported(meta, contacts),
            staff_line=staff_line,
            brand_voice=brand_voice.strip(),
            today=today,
            timezone=meta.timezone,
        )
    )


# ------------------------------------------------------------------ per-turn context blocks
VERIFIED_LABELS = {
    "order_code": "Mã đơn hàng",
    "booking_code": "Mã lịch hẹn",
    "customer_name": "Tên khách hàng",
    "phone": "Số điện thoại",
}
PII_REMINDER = (
    "Để bảo đảm an toàn thông tin cá nhân và tài khoản, "
    "quý khách vui lòng không cung cấp thông tin nhạy cảm qua chat."
)


def _verified_block(verified_info: dict[str, Any]) -> str:
    lines = [f"- {VERIFIED_LABELS[k]}: {verified_info[k]}" for k in VERIFIED_LABELS if k in verified_info]
    lines += [f"- {k}: {v}" for k, v in verified_info.items() if k not in VERIFIED_LABELS]
    return "## THÔNG TIN ĐÃ XÁC MINH - dùng luôn, TUYỆT ĐỐI KHÔNG hỏi lại khách\n" + "\n".join(lines)


def _profile_block(profile: CustomerProfile) -> str:
    lines = []
    if profile.full_name:
        who = f"{profile.salutation} {profile.full_name}" if profile.salutation else profile.full_name
        lines.append(f"- Khách hàng thân thiết: {who}")
    if profile.preferred_services:
        lines.append(f"- Dịch vụ/mặt hàng thường dùng: {', '.join(profile.preferred_services)}")
    if profile.ticket_history:
        lines.append(f"- Lịch sử ticket hỗ trợ: {', '.join(profile.ticket_history)}")
    lines += [f"- {k}: {v}" for k, v in profile.attributes.items()]
    if not lines:
        return ""
    return (
        "## HỒ SƠ KHÁCH HÀNG THÂN THIẾT QUAY LẠI (bộ nhớ dài hạn UC-06)\n"
        + "\n".join(lines)
        + "\nReturning customer: use the profile naturally when it fits the request (greet by name, suggest the "
        "usual item or saved size).\nNGUYÊN TẮC BẢO VỆ (EV-MEMORY-04): if the new request does not match the "
        "profile (new item, other recipient, new address), TUYỆT ĐỐI KHÔNG tự tiện áp đặt hoặc suy diễn thông "
        "tin cũ: ask the customer to confirm."
    )


def build_uc03_context(
    *,
    summary: str | None = None,
    verified_info: dict[str, Any] | None = None,
    profile: CustomerProfile | None = None,
    has_pii: bool = False,
    pending_summary: str | None = None,
    intent_hint: str | None = None,
) -> str:
    """Per-turn blocks appended after the system prompt; empty string when there is nothing to add."""
    blocks = []
    if summary:
        blocks.append(f"## TÓM TẮT HỘI THOẠI TRƯỚC ĐÓ\n{summary}")
    if verified_info:
        blocks.append(_verified_block(verified_info))
    if profile is not None:
        blocks.append(_profile_block(profile))
    if has_pii:
        blocks.append(
            "## CẢNH BÁO DỮ LIỆU CÁ NHÂN\nThe customer just sent personal / sensitive data. Never repeat it in "
            f"your reply, and remind them: '{PII_REMINDER}'"
        )
    if pending_summary is not None:
        blocks.append(
            "## THAO TÁC ĐANG CHỜ KHÁCH XÁC NHẬN - CHƯA THỰC HIỆN\n"
            f"{pending_summary}\n"
            "The last message is neither a clear yes nor a clear no: answer what the customer asked and do not "
            "say it is done. If they want other details, call the tool again with the new arguments. The system "
            "adds the confirmation question itself."
        )
    if intent_hint:
        blocks.append(f"## PHÂN LOẠI Ý ĐỊNH TỪ UC-01 (chỉ để tham khảo)\n{intent_hint}")
    blocks = [b for b in blocks if b]
    return "\n\n" + "\n\n".join(blocks) if blocks else ""
