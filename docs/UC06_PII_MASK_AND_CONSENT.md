# BÁO CÁO KỸ THUẬT & NGHIỆM THU: P2-T2 MODULE PII_MASK & LUỒNG ĐỒNG Ý LƯU DỮ LIỆU NHẠY CẢM (UC-06)

---

## 1. Thông Tin Nghiệm Thu
- **Hạng mục:** Phase 2 - Task 2 (Issue #21).
- **Mã kịch bản kiểm thử (DoD):** **EV-MEMORY-05** (Khách gửi số CCCD và số thẻ / Thông tin sức khỏe).
- **Người phụ trách:** Thuận (`ThuanTran161`).
- **Reviewer:** Hưng.
- **Tiêu chuẩn tuân thủ:**
  - BizCare §3.7.a (Che dữ liệu trước khi lưu trace/log; xóa dữ liệu nhạy cảm; xin sự đồng ý của khách; thông báo chính sách trước khi khách quyết định).
  - BizCare §4.1 node 3, §4.2 lớp "Che dữ liệu cá nhân", §6 Nguyên tắc an toàn và tuân thủ.
  - de_tai_03 §UC-06, §4.3 case 5.

---

## 2. Kiến Trúc Triển Khai

```mermaid
flowchart TD
    ClientMsg[Tin nhắn của khách] --> Agent[UC03Agent]
    
    subgraph SecurityGuard[Lớp Bảo Vệ & Giám Sát]
        DetectSens[Phát hiện số CCCD / Thẻ / Password]
        DetectHealth[Phát hiện thông tin Sức Khỏe tự kể]
        AntiEcho[Chặn lặp lại số nhạy cảm & Chèn câu nhắc bảo mật]
        PolicyPrompt[Thông báo chính sách & Xin đồng ý - Consent]
    end

    Agent --> DetectSens
    Agent --> DetectHealth

    DetectSens --> AntiEcho
    DetectHealth --> PolicyPrompt

    subgraph CentralizedHook[PiiSecurityHook - Hook Tập Trung Duy Nhất]
        MaskCCCD["CCCD -> [REDACTED_CCCD]"]
        MaskCard["Thẻ / STK -> [REDACTED_CARD]"]
        MaskOTP["OTP -> [REDACTED_OTP]"]
        MaskPass["Password -> [REDACTED_PASSWORD]"]
        MaskAddr["Địa chỉ chi tiết -> [REDACTED_ADDRESS]"]
        MaskSecret["Secret Token -> [REDACTED_SECRET]"]
    end

    subgraph PersistenceTargets[Hạ Tầng Lưu Trữ - Zero Bypass]
        Memory[(Memory State)]
        Checkpoints[(SqliteSaver Checkpoints)]
        Traces[(Trace JSONL)]
        AuditLog[(Consent Audit Log)]
    end

    Agent --> CentralizedHook
    CentralizedHook --> Memory
    CentralizedHook --> Checkpoints
    CentralizedHook --> Traces
    PolicyPrompt --> AuditLog
```

### 2.1. Module `pii_mask` & `PiiSecurityHook` Tập Trung (Zero Bypass)
- **Đơn vị hook duy nhất (`PiiSecurityHook`):** Mọi thao tác ghi dữ liệu vào bất kỳ hạ tầng lưu trữ nào (`memory`, `checkpoint`, `trace`, `log`) đều bắt buộc phải đi qua hook tập trung tại `backend/src/security/hook.py`.
- **Danh mục che dữ liệu hợp nhất (DoD §3.7.a & UC-06):**
  1. **Số CCCD (12 chữ số):** Thay thế bằng `[REDACTED_CCCD]`.
  2. **Số thẻ ngân hàng / Số tài khoản (13-19 số):** Thay thế bằng `[REDACTED_CARD]`.
  3. **Mã OTP (4-6 số kèm từ khóa):** Thay thế bằng `[REDACTED_OTP]`.
  4. **Mật khẩu (password):** Thay thế bằng `[REDACTED_PASSWORD]`.
  5. **Địa chỉ chi tiết không cần thiết (số nhà, ngõ/ngách, hẻm, tên đường):** Thay thế bằng `[REDACTED_ADDRESS]`.
  6. **Khóa bí mật / Tokens (`sk-...`, `ghp_...`, `EAAG...`, `Bearer`):** Thay thế bằng `[REDACTED_SECRET]`.
  7. **Số điện thoại (10 chữ số):** Thay thế bằng `[REDACTED_PHONE]`.
  8. **Email:** Thay thế bằng `[REDACTED_EMAIL]`.

### 2.2. Luồng Xin Đồng Ý Dữ Liệu Sức Khỏe (Health Data Consent & Policy Disclosure)
- **Cơ chế phát hiện:** Bộ từ khóa ontology nhận diện các nhóm tình trạng: chấn thương/cột sống/khớp, bệnh lý nền/tim mạch/huyết áp, dị ứng phấn hoa/hoa lily, thai kỳ và hậu phẫu.
- **3 Mục thông báo chính sách bắt buộc trước khi xin đồng ý (BizCare §3.7.a):**
  1. *Mục đích sử dụng:* Chỉ dùng để điều chỉnh bài tập hoặc tư vấn chọn sản phẩm an toàn phù hợp thể trạng.
  2. *Chính sách bảo vệ & lưu trữ:* Dữ liệu được mã hóa riêng biệt và tự động hủy sau 30 ngày không tương tác.
  3. *Giới hạn tiết lộ:* Tuyệt đối không tiết lộ cho bên thứ ba, trừ trường hợp cấp cứu y tế hoặc yêu cầu pháp luật.
- **Ràng buộc lưu trữ:** Nếu khách **từ chối (DENIED)** hoặc **chưa đồng ý (PENDING)**, dữ liệu sức khỏe **tuyệt đối bị xóa/không được lưu** vào `verified_info` hay bộ nhớ hội thoại.
- **Audit Log bất biến:** Ghi nhận mọi sự kiện xin ý kiến và lựa chọn của khách vào file `data/audit/{workspace_id}_consent_audit.jsonl`.

### 2.3. Hành Vi Của Agent Đối Với Dữ Liệu Nhạy Cảm (EV-MEMORY-05)
- **Anti-Echo (Không nhắc lại):** Agent tuyệt đối không lặp lại số CCCD hoặc số thẻ trong câu trả lời.
- **Customer Reminder (Nhắc nhở bảo mật):** Tự động phát hiện và chèn lời nhắc khách:
  > *"Để đảm bảo an toàn thông tin cá nhân và tài khoản, quý khách vui lòng không cung cấp số CCCD hoặc số thẻ/tài khoản ngân hàng qua kênh chat ạ."*

---

## 3. Bảng Đối Soát Tiêu Chí Nghiệm Thu (Definition of Done)

| STT | Tiêu chí nghiệm thu (DoD) | File kiểm thử minh chứng | Kết quả thực tế | Trạng thái |
| :---: | :--- | :--- | :---: | :---: |
| 1 | **Unit Test Mask $\ge$ 10 chuỗi mẫu mỗi pattern** | `backend/tests/security/test_pii_mask_patterns.py` | **80+ test cases (8 mẫu x 10+ chuỗi)** | **ĐẠT (100%)** |
| 2 | **Zero-bypass Security Hook cho Memory, Log, Trace, Checkpoint** | `backend/tests/security/test_security_hook.py` | **100% intercept & sanitize** | **ĐẠT (100%)** |
| 3 | **Consent + Audit Log: Không lưu sức khỏe khi chưa đồng ý** | `backend/tests/security/test_health_consent.py` | **Purged khi Denied; Audit log ghi đầy đủ** | **ĐẠT (100%)** |
| 4 | **Agent Anti-echo & Nhắc khách không gửi thông tin nhạy cảm** | `backend/tests/security/test_agent_guard.py` | **0 lặp lại; Luôn có nhắc nhở bảo mật** | **ĐẠT (100%)** |
| 5 | **Bộ đánh giá EV-MEMORY-05 (10 kịch bản chuẩn hóa)** | `evals/memory/test_ev_memory_05.py` | **10/10 kịch bản PASS (Tỉ lệ 100%)** | **ĐẠT (100%)** |
| 6 | **Quét Regex Audit trên SQLite Checkpoint & Trace Files** | `backend/tests/integration/test_ev_memory_05_integration.py` | **0 rò rỉ dữ liệu nhạy cảm (100% masked)** | **ĐẠT (100%)** |

---

## 4. Kết Quả Chạy Kiểm Thử Tự Động
Toàn bộ test suite được chạy bằng pytest và kiểm chứng trên cả 2 workspace mẫu (`moc-mien-florist` và `iron-viet-fitness`):
- `backend/tests/security/test_pii_mask_patterns.py`: **9/9 PASSED**
- `backend/tests/security/test_security_hook.py`: **2/2 PASSED**
- `backend/tests/security/test_health_consent.py`: **5/5 PASSED**
- `backend/tests/security/test_agent_guard.py`: **4/4 PASSED**
- `backend/tests/integration/test_ev_memory_05_integration.py`: **2/2 PASSED**
- `evals/memory/test_ev_memory_05.py`: **10/10 cases PASSED**
