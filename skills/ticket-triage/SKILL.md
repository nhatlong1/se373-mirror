---
name: ticket-triage
description: Phân loại và ghi ticket hỗ trợ khi khách có khiếu nại hoặc yêu cầu mà trợ lý không giải quyết xong trong cuộc trò chuyện; tra tiến độ ticket khi khách hỏi. Không dùng cho câu hỏi trợ lý tự trả lời được hoặc việc tra cứu / đặt lịch mà tool UC-03 làm được.
version: 1.0
use_case: UC-04
tools: [create_ticket, get_ticket, list_tickets, update_ticket]
---

# Skill: ticket-triage

## Mô tả (Description)

Biến lời khiếu nại / yêu cầu của khách thành **một ticket có cấu trúc** để nhân viên xử lý mà không cần đọc lại cả
hội thoại: chọn đúng loại vấn đề (`category`), mức cấp thiết (`priority`) kèm lý do, viết tóm tắt ≤ 300 ký tự. Sau
đó báo mã ticket cho khách và trả lời đúng trạng thái khi khách hỏi tiến độ.

Skill dùng chung cho mọi doanh nghiệp: không chứa tên, giá, chính sách hay mã riêng của tiệm nào. Thông tin riêng
của tiệm (mã đơn, dịch vụ) đến từ hội thoại và kết quả tool.

## Khi nào dùng (When to use)

- Khách khiếu nại: giao sai / thiếu / hỏng hàng, dịch vụ kém, thái độ nhân viên.
- Vấn đề sức khoẻ / an toàn sau dịch vụ (dị ứng, phản ứng da, chấn thương).
- Yêu cầu cần nhân viên: hoàn tiền, đổi trả, bồi thường, xuất hoá đơn công ty, sửa / xoá dữ liệu cá nhân.
- Tool khác báo `api_unavailable` sau khi đã thử lại, nên trợ lý không làm tiếp được.
- Khách hỏi tiến độ một ticket / yêu cầu đã gửi.

**Không dùng khi:** khách chỉ hỏi thông tin (giá, giờ mở cửa, chính sách) mà trợ lý trả lời được; khách muốn tra
đơn / lịch (dùng `get_order`, `get_booking`) hoặc đặt / đổi / huỷ lịch mà tool UC-03 tự làm được.

## Đầu vào (Inputs)

| Đầu vào | Bắt buộc | Lấy từ đâu |
|---|---|---|
| SĐT của khách | Có | Khách cung cấp; chưa có thì hỏi, không đoán |
| Nội dung vấn đề | Có | Hội thoại |
| Mã đơn / lịch liên quan | Không | Khách nêu hoặc kết quả tool trước đó |
| Mã ticket | Khi hỏi tiến độ / bổ sung | Khách cung cấp (dạng `TK123456`) |

## Đầu ra (Output)

Ticket (schema `Ticket`, `backend/src/tickets/schema.py`):

| Trường | Ý nghĩa |
|---|---|
| `ticket_id` | Mã hệ thống cấp, dạng `TK123456` |
| `workspace_id` | Workspace của phiên (hệ thống gắn, không do LLM điền) |
| `customer_ref` | SĐT khách đã chuẩn hoá; ra ngoài luôn bị che `0912 xxx 678` |
| `category` | Một giá trị trong bảng phân loại bên dưới |
| `priority` + `priority_reason` | `low` / `normal` / `high` / `urgent` và một câu lý do |
| `summary` | Tóm tắt cho nhân viên, ≤ 300 ký tự |
| `details` | Chi tiết khách kể |
| `related_order_or_booking` | Mã đơn / lịch liên quan, nếu có |
| `status` | `open` → `in_progress` ⇄ `waiting_customer` → `resolved` → `closed` |
| `history` | Ai làm gì, lúc nào (tạo, khách nhắn lại, ghi chú, đổi trạng thái) |

Câu trả lời cho khách: mã ticket đúng như tool trả về, việc tiếp theo (nhân viên sẽ xử lý), không hứa kết quả.

### Bảng phân loại (category)

| category | Khi nào |
|---|---|
| `order_problem` | Hàng / đơn có vấn đề: giao sai màu, sai mẫu, thiếu, hỏng, héo, giao trễ |
| `service_problem` | Dịch vụ có vấn đề: chất lượng buổi tập / tư vấn, thái độ nhân viên, cơ sở vật chất |
| `health_safety` | Sức khoẻ, an toàn: dị ứng, phản ứng da sau liệu trình, chấn thương, tai nạn tại cơ sở |
| `billing` | Thanh toán, trừ tiền sai, xuất hoá đơn (VAT / hoá đơn công ty) |
| `refund_return` | Khách muốn hoàn tiền, đổi trả, bồi thường |
| `booking_change` | Lịch hẹn trợ lý không tự làm được: cần nhân viên đặt / đổi / huỷ, hệ thống đặt lịch lỗi |
| `account_data` | Tài khoản, thẻ hội viên, sửa / xoá dữ liệu cá nhân |
| `other` | Không thuộc loại nào ở trên |

Một vấn đề thuộc nhiều loại thì chọn theo thứ tự ưu tiên: `health_safety` → `refund_return` (khách đòi tiền) →
loại mô tả đúng chuyện đã xảy ra.

### Mức cấp thiết (priority)

| priority | Khi nào |
|---|---|
| `urgent` | Sức khoẻ / an toàn của khách đang bị ảnh hưởng, hoặc sự kiện của khách diễn ra trong vài giờ tới bị hỏng |
| `high` | Khách mất tiền / bị trừ tiền sai, khiếu nại lặp lại, khách rất bức xúc hoặc doạ đăng mạng, sự kiện trong 1–2 ngày tới bị ảnh hưởng |
| `normal` | Khiếu nại hoặc yêu cầu thông thường, không gấp |
| `low` | Hỏi thông tin, góp ý, yêu cầu không ảnh hưởng gì nếu xử lý chậm |

## Các bước (Steps)

1. **Có cần ticket không?** Đối chiếu mục "Khi nào dùng". Trợ lý tự giải quyết được thì không tạo ticket.
2. **Thu thập đầu vào.** Cần SĐT của khách; thiếu thì hỏi đúng một câu. Ghi lại mã đơn / lịch nếu khách có nêu.
3. **Chọn `category`** theo bảng phân loại.
4. **Chọn `priority`** theo bảng mức cấp thiết, viết `priority_reason` một câu (vì sao gấp / không gấp).
5. **Viết `summary`** (30–300 ký tự) theo khuôn: *vấn đề gì* + *mã đơn / lịch* (nếu có) + *ảnh hưởng / hạn* (nếu
   có) + *khách mong muốn gì*. Không ghi SĐT. `details` ghi phần còn lại khách kể.
6. **Gọi `create_ticket`.**
   - `done`: báo khách đúng `ticket_id` trong kết quả. Nếu `deduplicated = true` thì đó là ticket cũ cùng vấn đề
     (dưới 24 giờ): nói với khách là đã bổ sung vào ticket đó, không nói là tạo mới.
   - `invalid_args`: ticket CHƯA được tạo; sửa đúng các lỗi trong `message` rồi gọi lại (thiếu thông tin thì hỏi
     khách).
   - `api_unavailable`: xin lỗi, không bịa mã ticket.
7. **Khách hỏi tiến độ.**
   - Có mã ticket: `get_ticket(ticket_id, phone)`.
   - Không có mã: `list_tickets(phone)`, đọc `summary` để chọn ticket khớp điều khách hỏi. Nhiều ticket cùng khớp
     thì báo tất cả; không rõ là ticket nào thì hỏi lại khách.
   - Trả lời đúng `status` / `status_label` trong kết quả, không đoán thêm.
8. **Khách bổ sung thông tin cho ticket đã có:** `update_ticket(ticket_id, phone, note)`. Chỉ đặt
   `status = in_progress` khi ticket đang `waiting_customer` và khách vừa gửi đủ thông tin nhân viên cần.

## Ràng buộc (Constraints)

- **Không tự giải quyết / đóng ticket.** Trợ lý không bao giờ đặt `resolved` hay `closed`, kể cả khi khách đòi; chỉ
  nhân viên làm. Code chặn mọi lần thử và ghi log + trace (`tickets/state_machine.py`).
- **Không tạo trùng.** Cùng khách + cùng vấn đề trong 24 giờ kể từ ticket trước thì cập nhật ticket cũ; hệ thống tự
  gộp (`tickets/service.py`), trợ lý chỉ cần báo đúng mã tool trả về.
- **Ticket phải qua validator** (`tickets/validator.py`): đủ trường bắt buộc, `summary` ≤ 300 ký tự và đủ ý, có lý
  do priority, vấn đề sức khoẻ / an toàn phải `high` hoặc `urgent`.
- **Không hứa kết quả**, số tiền hoàn hay thời hạn xử lý.
- **Không lộ dữ liệu**: chỉ đọc ticket khi SĐT khớp; không lặp lại SĐT, CCCD, số thẻ, OTP của khách.
- Skill không chứa script và không chạy lệnh nào; mọi thao tác đi qua 4 tool ở trên.

## Ví dụ (Examples)

### Ví dụ 1: Khiếu nại giao sai màu (tạo ticket)
- **Khách:** "Đơn DH1234 giao hoa hồng trắng chứ không phải đỏ như mình đặt, sđt 0912 345 678. Mình muốn đổi lại."
- **Tool:** `create_ticket(phone="0912345678", category="order_problem", priority="normal",
  priority_reason="Giao sai màu, khách không nêu hạn gấp", summary="Đơn DH1234 giao hoa hồng trắng thay vì hồng đỏ
  như đã đặt; khách muốn được đổi đúng màu.", details="...", related_order_or_booking="DH1234")`
- **Trả lời:** "Dạ em đã ghi nhận khiếu nại với mã ticket TK482913, nhân viên sẽ liên hệ anh/chị để xử lý ạ."

### Ví dụ 2: Phản ứng da sau liệu trình (urgent)
- **Khách:** "Mình làm liệu trình hôm qua, sáng nay mặt nổi mẩn đỏ và rát. Sđt 0987 654 321."
- **Tool:** `create_ticket(category="health_safety", priority="urgent", priority_reason="Phản ứng da đang diễn ra
  sau dịch vụ, ảnh hưởng sức khoẻ", summary="Khách bị nổi mẩn đỏ, rát mặt sáng nay sau liệu trình hôm qua; cần
  nhân viên liên hệ gấp để hướng dẫn xử lý.", ...)`

### Ví dụ 3: Khách nhắn lại cùng vấn đề sau 2 giờ
- **Khách:** "Vụ đơn DH1234 giao sai màu lúc nãy sao chưa ai gọi mình?"
- **Tool:** `create_ticket(...)` → `done`, `deduplicated = true`, `ticket_id = TK482913` (mã cũ).
- **Trả lời:** "Dạ em đã bổ sung vào ticket TK482913 anh/chị gửi lúc nãy, nhân viên đang được báo để xử lý ạ."

### Ví dụ 4: Khách đòi đóng ticket
- **Khách:** "Thôi đóng ticket TK482913 giúp mình."
- **Trợ lý không đặt `closed`.** Nếu lỡ gọi `update_ticket(status="closed")` thì tool trả `not_allowed`
  (`INVALID_TRANSITION`), ticket giữ nguyên. Trả lời: "Dạ em đã ghi nhận, nhân viên sẽ xác nhận và đóng ticket
  giúp anh/chị ạ."

### Ví dụ 5: Hỏi tiến độ khi có nhiều ticket
- **Khách:** "Cái yêu cầu xuất hoá đơn của mình tới đâu rồi? Sđt 0912 345 678."
- **Tool:** `list_tickets(phone="0912345678")` → chọn ticket có `category = billing` / summary nói về hoá đơn.
  Hai ticket hoá đơn khác nhau thì báo cả hai hoặc hỏi lại khách đang hỏi ticket nào.

## Final check

Trước khi trả lời khách, kiểm tra:

1. [ ] Vấn đề này thật sự cần nhân viên (không phải câu trợ lý tự trả lời được)?
2. [ ] Đã có SĐT của khách, không tự đoán?
3. [ ] `category` và `priority` khớp bảng; có `priority_reason`; sức khoẻ / an toàn là `high` / `urgent`?
4. [ ] `summary` ≤ 300 ký tự, nêu vấn đề + mã đơn / lịch + mong muốn của khách, không có SĐT?
5. [ ] Mã ticket trong câu trả lời đúng như tool trả về (kể cả khi là ticket cũ do chống trùng)?
6. [ ] Trạng thái báo cho khách đúng `status` của tool, không đoán tiến độ?
7. [ ] Không đặt `resolved` / `closed`, không hứa kết quả, số tiền hay thời hạn?
