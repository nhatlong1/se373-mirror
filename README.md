# Tên dự án

## Cài đặt

```bash
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install pre-commit ruff detect-secrets
pre-commit install          # BẮT BUỘC sau khi clone
cp .env.example .env        # rồi điền key thật vào .env (không commit file này)
```

## Cấu trúc

`agents/` `skills/` `evals/` `data/` `docs/` `backend/` `frontend/` `demo/`
