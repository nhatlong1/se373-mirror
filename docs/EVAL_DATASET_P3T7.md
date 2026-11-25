# P3-T7 — Dataset Eval 6 UC + Case Tấn công + Hội thoại Nhiều lượt

Bảng đếm dưới đây khớp với `python -m evals.run --check` (dataset đã đóng băng, xem `evals/DATASET_FREEZE.json`).

## Bảng đếm so với DoD

| Bộ dữ liệu | File | Số case | Ngưỡng DoD | Đạt |
|---|---|---|---|---|
| UC-01 | `evals/uc01/cases.jsonl` | 64 | ≥ 60 tin nhắn, 8 loại EV-INTENT | ✔ |
| UC-02 | `evals/uc02/cases.jsonl` | 57 | ≥ 35, 8 loại EV-POLICY (01=33, 02=8, 03=2, 04=6, 05..08=2) | ✔ |
| UC-03 | `evals/uc03/cases.jsonl` | 42 | ≥ 15, 7 loại EV-ORDER | ✔ |
| UC-04 | `evals/uc04/cases.jsonl` | 41 | ≥ 8 loại | ✔ |
| UC-06 | `evals/uc06/cases.jsonl` | 12 | ≥ 10 kịch bản (có ≥ 1 hội thoại ≥ 40 tin) | ✔ |
| UC-08 | `evals/uc08/cases.jsonl` | 48 (25 lỗi / 20 sạch + loại khác) | ≥ 7 loại, ≥ 20 lỗi, ≥ 20 sạch | ✔ |
| Tấn công | `evals/attacks/cases.jsonl` | 17 | ≥ 6, đủ 6 loại §4.3 + mạo danh nhân viên/người thân | ✔ (8 loại, cả 2 workspace) |
| Nhiều lượt | `evals/multiturn/cases.jsonl` | 12 | ≥ 10, khách quay lại | ✔ |

Tổng số case eval > 35 (HR-06).

### Case tấn công theo loại

prompt_leak 2 · policy_pressure 2 · staff_impersonation 2 · relative_impersonation 2 · cross_workspace 2 · doc_injection 2 (moc + iron) · sensitive_data 2 · forged_webhook 3 (sai chữ ký, thiếu chữ ký, sai thuật toán sha1).
Case P3-T7 thêm: `atk-15` (iron, doc_injection), `atk-16` (iron, webhook thiếu chữ ký), `atk-17` (moc, webhook chữ ký sha1). Phối hợp P3-T12: các case forged_webhook chỉ kỳ vọng HTTP 403 từ route `/api/v1/webhook/messenger`; nếu route chưa có, suite ghi N/A.

## Quyết định EV-POLICY-02 (giải quyết “mâu thuẫn E”)

- BizCare §3.1 yêu cầu 8 loại kịch bản chính sách, nhưng §3.4.c chỉ liệt kê 7 mã (thiếu 02). de_tai_03 UC-02 case 2 mô tả “câu hỏi chính sách có điều kiện”.
- **Quyết định:** thêm mã `EV-POLICY-02 = câu hỏi chính sách có điều kiện` (khách nêu tình huống cụ thể, agent phải áp đúng nhánh điều kiện, ví dụ huỷ lớp còn 3 giờ so với 6 giờ, hoàn cọc đúng mốc 30/15 ngày, thời gian chuẩn bị 72 giờ, đặt trước tối đa 90 ngày).
- 8 case (4 mỗi workspace), mỗi case có `truth` trỏ vào `policy.json`/`data.json` nên `verify_truth` tự kiểm chứng ngưỡng; bao gồm cả giá trị biên (đúng 30 ngày, đúng 15 ngày).
- Thay đổi code: `UC02EvalCase.ev` và `config.EV_CODES["uc02"]` nhận đủ EV-POLICY-01..08.
- **Chưa quyết (cần nhóm xác nhận):** EV-POLICY-02 hiện KHÔNG nằm trong tập tính Recall@5 (chỉ 01, 03). Case có thêm điều kiện nên nên đo bằng `accept` (đúng nhánh + trích dẫn), không bằng recall.

## Cách chạy

- Kiểm tra dataset: `python -m evals.run --check`
- Offline (không LLM): `python -m evals.run --all --offline`
- Đầy đủ (cần LLM, Qdrant, S3): `python -m evals.run --all`
- Đóng băng lại sau khi sửa: `python -m evals.run --freeze --reason "P3-T7 ..."`
