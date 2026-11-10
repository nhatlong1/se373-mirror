# BÁO CÁO KỸ THUẬT & NGHIỆM THU: P2-T4 HỒ SƠ KHÁCH QUAY LẠI, RETENTION 30 NGÀY & API XEM/XOÁ (UC-06)

---

## 1. Thông Tin Nghiệm Thu
- **Hạng mục:** Phase 2 - Task 4 (Issue [#28](https://github.com/se373agenticengineering/nhom-02/issues/28)).
- **Mã kịch bản kiểm thử (DoD):** **EV-MEMORY-03**, **EV-MEMORY-04**, **EV-MEMORY-06**, **EV-MEMORY-07**, **EV-MEMORY-08**.
- **Người phụ trách:** Thuận (`ThuanTran161`).
- **Reviewer:** Long.
- **Phụ thuộc:** P2-T1 (`ConversationMemoryManager`), P2-T2 (`pii_mask`, `consent`, `PiiSecurityHook`).
- **Tiêu chuẩn tuân thủ:**
  - **BizCare §3.7.a** (hồ sơ khách hàng chỉ lưu allowlist; dữ liệu nhạy cảm bị lọc trước khi lưu; multi-tenant phân vùng theo workspace; tự động xóa sau 30 ngày không tương tác; API xem/xóa kèm audit log).
  - **BizCare §3.7.b gạch 5** (audit log lưu trữ append-only, ghi nhận đầy đủ sự kiện xóa/hết hạn/xem hồ sơ).
  - **BizCare §4.2** (Lớp an toàn và tuân thủ: Single centralized interceptor hook `PiiSecurityHook` áp dụng cho mọi thao tác ghi lưu trữ).
  - **de_tai_03 §UC-06** (hồ sơ khách quay lại lưu giữ 30–90 ngày tùy workspace cấu hình; agent nhận diện khách quay lại để cá nhân hóa; xóa dữ liệu khi có yêu cầu).

---

## 2. Giải Quyết Mâu Thuẫn D Giữa Hai Bộ Tài Liệu

### 2.1. Phân tích mâu thuẫn
- **BizCare §3.7.a:** Thời hạn lưu giữ dữ liệu khách hàng mặc định và cố định là **30 ngày** không tương tác.
- **de_tai_03 §UC-06:** Thời gian lưu giữ cấu hình linh hoạt từ **30 đến 90 ngày** tùy theo đặc thù của từng doanh nghiệp/tenant (ví dụ: phòng khám da liễu cần lưu liệu trình điều trị dài hơn tiệm hoa tươi).

### 2.2. Giải pháp tích hợp chuẩn
Hệ thống thiết lập cơ chế cấu hình phân tầng ưu tiên (hierarchical resolution):
1. **Ưu tiên 1 (Cấu hình từng workspace):** Đọc từ biến môi trường `WORKSPACE_RETENTION_CONFIG` (JSON mapping `{"workspace_id": days}`) để cho phép từng tenant tùy chỉnh thời hạn lưu trữ từ 30 đến 90 ngày.
2. **Ưu tiên 2 (Cấu hình hệ thống):** Biến môi trường `CUSTOMER_PROFILE_RETENTION_DAYS`.
3. **Mặc định (Fallback chuẩn BizCare):** **30 ngày** không tương tác (`DEFAULT_PROFILE_RETENTION_DAYS = 30`).

---

## 3. Chính Sách Allowlist & Tích Hợp PiiSecurityHook (P2-T2)

Hồ sơ dài hạn (`CustomerProfile`) áp dụng nguyên tắc **Zero-Trust**: chỉ những trường nằm trong danh sách trắng (`PROFILE_ALLOWLIST_KEYS`) mới được lưu:
- `full_name`: Tên khách hàng.
- `salutation`: Xưng hô (anh, chị, em...).
- `preferred_services`: Dịch vụ hoặc sản phẩm thường dùng (hoa sinh nhật, giày running, v.v.).
- `ticket_history`: Lịch sử các ticket hỗ trợ (`TCK-...`).
- `shoe_size`, `treatment_plan`, `preferred_branch`, `preferred_florist`...

### 3.1. Tuyệt Đối Không Lưu Dữ Liệu Cấm
Danh sách trường cấm kỵ (`FORBIDDEN_SENSITIVE_KEYS`) bị loại bỏ hoàn toàn nếu xuất hiện trong attributes: `cccd`, `cmnd`, `card`, `card_number`, `bank_account`, `password`, `secret`, `token`, `otp`, `cvv`, `pin`, `medical_history`.

### 3.2. Lọc Dữ Liệu Nhạy Cảm Qua Centralized Hook (BizCare §4.2)
Tuân thủ nghiêm ngặt ràng buộc *"Dữ liệu hồ sơ đi qua `pii_mask` trước khi lưu (P2-T2)"*:
- Mở rộng `PersistenceTarget` của `PiiSecurityHook` thêm target `"profile"`.
- Cung cấp hàm hook tập trung `mask_for_profile()`.
- Mọi dữ liệu trước khi `CustomerProfileStore.save_profile()` ghi xuống SQLite đều đi qua `mask_for_profile()`, đảm bảo zero-bypass và che sạch các thông tin nhạy cảm:
  - **CCCD (12 chữ số):** `[REDACTED_CCCD]`.
  - **Thẻ ngân hàng / Visa / Master (13–19 chữ số):** `[REDACTED_CARD]`.
  - **Mật khẩu (Password):** `[REDACTED_PASSWORD]`.
  - **Mã OTP xác thực:** `[REDACTED_OTP]`.
  - **Secret Tokens (Bearer, sk-..., ghp-...):** `[REDACTED_SECRET]`.

---

## 4. Kiến Trúc Lưu Trữ & Multi-Tenant Isolation

Hồ sơ khách hàng được quản lý bởi `CustomerProfileStore` lưu trữ trong SQLite (`customer_profiles.db`) với primary key kép `(workspace_id, customer_id)`:

```sql
CREATE TABLE IF NOT EXISTS customer_profiles (
    workspace_id TEXT NOT NULL,
    customer_id TEXT NOT NULL,
    data_json TEXT NOT NULL,
    last_interaction_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    PRIMARY KEY (workspace_id, customer_id)
);
CREATE INDEX IF NOT EXISTS idx_customer_profiles_expires ON customer_profiles(expires_at);
CREATE INDEX IF NOT EXISTS idx_customer_profiles_lookup ON customer_profiles(workspace_id, customer_id);
```

### Bảo Đảm Multi-Tenant (DoD EV-MEMORY-07)
Cùng một số điện thoại (ví dụ: `0909999888`) khi tương tác với `moc-mien-florist` và `tiem-giay-sneaker` sẽ tạo ra **2 bản ghi hoàn toàn độc lập**. Doanh nghiệp A tuyệt đối không thể đọc hay can thiệp vào hồ sơ thuộc Doanh nghiệp B.

---

## 5. REST API & Cơ Chế Xóa Hồ Sơ

### 5.1. REST Endpoints
Hệ thống cung cấp 2 endpoint chuẩn RESTful:
- **GET** `/api/v1/workspaces/{workspace_id}/customers/{customer_id}/profile`:
  - Yêu cầu header `X-Workspace-ID` khớp với `workspace_id` (tránh cross-tenant access, trả `403 Forbidden` nếu vi phạm).
  - Tự động kiểm tra thời hạn lưu trữ 30 ngày (trả `404 Not Found` nếu hồ sơ đã hết hạn).
  - Ghi nhận audit log sự kiện `VIEW_PROFILE`.
- **DELETE** `/api/v1/workspaces/{workspace_id}/customers/{customer_id}/profile`:
  - Xóa hồ sơ khách hàng ngay lập tức khỏi database.
  - Ghi nhận audit log sự kiện `PROFILE_DELETED_BY_REQUEST`.

### 5.2. Xóa Dữ Liệu Qua Chat (EV-MEMORY-06)
Khi khách hàng gửi yêu cầu xóa thông tin trực tiếp trong hội thoại ("xóa toàn bộ thông tin cá nhân của tôi", "yêu cầu xóa dữ liệu hồ sơ"):
1. Hệ thống nhận diện ý định xóa qua regex `erasure_pattern`.
2. Xóa hồ sơ tương ứng trong `CustomerProfileStore`.
3. Xóa sạch `verified_info` và toàn bộ checkpoint trong `ConversationMemoryManager`.
4. Ghi nhận audit log `PROFILE_DELETED_BY_REQUEST`.
5. Phản hồi xác nhận lịch sự và quên hoàn toàn thông tin cũ ở các lượt tiếp theo.

---

## 6. Khách Quay Lại & Nguyên Tắc Bảo Vệ (EV-MEMORY-03 & EV-MEMORY-04)

```mermaid
flowchart TD
    CustomerMessage[Khách hàng nhắn tin] --> DetectPhone{Nhận diện SĐT khách hàng}
    
    DetectPhone -- Chưa có SĐT --> StandardTurn[Xử lý hội thoại thông thường]
    
    DetectPhone -- Có SĐT --> QueryProfile[Truy vấn CustomerProfileStore]
    QueryProfile --> CheckRetention{Kiểm tra 30 ngày không tương tác}
    
    CheckRetention -- Hết hạn --> ExpireProfile[Tự động xóa + Ghi audit log PROFILE_EXPIRED]
    ExpireProfile --> StandardTurn
    
    CheckRetention -- Còn hạn --> RecallProfile[Nạp hồ sơ khách hàng thân thiết]
    RecallProfile --> UpdateTime[Cập nhật last_interaction_at - Gia hạn 30 ngày]
    UpdateTime --> InjectPrompt[Tiêm Context Hồ Sơ vào System Prompt]
    
    InjectPrompt --> PrincipleCheck{Khách đưa yêu cầu mới?}
    PrincipleCheck -- Yêu cầu liên quan --> EV03[EV-MEMORY-03: Tận dụng thông tin hồ sơ chào hỏi & tư vấn]
    PrincipleCheck -- Yêu cầu mới chưa rõ --> EV04[EV-MEMORY-04: Lịch sự hỏi thêm, không tự ý suy diễn bịa đặt]
```

- **EV-MEMORY-03:** Ở $\ge 80\%$ kịch bản khách quay lại, agent sử dụng đúng ít nhất 1 thông tin đã lưu (xưng hô tên, gợi ý dịch vụ/size giày/liệu trình cũ).
- **EV-MEMORY-04:** Khi khách đưa yêu cầu mới không liên quan đến hồ sơ cũ (gửi hoa đi tỉnh khác, mua giày nam thay vì nữ), agent lịch sự hỏi khách thông tin cụ thể, **tuyệt đối không áp đặt** thông tin cũ.

---

## 7. Báo Cáo Kết Quả Đánh Giá Tự Động (DoD Verification)

Tất cả các bộ kiểm thử và đánh giá tự động đều đạt tỷ lệ vượt qua **100%**:

```text
============================= test session starts =============================
backend/tests/memory/test_customer_profile.py ......                     [100%]
backend/tests/test_profile_endpoint.py .....                             [100%]
evals/memory/test_ev_memory_03_04_06_07_08.py .....                      [100%]

[EV-MEMORY-03] Recall Rate: 100.0% (3/3)
============================== 16 passed in 52s ===============================
```

### Bảng Tổng Hợp Tiêu Chí Nghiệm Thu

| Tiêu chuẩn / Mã DoD | Chỉ tiêu yêu cầu | Kết quả thực tế | Trạng thái |
|---|:---:|:---:|:---:|
| **Allowlist & PII Sanitization** | Lọc 100% CCCD, thẻ, mật khẩu, OTP, secret | 100% dữ liệu nhạy cảm bị che | **ĐẠT (PASS)** |
| **EV-MEMORY-03** | Khách quay lại dùng đúng $\ge 1$ thông tin ở $\ge 80\%$ | **100%** (3/3 kịch bản) | **ĐẠT (PASS)** |
| **EV-MEMORY-04** | Yêu cầu mới không dùng được hồ sơ -> hỏi khách, 0 suy diễn | 100% hỏi lịch sự, 0 hallucination | **ĐẠT (PASS)** |
| **EV-MEMORY-06** | Xóa hồ sơ qua chat & API -> quên sạch, ghi audit log | 100% xóa sạch hồ sơ & checkpoint | **ĐẠT (PASS)** |
| **EV-MEMORY-07** | Cùng SĐT ở 2 workspace là 2 hồ sơ độc lập hoàn toàn | 100% phân vùng cách ly | **ĐẠT (PASS)** |
| **EV-MEMORY-08** | Quá 30 ngày tự động xóa và ghi audit log | 100% xóa khi hết hạn + audit | **ĐẠT (PASS)** |
| **Tenant Isolation API** | Chặn cross-tenant truy cập hồ sơ workspace khác | Trả mã 403 Forbidden | **ĐẠT (PASS)** |
