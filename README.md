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
| Long | **UC-02** FAQ & chính sách có trích dẫn (RAG) | ✅ Phase 2 — `agents/uc02_faq`, xem [`docs/UC02.md`](docs/UC02.md) |
| Thọ | **UC-03** Tra cứu đơn / lịch hẹn qua tool · **UC-04** Ticket | ✅ Nối vào workflow tổng (bước `uc03`) |
| Thuận | **UC-06** Bộ nhớ hội thoại, checkpoint, nén context | ✅ Dùng chung cho mọi nhánh |
| Hưng (trưởng nhóm) | **UC-08** Reviewer agent | ⏳ Hiện thay bằng bước **nhân viên duyệt** |

## 2. Phase 2 — đối chiếu yêu cầu

| Yêu cầu Phase 2 | Đáp ứng ở đâu |
|---|---|
| RAG có trích dẫn nguồn | ✅ UC-02 (`backend/src/agents/uc02_faq/`): truy xuất hybrid dense + BM25 trên kho tri thức riêng của từng workspace, câu trả lời có mục **Nguồn: [n] Tên tài liệu · Mục**, trích dẫn và con số được kiểm bằng code, câu ngoài kho trả "chưa có thông tin". Chạy với kho thật: [`docs/UC02.md`](docs/UC02.md) §4.2 |
| Lưu state, dừng rồi chạy tiếp, nén context | ✅ `backend/src/memory/` (checkpoint SQLite theo workspace + phiên, sống qua restart, compaction). Workflow tổng cũng lưu checkpoint nên lượt đang chờ duyệt vẫn còn sau khi tắt server. |
| Workflow LangGraph có bước người duyệt | ✅ `backend/src/agents/orchestrator/graph.py`: `StateGraph` + `interrupt()` ở node `await_review`; nhân viên duyệt ở trang `/staff/reviews` hoặc API `/api/staff/reviews`. Thêm nữa: mọi thao tác ghi (đặt / đổi / huỷ lịch) dừng chờ **khách** xác nhận (`tools/confirmation.py`). |
| ≥ 3 use case chạy được | ✅ **5 use case** UC-01, UC-02, UC-03, UC-04, UC-06 chạy trong cùng một luồng chat qua workflow tổng. Kịch bản chứng minh từng UC: [`docs/PHASE2_DEMO_SCRIPT.md`](docs/PHASE2_DEMO_SCRIPT.md) |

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

## 5. Cài đặt (làm một lần)

Mọi lệnh dưới đây dùng **PowerShell trên Windows** (hoặc terminal trong VS Code).

### 5.1. Kiểm tra công cụ

```powershell
python --version   # cần 3.12 trở lên (uv tự tải 3.12 nếu máy chưa có)
uv --version       # chưa có: pip install uv
node -v            # cần 20 trở lên
pnpm -v            # chưa có: npm install -g pnpm
```

### 5.2. Cài thư viện

```powershell
cd <đường-dẫn-tới>\BizCare-Phase2      # thư mục gốc repo (có README.md này)

cd backend
uv sync --python 3.12                   # tạo backend\.venv
cd ..\frontend
pnpm install                            # tạo frontend\node_modules
cd ..
```

### 5.3. Biến môi trường

Chỉ cần **một file: `.env` ở thư mục gốc repo**.

```powershell
copy .env.example .env      # bỏ qua nếu đã có .env
notepad .env
```

Trong `.env`, cần sửa:

| Biến | Điền gì |
|---|---|
| `OPENAI_API_KEY` | Khoá LLM |
| `OPENAI_BASE_URL`, `OPENAI_MODEL` | Bỏ trống nếu dùng thẳng OpenAI; dùng proxy / endpoint khác thì điền địa chỉ và tên model |
| `MODEL_ID` | Cùng giá trị với `OPENAI_MODEL` (hoặc `gpt-4o-mini`) |
| `WORKSPACE_API_URLS` | Giữ nguyên: `moc-mien-florist=http://127.0.0.1:8010,iron-viet-fitness=http://127.0.0.1:8001` |

Các biến còn lại để nguyên giá trị mẫu. Nhóm `QDRANT_*`, `FS_S3_*`, `EMBEDDING_*` phải có giá trị thì backend mới khởi động.
Muốn UC-02 trả lời từ kho tri thức thật (đã nạp sẵn trên máy chung của nhóm), bật VPN Tailscale rồi điền:

| Biến | Giá trị |
|---|---|
| `QDRANT_URL` / `QDRANT_API_KEY` | `http://oracle-vps-arm-1:6333` / khoá nhóm gửi trong chat |
| `FS_S3_ENDPOINT` / `SEAWEEDFS_ACCESS_KEY` / `SEAWEEDFS_SECRET_KEY` | `http://oracle-vps-arm-1:8333` / cặp khoá S3 nhóm gửi |
| `EMBEDDING_ENDPOINT` / `EMBEDDING_MODEL` | `http://oracle-vps-arm-1:8980/v1` / `embeddinggemma-2-text-270m` |

Kiểm tra kết nối và thử truy xuất: `cd backend && uv run python scripts/check_uc02_live.py --no-llm`.
Không bật VPN thì nhánh FAQ vẫn chạy, chỉ trả câu "chưa có thông tin".

> **Không tạo** `backend\.env` hay `frontend\.env.local`. Nếu có `backend\.env`, backend sẽ đọc file đó và **bỏ qua**
> `.env` ở gốc (mất khoá LLM). Frontend không cần file env vì mặc định đã gọi backend ở `http://localhost:8000`.

### 5.4. (Chỉ khi viết code) bật hook kiểm tra trước commit

```powershell
pip install pre-commit
pre-commit install
```

Hook sẽ tự chạy `ruff-check`, `ruff-format`, `detect-secrets` và `ty` (kiểm tra kiểu cho `backend/` dựa trên `backend/ty-baseline.json`, yêu cầu đã chạy `cd backend && uv sync`). Có thể chạy kiểm tra kiểu thủ công bất cứ lúc nào:

```powershell
cd backend
uv run ty check --baseline ty-baseline.json
```

## 6. Chạy toàn bộ hệ thống

### 6.1. Bật 5 terminal

Mở **5 terminal**, terminal nào cũng `cd` về **thư mục gốc repo** trước, rồi chạy **theo đúng thứ tự**.
Chạy xong thì để nguyên cửa sổ đó (đừng tắt).

| # | Việc | Lệnh | Thấy gì là chạy được |
|---|---|---|---|
| T1 | API giả lập tiệm hoa (cổng 8010) | `backend\.venv\Scripts\python -m mock_apis moc-mien-florist --port 8010` | Terminal đứng yên, không báo lỗi. Mở http://127.0.0.1:8010/docs thấy Swagger |
| T2 | API giả lập phòng gym (cổng 8001) | `backend\.venv\Scripts\python -m mock_apis iron-viet-fitness --port 8001` | Như trên, với http://127.0.0.1:8001/docs |
| T3 | Backend (cổng 8000) | `cd backend` rồi `.venv\Scripts\python src\main.py` | Dòng `Uvicorn running on http://0.0.0.0:8000`. Mở http://localhost:8000/health thấy `"status":"ok"` |
| T4 | Frontend: widget + trang nhân viên (cổng 3000) | `cd frontend` rồi `pnpm dev` | Dòng `Ready in ...` |
| T5 | Website mẫu của 2 tiệm, có nhúng widget (cổng 5500) | `node demo/serve.mjs` | Dòng `Demo đang chạy: http://localhost:5500/` |

Thêm `--reset` vào lệnh T1 / T2 để đưa dữ liệu mẫu (đơn, lịch hẹn) về ban đầu. Nên làm trước mỗi lần quay demo.

Muốn xem agent gọi tool gì theo thời gian thực, mở thêm terminal thứ 6: `backend\.venv\Scripts\python tools\view_trace.py -f`

### 6.2. Mở trình duyệt

Khi demo chỉ cần **2 tab**:

| Tab | Địa chỉ | Vai |
|---|---|---|
| Khách | **http://localhost:5500/moc-mien/** (tiệm hoa) hoặc **http://localhost:5500/iron-viet/** (phòng gym) | Bấm nút chat tròn ở **góc phải dưới** để mở khung chat |
| Nhân viên | **http://localhost:3000/staff/reviews** | Duyệt / sửa / từ chối câu trả lời đang chờ |

Các địa chỉ khác:

| Địa chỉ | Dùng để |
|---|---|
| http://localhost:3000/staff/inbox | Ticket của khách (UC-04) |
| http://localhost:3000/portal | Portal chủ doanh nghiệp: tri thức (P3-T10) + cấu hình trợ lý, mã nhúng, fanpage, thống kê, trace (P3-T11, [`docs/PORTAL_CONFIG_DEMO_SCRIPT.md`](docs/PORTAL_CONFIG_DEMO_SCRIPT.md)) |
| http://localhost:3000/?workspace_id=moc-mien-florist | Widget trần, chỉ để lập trình viên thử nhanh (không dùng khi demo) |
| http://localhost:8000/docs | Swagger của backend: gọi thử API chat, API duyệt |
| http://127.0.0.1:8010/_admin/state | Dữ liệu hiện tại của tiệm hoa: xem đơn / lịch hẹn đã đổi chưa |

> Mỗi lượt trả lời gọi LLM 2 lần (UC-01 phân loại rồi UC-03 trả lời), có thể mất vài chục giây. Trong lúc chờ,
> ô nhập bị khoá: chờ câu trả lời hiện ra rồi mới gõ tin tiếp theo.

### 6.3. Thử nhanh không cần trình duyệt

```powershell
$body = @{ workspace_id = "moc-mien-florist"; session_id = "demo1"; message = "Đơn MM10131 sđt 0393826437 tới đâu rồi?" } | ConvertTo-Json
Invoke-RestMethod -Uri http://localhost:8000/api/chat/message -Method Post -ContentType "application/json; charset=utf-8" -Body ([Text.Encoding]::UTF8.GetBytes($body))
```

Phản hồi có `reply` (câu trả lời), `handler` (use case nào trả lời), `intent` (kết quả UC-01) và `review_status`
(`pending` nếu đang chờ nhân viên duyệt).

### 6.4. Kịch bản demo

Danh sách tin nhắn mẫu cho từng use case, kèm kết quả mong đợi: [`docs/PHASE2.md` §5](docs/PHASE2.md#5-kịch-bản-demo).
Kịch bản quay video đầy đủ (chuẩn bị, lời thoại, bằng chứng cho từng UC): [`docs/PHASE2_DEMO_SCRIPT.md`](docs/PHASE2_DEMO_SCRIPT.md).

### 6.5. Kênh Messenger (fanpage thử nghiệm, Meta App chế độ development)

Hướng dẫn đầy đủ, kèm cách kiểm từng tiêu chí: [`docs/MESSENGER_SETUP.md`](docs/MESSENGER_SETUP.md). Tóm tắt:

1. **Fanpage thử nghiệm:** tạo trang Facebook tên hư cấu bằng tài khoản chung của nhóm.
2. **Meta App:** developers.facebook.com → Create App → thêm sản phẩm **Messenger**. Giữ **Development mode**,
   **không gửi App Review**. App roles → thêm tài khoản của các bạn nhắn thử làm **Tester** (chế độ development chỉ nhận
   tin của người có vai trò trong app).
3. **`.env`:** `MESSENGER_APP_SECRET` (App settings → Basic), `MESSENGER_VERIFY_TOKEN` (chuỗi ngẫu nhiên tự đặt),
   `PUBLIC_BASE_URL` (địa chỉ của `cloudflared tunnel --url http://localhost:8000`) → khởi động lại backend.
4. **Portal → 💬 Fanpage (S9):** nhập Page ID + Page access token (Messenger API Settings → Generate), dán Callback URL +
   verify token vào Meta App → Webhooks (bật `messages`, `messaging_postbacks`), bấm **Đăng ký nhận tin nhắn**, rồi
   **Kiểm tra kết nối** phải báo Kết nối OK.
5. Nhắn fanpage bằng tài khoản tester → nhận lời chào có thông báo AI và câu trả lời của agent.

Backend chỉ nhận request có chữ ký `X-Hub-Signature-256` đúng, chọn workspace theo Page ID, và chỉ nhắn trong 24 giờ kể
từ tin cuối của khách (ngoài cửa sổ: chặn + ghi lý do `OUTSIDE_24H_WINDOW`). Page token mã hoá khi lưu, không bao giờ trả về
trình duyệt, không có trong log/trace.

### 6.6. Tắt và làm lại từ đầu

- Tắt: bấm `Ctrl + C` trong từng terminal.
- Xoá lịch sử chat và hàng đợi duyệt: tắt backend, xoá thư mục `backend\data\checkpoints\`, rồi bật lại.
- Xoá ticket: xoá file `data\tickets.db` ở gốc repo.
- Xoá lịch sử chat phía trình duyệt: mở trang 5500 bằng tab ẩn danh, hoặc F12 → Application → Session Storage → Clear.
- Đưa dữ liệu tiệm về ban đầu: chạy lại T1 / T2 với `--reset`.

## 7. Kiểm thử

```powershell
# Test backend nhanh, 100% offline (khớp lệnh CI — không cần LLM, PII-Tracer hay tải model)
cd backend
uv run pytest -m "not external_service and not slow"
uv run pytest -q tests/orchestrator tests/integration/test_orchestrator_e2e.py   # riêng Phase 2
uv run pytest -m "slow and not external_service"                                 # suite chậm offline (khớp job CI backend-slow-tests)
uv run pytest -m external_service                                                # suite cần PII-Tracer / tải model FastEmbed
uv run pytest                                                                    # chạy toàn bộ test backend
.venv\Scripts\python scripts\manual_uc06_checks.py                               # 5 kịch bản UC-06
cd ..

# Eval (chạy từ gốc repo)
backend\.venv\Scripts\python -m evals.run --check                          # kiểm dataset đúng bản đã đóng băng
backend\.venv\Scripts\python -m evals.run --all --offline --tag baseline   # phần tất định, không gọi LLM
backend\.venv\Scripts\python -m evals.run --all --tag baseline             # đầy đủ, cần khoá LLM
backend\.venv\Scripts\python -m pytest -q evals                            # test của bộ eval
```

Kết quả eval: `evals/results/<tag>/<thời điểm>/summary.md`. Chi tiết: [`evals/README.md`](evals/README.md).

> **Lưu ý về marker pytest (`backend/pyproject.toml`):**
> - Job `test` trên CI chạy `uv run pytest -m "not external_service and not slow"` — chạy toàn bộ test offline nhanh
>   (unit, API, security, memory, observability, channels, knowledge, orchestrator, widget, portal...) mà không cần khoá LLM,
>   `PII_TRACER_URL` hay tải model từ HuggingFace.
> - Marker `external_service`: các test gọi dịch vụ ngoài hoặc tải model (ví dụ test PII-Tracer live trong
>   `tests/utils/test_pii_mask.py` cần `PII_TRACER_URL`, và `test_knowledge_embedder_embed_sparse_texts_fastembed` trong
>   `tests/knowledge/test_vector_store.py` cần tải `Qdrant/bm25`). Chạy riêng khi có môi trường bằng `uv run pytest -m external_service`.
> - Marker `slow`: các suite khởi chạy subprocess (`mock_apis`, worker) hoặc pipeline nạp tri thức lớn
>   (`tests/business_api/test_conformance.py`, `tests/integration/test_write_confirmation_interrupt.py`,
>   `tests/test_uc03_fast_path.py`, `tests/tools/test_uc03_integration.py`, `tests/knowledge/test_knowledge_pipeline.py`,
>   `tests/knowledge/test_ingest_synthetic_docs.py`). Trên CI, các suite offline này chạy song song trong job `backend-slow-tests`;
>   chạy riêng cục bộ bằng `uv run pytest -m "slow and not external_service"`.

## 8. Biến môi trường chính (`.env` ở gốc repo)

| Biến | Ý nghĩa |
|---|---|
| `OPENAI_API_KEY`, `OPENAI_BASE_URL`, `OPENAI_MODEL` | LLM dùng cho UC-01 và UC-03 (endpoint OpenAI-compatible) |
| `MODEL_ID` | Model chính, backend bắt buộc có lúc khởi động |
| `WORKSPACE_API_URLS` | Địa chỉ API của từng doanh nghiệp: `moc-mien-florist=http://127.0.0.1:8010,iron-viet-fitness=http://127.0.0.1:8001` |
| `HUMAN_REVIEW_ENABLED` | `true` (mặc định) bật bước nhân viên duyệt; `false` để gửi thẳng |
| `UC02_AGENT` | Agent UC-02 dạng `module:factory` (mặc định `agents.uc02_faq.agent:create`); trống thì nhánh FAQ trả câu "chưa có thông tin" |
| `KB_MIN_DENSE_SCORE` / `KB_MIN_SPARSE_SCORE` | Ngưỡng liên quan của truy xuất UC-02 (cosine / BM25), mặc định 0,68 / 15 |
| `QDRANT_TIMEOUT` | Thời gian chờ mỗi lệnh Qdrant (giây), mặc định 30 |
| `CHECKPOINT_DIR` | Nơi lưu checkpoint + hàng đợi duyệt (mặc định `data/checkpoints` tính từ thư mục chạy backend, tức `backend\data\checkpoints`) |
| `TICKETS_DB_PATH` | File SQLite ticket (mặc định `data/tickets.db`) |
| `PII_TRACER_URL` | Server model che PII; không tới được thì tự hạ cấp về regex |
| `QDRANT_*`, `FS_S3_*`, `SEAWEEDFS_*`, `EMBEDDING_*` | Kho tri thức UC-02; backend kiểm tra có giá trị lúc khởi động |
| `MESSENGER_APP_SECRET`, `MESSENGER_VERIFY_TOKEN`, `PUBLIC_BASE_URL` | Kênh Messenger (portal S9, P3-T12): chữ ký webhook, verify token, địa chỉ https công khai (tunnel) của backend |
| `CHANNELS_DB_PATH` | File SQLite lưu fanpage + page token đã mã hoá, message id đã nhận, nhật ký gửi Messenger (mặc định `data/channels.db`, không commit) |

## 9. Quy trình làm việc nhóm

```bash
git checkout main && git pull
git checkout -b <ten-nhanh>          # không code trực tiếp trên main
git add . && git commit -m "feat: mô tả ngắn"   # hook tự chạy ruff + detect-secrets + ty
git push -u origin <ten-nhanh>       # rồi mở Pull Request, chờ CI xanh mới merge
```

- `ruff-check`/`ruff-format` báo Failed: hook đã tự sửa file, `git add .` rồi commit lại.
- `ty` báo Failed: có lỗi kiểu (type error) mới trong `backend/`; chạy `cd backend && uv run ty check --baseline ty-baseline.json` để xem chi tiết và sửa trước khi commit.
- `detect-secrets` báo Failed: có key/token trong file, chuyển vào `.env`.
- **Tuyệt đối không commit `.env`, API key, token** (vi phạm bị trừ 1,0 điểm đồ án).

## 10. Gỡ lỗi thường gặp

| Hiện tượng | Cách xử lý |
|---|---|
| Backend báo `QDRANT_URL is required` (hoặc `MODEL_ID`...) | Thiếu biến trong `.env`; chép nhóm biến tương ứng từ `.env.example` |
| Mọi câu trả lời là "Mình chưa xử lý tự động được yêu cầu này..." | UC-01 không gọi được LLM (sai khoá / endpoint / proxy chưa chạy). Xem log backend |
| Agent báo không kết nối được hệ thống của tiệm | Chưa chạy T1/T2, hoặc `WORKSPACE_API_URLS` sai cổng |
| Widget trả lời câu mẫu cố định | Có file `frontend\.env.local` để `NEXT_PUBLIC_USE_MOCK=true`: xoá file đó rồi chạy lại T4 |
| Trang 5500 không có nút chat | T4 (`pnpm dev`) chưa chạy: nút chat được tải từ cổng 3000 |
| Trang 5500 không mở được | T5 chưa chạy, hoặc cổng 5500 bị chiếm: `$env:PORT=5600; node demo/serve.mjs` rồi mở cổng 5600 |
| Widget báo "Chưa gửi được tin nhắn" | Backend (T3) chưa chạy hoặc đã tắt; xem lỗi ở cửa sổ T3 |
| Khách nhận "đang chờ nhân viên xem lại" mà không thấy gì thêm | Mở `/staff/reviews` để duyệt; widget tự nhận câu trả lời sau vài giây |
| `uv sync` báo lỗi wheel `onnxruntime` | Dùng đúng Python 3.12: `uv sync --python 3.12` |
| Nhắn fanpage mà không có trả lời | Xem [`docs/MESSENGER_SETUP.md` §5](docs/MESSENGER_SETUP.md#5-gỡ-lỗi): người nhắn chưa là tester của Meta App, tunnel đổi địa chỉ, token hết hạn... |
