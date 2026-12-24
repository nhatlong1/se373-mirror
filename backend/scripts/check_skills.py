"""Check the 5 skills (BizCare §4.2, de_tai_03 §4.2): full contract, no business data, no arbitrary-command scripts.

For every folder in skills/ (and the 5 required ones must exist):
  contract   SKILL.md has front matter `name` (= folder name) and `description`, and sections for: when to use,
             inputs/outputs, steps, constraints, examples, final check
  business   no workspace id, business name, sample code, branch or service name of a configured business
             (read from mock_apis/data/*/meta.json), and no API address / port
  scripts    only .py helpers; each one is pure: no subprocess / os / network / file access / eval / exec

Run from the repo root:  python backend/scripts/check_skills.py   (exit code 1 when a problem is found)
"""

from __future__ import annotations

import ast
import json
import re
import sys
import unicodedata
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SKILLS = REPO_ROOT / "skills"
BUSINESS_DATA = REPO_ROOT / "mock_apis" / "data"

REQUIRED_SKILLS = (
    "intent-extraction",
    "policy-answer",
    "order-lookup",
    "ticket-triage",
    "reply-review",
)
# de_tai_03 §4.2: tên, mô tả, khi nào dùng, đầu vào/đầu ra, các bước, ràng buộc, ví dụ, final check
REQUIRED_SECTIONS = {
    "when to use": re.compile(r"^#+ .*when to use", re.I | re.M),
    "inputs and outputs": re.compile(r"^#+ .*(inputs? and outputs?|inputs? / outputs?)", re.I | re.M),
    "steps": re.compile(r"^#+ .*(step-by-step|workflow|steps)", re.I | re.M),
    "constraints": re.compile(r"^#+ .*constraints", re.I | re.M),
    "examples": re.compile(r"^#+ .*examples?", re.I | re.M),
    "final check": re.compile(r"^#+ .*final check", re.I | re.M),
}
ADDRESS = re.compile(r"https?://(?!json-schema\.org)|\blocalhost\b|127\.0\.0\.1|\bport\s*`?\d{4}", re.I)
SCRIPT_SUFFIXES = {".py"}
ALLOWED_IMPORTS = frozenset(
    {
        "__future__",
        "argparse",
        "collections",
        "dataclasses",
        "datetime",
        "decimal",
        "enum",
        "functools",
        "itertools",
        "json",
        "math",
        "re",
        "string",
        "sys",
        "typing",
        "unicodedata",
    }
)
ALLOWED_SYS_ATTRS = frozenset({"exit", "stdout", "stderr", "argv"})
FORBIDDEN_CALLS = frozenset(
    {
        "eval",
        "exec",
        "compile",
        "__import__",
        "open",
        "input",
        "breakpoint",
        "getattr",
        "setattr",
        "delattr",
        "globals",
        "locals",
        "vars",
    }
)
FORBIDDEN_DUNDER_ATTRS = frozenset(
    {
        "__builtins__",
        "__globals__",
        "__subclasses__",
        "__import__",
        "__loader__",
        "__spec__",
        "__code__",
    }
)


def _fold(text: str) -> str:
    text = unicodedata.normalize("NFD", text.replace("đ", "d").replace("Đ", "D"))
    return "".join(c for c in text if unicodedata.category(c) != "Mn").lower()


def business_terms(data_dir: Path | None = None) -> dict[str, str]:
    """folded term -> where it comes from, for every business with a meta.json."""
    resolved_dir = BUSINESS_DATA if data_dir is None else data_dir
    if not resolved_dir.is_dir():
        raise RuntimeError(f"Business metadata directory not found: {resolved_dir}")
    meta_files = sorted(resolved_dir.glob("*/meta.json"))
    if not meta_files:
        raise RuntimeError(f"No business metadata files (*/meta.json) found in {resolved_dir}")

    terms: dict[str, str] = {}

    def add(value: object, source: str) -> None:
        if isinstance(value, str) and len(value.strip()) >= 4:
            terms[_fold(value.strip())] = source

    for meta_file in meta_files:
        meta = json.loads(meta_file.read_text(encoding="utf-8"))
        ws = meta_file.parent.name
        add(ws, f"{ws}: workspace id")
        add(ws.replace("-", " "), f"{ws}: workspace id")
        add(meta.get("name"), f"{ws}: business name")
        for loc in meta.get("locations") or []:
            add(loc.get("name"), f"{ws}: branch name")
            add(loc.get("address"), f"{ws}: branch address")
        for cap in ("order", "booking"):
            section = meta.get(cap) or {}
            add(section.get("code_example"), f"{ws}: sample {cap} code")
            for service in section.get("services") or []:
                add(service.get("label"), f"{ws}: service name")
        data_file = meta_file.with_name("data.json")
        if data_file.is_file():
            data = json.loads(data_file.read_text(encoding="utf-8"))
            for product in data.get("products") or []:
                add(product.get("name"), f"{ws}: product name")
            for customer in data.get("customers") or []:
                add(customer.get("phone"), f"{ws}: customer phone")
                add(customer.get("full_name"), f"{ws}: customer name")
            for kind in ("orders", "bookings", "requests"):
                for record in data.get(kind) or []:
                    add(record.get("code"), f"{ws}: {kind[:-1]} code")
    if not terms:
        raise RuntimeError(f"Business metadata in {resolved_dir} yielded no terms")
    return terms


def _front_matter(text: str) -> dict[str, str]:
    match = re.match(r"^---\n(.*?)\n---\n", text, re.S)
    if not match:
        return {}
    fields = {}
    for line in match.group(1).splitlines():
        if ":" in line:
            key, value = line.split(":", 1)
            fields[key.strip()] = value.strip()
    return fields


def check_contract(skill: Path) -> list[str]:
    path = skill / "SKILL.md"
    if not path.is_file():
        return [f"{skill.name}: missing SKILL.md"]
    text = path.read_text(encoding="utf-8")
    meta = _front_matter(text)
    problems = []
    if meta.get("name") != skill.name:
        problems.append(f"{skill.name}/SKILL.md: front matter name must be {skill.name!r}")
    if len(meta.get("description", "")) < 40:
        problems.append(f"{skill.name}/SKILL.md: front matter needs a real description")
    for section, pattern in REQUIRED_SECTIONS.items():
        if not pattern.search(text):
            problems.append(f"{skill.name}/SKILL.md: missing section '{section}'")
    return problems


def _rel_skill_path(path: Path, skill: Path) -> str:
    if path.is_relative_to(SKILLS):
        return path.relative_to(SKILLS).as_posix()
    return path.relative_to(skill.parent).as_posix()


def check_business_data(skill: Path, terms: dict[str, str]) -> list[str]:
    problems = []
    for path in sorted(p for p in skill.rglob("*") if p.is_file() and "__pycache__" not in p.parts):
        rel = _rel_skill_path(path, skill)
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            problems.append(f"{rel}: binary file in a skill")
            continue
        for number, line in enumerate(text.splitlines(), 1):
            folded = _fold(line)
            for term, source in terms.items():
                if term in folded:
                    problems.append(f"{rel}:{number}: business data ({source}): {line.strip()[:100]}")
            if ADDRESS.search(line):
                problems.append(f"{rel}:{number}: API address / port: {line.strip()[:100]}")
    return problems


def _collect_sys_aliases(nodes: list[ast.AST]) -> set[str]:
    aliases: set[str] = set()
    for node in nodes:
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "sys":
                    aliases.add(alias.asname or "sys")
    changed = True
    while changed:
        changed = False
        for node in nodes:
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Name) and node.value.id in aliases:
                for target in node.targets:
                    if isinstance(target, ast.Name) and target.id not in aliases:
                        aliases.add(target.id)
                        changed = True
            elif (
                isinstance(node, ast.AnnAssign)
                and isinstance(node.target, ast.Name)
                and isinstance(node.value, ast.Name)
                and node.value.id in aliases
                and node.target.id not in aliases
            ):
                aliases.add(node.target.id)
                changed = True
    return aliases


def _collect_re_aliases(nodes: list[ast.AST]) -> set[str]:
    aliases: set[str] = set()
    reassigned: set[str] = set()
    for node in nodes:
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "re":
                    aliases.add(alias.asname or "re")
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    reassigned.add(target.id)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            reassigned.add(node.target.id)
    return aliases - reassigned


def check_scripts(skill: Path) -> list[str]:
    problems = []
    for path in sorted(p for p in skill.rglob("*") if p.is_file() and "__pycache__" not in p.parts):
        rel = _rel_skill_path(path, skill)
        in_scripts = "scripts" in path.relative_to(skill).parts
        if path.suffix in {".sh", ".bash", ".ps1", ".bat", ".cmd", ".exe"} or (
            in_scripts and path.suffix not in SCRIPT_SUFFIXES
        ):
            problems.append(f"{rel}: only pure Python helpers are allowed in a skill")
            continue
        if path.suffix != ".py":
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        except SyntaxError as exc:
            line = exc.lineno or 1
            problems.append(f"{rel}:{line}: syntax error: {exc.msg}")
            continue
        nodes = list(ast.walk(tree))
        sys_aliases = _collect_sys_aliases(nodes)
        re_aliases = _collect_re_aliases(nodes)
        for node in nodes:
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".")[0]
                    if top not in ALLOWED_IMPORTS:
                        problems.append(
                            f"{rel}:{node.lineno}: disallowed import {alias.name!r} "
                            "(only pure stdlib allowlist permitted)"
                        )
                    elif top == "sys" and "." in alias.name:
                        problems.append(f"{rel}:{node.lineno}: disallowed sys import {alias.name!r}")
            elif isinstance(node, ast.ImportFrom):
                if node.level > 0:
                    problems.append(f"{rel}:{node.lineno}: relative import is not allowed in skill scripts")
                    continue
                module = node.module or ""
                top = module.split(".")[0]
                if top not in ALLOWED_IMPORTS:
                    problems.append(
                        f"{rel}:{node.lineno}: disallowed import from {module!r} (only pure stdlib allowlist permitted)"
                    )
                for alias in node.names:
                    if alias.name == "*":
                        problems.append(f"{rel}:{node.lineno}: wildcard import from {module!r} is not allowed")
                    elif top == "sys" and (module != "sys" or alias.name not in ALLOWED_SYS_ATTRS):
                        problems.append(f"{rel}:{node.lineno}: disallowed sys attribute import {alias.name!r}")
            elif isinstance(node, ast.Attribute):
                if node.attr in FORBIDDEN_DUNDER_ATTRS:
                    problems.append(f"{rel}:{node.lineno}: forbidden dunder attribute {node.attr!r}")
                if isinstance(node.value, ast.Name) and node.value.id in sys_aliases:
                    if node.attr not in ALLOWED_SYS_ATTRS:
                        problems.append(f"{rel}:{node.lineno}: disallowed sys attribute {node.value.id}.{node.attr}")
            elif isinstance(node, ast.Name):
                if node.id in FORBIDDEN_DUNDER_ATTRS:
                    problems.append(f"{rel}:{node.lineno}: forbidden dunder reference {node.id!r}")
            elif isinstance(node, ast.Call):
                if isinstance(node.func, ast.Name) and node.func.id in FORBIDDEN_CALLS:
                    problems.append(f"{rel}:{node.lineno}: forbidden call {node.func.id}()")
                elif isinstance(node.func, ast.Attribute) and node.func.attr in FORBIDDEN_CALLS:
                    if (
                        node.func.attr == "compile"
                        and isinstance(node.func.value, ast.Name)
                        and node.func.value.id in re_aliases
                    ):
                        continue
                    problems.append(f"{rel}:{node.lineno}: forbidden call .{node.func.attr}()")
    return problems


def run(skills_dir: Path = SKILLS, data_dir: Path | None = None) -> list[str]:
    terms = business_terms(data_dir)
    problems = [
        f"skills/{name}: required skill is missing" for name in REQUIRED_SKILLS if not (skills_dir / name).is_dir()
    ]
    for skill in sorted(p for p in skills_dir.iterdir() if p.is_dir() and not p.name.startswith(".")):
        problems += check_contract(skill)
        problems += check_business_data(skill, terms)
        problems += check_scripts(skill)
    return problems


def main() -> int:
    try:
        problems = run()
    except RuntimeError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    for problem in problems:
        print(problem)
    if problems:
        print(f"\n{len(problems)} problem(s) in skills/")
        return 1
    print(f"OK: {len(REQUIRED_SKILLS)} required skills present; contract, business data and scripts checks pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
