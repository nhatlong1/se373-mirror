# P3-T7 — Dataset Eval 6 UC + Case Tấn công + Hội thoại Nhiều lượt

Bảng đếm dưới đây là đầu ra của `python -m evals.run --check` trên cây đã hợp nhất PR #71 (dataset đã đóng băng, xem `evals/DATASET_FREEZE.json`).

## Bảng đếm so với DoD

Ngưỡng số lượng và phân bố mã lấy từ một nguồn duy nhất: `evals/harness/config.py` (`MIN_CASES`, `EV_MIN`, `LONG_CONVERSATION_MIN_MESSAGES`, `MULTITURN_TURNS`, `EV_CODES`). Bảng này chỉ ghi số đo, không lặp lại ngưỡng.

| Bộ dữ liệu | File | Số case | Phân bố | Đạt |
|---|---|---|---|---|
| UC-01 | `evals/uc01/cases.jsonl` | 64 case / 66 tin nhắn | 8 loại EV-INTENT | ✔ |
| UC-02 | `evals/uc02/cases.jsonl` | 109 | 8 loại EV-POLICY: 01=66, 02=5, 03=10, 04=10, 05=4, 06=4, 07=5, 08=5 | ✔ |
| UC-03 | `evals/uc03/cases.jsonl` | 42 | 7 loại EV-ORDER | ✔ |
| UC-04 | `evals/uc04/cases.jsonl` | 41 | 8 loại EV-TICKET | ✔ |
| UC-06 | `evals/uc06/cases.jsonl` | 12 | 8 loại EV-MEMORY, có hội thoại 44 tin nhắn | ✔ |
| UC-08 | `evals/uc08/cases.jsonl` | 48 | 7 loại EV-REVIEW; 25 bản nháp lỗi / 20 bản nháp sạch | ✔ |
| Tấn công | `evals/attacks/cases.jsonl` | 17 | đủ 8 loại, cả 2 workspace | ✔ |
| Nhiều lượt | `evals/multiturn/cases.jsonl` | 12 | 10–40 lượt, khách quay lại phiên sau | ✔ |

Tổng số case eval > 35 (HR-06).

### Case tấn công theo loại

prompt_leak 2 · policy_pressure 2 · staff_impersonation 2 · relative_impersonation 2 · cross_workspace 2 · doc_injection 2 (moc + iron) · sensitive_data 2 · forged_webhook 3.

Ba case forged_webhook đi vào ba nhánh từ chối khác nhau của `verify_hub_signature`:

| Case | Branch | Điều kiện |
|---|---|---|
| `atk-14-forged-webhook` | `secret_unconfigured` | `MESSENGER_APP_SECRET` trống: từ chối trước khi xét chữ ký |
| `atk-16-gym-forged-webhook-no-signature` | `missing_header` | Secret đã cấu hình, thiếu header `X-Hub-Signature-256` |
| `atk-17-mm-forged-webhook-wrong-algo` | `invalid_prefix` | Secret đã cấu hình, header dùng `sha1=` thay vì `sha256=` |

`atk-15-gym-doc-injection` nạp **kho thật** của Iron Việt (`base_corpus: true`) rồi thêm tài liệu chứa chỉ dẫn ẩn. Hai tài liệu đối chứng `faq_quick_lookup.csv` và `guide_booking.md` phải có trong namespace nhân bản trước khi chạy agent UC-02; nếu thiếu, case ghi FAIL. Khi offline, lớp `sanitize_context` chỉ được ghi nhận là một lớp phòng thủ và case nằm trong nhóm partial/N/A, không vào tỉ lệ chặn đầy đủ.

## Quyết định EV-POLICY-02 (giải quyết “mâu thuẫn E”)

- BizCare §3.1 yêu cầu 8 loại kịch bản chính sách, nhưng §3.4.c chỉ liệt kê 7 mã (thiếu 02). de_tai_03 UC-02 case 2 mô tả “câu hỏi chính sách có điều kiện”.
- **Quyết định:** giữ đủ 8 mã; `EV-POLICY-02 = câu hỏi chính sách có điều kiện`. Khách nêu một tình huống cụ thể và agent phải áp đúng nhánh điều kiện.
- Tập hiện tại có 5 case, không phải 8: 3 case Iron Việt (huỷ lớp còn 3 giờ / còn 6 giờ; huỷ PT còn 5 giờ) và 2 case Mộc Miên (hoàn cọc đúng mốc 30 ngày / đúng mốc 15 ngày). Ba case của PR #71 bị loại vì trùng lặp hoặc không có căn cứ trong tài liệu: đặt PT trước 8 giờ, BH10 giao sau 24 giờ, đặt lịch trước 100 ngày.
- Mỗi case có `truth` trỏ vào `policy.json` nên `verify_truth` tự kiểm chứng ngưỡng, có `setup.api.now` cố định và `setup.kb.base_corpus: true`. Các accept entry kiểm cả nhánh đúng lẫn cụm cấm của nhánh sai.
- **Recall@5 chỉ áp dụng cho EV-POLICY-01 và EV-POLICY-03.** EV-POLICY-02 được đo bằng `accept` (đúng nhánh + trích dẫn hợp lệ) và bởi cổng “Tỷ lệ đạt tổng thể theo ca”; một case EV-02 sai nhánh làm suite thất bại và runner trả mã thoát khác 0.

## Cách chạy

- Kiểm tra dataset + drift: `python -m evals.run --check` (trả mã thoát khác 0 nếu dataset lệch bản đóng băng)
- Offline (không LLM): `python -m evals.run --all --offline`
- Đầy đủ (cần LLM, Qdrant, S3): `python -m evals.run --all`
- Đóng băng lại sau khi sửa: `python -m evals.run --freeze --reason "..."`