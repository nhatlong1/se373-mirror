"""Fail when shared lint tool versions drift across CI, pre-commit, and backend configs.

Verifies exact version parity for the five shared lint/audit tools:
  - ``ruff``
  - ``pyyaml``
  - ``detect-secrets``
  - ``actionlint-py``
  - ``shellcheck-py``

Checked files:
  - ``.github/requirements-lint.txt``
  - ``.github/requirements-gitops.txt``
  - ``.pre-commit-config.yaml`` (SHA-pinned repo ``rev:`` comments and hook ``additional_dependencies``)
  - ``backend/pyproject.toml`` (``[project].dependencies`` and ``[dependency-groups]``)

Run from the repo root:
    python tools/check_lint_tool_versions.py
"""

from __future__ import annotations

import argparse
import re
import sys
import tomllib
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

import yaml

_reconfigure = getattr(sys.stdout, "reconfigure", None)
if callable(_reconfigure):
    _reconfigure(encoding="utf-8")

REPO_ROOT = Path(__file__).resolve().parents[1]

REQ_LINT_REL = Path(".github/requirements-lint.txt")
REQ_GITOPS_REL = Path(".github/requirements-gitops.txt")
PRE_COMMIT_REL = Path(".pre-commit-config.yaml")
PYPROJECT_REL = Path("backend/pyproject.toml")

SHARED_TOOLS: tuple[str, ...] = (
    "ruff",
    "pyyaml",
    "detect-secrets",
    "actionlint-py",
    "shellcheck-py",
)

EXPECTED_TOOLS_BY_FILE: dict[Path, frozenset[str]] = {
    REQ_LINT_REL: frozenset(SHARED_TOOLS),
    REQ_GITOPS_REL: frozenset({"pyyaml"}),
    PRE_COMMIT_REL: frozenset(SHARED_TOOLS),
    PYPROJECT_REL: frozenset({"pyyaml", "ruff"}),
}

PRE_COMMIT_REPO_TO_TOOL: dict[str, str] = {
    "https://github.com/astral-sh/ruff-pre-commit": "ruff",
    "https://github.com/yelp/detect-secrets": "detect-secrets",  # pragma: allowlist secret
}

COMMIT_SHA_RE = re.compile(r"^[0-9a-f]{40}$")
REV_VERSION_COMMENT_RE = re.compile(r"^\s*#\s*v(\d+\.\d+\.\d+(?:\.\d+)*)(?:\s+#.*)?\s*$")
REQ_ENTRY_RE = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)(?:\[[^\]]*\])?\s*(?:(==)\s*([^\s;#]+)|(.*))?$")


@dataclass(frozen=True)
class Pin:
    tool: str
    version: str
    path: str
    location: str


@dataclass(frozen=True)
class Finding:
    path: str
    location: str
    reason: str

    def __str__(self) -> str:
        return f"{self.path} ({self.location}): {self.reason}"


def _normalize_package_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name.strip().lower())


def _normalize_repo_url(url: str) -> str:
    normalized = url.strip().rstrip("/").lower()
    if normalized.endswith(".git"):
        normalized = normalized[:-4]
    return normalized


def _display_path(path: Path, repo_root: Path) -> str:
    return path.relative_to(repo_root).as_posix() if path.is_relative_to(repo_root) else str(path)


def _parse_requirement_entry(raw_entry: str) -> tuple[str | None, str | None, str | None]:
    """Parse a PEP 508 / requirements.txt line into ``(normalized_name, exact_version, error)``.

    Returns ``(None, None, None)`` for blank/comment-only lines or pip options.
    """
    no_comment = raw_entry.split("#", 1)[0].strip()
    if not no_comment or no_comment.startswith("-"):
        return None, None, None

    # Strip environment markers (`; python_version >= ...`)
    spec_part = no_comment.split(";", 1)[0].strip()
    match = REQ_ENTRY_RE.match(spec_part)
    if not match:
        return None, None, None

    name = _normalize_package_name(match.group(1))
    op = match.group(2)
    version = match.group(3)
    remainder = (match.group(4) or "").strip()

    if op == "==" and version and not remainder:
        return name, version, None

    return name, None, f"requirement for '{name}' must use an exact '==' pin (found '{spec_part}')"


def _collect_requirements_file(
    rel_path: Path,
    repo_root: Path,
    expected_tools: frozenset[str],
) -> tuple[list[Pin], list[Finding]]:
    path = repo_root / rel_path
    shown = _display_path(path, repo_root)
    pins: list[Pin] = []
    findings: list[Finding] = []

    try:
        raw_text = path.read_text(encoding="utf-8")
    except OSError as exc:
        return [], [Finding(path=shown, location="file", reason=f"failed to read file: {exc}")]

    seen_tools: set[str] = set()
    for line_no, line in enumerate(raw_text.splitlines(), start=1):
        name, version, error = _parse_requirement_entry(line)
        if name is None or name not in SHARED_TOOLS:
            continue
        seen_tools.add(name)
        location = f"line {line_no}"
        if error is not None or version is None:
            findings.append(Finding(path=shown, location=location, reason=error or f"unpinned '{name}'"))
        else:
            pins.append(Pin(tool=name, version=version, path=shown, location=location))

    for missing_tool in sorted(expected_tools - seen_tools):
        findings.append(Finding(path=shown, location="file", reason=f"missing pin for '{missing_tool}'"))

    return pins, findings


def _collect_pyproject_toml(
    rel_path: Path,
    repo_root: Path,
    expected_tools: frozenset[str],
) -> tuple[list[Pin], list[Finding]]:
    path = repo_root / rel_path
    shown = _display_path(path, repo_root)
    pins: list[Pin] = []
    findings: list[Finding] = []

    try:
        raw_text = path.read_text(encoding="utf-8")
        data = tomllib.loads(raw_text)
    except (OSError, tomllib.TOMLDecodeError) as exc:
        return [], [Finding(path=shown, location="file", reason=f"failed to parse TOML: {exc}")]

    dep_lists: list[tuple[str, list[object]]] = []

    project = data.get("project")
    if isinstance(project, dict):
        deps = project.get("dependencies")
        if isinstance(deps, list):
            dep_lists.append(("[project].dependencies", deps))
        opt_deps = project.get("optional-dependencies")
        if isinstance(opt_deps, dict):
            for group_name, entries in opt_deps.items():
                if isinstance(entries, list):
                    dep_lists.append((f"[project.optional-dependencies].{group_name}", entries))

    dep_groups = data.get("dependency-groups")
    if isinstance(dep_groups, dict):
        for group_name, entries in dep_groups.items():
            if isinstance(entries, list):
                dep_lists.append((f"[dependency-groups].{group_name}", entries))

    seen_tools: set[str] = set()
    for section, entries in dep_lists:
        for entry in entries:
            if not isinstance(entry, str):
                continue
            name, version, error = _parse_requirement_entry(entry)
            if name is None or name not in SHARED_TOOLS:
                continue
            seen_tools.add(name)
            if error is not None or version is None:
                findings.append(Finding(path=shown, location=section, reason=error or f"unpinned '{name}'"))
            else:
                pins.append(Pin(tool=name, version=version, path=shown, location=section))

    for missing_tool in sorted(expected_tools - seen_tools):
        findings.append(Finding(path=shown, location="file", reason=f"missing pin for '{missing_tool}'"))

    return pins, findings


def _extract_mapping_nodes(mapping: yaml.MappingNode) -> dict[str, yaml.Node]:
    result: dict[str, yaml.Node] = {}
    for key_node, val_node in mapping.value:
        if isinstance(key_node, yaml.ScalarNode):
            result[str(key_node.value)] = val_node
    return result


def _extract_sha_rev_comment_version(raw_line: str, rev_value: str) -> str | None:
    """Extract ``X.Y.Z`` from a ``rev: <sha>  # vX.Y.Z`` line, or return ``None``."""
    idx = raw_line.find(rev_value)
    if idx == -1:
        return None
    trailing = raw_line[idx + len(rev_value) :]
    # Strip optional closing quote if the SHA was quoted in YAML
    trailing = trailing.lstrip("\"'")
    match = REV_VERSION_COMMENT_RE.match(trailing)
    if not match:
        return None
    return match.group(1)


def _collect_pre_commit_config(
    rel_path: Path,
    repo_root: Path,
    expected_tools: frozenset[str],
) -> tuple[list[Pin], list[Finding]]:
    path = repo_root / rel_path
    shown = _display_path(path, repo_root)
    pins: list[Pin] = []
    findings: list[Finding] = []

    try:
        raw_text = path.read_text(encoding="utf-8")
        root_node = yaml.compose(raw_text)
    except (OSError, yaml.YAMLError) as exc:
        return [], [Finding(path=shown, location="file", reason=f"failed to parse YAML: {exc}")]

    if not isinstance(root_node, yaml.MappingNode):
        return [], [Finding(path=shown, location="file", reason="pre-commit config root must be a YAML mapping")]

    raw_lines = raw_text.splitlines()
    root_map = _extract_mapping_nodes(root_node)
    repos_node = root_map.get("repos")
    if not isinstance(repos_node, yaml.SequenceNode):
        return [], [Finding(path=shown, location="repos", reason="'repos' must be a YAML list")]

    seen_tools: set[str] = set()

    for repo_idx, repo_node in enumerate(repos_node.value, start=1):
        if not isinstance(repo_node, yaml.MappingNode):
            continue
        repo_map = _extract_mapping_nodes(repo_node)
        repo_val_node = repo_map.get("repo")
        repo_url = repo_val_node.value.strip() if isinstance(repo_val_node, yaml.ScalarNode) else ""
        normalized_repo = _normalize_repo_url(repo_url)
        tracked_tool = PRE_COMMIT_REPO_TO_TOOL.get(normalized_repo)

        if normalized_repo not in {"local", "meta"}:
            rev_node = repo_map.get("rev")
            rev_str = rev_node.value.strip() if isinstance(rev_node, yaml.ScalarNode) else ""
            rev_line_no = rev_node.start_mark.line + 1 if rev_node is not None else repo_node.start_mark.line + 1
            location = f"repo '{repo_url or f'#{repo_idx}'}' line {rev_line_no}"

            if COMMIT_SHA_RE.match(rev_str):
                raw_line = raw_lines[rev_line_no - 1] if 1 <= rev_line_no <= len(raw_lines) else ""
                comment_version = _extract_sha_rev_comment_version(raw_line, rev_str)
                if comment_version is None:
                    findings.append(
                        Finding(
                            path=shown,
                            location=location,
                            reason="SHA-pinned hook rev must include an inline '# vX.Y.Z' version comment",
                        )
                    )
                    if tracked_tool is not None:
                        seen_tools.add(tracked_tool)
                elif tracked_tool is not None:
                    seen_tools.add(tracked_tool)
                    pins.append(Pin(tool=tracked_tool, version=comment_version, path=shown, location=location))
            elif tracked_tool is not None:
                seen_tools.add(tracked_tool)
                findings.append(
                    Finding(
                        path=shown,
                        location=location,
                        reason=(
                            f"tracked repo for '{tracked_tool}' must be pinned to a 40-char lowercase "
                            f"commit SHA with a '# vX.Y.Z' comment (found rev '{rev_str}')"
                        ),
                    )
                )

        hooks_node = repo_map.get("hooks")
        if not isinstance(hooks_node, yaml.SequenceNode):
            continue

        for hook_idx, hook_node in enumerate(hooks_node.value, start=1):
            if not isinstance(hook_node, yaml.MappingNode):
                continue
            hook_map = _extract_mapping_nodes(hook_node)
            hook_id_node = hook_map.get("id")
            hook_id = hook_id_node.value.strip() if isinstance(hook_id_node, yaml.ScalarNode) else f"#{hook_idx}"

            add_deps_node = hook_map.get("additional_dependencies")
            if not isinstance(add_deps_node, yaml.SequenceNode):
                continue

            for dep_node in add_deps_node.value:
                if not isinstance(dep_node, yaml.ScalarNode):
                    continue
                dep_entry = str(dep_node.value)
                name, version, error = _parse_requirement_entry(dep_entry)
                if name is None or name not in SHARED_TOOLS:
                    continue
                seen_tools.add(name)
                dep_line_no = dep_node.start_mark.line + 1
                location = f"hook '{hook_id}' additional_dependencies (line {dep_line_no})"
                if error is not None or version is None:
                    findings.append(Finding(path=shown, location=location, reason=error or f"unpinned '{name}'"))
                else:
                    pins.append(Pin(tool=name, version=version, path=shown, location=location))

    for missing_tool in sorted(expected_tools - seen_tools):
        findings.append(Finding(path=shown, location="file", reason=f"missing pin for '{missing_tool}'"))

    return pins, findings


def check_lint_tool_versions(repo_root: Path = REPO_ROOT) -> list[Finding]:
    """Validate version parity for all shared lint tools across repository config files."""
    all_pins: list[Pin] = []
    findings: list[Finding] = []

    lint_pins, lint_findings = _collect_requirements_file(
        REQ_LINT_REL,
        repo_root,
        EXPECTED_TOOLS_BY_FILE[REQ_LINT_REL],
    )
    all_pins.extend(lint_pins)
    findings.extend(lint_findings)

    gitops_pins, gitops_findings = _collect_requirements_file(
        REQ_GITOPS_REL,
        repo_root,
        EXPECTED_TOOLS_BY_FILE[REQ_GITOPS_REL],
    )
    all_pins.extend(gitops_pins)
    findings.extend(gitops_findings)

    pre_commit_pins, pre_commit_findings = _collect_pre_commit_config(
        PRE_COMMIT_REL,
        repo_root,
        EXPECTED_TOOLS_BY_FILE[PRE_COMMIT_REL],
    )
    all_pins.extend(pre_commit_pins)
    findings.extend(pre_commit_findings)

    pyproject_pins, pyproject_findings = _collect_pyproject_toml(
        PYPROJECT_REL,
        repo_root,
        EXPECTED_TOOLS_BY_FILE[PYPROJECT_REL],
    )
    all_pins.extend(pyproject_pins)
    findings.extend(pyproject_findings)

    pins_by_tool: dict[str, list[Pin]] = defaultdict(list)
    for pin in all_pins:
        pins_by_tool[pin.tool].append(pin)

    lint_shown = REQ_LINT_REL.as_posix()
    for tool in SHARED_TOOLS:
        tool_pins = pins_by_tool.get(tool, [])
        if len(tool_pins) < 2:
            continue

        lint_tool_pins = [p for p in tool_pins if p.path == lint_shown]
        canonical = lint_tool_pins[0] if lint_tool_pins else tool_pins[0]

        for pin in tool_pins:
            if pin.version != canonical.version:
                findings.append(
                    Finding(
                        path=pin.path,
                        location=pin.location,
                        reason=(
                            f"version mismatch for '{tool}': found '{pin.version}', "
                            f"expected '{canonical.version}' (from {canonical.path} {canonical.location})"
                        ),
                    )
                )

    return findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Verify exact version parity for shared lint tools across CI, pre-commit, and backend configs."
    )
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=REPO_ROOT,
        help="Path to the repository root (defaults to this script's repository root).",
    )
    args = parser.parse_args(argv)

    findings = check_lint_tool_versions(args.repo_root)
    if not findings:
        print("OK: all shared lint tool versions are aligned across CI, pre-commit, and backend configs.")
        return 0

    for finding in findings:
        print(finding)
    print(f"\nFound {len(findings)} lint tool version parity issue(s).")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
