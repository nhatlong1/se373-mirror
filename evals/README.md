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

## Nguyên tắc
- Mỗi case dựng lại trạng thái từ đầu (`harness/world.py`): API giả lập, kho ticket, checkpoint nằm trong thư mục tạm; `World.fingerprint()` để kiểm tái lập.
- Ba loại tiêu chí: **tất định** (luôn đo, chạy thẳng `ToolService`/`TicketService`), **LLM** (N/A nếu không có khoá — không bao giờ giả số), **thiếu thành phần** (N/A kèm lý do).
- Sự thật UC-02 (`truth`) được máy kiểm lại với `mock_apis/data/<ws>/*.json`.

## Chưa có trong repo (nên chỉ báo N/A)
- Agent UC-02 + kho tri thức: đặt `EVAL_UC02_AGENT=module:factory` (hợp đồng ở `evals/harness/agent_adapters.py`). App dùng cùng hợp đồng qua `UC02_AGENT`, xem `backend/src/agents/orchestrator/uc02.py`.
- Hồ sơ khách dài hạn (`memory.profile`): EV-MEMORY-03/04/06/07/08.
- Endpoint webhook Messenger (tấn công `forged_webhook`).

`evals/memory` là bộ hồi quy tất định của UC-06 (suite uc06 gọi lại). Bộ `evals/kb` cũ đã xoá, thay bằng `evals/uc02`. Hai runner cũ (`uc03/tool_selection.py`, `uc04/ticket_triage.py`) bỏ qua case có `script`.
Lớp cô lập workspace trong bộ tấn công mới ở mức smoke test.
