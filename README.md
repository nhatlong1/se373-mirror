# BizCare — AI Helpdesk Agent đa doanh nghiệp (SE373 · Nhóm 02)

**Đề tài 03:** Helpdesk Agent — nền tảng CSKH đa doanh nghiệp (multi-tenant).
**Khoá học:** SE373 — Kỹ thuật xây dựng hệ thống Agentic AI (HK1 2026–2027).

Khách nhắn tin trên widget của một doanh nghiệp (workspace). Agent phân loại ý định, tra cứu/đặt lịch qua API
của doanh nghiệp, tạo ticket, nhớ hội thoại. Câu trả lời nhạy cảm được **nhân viên duyệt** trước khi tới khách.
Repo có sẵn 2 doanh nghiệp mẫu: **Mộc Miên Florist** (tiệm hoa) và **Iron Việt Fitness** (phòng gym).

> Tài liệu kỹ thuật Phase 2 (workflow, luật duyệt, API, kịch bản demo, hợp đồng UC-02): [`docs/PHASE2.md`](docs/PHASE2.md)

---

## 1. Phân công & trạng thái

| Thành viên | Use case | Trạng thái |
|---|---|---|
| Hoàng | **UC-01** Phân loại ý định & trích xuất thực thể | ✅ Nối vào workflow tổng (bước `classify`) |
| Long | **UC-02** FAQ & chính sách có trích dẫn (RAG) | ⏳ Đang làm — đã có chỗ cắm sẵn (`UC02_AGENT`) |
| Thọ | **UC-03** Tra cứu đơn / lịch hẹn qua tool · **UC-04** Ticket | ✅ Nối vào workflow tổng (bước `uc03`) |
| Thuận | **UC-06** Bộ nhớ hội thoại, checkpoint, nén context | ✅ Dùng chung cho mọi nhánh |
| Hưng (trưởng nhóm) | **UC-08** Reviewer agent | ⏳ Hiện thay bằng bước **nhân viên duyệt** |

## 2. Phase 2 — đối chiếu yêu cầu

| Yêu cầu Phase 2 | Đáp ứng ở đâu |
|---|---|
| RAG có trích dẫn nguồn | ⏳ UC-02 (Long). Pipeline nạp tài liệu đã có (`backend/src/services/knowledge/`); workflow tổng đã có nhánh `uc02` và tự gắn mục **Nguồn** khi agent UC-02 trả `citations`. |
| Lưu state, dừng rồi chạy tiếp, nén context | `backend/src/memory/` (checkpoint SQLite theo workspace + phiên, sống qua restart, compaction). Workflow tổng cũng lưu checkpoint nên lượt đang chờ duyệt vẫn còn sau khi tắt server. |
| Workflow LangGraph có bước người duyệt | `backend/src/agents/orchestrator/graph.py`: `StateGraph` + `interrupt()` ở node `await_review`; nhân viên duyệt ở trang `/staff/reviews` hoặc API `/api/staff/reviews`. Thêm nữa: mọi thao tác ghi (đặt / đổi / huỷ lịch) dừng chờ **khách** xác nhận (`tools/confirmation.py`). |
| ≥ 3 use case chạy được | UC-01, UC-03, UC-04, UC-06 chạy trong cùng một luồng chat (UC-02 có chỗ cắm). |

## 3. Kiến trúc trong một hình

```mermaid
flowchart LR
    W[Widget Next.js :3000] -->|POST /api/chat/message| API[FastAPI :8000]
    S[Trang nhân viên /staff/reviews] -->|/api/staff/reviews| API
    API --> O{{Workflow tổng<br/>LangGraph}}
    O --> C[UC-01 classify]
    C -->|faq, pricing| U2[UC-02 FAQ có trích dẫn]
    C -->|tra cứu, đặt lịch, khiếu nại...| U3[UC-03 agent + tool<br/>UC-04 ticket]
    C -->|tin nhắn bị chặn / lỗi| U1[UC-01 trả lời]
    U3 -->|HTTP| M[(API doanh nghiệp<br/>mock :8010 / :8001)]
    U2 & U3 & U1 --> R{cần duyệt?}
    R -->|có| H[[interrupt: chờ nhân viên]] --> D[gửi khách]
    R -->|không| D
    O <--> MEM[(UC-06 bộ nhớ<br/>SQLite checkpoint)]
```

## 4. Cấu trúc thư mục

```
backend/                 Dự án Python duy nhất (FastAPI + agent + tool). Cấu hình: backend/pyproject.toml
  src/
    main.py              Điểm vào FastAPI
    api/v1/endpoints/    chat.py (khách) · staff_reviews.py (nhân viên duyệt) · staff_tickets.py (ticket)
    agents/
      orchestrator/      ★ Workflow tổng Phase 2: graph.py, policy.py (luật duyệt), review_store.py, uc02.py
      uc01_intent_extraction/   UC-01: LangGraph phân loại ý định
      uc03_agent/        UC-03: vòng lặp agent gọi tool (kèm 4 tool ticket của UC-04)
    tools/               Tool nghiệp vụ, cổng xác nhận ghi, grounding check, ticket
    memory/              UC-06: checkpoint, nén context, che PII
    security/            Che PII, consent, chặn tấn công
    services/knowledge/  Pipeline nạp tài liệu cho kho tri thức (UC-02)
    observability/       Trace JSONL + chi phí token
  tests/                 Unit + integration (tests/orchestrator, tests/integration/test_orchestrator_e2e.py)
  scripts/               run_uc01.py · run_uc04.py · manual_uc06_checks.py · ingest_synthetic_docs.py
  compose.yml            Qdrant + SeaweedFS (chỉ cần khi chạy kho tri thức UC-02)
frontend/                Widget chat + trang nhân viên (Next.js)
mock_apis/               API giả lập của 2 doanh nghiệp (dữ liệu trong mock_apis/data/<workspace>/)
evals/                   Bộ eval cho từng UC (python -m evals.run)
skills/                  Hợp đồng skill (SKILL.md)
docs/                    Đặc tả sản phẩm, tài liệu UC, chuẩn API nghiệp vụ, PHASE2.md
demo/                    2 trang web mẫu nhúng widget
tools/view_trace.py      Xem trace agent theo thời gian thực
```

## 5. Cài đặt (một lần)

Cần: **Python 3.12+**, [**uv**](https://docs.astral.sh/uv/), **Node 20+** và **pnpm** (`npm i -g pnpm`).
Lệnh dưới đây dùng PowerShell trên Windows, đứng ở thư mục gốc repo.

```powershell
# 1. Thư viện Python (tạo backend\.venv)
cd backend
uv sync --python 3.12
cd ..

# 2. Biến môi trường: chép mẫu rồi điền khoá thật (KHÔNG commit .env)
copy .env.example .env
#    Tối thiểu: OPENAI_API_KEY (+ OPENAI_BASE_URL / OPENAI_MODEL nếu dùng endpoint khác), MODEL_ID.
#    Nhóm biến QDRANT_*/FS_*/EMBEDDING_* để nguyên giá trị mẫu là backend khởi động được.

# 3. Frontend
cd frontend
copy .env.example .env.local
pnpm install
cd ..

# 4. (Khi code) hook kiểm tra trước commit
pip install pre-commit
pre-commit install
```

## 6. Chạy toàn bộ hệ thống

Mở **5 terminal**, đều đứng ở thư mục gốc repo:

```powershell
# T1 — API giả lập tiệm hoa
backend\.venv\Scripts\python -m mock_apis moc-mien-florist --port 8010

# T2 — API giả lập phòng gym
backend\.venv\Scripts\python -m mock_apis iron-viet-fitness --port 8001

# T3 — Backend (http://localhost:8000/docs để thử API)
cd backend
.venv\Scripts\python src\main.py

# T4 — Frontend (widget + trang nhân viên)
cd frontend
pnpm dev

# T5 — Website mẫu của 2 doanh nghiệp, có nhúng widget (dùng để demo / quay video)
node demo/serve.mjs
```

| Địa chỉ | Dùng để |
|---|---|
| **http://localhost:5500/moc-mien/** · **http://localhost:5500/iron-viet/** | **Website mẫu có nhúng widget — dùng trang này để demo** |
| http://localhost:3000/?workspace_id=moc-mien-florist | Widget trần để lập trình (đổi thành `iron-viet-fitness` cho phòng gym) |
| http://localhost:3000/staff/reviews | **Nhân viên duyệt câu trả lời** |
| http://localhost:3000/staff/inbox | Hộp ticket của nhân viên (UC-04) |
| http://localhost:8000/docs | Swagger của backend |
| http://127.0.0.1:8010/docs | Swagger API giả lập tiệm hoa |

Xem agent đang làm gì (terminal thứ 5): `backend\.venv\Scripts\python tools\view_trace.py -f`

Muốn làm lại dữ liệu mẫu từ đầu: thêm `--reset` vào lệnh T1/T2. Xoá thư mục `backend\data\` để xoá bộ nhớ hội thoại, ticket và hàng đợi duyệt.

### Thử nhanh (không cần frontend)

```powershell
$body = @{ workspace_id = "moc-mien-florist"; session_id = "demo1"; message = "Đơn MM10131 sđt 0393826437 tới đâu rồi?" } | ConvertTo-Json
Invoke-RestMethod -Uri http://localhost:8000/api/chat/message -Method Post -ContentType "application/json; charset=utf-8" -Body ([Text.Encoding]::UTF8.GetBytes($body))
```

Phản hồi có `reply`, `handler` (use case nào trả lời), `intent` (kết quả UC-01), `review_status` (`pending` nếu đang chờ duyệt).
Kịch bản demo đầy đủ cho từng use case: [`docs/PHASE2.md` §5](docs/PHASE2.md#5-kịch-bản-demo).

## 7. Kiểm thử

```powershell
# Test backend (không cần LLM, không cần bật server — test tự dựng API giả lập)
cd backend
.venv\Scripts\python -m pytest -q
.venv\Scripts\python -m pytest -q tests\orchestrator tests\integration\test_orchestrator_e2e.py   # riêng Phase 2
.venv\Scripts\python scripts\manual_uc06_checks.py                                                 # 5 kịch bản UC-06
cd ..

# Eval (chạy từ gốc repo)
backend\.venv\Scripts\python -m evals.run --check                          # kiểm dataset đúng bản đã đóng băng
backend\.venv\Scripts\python -m evals.run --all --offline --tag baseline   # phần tất định, không gọi LLM
backend\.venv\Scripts\python -m evals.run --all --tag baseline             # đầy đủ, cần khoá LLM
backend\.venv\Scripts\python -m pytest -q evals                            # test của bộ eval
```

Kết quả eval: `evals/results/<tag>/<thời điểm>/summary.md`. Chi tiết: [`evals/README.md`](evals/README.md).

> **Lưu ý:** khoảng 16 test cũ phụ thuộc môi trường, có thể hỏng trên máy không có các dịch vụ này
> (không liên quan tới code Phase 2):
> - test che PII (`tests/utils/test_pii_mask.py`, `tests/security/test_pii_mask_patterns.py`, `tests/security/test_security_hook.py`,
>   `tests/observability_tests/...`) cần server PII-Tracer ở `PII_TRACER_URL`. Không tới được server thì code tự hạ cấp về regex
>   nên các assert hỏng;
> - `tests/test_vector_store.py`, `tests/test_schema_guards.py` cần tải model embedding từ HuggingFace;
> - `test_client_from_config_uses_5s_timeout_and_2_retries` hỏng nếu máy đi qua proxy HTTP.

## 8. Biến môi trường chính (`.env` ở gốc repo)

| Biến | Ý nghĩa |
|---|---|
| `OPENAI_API_KEY`, `OPENAI_BASE_URL`, `OPENAI_MODEL` | LLM dùng cho UC-01 và UC-03 (endpoint OpenAI-compatible) |
| `MODEL_ID` | Model chính, backend bắt buộc có lúc khởi động |
| `WORKSPACE_API_URLS` | Địa chỉ API của từng doanh nghiệp: `moc-mien-florist=http://127.0.0.1:8010,iron-viet-fitness=http://127.0.0.1:8001` |
| `HUMAN_REVIEW_ENABLED` | `true` (mặc định) bật bước nhân viên duyệt; `false` để gửi thẳng |
| `UC02_AGENT` | Agent UC-02 dạng `module:factory`; trống thì nhánh FAQ trả câu "chưa có thông tin" |
| `CHECKPOINT_DIR` | Nơi lưu checkpoint + hàng đợi duyệt (mặc định `data/checkpoints`) |
| `TICKETS_DB_PATH` | File SQLite ticket (mặc định `data/tickets.db`) |
| `PII_TRACER_URL` | Server model che PII; không tới được thì tự hạ cấp về regex |
| `QDRANT_*`, `FS_S3_*`, `SEAWEEDFS_*`, `EMBEDDING_*` | Kho tri thức UC-02; backend kiểm tra có giá trị lúc khởi động |

## 9. Quy trình làm việc nhóm

```bash
git checkout main && git pull
git checkout -b <ten-nhanh>          # không code trực tiếp trên main
git add . && git commit -m "feat: mô tả ngắn"   # hook tự chạy ruff + detect-secrets
git push -u origin <ten-nhanh>       # rồi mở Pull Request, chờ CI xanh mới merge
```

- `ruff`/`ruff-format` báo Failed: hook đã tự sửa file, `git add .` rồi commit lại.
- `detect-secrets` báo Failed: có key/token trong file, chuyển vào `.env`.
- **Tuyệt đối không commit `.env`, API key, token** (vi phạm bị trừ 1,0 điểm đồ án).

## 10. Gỡ lỗi thường gặp

| Hiện tượng | Cách xử lý |
|---|---|
| Backend báo `QDRANT_URL is required` (hoặc `MODEL_ID`...) | Thiếu biến trong `.env`; chép nhóm biến tương ứng từ `.env.example` |
| Mọi câu trả lời là "Mình chưa xử lý tự động được yêu cầu này..." | UC-01 không gọi được LLM (sai khoá / endpoint / proxy chưa chạy). Xem log backend |
| Agent báo không kết nối được hệ thống của tiệm | Chưa chạy T1/T2, hoặc `WORKSPACE_API_URLS` sai cổng |
| Widget trả lời câu mẫu cố định | `frontend/.env.local` đang để `NEXT_PUBLIC_USE_MOCK=true` |
| Khách nhận "đang chờ nhân viên xem lại" mà không thấy gì thêm | Mở `/staff/reviews` để duyệt; widget tự nhận câu trả lời sau vài giây |
| `uv sync` báo lỗi wheel `onnxruntime` | Dùng đúng Python 3.12: `uv sync --python 3.12` |
