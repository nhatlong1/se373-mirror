

# BizCare — AI Helpdesk Agent Platform (Nhóm 02)

**Đề tài 03:** Helpdesk Agent (Nền tảng CSKH đa doanh nghiệp Multi-tenant)  
**Khóa học:** SE373 — Kỹ thuật xây dựng hệ thống Agentic AI (HK1 2026–2027)

---

## 1. Đăng ký nhóm & Bảng phân công Use Case (Phase 1)

| STT | Thành viên | MSSV / Vai trò | Use Case sở hữu | Mảng K phụ trách | Trạng thái Phase 1 |
| :---: | :--- | :--- | :--- | :--- | :--- |
| 1 | **Hoàng [Điền họ tên]** | MSSV: [Điền MSSV] | **UC-01:** Phân loại ý định & trích xuất thực thể | K1, K5 | Đạt (17/17 eval cases, 100%) |
| 2 | **Long [Điền họ tên]** | MSSV: [Điền MSSV] | **UC-02:** Trả lời FAQ & chính sách có trích dẫn | K3, K7 | Đang thực hiện (Phase 2) |
| 3 | **Thọ [Điền họ tên]** | MSSV: [Điền MSSV] | **UC-03:** Tra cứu đơn hàng & lịch hẹn qua tool<br/>**UC-04:** Tạo ticket & theo dõi tiến độ | K1, K2<br/>K2, K5 | **UC-03 Sẵn sàng ship Phase 1** (Agent loop, 20 evals, 26 integration tests) |
| 4 | **Thuận [Điền họ tên]** | MSSV: [Điền MSSV] | **UC-06:** Bộ nhớ hội thoại & hồ sơ khách quay lại | K4, K8 | Đang thực hiện (Phase 2) |
| 5 | **Hưng [Điền họ tên]** | MSSV: [Điền MSSV] (Trưởng nhóm) | **UC-08:** Reviewer agent kiểm tra câu trả lời | K6, K7 | Đang thực hiện (Phase 2) |

---

## 2. Cài đặt (làm 1 lần sau khi clone)

```bash
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install pre-commit ruff==0.6.9 detect-secrets==1.5.0
pre-commit install          # BẮT BUỘC sau khi clone
cp .env.example .env        # rồi điền key thật vào .env (không commit file này)
```

## Quy trình làm việc (mỗi lần code)

```bash
git checkout main && git pull
git checkout -b <ten-nhanh>          # không code trực tiếp trên main
# ... code ...
git add .
git commit -m "feat: mô tả ngắn"     # hook tự chạy ruff + detect-secrets
git push -u origin <ten-nhanh>
# rồi mở Pull Request trên GitHub, chờ CI xanh mới merge
```

Nếu commit bị chặn:
- `ruff`/`ruff-format` Failed: hook đã tự sửa file, chạy `git add .` rồi commit lại.
- `detect-secrets` Failed: có key/token trong file. Xóa nó đi, đưa vào `.env`, rồi commit lại.

**Tuyệt đối không commit file `.env`, API key, token.** Vi phạm bị trừ 1,0 điểm đồ án.

## Cấu trúc

- `backend/` — dự án Python duy nhất (FastAPI + agent + tools + knowledge base). Cấu hình: `backend/pyproject.toml`.
  - `backend/src/agents/` — agent code (UC-01: `uc01_intent_extraction/`).
  - `backend/src/tools/` — UC-03 tools (read/write, identity, confirmation gate).
  - `backend/src/observability/` — tracing harness (JSONL trace, PII masking, cost).
  - `backend/src/services/knowledge/` — ingestion pipeline (S3 + Qdrant).
  - `backend/scripts/` — CLI (chạy UC-01: `python scripts/run_uc01.py`).
  - `backend/tests/` — unit + integration tests.
- `frontend/` — widget chat (Next.js).
- `evals/` — eval cases (chạy từ gốc repo: `pytest evals`).
- `skills/` — hợp đồng skill (SKILL.md).
- `mock_apis/`, `demo/`, `docs/`, `data/`, `traces/`.

## UC-01 — Phân loại ý định hội viên

UC-01 nằm trong backend:
- `backend/src/agents/uc01_intent_extraction/`: schema, classifier, validator và LangGraph workflow.
- `skills/order-lookup/SKILL.md`: hợp đồng tra cứu thông tin hội viên/đăng ký chỉ đọc.
- `evals/test_uc01.py`: kiểm thử offline.
- `docs/UC01.md`: hướng dẫn và giới hạn của UC-01.
- `backend/scripts/run_uc01.py`: chạy thử UC-01 từ terminal (`cd backend && python scripts/run_uc01.py`).

Cài dependency:
```powershell
cd backend
uv sync
& .venv\Scripts\python.exe -m pytest -q
```

## UC-04 — Ticket hỗ trợ

UC-04 nằm theo đúng khuôn UC-03, agent UC-03 đã gắn sẵn 4 tool ticket `create_ticket`, `get_ticket`, `list_tickets`, `update_ticket`:
- `backend/src/schemas/ticket.py`: schema Ticket + enum category / priority / status.
- `backend/src/tools/ticket_rules.py` (máy trạng thái, validator), `ticket_service.py` (chống trùng 24 giờ, chặn + ghi log), `ticket_store.py` (SQLite `data/tickets.db`, đổi bằng `TICKETS_DB_PATH`); tham số / mô tả / tool LangChain nằm trong `tools/schemas.py`, `tools/descriptions.py`, `tools/langchain_tools.py`.
- `skills/ticket-triage/`: hợp đồng skill (SKILL.md + references/ + assets/ + scripts/validate_ticket.py).
- `backend/tests/tools/test_ticket_*.py`: EV-TICKET-01…08 không cần LLM.
- Chạy tay với LLM thật: `cd backend && .venv\Scripts\python.exe scripts/run_uc04.py` (cần key trong `.env`).
- Eval category / priority: `backend/.venv/Scripts/python -m evals.uc04.ticket_triage` (cần key).
