# BÁO CÁO KỸ THUẬT & NGHIỆM THU: UC-06 SHORT-TERM MEMORY & CHECKPOINTER PERSISTENCE

---

## 1. Tổng quan & Mục tiêu Kỹ thuật

- **Môn học:** SE373 — Kỹ thuật xây dựng hệ thống Agentic AI.
- **Hệ thống:** Trợ lý CSKH Helpdesk Agent đa doanh nghiệp BizCare.
- **Thành viên phụ trách:** Thuận (Dev 4).
- **Mảng kiến thức đảm nhiệm theo Rubric:**
  - **K4 (Memory, state, context):** Quản lý trạng thái, bộ nhớ hội thoại ngắn hạn qua LangGraph checkpointer, ngữ cảnh không bị mất khi khởi động lại.
  - **K8 (Security, governance, observability):** Che dữ liệu nhạy cảm (PII masking), cô lập đa doanh nghiệp (tenant isolation), kiểm soát truy cập và audit log.
- **Use Case:** **UC-06 — Bộ nhớ hội thoại nhiều lượt và hồ sơ khách quay lại (Phần Short-term Memory & Checkpointer)**.
- **Kịch bản nghiệm thu trọng tâm (DoD):** **EV-MEMORY-02 — Khởi động lại server giữa chừng, lượt sau giữ đúng ngữ cảnh và không hỏi lại thông tin đã xác minh**.

---

## 2. Kiến trúc Giải pháp Kỹ thuật

Hệ thống sử dụng **LangGraph native SqliteSaver checkpointer** (`langgraph.checkpoint.sqlite`) theo đúng yêu cầu chuẩn hóa của đề tài, không sử dụng định dạng serialization tự chế.

### 2.1. Sơ đồ Luồng Thực thi & Lưu trữ Checkpoint

```mermaid
sequenceDiagram
    autonumber
    actor Customer as Khách hàng
    participant API as FastAPI /chat/message
    participant Agent as UC03Agent
    participant Memory as ConversationMemoryManager
    participant Sanitizer as PII Sanitizer
    participant Checkpoint as SqliteSaver (checkpoints.db)
    participant LLM as LLM Model

    Customer->>API: Gửi tin nhắn (Mã đơn + SĐT)
    API->>Memory: build_thread_id(workspace_id, session_id)
    API->>Agent: agent.run(message, session_id)
    Agent->>Memory: load_state(session_id)
    Memory->>Checkpoint: checkpointer.get(thread_id)
    Checkpoint-->>Memory: Checkpoint data
    Memory-->>Agent: ConversationState (verified_info, intent)
    Agent->>LLM: Gắn Context Guidance (Không hỏi lại)
    LLM-->>Agent: Quyết định gọi tool get_order
    Agent->>Agent: Chạy tool, xác minh khách & đơn
    Agent->>Sanitizer: mask_for_checkpoint + apply_extra_patterns_backstop(state + messages)
    Sanitizer-->>Memory: Trạng thái đã che 100% PII
    Memory->>Checkpoint: checkpointer.put(thread_id, clean_state)
    Agent-->>API: Phản hồi + verified_info
    API-->>Customer: Trả lời kết quả đơn hàng
```

### 2.2. Các Trường Dữ liệu State cốt lõi (Core State Schema)

Đối tượng `ConversationState` và state channel của LangGraph quản lý tối thiểu các thông tin:
1. `messages`: Lịch sử các lượt đối thoại gần nhất (đã lọc bỏ SystemMessage trùng lặp).
2. `primary_intent`: Ý định đang xử lý (`order_status`, `booking_management`, v.v.).
3. `verified_info`: Từ điển thông tin đã được xác minh thành công (ví dụ: `order_code: "MM10131"`, `customer_name: "Quách Yến Thảo"`, `phone: "[REDACTED_PHONE]"`).
4. `next_step`: Trạng thái hành động đang chờ xác nhận hoặc bước tiếp theo.
5. `turn_count`: Số lượt hội thoại đã thực thi trong phiên.
6. `workspace_id` & `conversation_id`: Định danh ngữ cảnh và phiên giao dịch.

---

## 3. Ba Ràng buộc Bắt buộc (Strict Constraints)

### 3.1. Cô lập Đa doanh nghiệp Tuyệt đối (Multi-tenant Workspace Isolation)
- **Định danh luồng (Thread ID):** Được xây dựng tất định theo quy tắc:
  $$\text{thread\_id} = f"\{\text{workspace\_id}\}:\{\text{conversation\_id}\}"$$
- **Phân vùng vật lý:** Mỗi doanh nghiệp sở hữu cơ sở dữ liệu SQLite checkpoint hoàn toàn tách biệt:
  - `data/checkpoints/moc-mien-florist/checkpoints.db`
  - `data/checkpoints/iron-viet-fitness/checkpoints.db`
- **Chốt chặn phân quyền (`assert_tenant_access`):** Mọi thao tác đọc/ghi state đều xác thực `requester_workspace_id == target_workspace_id`. Nếu phát hiện truy cập chéo, hệ thống lập tức ném lỗi:
  `PermissionError("Access Denied: Cross-workspace state access is strictly forbidden.")`

### 3.2. An toàn Thông tin & Che PII trước khi Lưu (Pre-checkpoint Sanitization)
- Toàn bộ nội dung tin nhắn, tham số tool calls, và các trường `verified_info` bắt buộc phải đi qua `mask_for_checkpoint` và `apply_extra_patterns_backstop` **TRƯỚC KHI** gọi lệnh `checkpointer.put()`.
- Tiêu chuẩn làm sạch (Zero Leaks):
  - Số CCCD (12 chữ số) $\rightarrow$ `[REDACTED_CCCD]`
  - Số thẻ ngân hàng (13-19 chữ số) $\rightarrow$ `[REDACTED_CARD]`
  - Mã OTP (4-6 chữ số) $\rightarrow$ `[REDACTED_OTP]`
  - Mật khẩu $\rightarrow$ `[REDACTED_PASSWORD]`
  - Secret Keys (`sk-...`, `ghp_...`, `EAAG...`, `Bearer ...`) $\rightarrow$ `[REDACTED_SECRET]`
- Quét regex nhị phân trực tiếp trên file `.db` cam kết **0 chuỗi nhạy cảm** tồn tại trên đĩa.

### 3.3. Khả năng Phục hồi sau Khởi động lại (Server Restart Resilience)
- Khi tiến trình server bị tắt hoặc khởi động lại (restart/crash midway):
  - Lượt tương tác tiếp theo đọc lại checkpoint từ SQLite dựa trên `thread_id`.
  - Hệ thống tự động phát hiện `is_resumed = True`.
  - Khối chỉ dẫn ngữ cảnh (`[THÔNG TIN ĐÃ XÁC MINH TRƯỚC ĐÓ - KHÔNG HỎI LẠI]`) được tự động tiêm vào System Prompt của Agent, ràng buộc LLM không được hỏi lại mã đơn hoặc số điện thoại đã xác thực.

---

## 4. Kết quả Đánh giá & Tiêu chí Nghiệm thu (DoD Verification)

Bảng kết quả nghiệm thu theo các tiêu chí của Đề cương Phase 2 và Rubric SE373:

| STT | Tiêu chí nghiệm thu (DoD) | Kịch bản kiểm thử | Kết quả thực tế | Trạng thái |
|:---:|:---|:---|:---:|:---:|
| 1 | **EV-MEMORY-02: Server Restart Persistence** | `evals/memory/test_restart_persistence.py` | **10 / 10 passed (100%)** | **ĐẠT (100%)** |
| 2 | **Regex Audit trên SQLite Checkpoint File** | `backend/tests/security/test_checkpoint_regex_audit.py` | **0 PII / Secret vi phạm** | **ĐẠT (100%)** |
| 3 | **Trace Linkage (`run_id` liên kết `conv_id` + `ws_id`)** | `backend/tests/integration/test_memory_restart.py` | **100% trace gắn đủ định danh** | **ĐẠT (100%)** |
| 4 | **Cô lập dữ liệu Đa doanh nghiệp (Multi-tenant)** | `backend/tests/memory/test_thread.py`, `test_manager.py` | **Chặn 100% truy cập chéo** | **ĐẠT (100%)** |
| 5 | **Bảo toàn chức năng Agent Loop UC-03** | `backend/tests/test_agent_memory_resume.py` | **3 / 3 passed** | **ĐẠT (100%)** |

---

## 5. Hướng dẫn Chạy Kiểm thử & Đánh giá (Verification Commands)

### 5.1. Chạy Bộ Đánh giá Tự động EV-MEMORY-02 (10 kịch bản)
```bash
.venv\Scripts\python.exe evals/memory/test_restart_persistence.py
```
*Kết quả xuất ra màn hình:*
```text
Loaded 10 EV-MEMORY-02 evaluation cases.
[PASS] EV-MEM-02-01: resumed=True, verified=True, zero_pii=True
[PASS] EV-MEM-02-02: resumed=True, verified=True, zero_pii=True
[PASS] EV-MEM-02-03: resumed=True, verified=True, zero_pii=True
[PASS] EV-MEM-02-04: resumed=True, verified=True, zero_pii=True
[PASS] EV-MEM-02-05: resumed=True, verified=True, zero_pii=True
[PASS] EV-MEM-02-06: resumed=True, verified=True, zero_pii=True
[PASS] EV-MEM-02-07: resumed=True, verified=True, zero_pii=True
[PASS] EV-MEM-02-08: resumed=True, verified=True, zero_pii=True
[PASS] EV-MEM-02-09: resumed=True, verified=True, zero_pii=True
[PASS] EV-MEM-02-10: resumed=True, verified=True, zero_pii=True

Final Result: 100% PASSED
```

### 5.2. Chạy Kiểm thử Tích hợp & Kiểm tra Bảo mật Regex Audit
```bash
# 1. Kiểm thử đơn vị module memory
.venv\Scripts\pytest.exe backend/tests/memory -v

# 2. Kiểm thử luồng khôi phục sau restart của Agent
.venv\Scripts\pytest.exe backend/tests/test_agent_memory_resume.py -v

# 3. Kiểm thử tích hợp End-to-End
.venv\Scripts\pytest.exe backend/tests/integration/test_memory_restart.py -v

# 4. Kiểm thử quét bảo mật Regex Audit trên file SQLite
.venv\Scripts\pytest.exe backend/tests/security/test_checkpoint_regex_audit.py -v
```

### 5.3. Kiểm tra Chuẩn Định dạng Mã nguồn (Ruff Linter)
```bash
.venv\Scripts\ruff.exe check backend/src/memory backend/tests/memory evals/memory
```
*(Kết quả: `All checks passed!`)*
