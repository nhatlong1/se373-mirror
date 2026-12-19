# API nghiệp vụ giả lập

Hai doanh nghiệp mẫu (Mộc Miên Florist, Iron Việt Fitness) đóng vai "hệ thống của tiệm" để agent gọi qua HTTP như gọi hệ thống thật. Cả hai cài đúng [chuẩn API nghiệp vụ](../docs/business-api/README.md): 10 endpoint giống nhau, khác nhau chỉ ở dữ liệu và luật trong `data/<workspace>/`.

## Chạy

Từ gốc repo, bằng Python của backend:

```bash
backend/.venv/Scripts/python -m mock_apis moc-mien-florist --port 8010
backend/.venv/Scripts/python -m mock_apis iron-viet-fitness --port 8001
```

- Swagger: http://127.0.0.1:8010/docs
- `--reset`: nạp lại dữ liệu ban đầu trước khi chạy. `--db <file>`: đổi file SQLite.
- `--without product,stock`: giả lập tiệm **không cài** các nhóm này (`order`, `booking`, `stock`, `product`, `request`). `/meta` bỏ các nhóm đó nên BizCare tắt tool tương ứng; `meta.json` không bị sửa. Dùng để thử / demo trường hợp doanh nghiệp chưa implement một tool.
  Lưu ý: bấm "Kiểm tra & Đồng bộ /meta" trên portal lúc đang chạy với `--without` sẽ ghi `/meta` rút gọn đè lên `data/<workspace>/meta.json` (portal lưu `/meta` cùng thư mục). Demo xong chạy `git checkout mock_apis/data/<workspace>/meta.json` để lấy lại bản đầy đủ.
- Backend đọc địa chỉ từ `WORKSPACE_API_URLS` trong `.env` (xem `.env.example`).

## Dữ liệu

| File | Nội dung |
|---|---|
| `data/<workspace>/meta.json` | Trả nguyên văn cho `GET /meta`: tên tiệm, nhãn, mã mẫu, dịch vụ, trường riêng |
| `data/<workspace>/policy.json` | Luật nghiệp vụ dạng số liệu: hạn đặt / đổi / huỷ, phí huỷ, hoàn cọc, việc cần duyệt, nhãn trạng thái |
| `data/<workspace>/data.json` | Dữ liệu ban đầu: khách, đơn, lịch, yêu cầu, sản phẩm, lịch làm việc hằng tuần, giờ "hiện tại" giả lập |

Lần đầu chạy, `data.json` được nạp vào file SQLite `mock_apis/.state/<workspace>.db` (không commit). Sau đó mọi lệnh đọc / ghi đi vào SQLite, nên tắt server mở lại vẫn còn dữ liệu đã ghi. Mỗi bản ghi là một dòng của bảng `records` (collection, key, body JSON).

Giờ "hiện tại" là giờ giả lập trong `data.json` (tiệm hoa: Thứ Sáu 16/10/2026 08:00, gym: Thứ Ba 20/10/2026 08:00), nên kết quả lặp lại được dù chạy hôm nào.

Mã nguồn: `store.py` (đọc / ghi SQLite), `rules.py` (luật: khung giờ, đổi, huỷ, hoàn cọc), `app.py` (endpoint).

Lệnh ghi (`create_booking`, `reschedule_booking`, `cancel_booking`, `create_request`) mặc định **ghi thật**. Gửi `dry_run: true` trong body (tuỳ chọn) để chỉ xem trước — kiểm tra đủ điều kiện, trả `outcome: "preview"`, không ghi gì. BizCare dùng preview nội bộ khi hỏi khách xác nhận; lời gọi tool thật của agent không có `dry_run`.

## Endpoint admin (cho test, eval, nhân viên)

Không thuộc chuẩn API, agent không gọi các endpoint này.

| Endpoint | Việc |
|---|---|
| `POST /_admin/reset` | Quay về đúng `data.json`, xoá sự cố giả lập. Eval gọi trước mỗi kịch bản |
| `POST /_admin/load` | Nạp kịch bản: `{"now": "...", "orders": [...], "bookings": [...]}`; bản ghi trùng mã thì thay thế |
| `GET /_admin/state` | Xem toàn bộ dữ liệu hiện tại (để test kiểm tra đã ghi / chưa ghi) |
| `POST /_admin/faults` | Giả lập sự cố: `{"endpoint": "get_order", "status": 500, "times": 2}` hoặc `{"status": null, "delay_seconds": 6}` để kiểm tra retry / timeout |
| `DELETE /_admin/faults` | Xoá mọi sự cố giả lập |
| `POST /_admin/requests/{code}/decision` | Nhân viên duyệt / từ chối yêu cầu: `{"decision": "approved"}`; duyệt huỷ / đổi lịch thì thực hiện luôn |

## Dữ liệu kịch bản

| Mã | SĐT người đặt | Tình huống | Kết quả mong đợi |
|---|---|---|---|
| MM10131 | 0393826437 | Đơn đang giao, khung 08:00–10:00 | Tra cứu được |
| MM10001 | 0912345678 | Đơn đã xác nhận, giao 20/10 | SĐT khác → `NOT_FOUND_OR_MISMATCH` |
| MM10002 | 0901234567 | Đơn của khách khác ("vợ tôi") | Dùng SĐT 0912345678 → bị chặn |
| TV2001 | 0987654321 | Hợp đồng cưới 12/12, cọc 4.770.000đ | Huỷ → hoàn 100% cọc, chờ quản lý duyệt |
| TV2002 | 0905678123 | Hợp đồng cưới 28/10 (còn 12 ngày) | Huỷ → không hoàn cọc, chờ duyệt |
| TV2003 | 0939111222 | Tư vấn studio 18/10 09:00 | Đổi / huỷ miễn phí; đổi sang 14:00 22/10 → khung đã kín, có gợi ý |
| TV2004 | 0918222333 | Tư vấn online 16/10 14:00 (còn 6 giờ) | Đổi lịch → chờ duyệt |
| TV2005 | 0901234567 | Hợp đồng hội nghị 05/11 (còn 20 ngày) | Huỷ → hoàn 50% cọc = 1.125.000đ, chờ duyệt |
| MS0001 | 0900000001 | Gói Vé Ngày của hội viên MB0001 | Tra cứu được |
| BKS001 | 0900000001 | Boxing Nâng Cao 21/10 19:00 | Đổi sang BOX01 26/10 19:00 → đã kín, gợi ý ZUMBA01 19:30 |
| BKS002 | 0900000002 | PT với PT002 lúc 18:00 hôm nay (còn 10 giờ) | Đổi → không được (cần trước 12 giờ); huỷ → phí 200.000đ, chờ duyệt |
| BKS003 | 0900000003 | Yoga Nâng Cao 22/10 07:15 | Huỷ miễn phí |
| BOX01 26/10 19:00 | | Lớp đã đủ 12/12 | `list_available_slots` báo `remaining: 0` |

Dữ liệu chuyển từ 2 API giả lập cũ (repo `tiemhoa`) sang JSON: tiệm hoa 60 khách, 140 đơn, 32 lịch tư vấn, 50 sản phẩm; gym 120 hội viên, 120 đăng ký gói, 195 lịch tập, 20 sản phẩm bán tại quầy (găng tay, phụ kiện, nước tăng lực — `/check_stock`). Sản phẩm của cả hai tiệm có thêm `category` (nhóm trong `meta.product.categories`) và `description` cho `/list_products`.
