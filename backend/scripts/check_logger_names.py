"""Fail when backend/src calls logging.getLogger(...) with anything other than __name__.

Enforces package-hierarchical logger naming across backend/src so operators can
filter and adjust log levels by Python module prefix (e.g. ``tools.api_client``,
``services.auth``, ``agents``).

Allowed calls:
  - ``logging.getLogger(__name__)``
  - ``logging.getLogger()`` (root logger with no arguments)
  - Calls inside ``backend/src/core/logging.py``, which configures root and
    third-party loggers (``uvicorn.access``, ``httpx``, etc.).

Run from the repo root:
    python backend/scripts/check_logger_names.py
"""

from __future__ import annotations

import ast
import sys
from dataclasses import dataclass
from pathlib import Path

_reconfigure = getattr(sys.stdout, "reconfigure", None)
if callable(_reconfigure):
    _reconfigure(encoding="utf-8")

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC = REPO_ROOT / "backend" / "src"
EXEMPT_RELATIVE = {"core/logging.py"}


@dataclass(frozen=True)
class Finding:
    path: str
    line: int
    message: str

    def __str__(self) -> str:
        return f"{self.path}:{self.line}: {self.message}"


def _is_get_logger_call(node: ast.Call) -> bool:
    func = node.func
    if isinstance(func, ast.Attribute) and func.attr == "getLogger":
        return True
    if isinstance(func, ast.Name) and func.id == "getLogger":
        return True
    return False


def _is_allowed_get_logger_args(node: ast.Call) -> bool:
    # logging.getLogger() -> root logger
    if not node.args and not node.keywords:
        return True
    # logging.getLogger(__name__)
    if (
        len(node.args) == 1
        and not node.keywords
        and isinstance(node.args[0], ast.Name)
        and node.args[0].id == "__name__"
    ):
        return True
    return False


def check_file(path: Path, root: Path = SRC) -> list[Finding]:
    rel = path.relative_to(root).as_posix()
    if rel in EXEMPT_RELATIVE:
        return []
    shown = path.relative_to(REPO_ROOT).as_posix() if path.is_relative_to(REPO_ROOT) else str(path)
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(path))
    findings: list[Finding] = []

    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and _is_get_logger_call(node) and not _is_allowed_get_logger_args(node):
            segment = ast.unparse(node)
            findings.append(
                Finding(
                    path=shown,
                    line=node.lineno,
                    message=f"Use logging.getLogger(__name__) instead of {segment}",
                )
            )
    return findings


def run(src: Path = SRC) -> list[Finding]:
    findings: list[Finding] = []
    for path in sorted(src.rglob("*.py")):
        findings.extend(check_file(path, root=src))
    return findings


def main() -> int:
    findings = run()
    if not findings:
        print("OK: all loggers in backend/src use logging.getLogger(__name__).")
        return 0
    for finding in findings:
        print(finding)
    print(f"\nFound {len(findings)} non-standard logger name(s) in backend/src.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
