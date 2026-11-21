# Kịch bản Demo Portal Khối Tri thức Doanh nghiệp (P3-T10)

Tài liệu này hướng dẫn chạy thử nghiệm và kiểm tra nghiệm thu (DoD) đầy đủ cho **Issue #55 [P3-T10] Portal Khối Tri thức: Đăng ký/Workspace, Tải Tài liệu, Trạng thái Index, Sửa FAQ/Policy** trên BizCare Helpdesk.

---

## 1. Tổng quan 5 màn hình Portal (S1 – S5)

Hệ thống cung cấp giao diện Portal tại đường dẫn `/portal` dành riêng cho **Chủ doanh nghiệp (Owner)**:
- **S1 (Đăng ký / Workspace / RBAC)**: Đăng ký tài khoản, Đăng nhập (Bearer token thực, không có auto-login hay header bypass), Tạo Workspace doanh nghiệp (tự động khởi tạo `agent.yaml`, `policy.yaml`, `brand_voice.md`, `widget.json` và S3 bucket `ws-<workspace_id>`), chuyển đổi workspace, kiểm soát phân quyền RBAC (chặn truy cập chưa xác thực với HTTP 401, chặn `staff`/`customer` và truy cập chéo workspace với HTTP 403 Forbidden trên toàn bộ `/api/v1/kb/*`).
- **S2 (Danh sách & Chi tiết tài liệu)**: Xem danh mục tài liệu phân lập theo workspace, tìm kiếm không dùng regex, lọc theo 4 nhóm định dạng và trạng thái index, xem chi tiết metadata (`DocumentManifest` + `DocumentMetadata` theo từng version) và lịch sử các phiên bản.
- **S3 (Tải tài liệu)**: Tải lên tài liệu thuộc đúng 4 nhóm định dạng (`Plaintext`: `.txt`, `.md`, `.html`; `PDF`: `.pdf`; `Bảng`: `.csv`, `.xlsx`). Từ chối tệp rỗng (0 bytes) và từ chối tệp trùng lặp mã băm SHA-256; ghi nhận người tải (`actor`) và thời điểm (`created_at`).
- **S4 (Trạng thái Index)**: Theo dõi tiến trình chỉ mục thời gian thực (`pending`, `indexing`, `indexed`, `failed`, `retracted`) cùng `error_reason` khi lỗi và poll `/api/v1/kb/operations/{op_id}`.
- **S5 (Sửa FAQ / Chính sách)**: Trình soạn thảo trực quan cho phép chỉnh sửa nội dung FAQ/chính sách, tự động sinh phiên bản mới, giữ nguyên phiên bản cũ trong lịch sử (`superseded`), kích hoạt tái lập chỉ mục (reindex) tự động và truy vấn nhật ký kiểm toán qua `GET /api/v1/kb/documents/{doc_id}/audit`.

---

## 2. Chuẩn bị môi trường

### 2.1. Khởi động Backend
```bash
# Tại thư mục gốc dự án D:\P1-T7 (từ thư mục backend/ hoặc đặt PYTHONPATH=backend/src)
.venv\Scripts\python.exe -m uvicorn --app-dir backend/src main:app --reload --port 8000
```
Backend Swagger Docs sẵn sàng tại: `http://localhost:8000/docs`.

### 2.2. Khởi động Frontend
```bash
cd frontend
npm.cmd run dev
```
Giao diện BizCare sẵn sàng tại: `http://localhost:3000`.

---

## 3. Các bước kiểm thử chi tiết từng kịch bản

### Kịch bản 1: S1 — Kiểm tra Đăng nhập, Đăng ký & RBAC
1. Truy cập `http://localhost:3000/portal`.
2. Hộp thoại Đăng nhập/Đăng ký mở ra (không auto-login):
   - **Tài khoản mẫu Owner có sẵn (`backend/src/services/auth_fixtures.json`)**:
     - Tên đăng nhập: `owner_mocmien` (hoặc `owner_ironviet`)
     - Mật khẩu: `password123`
     - Workspace mặc định: `moc-mien-florist` (hoặc `iron-viet-fitness`)
   - **Thử đăng nhập tài khoản Staff / Customer**:
     - Tên đăng nhập: `staff_mocmien` (hoặc `customer_mocmien`) / Mật khẩu: `password123`
     - **Kết quả**: Giao diện hiển thị màn hình **403 - Quyền truy cập bị từ chối** và mọi request API `/api/v1/kb/*` trả về HTTP 403.
   - **Đăng ký tài khoản Owner mới**:
     - Chọn tab "Đăng ký Doanh nghiệp".
     - Nhập Username, Email, Mật khẩu, Chọn vai trò `owner`, nhập tên Doanh nghiệp ban đầu (VD: `Tiệm Cà Phê Mùa Thu`) — hệ thống tự gợi ý slug `tiem-ca-phe-mua-thu` (không dùng regex).
     - Bấm "Hoàn tất đăng ký": Hệ thống tự động tạo tài khoản, sinh workspace + cấu hình `mock_apis/data/<workspace_id>/` và chuyển phiên làm việc.
   - **Tạo thêm Workspace**:
     - Chọn tab "+ Tạo Workspace".
     - Nhập tên: `Tiệm Hoa Lan`, slug: `tiem-hoa-lan`, hotline: `0909123456`.
     - Bấm "Khởi tạo Workspace": Gọi `POST /api/v1/workspaces`, cấp phát file cấu hình và cập nhật dropdown workspace.

### Kịch bản 2: S2 & S4 — Xem danh sách tài liệu & Trạng thái Index
1. Trên thanh tiêu đề Portal, chọn workspace `moc-mien-florist`.
2. Quan sát bảng tài liệu (`GET /api/v1/kb/documents`):
   - Hiển thị Mã tài liệu, Nhóm định dạng (Plaintext, PDF, Bảng), Phiên bản (`v1`, `v2`), Trạng thái index S4 (`indexed`, `indexing`, `pending`, `failed` kèm `error_reason`).
3. Sử dụng thanh tìm kiếm (lọc pure string, không regex), bộ lọc định dạng và bộ lọc trạng thái index.
4. Nhấn **"Chi tiết"** của một tài liệu:
   - Ngăn kéo (Drawer) gọi song song `/documents/{doc_id}`, `/documents/{doc_id}/versions` và `/documents/{doc_id}/audit`.
   - Hiển thị metadata (`filename`, `size_bytes`, `created_by`, `updated_at`, `sha256`), bảng lịch sử phiên bản (`active`/`superseded`/`retracted`), xem trước nội dung từng phiên bản và dòng thời gian **Nhật ký kiểm toán (Audit Log)**.

### Kịch bản 3: S3 — Tải tài liệu & Kiểm tra ràng buộc tệp rỗng/trùng lặp
1. Nhấn **"➕ Tải tài liệu"**.
2. **Thử tải tệp rỗng (0 bytes)**: Hệ thống chặn ngay với thông báo từ chối tệp rỗng.
3. **Thử tải tệp định dạng không được hỗ trợ** (`.exe`, `.zip`, ...): Bị từ chối rõ ràng ở cả UI và `POST /api/v1/kb/documents/ingest`.
4. **Tải tệp hợp lệ** (`.txt`, `.md`, `.html`, `.pdf`, `.csv`, `.xlsx`): Trả về `202 Accepted` kèm `OperationHandle` (`op_id`), Portal tự poll `/operations/{op_id}` và cập nhật trạng thái index S4.
5. **Thử tải lại chính tệp đó (Trùng lặp SHA-256)**: Backend trả về `400 Bad Request` kèm thông báo trùng SHA-256.

### Kịch bản 4: S5 — Xem & Sửa nội dung FAQ/Chính sách, Reindex tự động
1. Tại danh sách tài liệu, chọn tài liệu Plaintext/Markdown và bấm **"Sửa FAQ"**.
2. Thử lưu khi chưa sửa gì: Cảnh báo trùng nội dung (SHA-256 trùng khớp).
3. Chỉnh sửa nội dung mới và bấm **"💾 Lưu thay đổi & Kích hoạt Index lại"**:
   - Ghi nhận người sửa (`actor`), tạo version mới `v(k+1)`, giữ nguyên bản cũ trong lịch sử và kích hoạt reindex.
4. Mở lại **"Chi tiết"**:
   - Kiểm tra cả phiên bản cũ `v1` và bản mới `v2` trong bảng lịch sử, đối chiếu nội dung từng bản và xác nhận **Audit Log** ghi nhận đầy đủ sự kiện kèm người thực hiện & thời điểm.

### Kịch bản 5: Kiểm tra Cô lập Workspace & Chặn Spoof Header
1. Gửi request tới `/api/v1/kb/documents` không kèm Bearer token (kể cả khi gửi giả header `X-User-Role: owner`): Backend từ chối với **HTTP 401 Unauthorized**.
2. Đăng nhập với `owner_mocmien`, gửi request với `X-Workspace-ID: iron-viet-fitness`: Backend từ chối cả route đọc lẫn route ghi với **HTTP 403 Forbidden**.

---

## 4. Chạy Tự động Toàn bộ Test Suite

```bash
.venv\Scripts\pytest.exe backend/tests/portal/ backend/tests/knowledge/test_knowledge_routes_read.py backend/tests/knowledge/test_knowledge_routes_mutating.py backend/tests/knowledge/test_knowledge_routes_query.py backend/tests/knowledge/test_document_store.py -v
```
- Tất cả mã nguồn mới/sửa đổi trên nhánh `P3-T10` tuân thủ **ZERO REGEX**, qua kiểm tra `check_hardcoded_config.py`, `detect-secrets-hook.exe`, `ruff check`, `pytest` và `next build`.
