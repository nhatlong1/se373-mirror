#!/usr/bin/env bash
# Chạy trong thư mục gốc của repo (đã git init hoặc đã clone): bash init_repo.sh
set -euo pipefail

# 1. Cấu trúc thư mục bắt buộc
for d in agents skills evals data docs backend frontend demo; do
  mkdir -p "$d"
  touch "$d/.gitkeep"
done

# 2. .gitignore
cat > .gitignore << 'EOF'
# Secrets - KHÔNG BAO GIỜ commit
.env
.env.*
!.env.example

# Python
__pycache__/
*.py[cod]
.venv/
venv/
.pytest_cache/
.ruff_cache/
*.egg-info/

# Node
node_modules/

# OS / IDE
.DS_Store
.idea/
.vscode/
EOF

# 3. pyproject.toml
cat > pyproject.toml << 'EOF'
[project]
name = "agent-project"
version = "0.1.0"
requires-python = ">=3.10"

[tool.ruff]
target-version = "py310"
line-length = 100

[tool.ruff.lint]
select = ["E", "F", "I", "UP", "B"]
EOF

# 4. pre-commit
cat > .pre-commit-config.yaml << 'EOF'
repos:
  - repo: https://github.com/astral-sh/ruff-pre-commit
    rev: v0.6.9
    hooks:
      - id: ruff
        args: [--fix]
      - id: ruff-format

  - repo: https://github.com/Yelp/detect-secrets
    rev: v1.5.0
    hooks:
      - id: detect-secrets
        args: ["--baseline", ".secrets.baseline"]
EOF

# 5. GitHub Actions CI
mkdir -p .github/workflows
cat > .github/workflows/ci.yml << 'EOF'
name: CI

on:
  push:
    branches: [main]
  pull_request:

jobs:
  lint-and-secrets:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4

      - uses: actions/setup-python@v5
        with:
          python-version: "3.11"

      - name: Install tools
        run: pip install ruff==0.6.9 detect-secrets==1.5.0 pre-commit

      - name: Ruff lint
        run: ruff check .

      - name: Ruff format check
        run: ruff format --check .

      - name: Detect secrets
        run: |
          git ls-files -z | xargs -0 detect-secrets-hook --baseline .secrets.baseline
EOF

# 6. .env.example (chỉ có tên biến, KHÔNG có giá trị thật)
# Sửa danh sách này cho khớp với dự án của nhóm.
cat > .env.example << 'EOF'
# LLM providers
OPENAI_API_KEY=
ANTHROPIC_API_KEY=
GOOGLE_API_KEY=

# Database / backend
SUPABASE_URL=
SUPABASE_KEY=
DATABASE_URL=

# App
APP_ENV=development
BACKEND_PORT=8000
FRONTEND_URL=http://localhost:3000

# Tracing / eval (nếu dùng)
LANGCHAIN_API_KEY=
LANGCHAIN_TRACING_V2=false
EOF

# 7. README
cat > README.md << 'EOF'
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
EOF

# 8. Tạo baseline cho detect-secrets rồi cài hook
pip install pre-commit detect-secrets ruff
detect-secrets scan > .secrets.baseline
pre-commit install

echo "Xong. Giờ chạy: git add . && pre-commit run --all-files"
