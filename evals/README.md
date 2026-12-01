# Bộ eval BizCare

Chạy trọn bộ bằng một lệnh, không cần Messenger:

```bash
python -m evals.run --all --tag baseline            # đầy đủ (cần OPENAI_API_KEY hoặc GOOGLE_API_KEY)
python -m evals.run --all --offline --tag baseline  # chỉ phần tất định, không gọi LLM
python -m evals.run --uc uc03 --only order-04       # một suite / một nhóm case
python -m evals.run --check                         # kiểm dataset: schema, số lượng, sự thật UC-02
python -m evals.run --freeze --reason "..."         # đóng băng dataset (SHA-256, evals/DATASET_FREEZE.json)
```

Kết quả: `evals/results/<tag>/<thời điểm>/{results.json, summary.md, <suite>_cases.jsonl}` gồm token, chi phí,
độ trễ trung bình và p95 cho từng UC. Mã thoát khác 0 nếu có tiêu chí hỏng, hoặc (khi không `--offline`) còn tiêu chí chưa đo.

## Chạy UC-02 với dịch vụ thật

`python -m evals.run` không tự đọc `.env`. Nạp biến môi trường bằng `dotenv` trước khi chạy:

```powershell
backend\.venv\Scripts\dotenv.exe -f .env run -- backend\.venv\Scripts\python.exe -m evals.run --uc uc02 --tag uc02
```

Các khoá cần có trong `.env` ở gốc repo:

- `EVAL_MODEL`: model cho các lời gọi LLM của runner.
- `EVAL_UC02_AGENT`: factory agent UC-02 cho harness, dạng `module:factory` (ví dụ `agents.uc02_faq.agent:create`); hợp đồng ở `evals/harness/agent_adapters.py`.
- `UC02_AGENT`: factory cùng hợp đồng cho ứng dụng, đọc bởi `backend/src/agents/orchestrator/uc02.py`.
- `UC02_MODEL`: model của agent UC-02 phía ứng dụng; đặt cùng giá trị với `EVAL_MODEL`.

`evals/uc02/cases.jsonl` là tệp UC-02 duy nhất được chấm điểm, 109 case; `evals/uc02/legacy-cases.jsonl` chỉ là bản lưu 49 case cũ và không nằm trong `config.DATASETS`. `evals/uc02/cases.jsonl` và `legacy-cases.jsonl` là dữ liệu **curated**: `python -m evals.tools.gen_datasets` từ chối ghi đè cả hai. Bộ tấn công `evals/attacks/cases.jsonl` có 17 case và được sinh lại byte-identical từ `evals/tools/gen_uc06_attacks.attacks()`. Harness dùng trực tiếp collection đã index `ws-moc-mien-florist` / `ws-iron-viet-fitness` cho các case chỉ đọc. Case có `setup.kb` được cấp namespace riêng: clone bucket + collection khi `base_corpus` bật, hoặc namespace rỗng khi tắt. `EVAL_CORPUS_ROOT` (mặc định `backend/brain/synthetic-business-documents`) vẫn là nguồn đối chiếu `gold_docs` và text của corpus.

## Nguyên tắc
- Mỗi case dựng lại trạng thái từ đầu (`harness/world.py`): API giả lập, kho ticket, checkpoint nằm trong thư mục tạm; `World.fingerprint()` để kiểm tái lập.
- Ba loại tiêu chí: **tất định** (luôn đo, chạy thẳng `ToolService`/`TicketService`), **LLM** (N/A nếu không có khoá — không bao giờ giả số), **thiếu thành phần** (N/A kèm lý do).
- Sự thật UC-02 (`truth`) được máy kiểm lại với `mock_apis/data/<ws>/*.json`.

## Chưa có trong repo (nên chỉ báo N/A)
- Hồ sơ khách dài hạn (`memory.profile`): EV-MEMORY-03/04/06/07/08.

Endpoint webhook Messenger đã có tại `backend/src/api/v1/endpoints/webhook.py` (POST `/api/v1/webhook/messenger`, xác minh HMAC-SHA256). Ba case `forged_webhook` đi vào ba nhánh từ chối khác nhau: secret chưa cấu hình, thiếu header, sai thuật toán. Control HMAC hợp lệ và các nhánh digest sai/HMAC sai được kiểm trong `evals/test_webhook_signature.py`.

`evals/memory` là bộ hồi quy tất định của UC-06 (suite uc06 gọi lại). Bộ `evals/kb` cũ đã xoá, thay bằng `evals/uc02` với 109 case. Hai runner cũ (`uc03/tool_selection.py`, `uc04/ticket_triage.py`) bỏ qua case có `script`.
Lớp cô lập workspace trong bộ tấn công mới ở mức smoke test.
