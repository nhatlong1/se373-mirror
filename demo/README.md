# Demo nhúng chat widget

Hai website mẫu của **doanh nghiệp hư cấu**. Mỗi trang chỉ dán **1 thẻ `<script>`** để nhúng widget, không tự viết iframe.

| Trang | workspace_id |
|---|---|
| `moc-mien/index.html` – Mộc Miên Florist (tiệm hoa) | `moc-mien-florist` |
| `iron-viet/index.html` – Iron Việt Fitness (phòng gym) | `iron-viet-fitness` |

## Cách chạy

1. Chạy widget (cổng 3000):

   ```bash
   cd frontend
   pnpm install
   pnpm dev
   ```

2. Mở terminal khác, đứng ở thư mục gốc repo, chạy server tĩnh cho demo (cổng 5500, không cần cài thêm gì):

   ```bash
   node demo/serve.mjs
   ```

3. Mở trình duyệt:
   - Mục lục: http://localhost:5500/
   - Mộc Miên Florist: http://localhost:5500/moc-mien/
   - Iron Việt Fitness: http://localhost:5500/iron-viet/

Cổng 5500 bị chiếm thì đổi cổng: `$env:PORT=5600; node demo/serve.mjs` (PowerShell).

> Vì sao không mở thẳng file `index.html`? Mở qua `http://` thì website và widget nằm ở 2 địa chỉ khác nhau
> (cổng 5500 và 3000), giống hệt khi doanh nghiệp nhúng widget vào website thật.

## Mã nhúng

```html
<script src="http://localhost:3000/embed.js" data-workspace-id="moc-mien-florist" async></script>
```

- `embed.js` (nằm ở `frontend/public/embed.js`) tự lấy địa chỉ widget từ `src` của thẻ script, nên khi deploy chỉ cần đổi `src`.
- Mã nhúng chỉ chứa `workspace_id` công khai, không có khoá bí mật nào.
- Dán thẻ script 2 lần vẫn chỉ có 1 widget.

## Thử nhanh

- Bấm nút tròn ở góc phải dưới để mở, nút `─` để thu nhỏ. Lúc thu nhỏ, iframe chỉ còn cỡ nút tròn nên không che website.
- Muốn widget trả lời thật (agent + LLM) thì phải chạy đủ mock API và backend: xem README ở gốc repo, mục 6.1. Kịch bản tin nhắn mẫu: `docs/PHASE2.md` mục 5.
- Tải lại trang (F5): lịch sử chat vẫn còn. Mở trang của tiệm kia: lịch sử riêng, không lẫn.
- Màn hình điện thoại: F12 → bật Device Toolbar (Ctrl+Shift+M) → chọn máy có chiều rộng < 480px → mở widget sẽ chiếm toàn màn hình.

## Lưu ý

- Mộc Miên Florist và Iron Việt Fitness là doanh nghiệp hư cấu; trang chỉ dùng thông tin nhóm đã chốt (tên, hotline, giờ hotline, Zalo). Các khối "Nội dung mẫu" chỉ để giữ chỗ.
- `serve.mjs` chỉ dùng để chạy demo trên máy (chỉ nghe `127.0.0.1`), không dùng cho production.
