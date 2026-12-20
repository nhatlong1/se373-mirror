# Demo nhúng chat widget (P3-T13)

Website mẫu của **doanh nghiệp hư cấu** (de_tai_03 §5.b; BizCare §2.1). Mỗi trang chỉ dán **1 thẻ `<script>`** để nhúng widget an toàn với Public Key và cơ chế kiểm soát tên miền Allowlist (de_tai_03 §1.5; BizCare §6).

| Trang | workspace_id | Public Key | Allowlist Domain |
|---|---|---|---|
| `moc-mien/index.html` – Mộc Miên Florist | `moc-mien-florist` | `pk_live_moc_mien_florist_98f12` | `localhost`, `127.0.0.1`, `mocmien.vn`, `mocmienflorist.vn`, `tiemhoamocmien.com`, `demo.bizcare.vn` |
| `iron-viet/index.html` – Iron Việt Fitness | `iron-viet-fitness` | `pk_live_iron_viet_fitness_42e61` | `localhost`, `127.0.0.1`, `ironviet.vn`, `ironvietfitness.com`, `demo.bizcare.vn` |
| `unauthorized/index.html` – Giả mạo / Trái phép | `moc-mien-florist` | `pk_live_fake_attacker_invalid_999` | Bị từ chối (401 / 403), hiện cảnh báo bảo mật |

---

## 0. Cấu trúc website mẫu

```
demo/
├── assets/fonts/          # Font tự host (Cormorant Garamond, Be Vietnam Pro, Barlow Condensed – giấy phép SIL OFL)
├── moc-mien/              # Tiệm hoa: tông ấm, thủ công
│   ├── index.html
│   ├── assets/site.css, assets/img/
│   └── chinh-sach/        # chi-nhanh, giao-hang, doi-tra, hoan-tien, thanh-toan, dat-lich-tu-van, bang-gia, huong-dan-cham-soc-hoa
└── iron-viet/             # Phòng gym: tông tối, năng động
    ├── index.html
    ├── assets/site.css, assets/img/
    └── chinh-sach/        # chi-nhanh, goi-tap, goi-pt, huong-dan-dat-lich, huy-lich, hoan-tien, dieu-khoan-hoi-vien, noi-quy
```

- Số liệu trên trang (chi nhánh, sản phẩm, giá, lịch lớp, HLV, quy định đặt/huỷ lịch, mức hoàn cọc) lấy từ `mock_apis/data/<workspace_id>/` (`meta.json`, `data.json`, `policy.json`). Mục nào chỉ có trong tài liệu kho tri thức được để khung "đang cập nhật" (có comment `TODO(#99)` trong HTML) và sẽ bổ sung khi #99 xong.
- Ảnh minh hoạ lấy từ [Unsplash](https://unsplash.com) (Unsplash License, dùng miễn phí), đã nén lại và lưu trong repo để demo chạy được khi không có mạng.
- Góc phải dưới mỗi trang được chừa trống cho chat widget.
- `tools/seed_citation_urls.py` gắn `source_url` của một số tài liệu KB vào các trang `chinh-sach/` ở trên (mặc định `http://localhost:5500`, đổi bằng biến môi trường `DEMO_SITE_BASE`). Một số tài liệu cố ý không có URL để demo thẻ "Tài liệu nội bộ".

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


## 1b. Bảng quản lý đơn hàng & lịch hẹn (demo)

Mỗi website có một trang quản lý **chỉ đọc** cho nhân viên, hiển thị đơn hàng và lịch hẹn đang có trong API giả lập của doanh nghiệp (tự làm mới 5 giây, lịch/đơn mới tạo qua chat hiện nhãn **Mới** ở đầu bảng):

- Mộc Miên: http://localhost:5500/moc-mien/quan-ly/
- Iron Việt: http://localhost:5500/iron-viet/quan-ly/

Cần chạy API giả lập trước (mỗi lệnh một terminal, ở thư mục `nhom-02`):

```powershell
backend\.venv\Scripts\python -m mock_apis moc-mien-florist --port 8010
backend\.venv\Scripts\python -m mock_apis iron-viet-fitness --port 8001
```

`demo/serve.mjs` chuyển tiếp 2 đường GET `/api/<site>/meta` → `/meta` và `/api/<site>/state` → `/_admin/state` của API giả lập (đổi địa chỉ bằng `MOC_MIEN_API`, `IRON_VIET_API`). Trang chỉ dành cho demo trên máy cá nhân vì `/_admin/state` trả toàn bộ dữ liệu giả lập.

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
