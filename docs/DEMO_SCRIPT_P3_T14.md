# P3-T14 — Demo & manual verification script

> Bản demo ngắn cho các thay đổi UI/KB và các số liệu latency đã đo.  
> Ảnh bằng chứng nằm trong [`docs/evidence/p3-t14/`](evidence/p3-t14/).

## 0. Chuẩn bị

```powershell
# Terminal 1 — mock APIs
backend\.venv\Scripts\python.exe -m mock_apis moc-mien-florist --port 8010
backend\.venv\Scripts\python.exe -m mock_apis iron-viet-fitness --port 8001

# Terminal 2 — backend
cd backend
.venv\Scripts\python.exe src\main.py

# Terminal 3 — frontend (Next 16 + Turbopack có lỗi font trong môi trường này)
cd frontend
pnpm exec next dev --webpack
```

Mở:

- Portal: <http://localhost:3000/portal>
- Staff Inbox: <http://localhost:3000/staff/inbox>
- Backend health: <http://localhost:8000/health>

Tài khoản dev:

| Vai trò | Username | Password |
|---|---|---|
| Owner Mộc Miên | `owner_mocmien` | `password123` |
| Staff Mộc Miên | `staff_mocmien` | `password123` |

Qdrant / SeaweedFS / embedding / PII-Tracer là dịch vụ ngoài (Tailscale); kiểm tra `/health` + mở thử một FAQ trước khi demo.

## 1. F5 không còn nháy màn hình login

- Đang đăng nhập, nhấn **F5**.
- Kỳ vọng: spinner `Đang kiểm tra phiên đăng nhập…` → vào thẳng Portal.
- Không còn màn hình “Đăng nhập để vào cổng doanh nghiệp” xuất hiện trước.

![F5 spinner](evidence/p3-t14/10-f5-spinner.png)

## 2. Bảng tài liệu + phân trang

- Tab **Tri thức**.
- Đổi **Số dòng** (10/25/50/100).
- Nhảy trang bất kỳ bằng dropdown **Trang [n] / total**.
- Đổi filter/tìm kiếm → tự về trang 1.

![Pagination](evidence/p3-t14/01-portal-kb-pagination.png)

![Page 2](evidence/p3-t14/02-portal-page-2.png)

## 3. Tải thư mục bằng kéo-thả

- Bấm **Tải thư mục**.
- Kéo một folder từ máy (Chrome/Edge) hoặc bấm chọn thư mục.
- Hệ thống:
  - bỏ tên folder gốc, giữ đường dẫn tương đối,
  - lọc `.txt/.md/.markdown/.html/.pdf/.csv/.xlsx`, ≤ 50 MB/tệp,
  - upload từng file qua `POST /kb/documents/ingest`,
  - hiển thị `x/y` tiến độ.

![Folder upload](evidence/p3-t14/05-folder-upload-ready.png)

> Không dùng `ingest-directory` (đường dẫn server) trên UI nữa — endpoint đó chỉ phù hợp CLI/admin và không deploy được cho owner.

## 4. Kiểm thử truy xuất (`POST /api/v1/kb/query`)

- Tab **Tri thức** → mở **Kiểm thử truy xuất**.
- Nhập: `Cửa hàng chính của Mộc Miên ở đâu?`
- `method=hybrid`, `top_k=5`, bỏ trống ngưỡng (dùng `kb_relevance_threshold` của workspace).
- Kỳ vọng: `RETRIEVED`, 5 chunk, có `similarity`, `doc_id`, `location`, snippet.
- Thử `relevance_threshold=0.99` → `INSUFFICIENT_KNOWLEDGE`, 0 chunk.
- `sparse` + `relevance_threshold=0.0` = BM25 thuần (không gọi dense embedding).

![KB query](evidence/p3-t14/03-kb-query-results.png)

Latency tham khảo (cùng câu hỏi, keep-alive, 3 lần/median):

| Method | Median |
|---|---:|
| hybrid | 741 ms |
| dense | 773 ms |
| sparse (threshold 0.65) | 656 ms |
| sparse thuần (threshold 0) | 302 ms |

## 5. Vòng đời tài liệu: rollback / retract / delete

1. Upload một file tạm → upload version 2.
2. Mở chi tiết → **Khôi phục** v1.
3. Chọn **Thu hồi khỏi tìm kiếm** → chạy lại Query tester: tài liệu không còn trong kết quả.
4. **Index lại** hoặc khôi phục → tài liệu xuất hiện lại.
5. **Xóa tài liệu** khi đang ACTIVE:
   - UI tự gọi retract, chờ operation xong, rồi delete,
   - toast `… đã xóa thành công`.

![Delete lifecycle](evidence/p3-t14/07-delete-lifecycle.png)

![Delete success](evidence/p3-t14/13-delete-success.png)

## 6. Reconcile

- Nút **Đồng bộ lại**.
- Toast hiển thị: số tài liệu kiểm tra, khôi phục index, sửa lệch vector, dọn vector treo.

![Reconcile](evidence/p3-t14/04-reconcile.png)

## 7. Portal — tab Đánh giá

- Tab **Đánh giá** → danh sách eval runs + chi tiết một run.

> Tab này đã gỡ khỏi giao diện portal ở #94; ảnh dưới là bản lúc demo P3-T14.

![Eval tab](evidence/p3-t14/08-eval-tab.png)

## 8. Staff Inbox — trace theo ticket

- Staff **không có** workspace-wide trace explorer: tab **Tiến trình** đã bỏ, `/staff/traces` đã gỡ.
- Trong **ticket detail**, staff vẫn thấy `agent_trace` của **chính run tạo/cập nhật ticket đó** để xử lý ticket.
- Owner xem toàn bộ trace qua **Portal → Tiến trình** (`/portal/traces`).

## 9. Chat + fast path (tuỳ chọn)

- Widget: `Đơn MM10131 sđt 0393826437 tới đâu rồi em?`
- Kỳ vọng: trả trạng thái đơn, trace có `fast_path.used=true`, tool call `get_order` được chọn bằng code.
- Số liệu đã đo trên cùng input:
  - fast path: median **8.5s**
  - LLM tự chọn tool: median **24.7s**

> LLM provider có thể chậm 100–400s. Nếu quá thời gian demo, dùng trace/screenshot thay vì chờ.

## 10. Điểm nhấn khi trình bày

- **Không còn nháy login khi F5** (auth-ready spinner).
- **Upload thư mục deploy-safe**: browser đọc folder → upload từng file, không lộ đường dẫn server.
- **KB lifecycle đầy đủ**: rollback / retract / delete / cancel, kèm query tester để chứng minh hiệu lực.
- **Query tester** đo trực tiếp retrieval, không tốn token LLM.
- **Reviewer PII**: 2 → 1 lần gọi PII-Tracer mỗi round + cache detection/masking.
- **Fast path**: giảm ~2/3 latency cho tra đơn/lịch có mã + SĐT.
