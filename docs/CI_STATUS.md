# CI status — P3-T14

This note records the known CI lint debt so a red `lint-and-secrets` job is not mistaken for a regression in P3-T14.

## What passes

```text
backend: check_hardcoded_config.py      -> exit 0
backend: check_skills.py                -> exit 0
backend: pytest (feature suites)        -> pass
frontend: pnpm exec tsc --noEmit        -> 0
frontend: pnpm test                     -> pass
detect-secrets                          -> skills-lock.json is a lockfile, now excluded
```

## What is still red (pre-existing)

`ruff check .` / `ruff format --check .` at the repository root fail on debt that predates this branch:

| Rule / check | Count (approx.) |
|---|---:|
| `E501` line-too-long | 340 |
| `E402` import-not-at-top | 62 |
| `BLE001` blind-except | 16 |
| `UP038` isinstance style | 14 |
| `I001` import sorting | 6 |
| others (`B008`, `B023`, `UP015`, …) | ~20 |
| files needing `ruff format` | 185 |

Most long lines are Vietnamese docstrings, prompt text, and long literal strings; they are not safe to reflow automatically. A repo-wide `ruff format` would also rewrite unrelated agent/frontend-adjacent code, so it should be a standalone formatting commit, not part of P3-T14.

## Safe local checks for this branch

```powershell
cd backend
..\.venv\Scripts\ruff.exe check src scripts --select F,E9
..\.venv\Scripts\ruff.exe check src\utils\pii_mask.py src\security\agent_guard.py `
  src\security\pii_mask.py src\agents\uc08_reviewer\agent.py --select F,E9
```

`F`/`E9` (undefined names, syntax errors) pass. The repo-wide lint job stays red until the formatting/lint cleanup is done separately.
