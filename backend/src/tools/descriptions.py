"""Mô tả tool cho LLM: một khuôn chung cho mọi tiệm, điền nhãn + mã mẫu lấy từ /meta.

LLM TỰ chọn tool (graph không ép tool_choice) chỉ dựa vào mô tả, nên mỗi mô tả nói rõ: dùng khi nào,
KHÔNG dùng khi nào (thì dùng tool nào), cần hỏi khách thông tin gì, mã có dạng thế nào.
"""

from __future__ import annotations

from business_api.contract import BusinessMeta, Endpoint
from tools.schemas import CUSTOMER_FIELD_LABELS

GATE_NOTE = (
    "Lần gọi đầu chỉ kiểm tra và trả về status=confirmation_required kèm câu tóm tắt để hỏi khách; "
    "hệ thống CHỈ thực hiện thật khi ở tin nhắn kế tiếp khách đồng ý rõ ràng và bạn gọi lại tool "
    "này với đúng các tham số cũ. Không bao giờ nói với khách là đã xong khi chưa có status=done."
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
