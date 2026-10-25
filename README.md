

## Cài đặt (làm 1 lần sau khi clone)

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

`agents/` `skills/` `evals/` `data/` `docs/` `backend/` `frontend/` `demo/` `mock_apis/`

- Chuẩn API nghiệp vụ mà mọi doanh nghiệp cài (tool của agent gọi theo chuẩn này): [docs/business-api/](docs/business-api/README.md)
- API giả lập của 2 doanh nghiệp mẫu, cách chạy và dữ liệu kịch bản: [mock_apis/](mock_apis/README.md)
- Tool UC-03 của agent: [backend/src/tools/](backend/src/tools/__init__.py)

