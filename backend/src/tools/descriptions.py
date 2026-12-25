"""Tool descriptions for the LLM: one shared template for every business, filled with labels + sample codes from /meta.

The LLM chooses tools ON ITS OWN (the graph does not force tool_choice) based only on the descriptions, so each
description states: when to use it, when NOT to use it (and which tool to use instead), what to ask the customer,
and what the codes look like.
"""

from __future__ import annotations

from business_api.contract import BusinessMeta, Endpoint
from tools.schemas import CUSTOMER_FIELD_LABELS

# The full confirmation rule is in the UC-03 system prompt ("Changes"); each write tool only repeats the core.
GATE_NOTE = (
    "Creates a proposal only (status=confirmation_required), NOT executed yet: the system automatically asks "
    "the customer and runs once they agree; do not call again to confirm, it is not completed until status=done."
)
ASK_DONT_GUESS = "thiếu thứ nào thì hỏi khách đúng thứ đó, không tự đoán"


def describe(endpoint: Endpoint, meta: BusinessMeta) -> str:
    o, b, s, p = meta.order, meta.booking, meta.stock, meta.product
    if endpoint == Endpoint.GET_ORDER:
        if o is None:
            raise ValueError(f"BusinessMeta thiếu cấu hình order cho {endpoint}")
        hint = f", {o.code_hint}" if o.code_hint else ""
        text = (
            f"Tra cứu MỘT {o.label} khách đã đặt: trạng thái, thời gian giao / nhận hoặc thời hạn, "
            f"sản phẩm, số tiền, thanh toán, yêu cầu hoàn tiền. Bắt buộc có CẢ mã {o.label} (dạng "
            f"{o.code_example}{hint}) VÀ số điện thoại người đặt: {ASK_DONT_GUESS}, không dùng "
            "SĐT người nhận."
        )
        if b:
            text += f" Không dùng cho {b.label} (mã dạng {b.code_example}): dùng get_booking."
        return text + " Kết quả not_found nghĩa là chưa xác minh được: không nói gì về đơn."
    if endpoint == Endpoint.CREATE_ORDER:
        if o is None:
            raise ValueError(f"BusinessMeta thiếu cấu hình order cho {endpoint}")
        return (
            f"Tạo MỘT {o.label} mới cho khách (trạng thái chờ xác nhận / chưa thanh toán — việc thanh toán "
            "do doanh nghiệp xử lý trực tiếp, trợ lý không thu tiền). Dùng khi khách muốn đặt mua sản phẩm "
            "có mã SKU từ list_products / check_stock. Bắt buộc có: danh sách sản phẩm (sku + quantity), "
            "SĐT 10 số, họ tên người đặt, hình thức nhận (delivery hoặc pickup; nếu delivery phải ghi nhận "
            "đúng nguyên văn delivery_address khách đưa, không tự suy đoán hay thêm phường/quận/thành phố); "
            f"{ASK_DONT_GUESS}. {GATE_NOTE}"
        )
    if endpoint == Endpoint.GET_BOOKING:
        if b is None:
            raise ValueError(f"BusinessMeta thiếu cấu hình booking cho {endpoint}")
        text = (
            f"Tra cứu MỘT {b.label} đã đặt (mã dạng {b.code_example}): trạng thái, giờ hẹn, chi "
            "nhánh, người phụ trách, phí, tiền cọc, điều kiện đổi / huỷ hiện tại. Bắt buộc có CẢ "
            f"mã lịch VÀ số điện thoại người đặt: {ASK_DONT_GUESS}. Chỉ đọc: khách muốn đổi hay "
            "huỷ thì dùng reschedule_booking / cancel_booking."
        )
        if o:
            text += f" Không dùng cho {o.label} (mã dạng {o.code_example}): dùng get_order."
        return text
    if endpoint == Endpoint.LIST_AVAILABLE_SLOTS:
        if b is None:
            raise ValueError(f"BusinessMeta thiếu cấu hình booking cho {endpoint}")
        return (
            f"Xem các khung giờ của {b.label} trong MỘT ngày, gồm cả khung đã kín "
            "(available=false, remaining = số chỗ còn). Dùng khi khách muốn đặt / đổi lịch và hỏi "
            "còn giờ nào, hoặc hỏi một lớp / khung giờ còn chỗ không. Không cần SĐT. Gọi trước "
            "create_booking / "
            "reschedule_booking để lấy slot_id. Không dùng để tra một lịch khách đã đặt: dùng "
            "get_booking. Chỉ lọc theo điều khách nói rõ: mã HLV / tư vấn viên khách nêu thì điền "
            "resource_id; khách không nói chi nhánh thì bỏ trống location_id."
        )
    if endpoint == Endpoint.CHECK_STOCK:
        if s is None:
            raise ValueError(f"BusinessMeta thiếu cấu hình stock cho {endpoint}")
        note = f" Lưu ý: {s.note}." if s.note else ""
        catalog = " Khách chỉ hỏi giá hoặc tiệm có những mẫu nào (không hỏi còn hàng): dùng list_products." if p else ""
        return (
            f"Kiểm tra {s.label} còn hàng không ở từng chi nhánh, kèm giá và số giờ cần đặt trước. "
            "Dùng khi khách hỏi còn sản phẩm / loại hàng nào không. Không cần SĐT, không cần mã "
            "đơn. Khách không nói chi nhánh thì gọi luôn để xem mọi chi nhánh, không hỏi lại. "
            f"Khách nói mã sản phẩm thì chỉ điền sku.{catalog}{note}"
        )
    if endpoint == Endpoint.LIST_PRODUCTS:
        if p is None:
            raise ValueError(f"BusinessMeta thiếu cấu hình product cho {endpoint}")
        note = f" Lưu ý: {p.note}." if p.note else ""
        stock = " Khách hỏi còn hàng ở chi nhánh nào thì dùng check_stock." if s else ""
        return (
            f"Xem danh mục và giá {p.label}: tên, nhóm, giá, đơn vị, mô tả, còn bán không. Dùng khi khách hỏi "
            "giá một sản phẩm, hỏi tiệm có những mẫu / loại nào, hoặc nhờ gợi ý theo nhóm hay khoảng giá. "
            "Không cần SĐT, không cần mã đơn. Chỉ nêu sản phẩm và giá có trong kết quả; nếu total lớn hơn số "
            f"sản phẩm trả về thì nói còn mẫu khác và hỏi khách muốn lọc theo gì.{stock}{note}"
        )
    if endpoint == Endpoint.CREATE_BOOKING:
        if b is None:
            raise ValueError(f"BusinessMeta thiếu cấu hình booking cho {endpoint}")
        needs = ["SĐT", *(CUSTOMER_FIELD_LABELS[f].lower() for f in b.customer_fields)]
        needs += [f.label.lower() for f in b.extra_fields if f.required]
        return (
            f"Đặt {b.label} mới cho khách vào một khung lấy từ list_available_slots (slot_id). "
            f"Cần: {', '.join(needs)}; {ASK_DONT_GUESS}. {GATE_NOTE}"
        )
    if endpoint == Endpoint.RESCHEDULE_BOOKING:
        if b is None:
            raise ValueError(f"BusinessMeta thiếu cấu hình booking cho {endpoint}")
        return (
            f"Đổi một {b.label} đã có sang khung khác (cần mã lịch + SĐT người đặt + new_slot_id "
            "từ list_available_slots). Không cần get_booking trước: tool tự kiểm mã + SĐT. Nếu "
            "khung mới đã kín, tool trả về các khung còn trống để "
            f"gợi ý. {GATE_NOTE}"
        )
    if endpoint == Endpoint.CANCEL_BOOKING:
        if b is None:
            raise ValueError(f"BusinessMeta thiếu cấu hình booking cho {endpoint}")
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
        "deduplicates: the same issue within 24 hours updates the old ticket and returns its id. On invalid_args "
        "the ticket was NOT created: fix the listed problems and call again."
        " When the customer reports a problem or request that needs staff and you have their phone, call it in "
        "this same turn (also right after they accept a ticket you offered): do not ask whether they want a "
        "ticket, and never say staff will follow up without creating one."
    ),
    "get_ticket": (
        "Read the current status and the customer-visible staff replies of ONE ticket when the customer "
        "gives its id (like TK123456). "
        f"Requires BOTH the ticket id AND the customer's phone: {ASK_DONT_GUESS_EN}. If the customer does not "
        "remember the id, use list_tickets. When the customer asks what staff answered, quote the matching "
        "item in staff_replies verbatim, even if this is a new chat session; never paraphrase or drop "
        "details, and never reveal internal notes or the notification history. status_label explains the "
        "status; do not guess progress."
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
        "waiting_customer and the customer just sent what staff asked for (-> in_progress). NEVER set resolved "
        "or closed, even if the customer asks: staff only, attempts are blocked and logged. A closed ticket "
        "cannot be reopened or changed: if the problem is still "
        "there, offer a new ticket (create_ticket). If the customer reports the same issue again without a "
        "ticket id, use create_ticket (the system merges it into the old ticket)."
    ),
}
