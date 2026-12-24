# Repository Instructions (AGENTS.md)

This document describes the local setup, lint, and test commands for `se373-mirror` so that local development and automated agents match `.github/workflows/ci.yml`.

## Prerequisites & Submodules

The backend depends on the local editable submodule `backend/vendored/pyvi` (defined in `.gitmodules` and `backend/pyproject.toml`). Ensure submodules are initialized before syncing dependencies:

```bash
git submodule update --init --recursive
```

Python 3.12 and [`uv`](https://docs.astral.sh/uv/) are required for the backend.

## Backend Dependency Installation

Install backend dependencies from `backend/`:

```bash
cd backend
uv sync
```

Notes:
- `backend/uv.lock` is intentionally ignored in `backend/.gitignore` and must **not** be committed to Git.
- Do not pass `--frozen` to `uv sync` (either locally, in CI, or in `deploy/Dockerfile.backend`).
- For production-only installs (matching `deploy/Dockerfile.backend`), run `uv sync --no-dev`.
- Because `backend/pyproject.toml` uses `>=` version ranges for several dependencies, `uv sync` resolves packages dynamically from `backend/pyproject.toml` and may install newer transitive versions between runs.

## Running Tests (CI Suite)

Run the fast unit and integration test suite from `backend/` with a mock OpenAI key (matching the `test` job in `.github/workflows/ci.yml`):

```bash
cd backend
export OPENAI_API_KEY="mock-key-for-tests"  # pragma: allowlist secret
uv run pytest -m "not external_service and not slow"
```

Run the slow offline integration and conformance suites (matching the parallel `backend-slow-tests` job in `.github/workflows/ci.yml`):

```bash
cd backend
export OPENAI_API_KEY="mock-key-for-tests"  # pragma: allowlist secret
uv run pytest -m "slow and not external_service"
```

## Running CI Lint, Audit, and Secret Checks

Run all checks from the repository root (matching the `lint-and-secrets` job in `.github/workflows/ci.yml`):

```bash
# Install lint/audit tools (matches CI)
pip install ruff==0.17.6 detect-secrets==1.5.0 pre-commit  # pragma: allowlist secret

# Ruff lint & format check (root pyproject.toml is the sole Ruff configuration)
ruff check .
ruff format --check .

# Config audit: no hardcoded workspace id / limit / URL / model in backend/src outside core/config.py
python backend/scripts/check_hardcoded_config.py

# Skills contract validation
python backend/scripts/check_skills.py

# Secret scan against .secrets.baseline
git ls-files -z | xargs -0 detect-secrets-hook --baseline .secrets.baseline \
  --exclude-files '.*\.lock$' \
  --exclude-files '.*-lock\.yaml$' \
  --exclude-files 'package-lock\.json' \
  --exclude-files 'skills-lock\.json' \
  --exclude-files 'evals/DATASET_FREEZE\.json'

# Or run all local hooks together via pre-commit
pre-commit run --all-files
```

## Backend Container Build

To build the backend image from the repository root (ensure `backend/vendored/pyvi` is initialized first):

```bash
docker build -f deploy/Dockerfile.backend .
```
