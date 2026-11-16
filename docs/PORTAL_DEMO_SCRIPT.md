# Kịch bản Demo Portal Khối Tri thức Doanh nghiệp (P3-T10)

Tài liệu này hướng dẫn chạy thử nghiệm và kiểm tra nghiệm thu (DoD) đầy đủ cho **Issue #55 [P3-T10] Portal Khối Tri thức: Đăng ký/Workspace, Tải Tài liệu, Trạng thái Index, Sửa FAQ/Policy** trên BizCare Helpdesk.

---

## 1. Tổng quan 5 màn hình Portal (S1 – S5)

Hệ thống cung cấp giao diện Portal tại đường dẫn `/portal` dành riêng cho **Chủ doanh nghiệp (Owner)**:
- **S1 (Đăng ký / Workspace / RBAC)**: Đăng ký tài khoản, Đăng nhập, Tạo Workspace doanh nghiệp, chuyển đổi workspace, kiểm soát phân quyền RBAC (chặn nghiêm ngặt các vai trò `staff` và `customer` truy cập portal với mã lỗi HTTP 403 Forbidden).
- **S2 (Danh sách & Chi tiết tài liệu)**: Xem danh mục tài liệu phân lập theo workspace, tìm kiếm không dùng regex, lọc theo 4 nhóm định dạng và trạng thái index, xem chi tiết metadata và lịch sử các phiên bản.
- **S3 (Tải tài liệu)**: Tải lên tài liệu thuộc đúng 4 nhóm định dạng (`Plaintext`: `.txt`, `.md`, `.html`; `PDF`: `.pdf`; `Bảng`: `.csv`, `.xlsx`). Từ chối tệp rỗng (0 bytes) và từ chối tệp trùng lặp mã băm SHA-256; ghi nhận người tải và thời điểm.
- **S4 (Trạng thái Index)**: Theo dõi tiến trình chỉ mục thời gian thực (`pending`, `indexing`, `indexed`, `failed` kèm mã lỗi và lý do).
- **S5 (Sửa FAQ / Chính sách)**: Trình soạn thảo trực quan cho phép chỉnh sửa nội dung FAQ/chính sách, tự động sinh phiên bản mới, chuyển phiên bản cũ sang `superseded`, kích hoạt tái lập chỉ mục (reindex) tự động và lưu audit log đầy đủ.

---

## 2. Chuẩn bị môi trường

### 2.1. Khởi động Backend
```bash
# Tại thư mục gốc dự án D:\P1-T7
.\.venv\Scripts\python.exe -m uvicorn main:app --reload --port 8000
```
Backend Swagger Docs sẽ sẵn sàng tại: `http://localhost:8000/docs`.

### 2.2. Khởi động Frontend
```bash
cd frontend
npm run dev
```
Giao diện BizCare sẽ sẵn sàng tại: `http://localhost:3000`.

---

## 3. Các bước kiểm thử chi tiết từng kịch bản

### Kịch bản 1: S1 — Kiểm tra Đăng nhập, Đăng ký & RBAC
1. Truy cập `http://localhost:3000/portal`.
2. Mở hộp thoại Đăng nhập/Đăng ký:
   - **Tài khoản mẫu Owner có sẵn**:
     - Tên đăng nhập: `mocmien_owner`
     - Mật khẩu: `Owner@123`
     - Workspace: `moc-mien-florist`
   - **Thử đăng nhập tài khoản Staff**:
     - Tên đăng nhập: `mocmien_staff`
     - Mật khẩu: `Staff@123`
     - **Kết quả**: Giao diện hiển thị màn hình **403 - Quyền truy cập bị từ chối** ("Portal Khối Tri thức chỉ dành riêng cho Chủ doanh nghiệp...").
   - **Đăng ký tài khoản Owner mới**:
     - Chọn tab "Đăng ký Doanh nghiệp".
     - Nhập Username, Email, Mật khẩu, Chọn vai trò `owner`, nhập tên Doanh nghiệp ban đầu (VD: `Tiệm Cà Phê Mùa Thu`).
     - Bấm "Hoàn tất đăng ký": Hệ thống tự động tạo tài khoản, sinh workspace và chuyển phiên làm việc.
   - **Tạo thêm Workspace**:
     - Chọn tab "+ Tạo Workspace".
     - Nhập tên: `Chi nhánh Quận 1`, hotline: `0909123456`.
     - Bấm "Khởi tạo Workspace": Danh sách dropdown workspace cập nhật ngay lập tức.

### Kịch bản 2: S2 & S4 — Xem danh sách tài liệu & Trạng thái Index
1. Trên thanh tiêu đề Portal, chọn workspace `moc-mien-florist`.
2. Quan sát bảng tài liệu:
   - Hiển thị danh mục tài liệu gồm: Mã tài liệu, Nhóm định dạng (badge tím: Plaintext, badge đỏ: PDF, badge xanh lá: Bảng), Phiên bản hiện tại (`v1`, `v2`), Trạng thái index (`Đã index`, `Đang index`, `Lỗi index`).
3. Sử dụng thanh tìm kiếm và bộ lọc định dạng:
   - Gõ từ khóa tìm kiếm (lọc pure string, không dùng regex).
   - Lọc theo định dạng `Plaintext` hoặc `Bảng`.
4. Nhấn **"Chi tiết"** của một tài liệu (ví dụ: `menu/bang-gia.md` hoặc `policy/doi-tra.txt`):
   - Mở ngăn kéo chi tiết (Drawer) hiển thị metadata: Kích thước tệp, mã băm SHA-256, người khởi tạo, thời điểm tạo.
   - Bảng lịch sử phiên bản hiển thị các bản ghi với trạng thái `active` và `superseded`.
   - Bấm "Xem" tại từng phiên bản để xem trước nội dung văn bản tương ứng.

### Kịch bản 3: S3 — Tải tài liệu & Kiểm tra ràng buộc tệp rỗng/trùng lặp
1. Nhấn nút **"➕ Tải tài liệu"**.
2. **Thử tải tệp rỗng (0 bytes)**:
   - Chọn một tệp có dung lượng 0 bytes.
   - **Kết quả**: Hệ thống chặn ngay lập tức và báo lỗi: `"Tệp rỗng (0 bytes). Hệ thống từ chối tệp rỗng theo BizCare §2.2.c."`
3. **Thử tải tệp định dạng không được hỗ trợ** (ví dụ: `.exe`, `.zip`, `.py`):
   - Chọn tệp `.zip`.
   - **Kết quả**: Hệ thống từ chối: `"Định dạng tệp '.zip' không được hỗ trợ. Chỉ chấp nhận 4 nhóm: Plaintext, PDF, Bảng."`
4. **Tải tệp hợp lệ**:
   - Chọn một tệp `.md`, `.txt`, `.pdf` hoặc `.csv`.
   - Nhập đường dẫn: `policy/quy-dinh-giao-hang.md`.
   - Nhấn "Tải lên & Khởi tạo Index": Tác vụ chuyển vào hàng đợi, hiển thị mã tiến trình `op_id` và cập nhật danh sách.
5. **Thử tải lại chính tệp đó (Trùng lặp SHA-256)**:
   - Chọn lại tệp vừa tải với cùng đường dẫn.
   - **Kết quả**: Hệ thống trả về lỗi 400 Bad Request: `"Tệp tải lên có nội dung trùng khớp hoàn toàn với phiên bản hiện tại (SHA-256 trùng khớp)."`

### Kịch bản 4: S5 — Xem & Sửa nội dung FAQ/Chính sách, Reindex tự động
1. Tại danh sách tài liệu, chọn một tài liệu Plaintext/Markdown (ví dụ: `faq/chinh-sach.md`).
2. Bấm nút **"Sửa FAQ"**:
   - Modal soạn thảo văn bản hiện lên với nội dung hiện tại của phiên bản `v1`.
3. Thử không sửa gì và bấm lưu:
   - Hệ thống cảnh báo: `"Nội dung chỉnh sửa trùng khớp với phiên bản hiện tại (chưa có thay đổi)."`
4. Thêm một dòng mới:
   - Thêm câu hỏi: `### Q: Có giao hàng hỏa tốc trong 2 giờ không? \n A: Có, hỗ trợ hỏa tốc tại nội thành.`
5. Bấm **"💾 Lưu thay đổi & Kích hoạt Index lại"**:
   - Hệ thống ghi nhận người sửa là Owner đang đăng nhập.
   - Tự động tạo phiên bản mới `v2`, chuyển `v1` sang trạng thái `superseded`.
   - Kích hoạt quy trình reindex tài liệu với nội dung mới.
6. Mở lại **"Chi tiết"**:
   - Kiểm tra bảng lịch sử: Đã có thêm phiên bản `v2` (`active`) và phiên bản `v1` (`superseded`).
   - Có thể bấm xem lại nội dung cũ của `v1` và nội dung mới của `v2` trực quan.

### Kịch bản 5: Kiểm tra Cô lập Workspace (Cross-Workspace Denial)
1. Đăng nhập với tài khoản `mocmien_owner` (sở hữu workspace `moc-mien-florist`).
2. Thử truy cập tài liệu hoặc gọi API sửa tài liệu thuộc workspace khác (`iron-viet-fitness`):
   - Kết quả: Hệ thống chặn với lỗi HTTP 403 Forbidden: `"Truy cập chéo workspace bị từ chối: Tài khoản 'mocmien_owner' không có quyền truy cập trên workspace 'iron-viet-fitness'."`

---

## 4. Chạy Tự động Toàn bộ Test Suite

Chạy 14 kịch bản kiểm thử tự động của Portal:
```bash
.\.venv\Scripts\pytest.exe backend/tests/portal -v
```
Kết quả kiểm tra:
- `backend/tests/portal/test_auth_rbac.py`: 6/6 tests PASS (Đăng ký, Đăng nhập, Tạo Workspace, Chặn vai trò Staff/Customer, Chặn truy cập chéo Workspace).
- `backend/tests/portal/test_kb_portal_endpoints.py`: 7/7 tests PASS (Từ chối tệp rỗng, Từ chối định dạng lạ, Từ chối tệp trùng lặp SHA-256, Tải 4 nhóm định dạng, Từ chối sửa rỗng, Từ chối sửa không đổi, Sửa FAQ thành công sinh phiên bản mới & reindex).
- `backend/tests/portal/test_e2e_portal_lifecycle.py`: 1/1 test PASS (Vòng đời hoàn chỉnh từ Đăng ký -> Tạo workspace -> Tải 4 nhóm tệp -> Kiểm tra trạng thái index -> Sửa chính sách -> Tái lập chỉ mục -> Kiểm tra lịch sử v1 & v2 -> Chặn truy cập chéo).

Toàn bộ **14/14 tests Portal** và **27/27 tests Knowledge Base** đều vượt qua 100%.
Build Next.js Frontend (`npm run build`) biên dịch thành công 100% không có cảnh báo hay lỗi kiểu dữ liệu.
Mã nguồn tuân thủ nghiêm ngặt **ZERO REGEX** theo yêu cầu của Reviewer.
