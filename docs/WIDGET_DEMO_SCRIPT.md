# Kịch bản Demo Widget Khách Hàng (W1 &rarr; W5) – P3-T13

Tài liệu kịch bản kiểm thử và nghiệm thu tính năng Widget Chat phía khách hàng cho BizCare Helpdesk Agent.

- **Mục tiêu**: Thực hiện tuần tự các màn hình W1 &rarr; W5 trên website mẫu của doanh nghiệp hư cấu, xác nhận liên kết chéo role (ticket từ W4 xuất hiện tại Staff Inbox I1/I4 kèm `Kênh: widget`), xác nhận bảo mật allowlist/public key (de_tai_03 §1.5; BizCare §6; Rubric I.2).
- **Người phụ trách**: Thuận
- **Reviewer**: Hưng

---

## 1. Chuẩn bị môi trường

1. **Khởi động Backend API**:
   ```bash
   python -m uvicorn main:app --app-dir backend/src --reload --port 8000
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
  - [x] Header hiển thị rõ: Tiêu đề `Mộc Miên Florist` cùng nhãn **`Đang trực tuyến • Trợ lý AI`**.
  - [x] Nút **`Gặp nhân viên`** hiển thị rõ ngay trên thanh header.
  - [x] Tin nhắn chào đầu tiên thông báo rõ đang trò chuyện với trợ lý AI và cách bấm **`Gặp nhân viên`** / gọi hotline.
  - [x] Banner lưu ý hiển thị dưới header: **`Bạn đang trò chuyện với trợ lý AI`**.

---

### Bước 2: Thử nghiệm W2 (Typing Indicator & Popup Menu kiểu Telegram)
- **Hành động**:
  - Nhấp nút **`☰ Menu`** ngay trên thanh gợi ý phía trên ô nhập tin nhắn để mở Popup Menu phân nhánh (fix cứng câu trả lời chuẩn từ `policy.yaml` / cấu hình workspace, không qua regex).
  - Chọn **`📋 Chính sách đặt lịch & hoàn cọc`** &rarr; **`💳 Hoàn cọc sự kiện (CON-06)`**.
- **Quan sát 1**:
  - Khung chat hiển thị lựa chọn của khách và câu trả lời chuẩn xác nhận chính sách CON-06 tức thì.
- **Thao tác 2**: Gõ tin nhắn tự do (vd: hỏi đơn hàng hoặc giờ hỗ trợ) và nhấn gửi.
- **Quan sát 2**:
  - Chỉ báo **Typing / Streaming Indicator** (`Trợ lý AI đang trả lời...`) xuất hiện trong lúc chờ `/api/chat/message`.
  - Agent qua Reviewer (`uc08`) trả lời kèm trích dẫn nguồn khi trả lời từ KB (`uc02`).

---

### Bước 3: Thử nghiệm W3 (Giữ phiên khi Reload trang)
- **Hành động**:
  - Giữ nguyên khung chat đang có lịch sử trao đổi.
  - Nhấn phím `F5` hoặc nút Reload trình duyệt trên trang `http://localhost:5500/moc-mien/`.
- **Quan sát màn hình W3**:
  - [x] Widget mở lại với đúng trạng thái trước khi reload.
  - [x] Phiên làm việc (`sessionId`) được giữ nguyên trong `localStorage`.
  - [x] Toàn bộ lịch sử tin nhắn đã chat được khôi phục đầy đủ, không bị mất.
- **Thao tác 3**: Nhấp nút icon **`Cuộc trò chuyện mới`** trên header.
- **Quan sát**: Widget xóa lịch sử phiên cũ, cấp `sessionId` mới và hiển thị lại tin nhắn chào AI ban đầu.

---

### Bước 4: Thử nghiệm W4 (Gặp nhân viên & Tạo Ticket hỗ trợ qua UC-04 `TicketService`)
- **Hành động**: Nhấp vào nút **`Gặp nhân viên`** (trên header hoặc dải gợi ý/menu).
- **Quan sát modal W4**:
  - Modal **`Yêu cầu Gặp Nhân viên`** xuất hiện.
  - Các trường thông tin:
    - Số điện thoại liên hệ * (bắt buộc, 10 chữ số bắt đầu bằng `0`)
    - Họ tên (tùy chọn)
    - Danh mục vấn đề (`order_problem`, `service_problem`, `refund_return`, `booking_change`, `billing`, `other`)
    - Tóm tắt vấn đề cần hỗ trợ * (bắt buộc)
    - Chi tiết thêm (tùy chọn)
- **Thao tác**:
  - Nhập SĐT: `0912345678`
  - Nhập Họ tên: `Nguyễn Văn A`
  - Nhập Tóm tắt: `Hoa giao bị dập cánh, cần đổi mẫu khác gấp trong ngày mai`
  - Nhấn nút **`Gửi yêu cầu`**.
- **Quan sát**:
  - Hệ thống gửi `POST /api/chat/tickets` đi qua `TicketService.create_ticket(..., channel=Channel.WIDGET)` (tự che PII trong `details`, chống trùng 24h, sinh mã `TKxxxxxx`).
  - Modal đóng lại và tin nhắn xác nhận xuất hiện trong khung chat kèm mã `#TKxxxxxx` và SĐT đã che (`0912 xxx 678`).
  - **Lưu ý tuân thủ**: Không xảy ra handoff trực tiếp (tuân thủ BizCare §1.4.2 và §1.4.3).

---

### Bước 5: Kiểm tra chéo Role (P3-T14 I1 / I4 Staff Inbox)
- **Hành động**: Mở tab trình duyệt mới truy cập Staff Inbox: `http://localhost:3000/staff/inbox`.
- **Quan sát**:
  - [x] Ticket `#TKxxxxxx` vừa tạo từ Widget lập tức xuất hiện trong hàng đợi của nhân viên.
  - [x] Badge nguồn hiển thị rõ: **`Kênh: widget`**.
  - [x] Số điện thoại được che PII (`0912 xxx 678`) và nội dung yêu cầu hiển thị đầy đủ.
  - [x] Nhân viên mở chi tiết và chuyển trạng thái (vd: `open` &rarr; `in_progress` &rarr; `resolved`), hệ thống gửi thông báo ngược về phiên widget theo P2-T9.

---

### Bước 6: Thử nghiệm W5 (Kiểm soát Bảo mật Allowlist & Public Key)
- **Kịch bản 1 (Tên miền hợp lệ)**:
  - Truy cập `http://localhost:5500/iron-viet/` (Iron Việt Fitness, public key `pk_live_iron_viet_fitness_42e61`).
  - Widget tải mượt mà với thương hiệu Iron Việt và bộ menu riêng của phòng gym.
- **Kịch bản 2 (Chặn nhúng trái phép)**:
  - Truy cập `http://localhost:5500/unauthorized/` (sử dụng khóa giả mạo `pk_live_fake_attacker_invalid_999`).
  - **Quan sát**:
    - Frontend SSR gọi `GET /api/chat/widget-config`; backend từ chối với mã lỗi `401 Unauthorized` (hoặc `403 Forbidden` khi domain ngoài allowlist).
    - Khung iframe mở rộng vừa đủ để hiển thị thẻ cảnh báo bảo mật màu đỏ rõ ràng, khóa hoàn toàn khung chat và truy xuất dữ liệu.
