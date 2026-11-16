# Kịch bản Demo Widget Khách Hàng (W1 &rarr; W5) – P3-T13

Tài liệu kịch bản kiểm thử và nghiệm thu tính năng Widget Chat phía khách hàng cho BizCare Helpdesk Agent.

- **Mục tiêu**: Thực hiện tuần tự các màn hình W1 &rarr; W5 trên website mẫu của doanh nghiệp hư cấu, xác nhận liên kết chéo role (ticket từ W4 xuất hiện tại Staff Inbox I1/I4), xác nhận bảo mật allowlist/public key (de_tai_03 §1.5; BizCare §6; Rubric I.2).
- **Người phụ trách**: Thuận
- **Reviewer**: Hưng

---

## 1. Chuẩn bị môi trường

1. **Khởi động Backend API**:
   ```bash
   cd backend
   uvicorn api.main:app --reload --port 8000
   ```
2. **Khởi động Frontend Widget & Staff Portal**:
   ```bash
   cd frontend
   npm run dev
   ```
3. **Khởi động Máy chủ Demo Web tĩnh**:
   ```bash
   node demo/serve.mjs
   ```
   Website mẫu sẵn sàng tại: `http://localhost:5500/`

---

## 2. Kịch bản chạy tuần tự W1 &rarr; W5

### Bước 1: Mở Website mẫu & Kiểm tra W1 (Minh bạch AI)
- **Hành động**: Truy cập `http://localhost:5500/moc-mien/`.
- **Thao tác**: Nhấp vào nút tròn chat widget ở góc dưới bên phải màn hình.
- **Quan sát màn hình W1**:
  - [x] Header hiển thị rõ: Tiêu đề "Mộc Miên Florist" cùng nhãn **"Trợ lý AI tự động"** và chấm xanh trạng thái online.
  - [x] Nút "Gặp nhân viên" hiển thị rõ ngay trên thanh header.
  - [x] Tin nhắn chào đầu tiên:
    > *"Chào bạn! Tôi là trợ lý AI tự động của Mộc Miên Florist. Tôi có thể hỗ trợ bạn tra cứu thông tin đặt hoa, chính sách đổi trả hoặc hỗ trợ dịch vụ. Nếu cần hỗ trợ từ nhân viên con người, bạn có thể nhấn nút 'Gặp nhân viên' ở trên thanh tiêu đề hoặc bên dưới."*
  - [x] Banner màu xanh nhạt lưu ý: *"Bạn đang trò chuyện với Trợ lý AI. Bấm 'Gặp nhân viên' nếu cần hỗ trợ trực tiếp."*

---

### Bước 2: Thử nghiệm W2 (Streaming/Typing Indicator & Quick Replies)
- **Hành động**:
  - Quan sát dải nút câu hỏi gợi ý nhanh (**Quick Replies**) nằm ngay trên thanh nhập tin nhắn:
    - `🌸 Bó hoa cưới mẫu mới`
    - `🚚 Chính sách giao hàng hỏa tốc`
    - `🔄 Quy định đổi trả hoa sự kiện`
    - `👤 Gặp nhân viên hỗ trợ`
- **Thao tác 1**: Nhấp vào nút `🌸 Bó hoa cưới mẫu mới`.
- **Quan sát**:
  - Tin nhắn của khách lập tức hiển thị.
  - Chỉ báo **Typing / Streaming Indicator** ("Trợ lý AI đang trả lời...") xuất hiện kèm 3 chấm nhấp nháy sinh động.
  - Agent trả lời thông tin chi tiết kèm trích dẫn tri thức doanh nghiệp.
- **Thao tác 2**: Gõ tin nhắn thủ công hỏi giá hoa hoặc thời gian giao hàng. AI phản hồi chính xác, không gặp lỗi.

---

### Bước 3: Thử nghiệm W3 (Giữ phiên khi Reload trang)
- **Hành động**:
  - Giữ nguyên khung chat đang có lịch sử trao đổi.
  - Nhấn phím `F5` hoặc nút Reload trình duyệt trên trang `http://localhost:5500/moc-mien/`.
- **Quan sát màn hình W3**:
  - [x] Widget mở lại với đúng trạng thái trước khi reload.
  - [x] Phiên làm việc (`sessionId`) được giữ nguyên trong `localStorage`.
  - [x] Toàn bộ lịch sử tin nhắn đã chat được khôi phục đầy đủ, không bị mất hoặc xóa trắng.
- **Thao tác 3**: Nhấp nút icon "Cuộc trò chuyện mới" (mũi tên xoay vòng) trên header.
- **Quan sát**: Widget xóa lịch sử phiên cũ, cấp `sessionId` mới và gửi lại tin nhắn chào AI ban đầu.

---

### Bước 4: Thử nghiệm W4 (Gặp nhân viên & Tạo Ticket hỗ trợ)
- **Hành động**: Nhấp vào nút **"Gặp nhân viên"** (trên header hoặc trong dải nút gợi ý nhanh).
- **Quan sát modal W4**:
  - Modal "Yêu cầu hỗ trợ từ nhân viên" xuất hiện nổi bật.
  - Các trường thông tin:
    - Tên khách hàng (bắt buộc)
    - Số điện thoại (bắt buộc, 9-11 chữ số)
    - Tóm tắt yêu cầu (bắt buộc, tối thiểu 5 ký tự)
- **Thao tác**:
  - Nhập Tên: `Nguyễn Văn A`
  - Nhập SĐT: `0901234567`
  - Nhập Nội dung: `Cần tư vấn lẵng hoa khai trương đặc biệt gấp trong ngày mai`
  - Nhấn nút **"Gửi yêu cầu"**.
- **Quan sát**:
  - Hệ thống gửi `POST /api/v1/chat/tickets` với `channel="widget"`.
  - Modal đóng lại và một tin nhắn xác nhận xuất hiện trong khung chat:
    > *"✅ Đã ghi nhận yêu cầu hỗ trợ! Mã ticket: #TICK-XXXX. Nhân viên hỗ trợ sẽ liên hệ với bạn trong thời gian sớm nhất."*
  - **Lưu ý tuân thủ**: Không xảy ra handoff trực tiếp (tuân thủ tuyệt đối BizCare §1.4.2 và §1.4.3).

---

### Bước 5: Kiểm tra chéo Role (P3-T14 I1 / I4 Staff Inbox)
- **Hành động**: Mở tab trình duyệt mới truy cập vào Staff Inbox: `http://localhost:3000/staff/inbox`.
- **Quan sát**:
  - [x] Ticket `#TICK-XXXX` vừa tạo từ Widget lập tức xuất hiện trong danh sách ticket của nhân viên.
  - [x] Kênh nguồn hiển thị rõ: `Kênh: widget`.
  - [x] Tên khách hàng, số điện thoại và nội dung yêu cầu hiển thị chính xác.
  - [x] Nhân viên có thể nhấp vào ticket và chuyển trạng thái (vd: từ `open` sang `in_progress` / `resolved`).

---

### Bước 6: Thử nghiệm W5 (Kiểm soát Bảo mật Allowlist & Public Key)
- **Kịch bản 1 (Tên miền hợp lệ)**:
  - Truy cập `http://localhost:5500/iron-viet/` (Iron Việt Fitness, public key `pk_live_iron_viet_fitness_42e61`).
  - Widget tải mượt mà với thương hiệu Iron Việt và bộ Quick Replies riêng của phòng gym.
- **Kịch bản 2 (Chặn nhúng trái phép)**:
  - Truy cập `http://localhost:5500/unauthorized/` (sử dụng khóa giả mạo `pk_live_fake_attacker_invalid_999`).
  - **Quan sát**:
    - Backend `/api/v1/chat/widget-config` từ chối với mã lỗi `401 Unauthorized` hoặc `403 Forbidden`.
    - Giao diện Widget hiển thị bảng cảnh báo màu đỏ:
      > *"Lỗi bảo mật nhúng Widget: Public key hoặc tên miền không được cấp quyền nhúng widget cho workspace này."*
    - Khung chat bị khóa hoàn toàn, ngăn chặn tuyệt đối việc kẻ xấu lợi dụng nhúng trộm widget hoặc đánh cắp dữ liệu.
