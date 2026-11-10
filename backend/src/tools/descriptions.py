"""Tool descriptions for the LLM: one shared template for every business, filled with labels + sample codes from /meta.

The LLM chooses tools ON ITS OWN (the graph does not force tool_choice) based only on the descriptions, so each
description states: when to use it, when NOT to use it (and which tool to use instead), what to ask the customer,
and what the codes look like.
"""

from __future__ import annotations

from business_api.contract import BusinessMeta, Endpoint
from tools.schemas import CUSTOMER_FIELD_LABELS

GATE_NOTE = (
    "Gọi tool chỉ kiểm tra và tạo đề xuất (status=confirmation_required), CHƯA thực hiện gì: hệ "
    "thống tự dừng lại hỏi khách, khách đồng ý rõ ràng thì hệ thống tự thực hiện rồi đưa kết quả "
    "cho bạn. KHÔNG gọi lại tool để chốt. Chỉ gọi lại khi khách muốn đổi nội dung. Không bao giờ "
    "nói với khách là đã xong khi chưa có status=done."
)
ASK_DONT_GUESS = "thiếu thứ nào thì hỏi khách đúng thứ đó, không tự đoán"


def describe(endpoint: Endpoint, meta: BusinessMeta) -> str:
    o, b, s = meta.order, meta.booking, meta.stock
    if endpoint == Endpoint.GET_ORDER:
        hint = f", {o.code_hint}" if o.code_hint else ""
        text = (
            f"Tra cứu MỘT {o.label} khách đã đặt: trạng thái, thời gian giao / nhận hoặc thời hạn, "
            f"sản phẩm, số tiền, thanh toán, yêu cầu hoàn tiền. Bắt buộc có CẢ mã {o.label} (dạng "
            f"{o.code_example}{hint}) VÀ số điện thoại người đặt: {ASK_DONT_GUESS}, không dùng "
            "SĐT người nhận."
        )
        if b:
            text += f" Không dùng cho {b.label} (mã dạng {b.code_example}): dùng get_booking."
        return (
            text
            + " Kết quả not_found nghĩa là chưa xác minh được: không nói gì về đơn."
        )
    if endpoint == Endpoint.GET_BOOKING:
        text = (
            f"Tra cứu MỘT {b.label} đã đặt (mã dạng {b.code_example}): trạng thái, giờ hẹn, chi "
            "nhánh, người phụ trách, phí, tiền cọc, điều kiện đổi / huỷ hiện tại. Bắt buộc có CẢ "
            f"mã lịch VÀ số điện thoại người đặt: {ASK_DONT_GUESS}. Chỉ đọc: khách muốn đổi hay "
            "huỷ thì dùng reschedule_booking / cancel_booking."
        )
        if o:
            text += (
                f" Không dùng cho {o.label} (mã dạng {o.code_example}): dùng get_order."
            )
        return text
    if endpoint == Endpoint.LIST_AVAILABLE_SLOTS:
        return (
            f"Xem các khung giờ của {b.label} trong MỘT ngày, gồm cả khung đã kín "
            "(available=false, remaining = số chỗ còn). Dùng khi khách muốn đặt / đổi lịch và hỏi "
            "còn giờ nào, hoặc hỏi một lớp / khung giờ còn chỗ không. Không cần SĐT. Gọi trước "
            "create_booking / "
            "reschedule_booking để lấy slot_id. Không dùng để tra một lịch khách đã đặt: dùng "
            "get_booking."
        )
    if endpoint == Endpoint.CHECK_STOCK:
        note = f" Lưu ý: {s.note}." if s.note else ""
        return (
            f"Kiểm tra {s.label} còn hàng không ở từng chi nhánh, kèm giá và số giờ cần đặt trước. "
            "Dùng khi khách hỏi còn sản phẩm / loại hàng nào không. Không cần SĐT, không cần mã "
            f"đơn.{note}"
        )
    if endpoint == Endpoint.CREATE_BOOKING:
        needs = ["SĐT", *(CUSTOMER_FIELD_LABELS[f].lower() for f in b.customer_fields)]
        needs += [f.label.lower() for f in b.extra_fields if f.required]
        return (
            f"Đặt {b.label} mới cho khách vào một khung lấy từ list_available_slots (slot_id). "
            f"Cần: {', '.join(needs)}; {ASK_DONT_GUESS}. {GATE_NOTE}"
        )
    if endpoint == Endpoint.RESCHEDULE_BOOKING:
        return (
            f"Đổi một {b.label} đã có sang khung khác (cần mã lịch + SĐT người đặt + new_slot_id "
            "từ list_available_slots). Nếu khung mới đã kín, tool trả về các khung còn trống để "
            f"gợi ý. {GATE_NOTE}"
        )
    if endpoint == Endpoint.CANCEL_BOOKING:
        return (
            f"Huỷ một {b.label} đã có (cần mã lịch + SĐT người đặt). Câu tóm tắt cho biết phí huỷ, "
            f"mức hoàn cọc theo chính sách và việc có phải chờ nhân viên duyệt. {GATE_NOTE}"
        )
    raise ValueError(f"Chưa có mô tả cho tool {endpoint}")


# ---------------------------------------------------------------------------------- UC-04 tickets
# Same for every business (tickets belong to BizCare), so these are fixed English texts.
ASK_DONT_GUESS_EN = "if missing, ask the customer instead of guessing"
TICKET_DESCRIPTIONS = {
    "create_ticket": (
        "Create a ticket for staff when the customer has a complaint or request the assistant cannot finish in "
        "this chat: wrong / damaged goods, a health reaction after a service, a refund or return request, a "
        "company invoice, wanting staff to call back, or another tool returned api_unavailable. Do not use it "
        "for questions the assistant can answer or for order / booking lookups (use get_order / get_booking). "
        f"Requires the customer's phone: {ASK_DONT_GUESS_EN}. No confirmation step is needed. The system "
        "deduplicates: if the customer reported the same issue in the last 24 hours, the old ticket is updated "
        "and its id is returned. On done, give the customer the exact ticket id from data and promise no "
        "outcome or deadline. On invalid_args the ticket was NOT created: fix the listed problems and call again."
    ),
    "get_ticket": (
        "Read the current status and history of ONE ticket when the customer gives its id (like TK123456). "
        f"Requires BOTH the ticket id AND the customer's phone: {ASK_DONT_GUESS_EN}. If the customer does not "
        "remember the id, use list_tickets. Report exactly the status in the result (status_label explains "
        "it); do not guess progress."
    ),
    "list_tickets": (
        "List the customer's tickets by phone (newest first), optionally filtered by status or order / booking "
        "code. Use when the customer asks about a request or complaint without the ticket id, or asks about "
        "their requests in general. Read each summary to pick the ticket the customer means: if several match, "
        f"report all of them; if it is unclear, ask the customer. Requires the phone: {ASK_DONT_GUESS_EN}."
    ),
    "update_ticket": (
        "Add information the customer just gave (note) to an existing ticket, when the customer gives the "
        f"ticket id. Requires the ticket id and phone: {ASK_DONT_GUESS_EN}. Only set status when the ticket is "
        "waiting_customer and the customer just sent what staff asked for (-> in_progress). The assistant must "
        "NEVER set resolved or closed, even if the customer asks to close the ticket: only staff can, and any "
        "attempt is blocked and logged. A closed ticket cannot be reopened or changed: if the problem is still "
        "there, offer a new ticket (create_ticket). If the customer reports the same issue again without a "
        "ticket id, use create_ticket (the system merges it into the old ticket)."
    ),
}
