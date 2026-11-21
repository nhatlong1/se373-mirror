"""Fail when agent code hardcodes what must come from config (task "config audit", BizCare §3.5.a / §4.3).

Checks every .py file under backend/src except core/config.py (the one place defaults may be written):

  workspace    a workspace id or business name of a configured business (read from the businesses' own
               meta.json, so a new business is checked without editing this script)
  limit        a number written for a timeout / retry / tool-call limit / repair rounds / threshold / retention
               (assignment, parameter default, keyword argument, dict.get default, os.getenv default)
  url          an http(s) URL or a localhost / 127.0.0.1 address
  model        an LLM model name (gpt-*, gemini-*, claude-*, llama*, qwen*...)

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

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC = REPO_ROOT / "backend" / "src"
CONFIG_FILE = SRC / "core" / "config.py"
BUSINESS_DATA = REPO_ROOT / "mock_apis" / "data"

LIMIT_NAME = re.compile(
    r"(timeout|retr(y|ies)|threshold|max_tool_calls|max_repairs?|repair_rounds|max_attempts|retention)",
    re.IGNORECASE,
)
URL = re.compile(r"https?://|\b(localhost|127\.0\.0\.1)(:\d+)?\b")
RESERVED_URL = re.compile(
    r"^https?://[\w.-]+\.invalid(/|$)"
)  # RFC 2606: never resolves, used as "no address"
MODEL = re.compile(
    r"\b(gpt-[\w.]+|gemini-[\w.]+|claude-[\w.]+|llama[\w.-]*\d|qwen[\w.-]*\d|o[134]-mini)\b",
    re.I,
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


def business_terms(data_dir: Path = BUSINESS_DATA) -> set[str]:
    """Workspace ids and business names of every business that has a meta.json."""
    terms: set[str] = set()
    for meta_file in sorted(data_dir.glob("*/meta.json")):
        meta = json.loads(meta_file.read_text(encoding="utf-8"))
        for value in (
            meta_file.parent.name,
            meta.get("workspace_id"),
            meta.get("name"),
        ):
            if value:
                terms.add(_fold(value))
                terms.add(_fold(value).replace("-", " "))
    return {t for t in terms if len(t) >= 4}


def _is_number(node: ast.AST | None) -> bool:
    return (
        isinstance(node, ast.Constant)
        and isinstance(node.value, int | float)
        and not isinstance(node.value, bool)
    )


def _numeric_string(node: ast.AST | None) -> bool:
    return (
        isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and bool(re.fullmatch(r"\s*\d+(\.\d+)?\s*", node.value))
    )


def _target_names(node: ast.Assign | ast.AnnAssign) -> list[str]:
    targets = node.targets if isinstance(node, ast.Assign) else [node.target]
    names = []
    for target in targets:
        if isinstance(target, ast.Name):
            names.append(target.id)
        elif isinstance(target, ast.Attribute):
            names.append(target.attr)
    return names


class _LimitVisitor(ast.NodeVisitor):
    def __init__(self) -> None:
        self.hits: list[tuple[int, str]] = []

    def visit_Assign(self, node: ast.Assign) -> None:  # noqa: N802
        self._assign(node)
        self.generic_visit(node)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:  # noqa: N802
        self._assign(node)
        self.generic_visit(node)

    def _assign(self, node: ast.Assign | ast.AnnAssign) -> None:
        if _is_number(node.value):
            for name in _target_names(node):
                if LIMIT_NAME.search(name):
                    self.hits.append(
                        (node.lineno, f"{name} = {ast.unparse(node.value)}")
                    )

    def _function(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        args = node.args
        positional = args.posonlyargs + args.args
        pairs = list(
            zip(
                positional[len(positional) - len(args.defaults) :],
                args.defaults,
                strict=True,
            )
        )
        pairs += [
            (a, d)
            for a, d in zip(args.kwonlyargs, args.kw_defaults, strict=True)
            if d is not None
        ]
        for arg, default in pairs:
            if LIMIT_NAME.search(arg.arg) and _is_number(default):
                self.hits.append(
                    (default.lineno, f"{node.name}({arg.arg}={ast.unparse(default)})")
                )
        self.generic_visit(node)

    visit_FunctionDef = _function  # noqa: N815
    visit_AsyncFunctionDef = _function  # noqa: N815

    def visit_Call(self, node: ast.Call) -> None:  # noqa: N802
        for kw in node.keywords:
            # 0 as an argument means "none" (a trace count, a client that must not retry), not a tuned limit
            if (
                kw.arg
                and LIMIT_NAME.search(kw.arg)
                and _is_number(kw.value)
                and kw.value.value != 0
            ):
                self.hits.append(
                    (
                        node.lineno,
                        f"{ast.unparse(node.func)}({kw.arg}={ast.unparse(kw.value)})",
                    )
                )
        func = node.func
        name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
        if name in ("get", "getenv") and len(node.args) == 2:
            key, default = node.args
            if (
                isinstance(key, ast.Constant)
                and isinstance(key.value, str)
                and LIMIT_NAME.search(key.value)
                and (_is_number(default) or _numeric_string(default))
            ):
                self.hits.append((node.lineno, ast.unparse(node)))
        self.generic_visit(node)


def _string_constants(tree: ast.AST):
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            yield node


def check_file(path: Path, terms: set[str], root: Path = SRC) -> list[Finding]:
    rel = path.relative_to(root).as_posix()
    shown = (
        path.relative_to(REPO_ROOT).as_posix()
        if path.is_relative_to(REPO_ROOT)
        else str(path)
    )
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
    visitor = _LimitVisitor()
    visitor.visit(tree)
    for line, text in visitor.hits:
        add(line, "limit", text)
    for node in _string_constants(tree):
        if URL.search(node.value) and not RESERVED_URL.match(node.value):
            add(node.lineno, "url", node.value)
        if MODEL.search(node.value):
            add(node.lineno, "model", node.value)
    return findings


def run(src: Path = SRC) -> list[Finding]:
    terms = business_terms()
    findings: list[Finding] = []
    for path in sorted(src.rglob("*.py")):
        if path == CONFIG_FILE or "__pycache__" in path.parts:
            continue
        findings.extend(check_file(path, terms))
    return findings


def main() -> int:
    findings = run()
    for finding in findings:
        print(finding)
    if findings:
        print(
            f"\n{len(findings)} hardcoded value(s): move them to backend/src/core/config.py / .env / agent.yaml"
        )
        return 1
    print(
        "OK: no hardcoded workspace id, limit, URL or model name in backend/src (outside core/config.py)"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
