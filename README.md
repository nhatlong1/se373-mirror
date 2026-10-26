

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

`agents/` `skills/` `evals/` `data/` `docs/` `backend/` `frontend/` `demo/`

## UC-01 — Phân loại ý định hội viên

UC-01 đã được tích hợp vào cấu trúc repository hiện tại:
- `agents/uc01_intent_extraction/`: schema, classifier, validator và LangGraph workflow.
- `skills/order-lookup/SKILL.md`: hợp đồng tra cứu thông tin hội viên/đăng ký chỉ đọc.
- `evals/test_uc01.py`: kiểm thử offline.
- `docs/UC01.md`: hướng dẫn và giới hạn của UC-01.
- `run_uc01.py`: chạy thử UC-01 từ terminal.

Cài dependency UC-01:
```powershell
py -m pip install -r requirements-uc01.txt
py -m pytest -q
```
