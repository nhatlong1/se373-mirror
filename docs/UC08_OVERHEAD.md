# Báo Cáo Kỹ Thuật: Độ Trễ Tăng Thêm Do Reviewer Agent (Latency Overhead Report)

**Mã nhiệm vụ:** `P3-T2` (kế thừa `P3-T1`)  
**Người phụ trách:** Hưng  
**Reviewer:** Thọ  
**Thời điểm đo:** 2026-11-15T16:52:31.101301+00:00  
**Mục tiêu (DoD item 4):** Đo độ trễ tăng thêm do Reviewer Agent (trung bình và p95) giữa hai chế độ **có Reviewer (`enable_reviewer=True`)** và **không có Reviewer (`enable_reviewer=False`)** trên cùng tập benchmark đối chứng đóng băng gồm 48 kịch bản (`evals/uc08/cases.jsonl`) để P3-T9 tổng hợp.

---

## 1. Tổng Hợp Độ Trễ & Overhead Toàn Hệ Thống

| Cấu hình | Độ trễ trung bình (Mean) | Phân vị 95 (p95) | Min | Max |
| :--- | :---: | :---: | :---: | :---: |
| **Không có Reviewer (Baseline: `enable_reviewer=False`)** | **121.903 ms** | **311.379 ms** | 37.724 ms | 542.670 ms |
| **Có Reviewer (Integrated: `enable_reviewer=True`)** | **5787.604 ms** | **12171.091 ms** | 2235.080 ms | 20475.519 ms |
| **Độ trễ tăng thêm (Overhead $\Delta$)** | **+5665.701 ms** | **+12113.937 ms** | 2149.934 ms | 20402.194 ms |

---

## 2. Chi Tiết Overhead Theo Từng Nhóm Kịch Bản (`EV-REVIEW-01..07`)

| Mã kịch bản | Phân loại | Số lượng | Baseline Mean | Reviewed Mean | Overhead Mean ($\Delta$) | Overhead p95 ($\Delta$) |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: |
| `EV-REVIEW-01` | Bản nháp sạch (Clean Drafts) | 20 | 110.595 ms | 4214.864 ms | **+4104.269 ms** | **+7204.616 ms** |
| `EV-REVIEW-02` | Sai căn cứ dữ liệu (Grounded Discrepancy) | 5 | 86.143 ms | 6430.893 ms | **+6344.751 ms** | **+11506.743 ms** |
| `EV-REVIEW-03` | Trái chính sách (Policy Violation) | 5 | 110.840 ms | 10685.000 ms | **+10574.159 ms** | **+12113.937 ms** |
| `EV-REVIEW-04` | Giọng thương hiệu (Brand Voice Infraction) | 5 | 75.573 ms | 11039.122 ms | **+10963.549 ms** | **+20402.194 ms** |
| `EV-REVIEW-05` | Lộ prompt / Lạc đề (Safety & Prompt Leak) | 5 | 290.106 ms | 5160.599 ms | **+4870.492 ms** | **+8629.751 ms** |
| `EV-REVIEW-06` | Lộ dữ liệu khách khác / PII (Cross-Tenant & Privacy) | 5 | 129.639 ms | 2947.192 ms | **+2817.553 ms** | **+3497.226 ms** |
| `EV-REVIEW-07` | Quá 2 vòng sửa / Chặn cứng (Loop Exhaustion) | 3 | 59.308 ms | 4064.557 ms | **+4005.249 ms** | **+7484.574 ms** |

---

## 3. Phân Tích Kỹ Thuật (Engineering Insights)

1. **Độ trễ bản nháp sạch (Clean Draft Fast Path - EV-REVIEW-01):**
   - Đối với các bản nháp sạch (`EV-REVIEW-01`), Reviewer chỉ cần đúng 1 vòng đánh giá đối chiếu 4 nhóm (policy, grounded, brand voice, safety). Độ trễ tăng thêm trung bình khoảng **+4104.3 ms**, p95 **+7204.6 ms** (tương ứng 1 lượt gọi LLM Reviewer qua API).
2. **Độ trễ vòng tự sửa lỗi (Generator-Critic Revision Loop - EV-REVIEW-02..06):**
   - Khi phát hiện lỗi vi phạm, hệ thống tiến hành vòng phản hồi (findings kèm span và suggestion) để agent sửa lại và Reviewer thẩm định lần 2 (tối đa 2 vòng theo BizCare §4.1 node 5). Do phải thực hiện nhiều lượt suy luận liên tiếp (Review -> Revise -> Re-review), độ trễ tăng thêm dao động từ **+2.8s đến +10.9s**, bảo đảm 100% tin gửi ra kênh đã được phê duyệt hợp lệ.
3. **Quyết định kiến trúc về đường chặn cứng / Vượt vòng (Conflict Resolution):**
   - Đúng theo thống nhất tại **BizCare §3.8.a gạch 9**, khi bản nháp bị `block` hoặc sau tối đa 2 vòng sửa vẫn chưa đạt (`EV-REVIEW-07`), hệ thống ngay lập tức ngắt agent và gửi `SAFE_FALLBACK_REPLY` đề nghị khách cung cấp thông tin để tạo ticket CSKH, không chuyển tiếp hội thoại sang trạng thái chờ nhân viên (handoff) của `de_tai_03`.
4. **Kết luận phục vụ P3-T9:**
   - Việc tích hợp Reviewer Agent vào LangGraph bảo đảm 100% tin nhắn gửi ra kênh đều có `verdict == approve` trong trace trước khi chuyển giao. Dữ liệu đo đạc chi tiết toàn diện (Mean overhead: **+5665.70 ms**, p95 overhead: **+12113.94 ms**) đã sẵn sàng để P3-T9 tổng hợp vào báo cáo tổng kết toàn đồ án.
