"""Fail when agent code hardcodes a workspace id, URL, or model name that belongs in config.

Checks every .py file under backend/src except core/config.py:

  workspace    a workspace id or business name of a configured business (read from the businesses'
               own meta.json, so a new business is checked without editing this script)
  url          an http(s) URL or a localhost / 127.0.0.1 address
  model        an LLM model name (gpt-*, gemini-*, claude-*, llama*, qwen*...)

Numeric defaults are intentionally not checked. Whether a number belongs in config depends on its
role (business policy vs transport retry/backoff mechanics), which is a review decision, not a
mechanically decidable rule.

Run from the repo root:  python backend/scripts/check_hardcoded_config.py   (exit code 1 when something is found)
"""

from __future__ import annotations

import ast
import json
import re
import sys
import unicodedata
from dataclasses import dataclass
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC = REPO_ROOT / "backend" / "src"
CONFIG_RELATIVE = "core/config.py"
BUSINESS_DATA = REPO_ROOT / "mock_apis" / "data"

URL = re.compile(r"https?://|\b(localhost|127\.0\.0\.1)(:\d+)?\b")
RESERVED_URL = re.compile(r"^https?://[\w.-]+\.invalid(/|$)")  # RFC 2606: never resolves, used as "no address"
MODEL = re.compile(
    r"\b(gpt-[\w.]+|gemini-[\w.]+|claude-[\w.]+|llama[\w.-]*\d|qwen[\w.-]*\d|o[134]-mini)\b",
    re.IGNORECASE,
)

# (file relative to backend/src, rule) -> why it is allowed. Keep this list short and explained.
ALLOWED: dict[tuple[str, str], str] = {
    (
        "observability/cost_calculator.py",
        "model",
    ): "price list keyed by model name (data, not a model choice)",
}


@dataclass(frozen=True)
class Finding:
    path: str
    line: int
    rule: str
    text: str

    def __str__(self) -> str:
        return f"{self.path}:{self.line}: [{self.rule}] {self.text}"


def _fold(text: str) -> str:
    """Lowercase without Vietnamese accents, so 'Mộc Miên' and 'moc mien' both match."""
    text = unicodedata.normalize("NFD", text.replace("đ", "d").replace("Đ", "D"))
    return "".join(c for c in text if unicodedata.category(c) != "Mn").lower()


def business_terms(data_dir: Path | None = None) -> set[str]:
    """Workspace ids and business names of every business that has a meta.json."""
    resolved_dir = BUSINESS_DATA if data_dir is None else data_dir
    if not resolved_dir.is_dir():
        raise RuntimeError(f"Business metadata directory not found: {resolved_dir}")
    meta_files = sorted(resolved_dir.glob("*/meta.json"))
    if not meta_files:
        raise RuntimeError(f"No business metadata files (*/meta.json) found in {resolved_dir}")
    terms: set[str] = set()
    for meta_file in meta_files:
        meta = json.loads(meta_file.read_text(encoding="utf-8"))
        for value in (
            meta_file.parent.name,
            meta.get("workspace_id"),
            meta.get("name"),
        ):
            if value:
                terms.add(_fold(value))
                terms.add(_fold(value).replace("-", " "))
    filtered = {t for t in terms if len(t) >= 4}
    if not filtered:
        raise RuntimeError(f"Business metadata in {resolved_dir} yielded no terms")
    return filtered


def _string_constants(tree: ast.AST):
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            yield node


def check_file(path: Path, terms: set[str], root: Path = SRC) -> list[Finding]:
    rel = path.relative_to(root).as_posix()
    shown = path.relative_to(REPO_ROOT).as_posix() if path.is_relative_to(REPO_ROOT) else str(path)
    source = path.read_text(encoding="utf-8")
    findings: list[Finding] = []

    def add(line: int, rule: str, text: str) -> None:
        if (rel, rule) not in ALLOWED:
            findings.append(Finding(shown, line, rule, text.strip()[:120]))

    # workspace ids / business names: plain text, so comments and docstrings count too
    for number, line in enumerate(source.splitlines(), 1):
        folded = _fold(line)
        for term in terms:
            if term in folded:
                add(number, "workspace", line)
                break

    tree = ast.parse(source, filename=str(path))
    for node in _string_constants(tree):
        if URL.search(node.value) and not RESERVED_URL.match(node.value):
            add(node.lineno, "url", node.value)
        if MODEL.search(node.value):
            add(node.lineno, "model", node.value)
    return findings


def run(src: Path = SRC, data_dir: Path | None = None) -> list[Finding]:
    terms = business_terms(data_dir)
    findings: list[Finding] = []
    for path in sorted(src.rglob("*.py")):
        if path.relative_to(src).as_posix() == CONFIG_RELATIVE:
            continue
        if "__pycache__" in path.parts:
            continue
        findings.extend(check_file(path, terms, root=src))
    return findings


def main() -> int:
    try:
        findings = run()
    except RuntimeError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    for finding in findings:
        print(finding)
    if findings:
        print(f"\n{len(findings)} hardcoded value(s): move them to backend/src/core/config.py / .env / agent.yaml")
        return 1
    print("OK: no hardcoded workspace id, URL or model name in backend/src (outside core/config.py)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
