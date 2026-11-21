# BÁO CÁO KỸ THUẬT & NGHIỆM THU: P2-T3 COMPACTION HỘI THOẠI DÀI & VALIDATOR TÓM TẮT NGỮ CẢNH (UC-06)

---

## 1. Thông Tin Nghiệm Thu
- **Hạng mục:** Phase 2 - Task 3 (Issue #24).
- **Mã kịch bản kiểm thử (DoD):** **EV-MEMORY-01** (Compaction hội thoại dài & Validator tóm tắt ngữ cảnh).
- **Người phụ trách:** Thuận (`ThuanTran161`).
- **Reviewer:** Hoàng.
- **Phụ thuộc:** P2-T1 (`ConversationMemoryManager`, `SqliteSaver` checkpointer).
- **Tiêu chuẩn tuân thủ:**
  - **BizCare §3.7.a** (gạch 2–4: tóm tắt khi vượt ngưỡng; đủ 5 mục BizCare; validator trước khi thay thế; thiếu -> giữ nguyên lịch sử cũ + ghi log/trace lỗi).
  - **BizCare §3.7.b gạch 2** (100% bản tóm tắt sau compaction giữ đủ năm mục theo hàm kiểm tra tự động).
  - **BizCare §3.1 & EV-MEMORY-01 (§3.7.c)** (kịch bản hội thoại dài $\ge 40$ tin nhắn).
  - **de_tai_03 §UC-06** (ngưỡng do nhóm đặt; danh sách mục kết thúc bằng *"bước tiếp theo"*).

---

## 2. Giải Quyết Mâu Thuẫn A Giữa Hai Bộ Đặc Tả

### 2.1. Phân tích mâu thuẫn
- **BizCare §3.7.a (gạch 3):** Bản tóm tắt phải gồm 5 mục:
  1. Nhu cầu hiện tại của khách
  2. Thông tin đã xác minh
  3. Việc đã làm
  4. Việc đang chờ
  5. Việc đang làm
- **de_tai_03 §UC-06:** Danh sách tóm tắt gồm 5 mục và bắt buộc kết thúc bằng:
  - *"Bước tiếp theo"*.

### 2.2. Giải pháp tích hợp chuẩn (6 mục đầy đủ)
Hệ thống chuẩn hoá cấu trúc `ContextSummary` gồm **6 mục bắt buộc**, bao hàm trọn vẹn 5 mục của BizCare và bổ sung mục thứ 6 theo de_tai_03:

| STT | Tên mục | Khóa dữ liệu | Ý nghĩa nghiệp vụ |
|:---:|---|---|---|
| **1** | **Nhu cầu hiện tại của khách** | `customer_need` | Yêu cầu, nguyện vọng hoặc vấn đề chính khách đang cần xử lý |
| **2** | **Thông tin đã xác minh** | `verified_info` | SĐT, mã đơn (`MM...`), mã lịch hẹn (`BK...`), tên khách hàng |
| **3** | **Việc đã làm** | `completed_actions` | Các tool đã chạy thành công, giải đáp thắc mắc đã gửi |
| **4** | **Việc đang chờ** | `pending_actions` | Mã phiếu hỗ trợ (`TCK-...`), yêu cầu đổi trả, chờ CSKH hoặc quản lý duyệt |
| **5** | **Việc đang làm** | `in_progress_actions` | Thao tác đang xử lý dở dang, đang đối soát dữ liệu với tiệm |
| **6** | **Bước tiếp theo** | `next_step` | Hành động tiếp theo dự kiến cho khách hoặc nhân viên hỗ trợ |

---

## 3. Kiến Trúc & Luồng Xử Lý (Node 7 - State Persistence)

```mermaid
flowchart TD
    TurnEnd[Kết thúc lượt hội thoại - Node 7] --> CheckThreshold{should_compact?<br/>Vượt ngưỡng lượt/tin nhắn?}
    
    CheckThreshold -- Không --> SaveDB[Lưu State & Full Lịch Sử vào Checkpointer DB]
    
    CheckThreshold -- Có --> GenerateSummary[Sinh bản tóm tắt 6 mục<br/>LLM invoke / ContextSummary]
    
    GenerateSummary --> AutoValidator{validate_summary<br/>Hàm kiểm tra tự động}
    
    AutoValidator -- "Không đạt (Thiếu mục / Mất SĐT / Mất Ticket)" --> RejectCompaction[CHẶN THAY THẾ<br/>1. Giữ nguyên 100% lịch sử cũ<br/>2. Ghi cảnh báo trace/log<br/>3. Thay thế count = 0]
    
    AutoValidator -- "Đạt chuẩn 100%" --> AcceptCompaction[CHẤP THUẬN COMPACTION<br/>1. Cắt tỉa tin nhắn cũ, giữ 6 tin nhắn gần nhất<br/>2. Gán SystemMessage tóm tắt ngữ cảnh<br/>3. Lưu summary vào state]
    
    RejectCompaction --> SaveDB
    AcceptCompaction --> SaveDB
    
    SaveDB --> NextTurn[Lượt kế tiếp: Tự động tiêm bản tóm tắt vào System Prompt]
    NextTurn --> NoReask[Agent trả lời chính xác thông tin xác minh & ticket, KHÔNG hỏi lại]
```

### 3.1. Các thành phần chính
1. **`should_compact(workspace_id, turn_count, message_count)`:**
   - Ngưỡng cấu hình theo workspace (`compaction_turn_threshold` / `compaction_message_threshold` trong `agent.yaml` của workspace, hoặc env `COMPACTION_TURN_THRESHOLD=30`, `COMPACTION_MESSAGE_THRESHOLD=40`; xem `docs/CONFIG_AUDIT.md`).
2. **`validate_summary(summary_text, expected_verified_info, expected_pending_tickets)`:**
   - Regex matcher kiểm tra sự hiện diện của toàn bộ 6 tiêu đề mục.
   - Kiểm tra đối soát bảo tồn thông tin: tuyệt đối không được làm rơi số điện thoại, mã đơn/mã lịch, hoặc mã ticket `TCK-...`.
3. **`assert_summary_valid(...)`:**
   - Hàm assertion phục vụ kiểm thử tự động theo BizCare §3.7.b gạch 2.
4. **Phòng vệ Zero-Fault Replacement:**
   - Nếu bản tóm tắt thiếu bất kỳ mục nào hoặc đánh mất thông tin đối soát, hàm `compact_conversation` trả về `compacted=False`, `summary=None`, và bảo tồn 100% mảng tin nhắn cũ.

---

## 4. Kết Quả Kiểm Định Nghiệm Thu (DoD Compliance)

### 4.1. Bảng đối chiếu tiêu chí nghiệm thu

| Tiêu chí DoD | Mô tả yêu cầu | File kiểm định | Kết quả thực tế | Trạng thái |
|---|---|---|:---:|:---:|
| **EV-MEMORY-01** | Kịch bản hội thoại dài $\ge 40$ tin nhắn (BizCare §3.1) vượt ngưỡng -> tóm tắt đủ 6 mục | `evals/memory/test_ev_memory_01.py` | Kịch bản 42 tin nhắn (21 user + 21 agent) kích hoạt compaction | **PASS** |
| **DoD 1 & 2** | 100% bản tóm tắt giữ đủ các mục theo hàm kiểm tra tự động (BizCare §3.7.b gạch 2) | `test_ev_memory_01_long_dialogue_compaction` | 100% đạt chuẩn `assert_summary_valid` | **100% PASS** |
| **DoD 3** | 0 lần thay lịch sử bằng tóm tắt thiếu mục (validator chặn) | `test_ev_memory_01_validator_defense_zero_fault_replacement` | 0 lần thay thế (5/5 trường hợp lỗi bị chặn đứng) | **0 VI PHẠM (PASS)** |
| **DoD 4** | Sau compaction agent vẫn trả lời đúng thông tin xác minh & ticket đang chờ | `test_ev_memory_01_long_dialogue_compaction` | Trả lời chính xác SĐT `0903123456`, mã đơn `MM10131`, ticket `TCK-MM-10131` | **PASS** |

### 4.2. Kết quả chạy kiểm thử tự động
```text
============================= test session starts =============================
backend/tests/memory/test_compaction.py::test_context_summary_structure_contains_all_six_sections PASSED [ 10%]
backend/tests/memory/test_compaction.py::test_validator_accepts_valid_summary PASSED                      [ 20%]
backend/tests/memory/test_compaction.py::test_validator_rejects_missing_sections PASSED                  [ 30%]
backend/tests/memory/test_compaction.py::test_validator_rejects_empty_or_none PASSED                     [ 40%]
backend/tests/memory/test_compaction.py::test_validator_rejects_when_verified_info_is_lost PASSED        [ 50%]
backend/tests/memory/test_compaction.py::test_validator_rejects_when_pending_ticket_is_lost PASSED      [ 60%]
backend/tests/memory/test_compaction.py::test_workspace_compaction_thresholds_configuration PASSED       [ 70%]
backend/tests/memory/test_compaction.py::test_should_compact_logic PASSED                                [ 80%]
backend/tests/memory/test_compaction.py::test_compact_conversation_zero_fault_replacement PASSED          [ 90%]
backend/tests/memory/test_compaction.py::test_uc03_agent_compaction_preserves_context_and_tickets PASSED   [100%]

evals/memory/test_ev_memory_01.py::test_ev_memory_01_long_dialogue_compaction PASSED                    [ 50%]
evals/memory/test_ev_memory_01.py::test_ev_memory_01_validator_defense_zero_fault_replacement PASSED     [100%]

================================== ALL 12 TESTS PASSED ==================================
```

---

## 5. Hướng Dẫn Kiểm Tra Bằng Tay (Manual Verification)

1. **Kiểm tra unit tests:**
   ```powershell
   .\.venv\Scripts\pytest.exe backend/tests/memory/test_compaction.py -v
   ```
2. **Kiểm tra bộ đánh giá EV-MEMORY-01 (hội thoại $\ge 40$ tin nhắn & validator phòng vệ):**
   ```powershell
   .\.venv\Scripts\pytest.exe evals/memory/test_ev_memory_01.py -v
   ```
3. **Kiểm tra tích hợp với kịch bản restart server (EV-MEMORY-02):**
   ```powershell
   .\.venv\Scripts\pytest.exe evals/memory/test_restart_persistence.py -v
   ```
