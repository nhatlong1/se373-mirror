# Repository Instructions (AGENTS.md)

This document describes the local setup, lint, and test commands for `se373-mirror` so that local development and automated agents match `.github/workflows/ci.yml`.

## Prerequisites & Submodules

The backend depends on the local editable submodule `backend/vendored/pyvi` (defined in `.gitmodules` and `backend/pyproject.toml`). Ensure submodules are initialized before syncing dependencies:

```bash
git submodule update --init --recursive
```

Python 3.12 and [`uv`](https://docs.astral.sh/uv/) are required for the backend. Node 22 and [`pnpm`](https://pnpm.io/) 10.26.0 are required for the frontend.

## Backend Dependency Installation

Install backend dependencies from `backend/`:

```bash
cd backend
uv sync
```

Notes:
- `backend/pyproject.toml` bounds `requires-python` to `>=3.12,<3.13` to match the Python 3.12 runtime across CI, `deploy/Dockerfile.backend`, and `deploy/validate_portainer_gitops.py` (preventing `uv sync` from resolving unsupported Python 3.15+ splits).
- `backend/uv.lock` is intentionally ignored in `backend/.gitignore` and must **not** be committed to Git.
- Do not pass `--frozen` to `uv sync` (either locally, in CI, or in `deploy/Dockerfile.backend`).
- For production-only installs, run `uv sync --no-dev` (`deploy/Dockerfile.backend` uses `uv sync --no-dev --no-install-project` to cache the third-party dependency layer separately from `backend/src`).
- Direct PyPI runtime dependencies are pinned with exact `==` versions in `backend/pyproject.toml` (while `pyvi` resolves from the local editable submodule `backend/vendored/pyvi`). Because `backend/uv.lock` remains untracked, `uv sync` still resolves transitive dependencies dynamically between runs.

## Running Tests (CI Suite)

Run backend type checking (`ty`, pinned in the `dev` dependency group in `backend/pyproject.toml`), the stale-baseline ratchet check, and the fast unit and integration test suite from `backend/` with a mock OpenAI key (matching the `test` job in `.github/workflows/ci.yml` and the `ty` hook in `.pre-commit-config.yaml`):

```bash
cd backend
uv run ty check --baseline ty-baseline.json --output-format github
uv run python scripts/check_ty_baseline.py
export OPENAI_API_KEY="mock-key-for-tests"  # pragma: allowlist secret
uv run pytest -n auto --dist loadscope -m "not external_service and not slow"
```

When you fix a baselined type error and `scripts/check_ty_baseline.py` reports stale entries, prune `backend/ty-baseline.json` from `backend/` with:

```bash
uv run ty check --baseline ty-baseline.json --update-baseline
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
# Install lint/audit tools (matches CI, including pinned pre-commit==4.7.0)
pip install -r .github/requirements-lint.txt

# Validate pre-commit hook configuration
pre-commit validate-config

# Lint GitHub Actions workflows (uses pinned actionlint + shellcheck)
actionlint

# Ruff lint & format check (root pyproject.toml is the sole Ruff configuration)
ruff check .
ruff format --check .

# Config audit: no hardcoded workspace id / limit / URL / model in backend/src outside core/config.py
python backend/scripts/check_hardcoded_config.py

# Skills contract validation
python backend/scripts/check_skills.py

# Logging guardrail: all backend/src module loggers must use logging.getLogger(__name__)
python backend/scripts/check_logger_names.py

# Logging guardrail: runtime module coverage >= 80% and stack traces in broad exception handlers
python backend/scripts/check_logging_guardrails.py

# Supply-chain guardrail: all third-party GitHub Actions uses must be pinned to 40-char commit SHAs
python tools/check_workflow_action_pins.py

# Tool parity guardrail: shared lint tool versions must match across CI, pre-commit, and backend/pyproject.toml,
# and .github/dependabot.yml must unconditionally ignore the 5 parity-locked tools
python tools/check_lint_tool_versions.py

# Secret scan against .secrets.baseline
git ls-files -z | xargs -0 detect-secrets-hook --baseline .secrets.baseline \
  --exclude-files '.*\.lock$' \
  --exclude-files '.*-lock\.yaml$' \
  --exclude-files 'package-lock\.json' \
  --exclude-files 'skills-lock\.json' \
  --exclude-files 'evals/DATASET_FREEZE\.json' \
  --exclude-files 'vendor/pii_tracer_client/assets/tokenizer\.json$' \
  --exclude-files '.*\.(jpg|jpeg|png|ico|woff2|pdf)$'

# Or install pinned pre-commit (`pip install pre-commit==4.7.0`) and run all local hooks together
pre-commit run --all-files
```

> **Coordinated lint tool bumps & Dependabot:** `.github/dependabot.yml` unconditionally ignores the 5 parity-locked tools (`ruff`, `pyyaml`, `detect-secrets`, `actionlint-py`, `shellcheck-py`) in `/.github` and `ruff`/`pyyaml` in `/backend` (enforced by `tools/check_lint_tool_versions.py`) so weekly Dependabot PRs do not cause cross-file version drift. To upgrade any of these 5 tools, bump them together across all 4 parity-checked files (`.github/requirements-lint.txt`, `.github/requirements-gitops.txt`, `.pre-commit-config.yaml`, and `backend/pyproject.toml`) and verify with `python tools/check_lint_tool_versions.py`. Because `pyyaml` is also a backend runtime dependency in `backend/pyproject.toml`, track `pyyaml` security advisories manually and apply coordinated bumps across all 4 files.

## Portainer GitOps Validation

Run Portainer 2.45 LTS GitOps validation from the repository root (matching the `validate-portainer-gitops` job in `.github/workflows/ci.yml`, which runs on PRs targeting `main` and pushes to `main`), including `docker compose config` rendering and fail-fast checks for `BIZCARE_IMAGE_TAG` and all required `api` stack variables:

```bash
pip install -r .github/requirements-gitops.txt
python3 deploy/validate_portainer_gitops.py --require-docker
```

For quick local checks without Docker (matching the `validate-portainer-gitops` pre-commit hook, which also triggers on changes to `backend/src/core/config.py`), omit `--require-docker` to skip `docker compose config` checks and run YAML hardening (`logging` rotation, `stop_grace_period`, `healthcheck.test`, `cap_drop`, `security_opt`), `.dockerignore` build-context hygiene, `deploy/.env.example` Compose-to-env parity, GitOps branch-reference, runtime env parity (`backend/src/core/config.py` primary variables mapped in `deploy/compose.yml` or listed in `COMPOSE_ENV_ALLOWLIST`, and all non-hardcoded `services.api.environment` variables documented in `deploy/.env.example`), and production Dockerfile checks (non-root final `USER`, explicit `@sha256:` digest pinning, and supported Python 3.12 and Node 22 runtime lines):

```bash
python3 deploy/validate_portainer_gitops.py
```

## Backend Infrastructure Compose Validation

Run backend infrastructure Compose validation from the repository root (matching the `validate-backend-compose` job in `.github/workflows/ci.yml`, which runs on pull requests and pushes to `staging` and `main`):

```bash
pip install -r .github/requirements-gitops.txt
python3 backend/scripts/validate_backend_compose.py --require-docker
```

For quick local checks without Docker (matching the `validate-backend-compose` pre-commit hook), omit `--require-docker` to skip `docker compose config` checks when Docker is unavailable and run YAML hardening, digest pinning, and `backend/deployment.env.example` parity validation:

```bash
python3 backend/scripts/validate_backend_compose.py
```

## Frontend Verification (CI Suite)

Quick local lint and typecheck commands from the repository root (matching the `frontend-lint` and `frontend-typecheck` pre-commit hooks):

```bash
pnpm --dir frontend lint
pnpm --dir frontend typecheck
```

Run the full frontend lint, typecheck, tests, and production build from `frontend/` (matching the `frontend` job in `.github/workflows/ci.yml`):

```bash
cd frontend
pnpm install --frozen-lockfile
pnpm lint
pnpm typecheck
pnpm test
NEXT_TELEMETRY_DISABLED=1 \
  NEXT_PUBLIC_USE_MOCK=false \
  NEXT_PUBLIC_API_BASE_URL=http://localhost:8000 \
  NEXT_PUBLIC_DEFAULT_WORKSPACE_ID=moc-mien-florist \
  pnpm build
```

See [`frontend/AGENTS.md`](frontend/AGENTS.md) for full frontend architectural guidelines and local CI parity commands (Section 9).

## Backend Container Build

To build the backend image from the repository root (ensure `backend/vendored/pyvi` is initialized first):

```bash
docker build -f deploy/Dockerfile.backend .
```
