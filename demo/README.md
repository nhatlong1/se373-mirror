# Demo nhúng chat widget (P3-T13)

Website mẫu của **doanh nghiệp hư cấu** (de_tai_03 §5.b; BizCare §2.1). Mỗi trang chỉ dán **1 thẻ `<script>`** để nhúng widget an toàn với Public Key và cơ chế kiểm soát tên miền Allowlist (de_tai_03 §1.5; BizCare §6).

| Trang | workspace_id | Public Key | Allowlist Domain |
|---|---|---|---|
| `moc-mien/index.html` – Mộc Miên Florist | `moc-mien-florist` | `pk_live_moc_mien_florist_98f12` | `localhost`, `127.0.0.1`, `mocmien.vn`, `mocmienflorist.vn`, `tiemhoamocmien.com`, `demo.bizcare.vn` |
| `iron-viet/index.html` – Iron Việt Fitness | `iron-viet-fitness` | `pk_live_iron_viet_fitness_42e61` | `localhost`, `127.0.0.1`, `ironviet.vn`, `ironvietfitness.com`, `demo.bizcare.vn` |
| `unauthorized/index.html` – Giả mạo / Trái phép | `moc-mien-florist` | `pk_live_fake_attacker_invalid_999` | Bị từ chối (401 / 403), hiện cảnh báo bảo mật |

---

## 1. Cách chạy

1. **Khởi chạy Widget Frontend** (cổng 3000):
   ```bash
   cd frontend
   npm run dev
   ```

2. **Khởi chạy Backend API** (cổng 8000):
   ```bash
   python -m uvicorn main:app --app-dir backend/src --reload --port 8000
   ```

3. **Mở server tĩnh cho demo website** (cổng 5500, không cần cài thêm gì):
   ```bash
   node demo/serve.mjs
   ```

4. **Mở trình duyệt thử nghiệm**:
   - Mục lục demo: http://localhost:5500/
   - Mộc Miên Florist (hợp lệ): http://localhost:5500/moc-mien/
   - Iron Việt Fitness (hợp lệ): http://localhost:5500/iron-viet/
   - Trang Giả Mạo / Chặn nhúng: http://localhost:5500/unauthorized/

---

## 2. Mã nhúng Widget chuẩn

```html
<script
  src="http://localhost:3000/embed.js"
  data-workspace-id="moc-mien-florist"
  data-public-key="pk_live_moc_mien_florist_98f12"
  async>
</script>
```

- `embed.js` (nằm ở `frontend/public/embed.js`) tự đọc `data-workspace-id` và `data-public-key`, trích xuất tên miền máy chủ nhúng (`host_domain`), và truyền vào URL widget iframe.
- Backend `GET /api/chat/widget-config` xác thực cặp `(workspace_id, public_key, domain)` từ `mock_apis/data/<workspace_id>/widget.json`. Khóa sai hoặc tên miền ngoài Allowlist sẽ bị từ chối 100%.

---

## 3. Các tính năng W1 – W5 được hoàn thiện

- **W1 (Minh bạch AI)**: Header ghi rõ trạng thái trợ lý AI và tin nhắn chào đầu tiên thông báo rõ khách hàng đang trò chuyện với AI kèm hướng dẫn bấm nút "Gặp nhân viên" để gửi yêu cầu hỗ trợ (de_tai_03 §1.5; BizCare §6).
- **W2 (Streaming/Typing & Menu Popup Telegram)**: Hiệu ứng typing/streaming sống động khi trợ lý đang suy nghĩ và trả lời. Nút **☰ Menu** mở popup phân nhánh fix cứng câu trả lời chuẩn để khách chọn nhanh không cần đi qua regex, kèm thanh gợi ý nhanh.
- **W3 (Giữ phiên khi tải lại)**: Lưu trạng thái phiên (`sessionId`, lịch sử tin nhắn, trạng thái đóng/mở) trong `localStorage`. Tải lại trang (F5) không mất hội thoại. Kèm nút "Cuộc trò chuyện mới" để bắt đầu phiên mới sạch sẽ.
- **W4 (Yêu cầu hỗ trợ tạo Ticket)**: Bấm nút "Gặp nhân viên" trên Header hoặc Quick Replies mở modal tạo Ticket hỗ trợ qua `TicketService.create_ticket()` (BizCare §1.4.3). Hệ thống tạo ticket mã `TK...` với `channel=widget` và chuyển thẳng vào Inbox nhân viên (`/staff/inbox`, `P3-T14 I1`), tuyệt đối KHÔNG handoff trực tiếp (BizCare §1.4.2).
- **W5 (Website mẫu)**: Doanh nghiệp mẫu hư cấu nhúng widget hoạt động mượt mà. Trang `demo/unauthorized/` chứng minh khả năng chặn nhúng trái phép khi sai khóa hoặc ngoài Allowlist.
