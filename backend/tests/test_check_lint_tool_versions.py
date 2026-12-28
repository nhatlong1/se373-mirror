"""Tests for lint tool version parity guardrail in tools/check_lint_tool_versions.py."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
CHECKER_PATH = REPO_ROOT / "tools" / "check_lint_tool_versions.py"

RUFF_SHA = "a1b2c3d4" * 5
SECOND_HOOK_SHA = "b2c3d4e5" * 5


def _load_checker() -> ModuleType:
    module_name = "check_lint_tool_versions"
    if module_name in sys.modules:
        return sys.modules[module_name]
    spec = importlib.util.spec_from_file_location(module_name, CHECKER_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


def _write_valid_repo(
    root: Path,
    *,
    requirements_lint: str | None = None,
    requirements_gitops: str | None = None,
    pre_commit_config: str | None = None,
    pyproject_toml: str | None = None,
    dependabot_yml: str | None = None,
) -> None:
    (root / ".github").mkdir(parents=True, exist_ok=True)
    (root / "backend").mkdir(parents=True, exist_ok=True)

    (root / ".github" / "requirements-lint.txt").write_text(
        requirements_lint
        if requirements_lint is not None
        else (
            "ruff==0.17.8\n"
            "detect-secrets==1.5.0\n"
            "pre-commit==4.7.0\n"
            "pyyaml==6.0.5\n"
            "actionlint-py==1.7.12.25\n"
            "shellcheck-py==0.12.0.1\n"
        ),
        encoding="utf-8",
    )
    (root / ".github" / "requirements-gitops.txt").write_text(
        requirements_gitops if requirements_gitops is not None else "pyyaml==6.0.5\n",
        encoding="utf-8",
    )
    (root / ".pre-commit-config.yaml").write_text(
        pre_commit_config
        if pre_commit_config is not None
        else (
            "repos:\n"
            "  - repo: https://github.com/astral-sh/ruff-pre-commit\n"
            f"    rev: {RUFF_SHA}  # v0.17.8  # pragma: allowlist secret\n"
            "    hooks:\n"
            "      - id: ruff\n"
            "  - repo: https://github.com/Yelp/detect-secrets\n"
            f"    rev: {SECOND_HOOK_SHA}  # v1.5.0  # pragma: allowlist secret\n"
            "    hooks:\n"
            "      - id: detect-secrets\n"
            "  - repo: local\n"
            "    hooks:\n"
            "      - id: check-lint-tool-versions\n"
            "        name: Check lint tool version parity\n"
            "        entry: python tools/check_lint_tool_versions.py\n"
            "        language: python\n"
            "        additional_dependencies: [pyyaml==6.0.5]\n"
            "      - id: actionlint\n"
            "        name: Lint GitHub Actions workflows\n"
            "        entry: actionlint\n"
            "        language: python\n"
            "        additional_dependencies:\n"
            "          - actionlint-py==1.7.12.25\n"
            "          - shellcheck-py==0.12.0.1\n"
        ),
        encoding="utf-8",
    )
    (root / "backend" / "pyproject.toml").write_text(
        pyproject_toml
        if pyproject_toml is not None
        else (
            "[project]\n"
            'name = "BizCare"\n'
            'version = "0.1.0"\n'
            "dependencies = [\n"
            '    "pyyaml==6.0.5",\n'
            "]\n\n"
            "[dependency-groups]\n"
            "dev = [\n"
            '    "ruff==0.17.8",\n'
            "]\n"
        ),
        encoding="utf-8",
    )
    (root / ".github" / "dependabot.yml").write_text(
        dependabot_yml
        if dependabot_yml is not None
        else (
            "version: 2\n"
            "updates:\n"
            '  - package-ecosystem: "pip"\n'
            '    directory: "/.github"\n'
            "    schedule:\n"
            '      interval: "weekly"\n'
            "    ignore:\n"
            '      - dependency-name: "ruff"\n'
            '      - dependency-name: "pyyaml"\n'
            '      - dependency-name: "detect-secrets"\n'
            '      - dependency-name: "actionlint-py"\n'
            '      - dependency-name: "shellcheck-py"\n'
            '  - package-ecosystem: "pip"\n'
            '    directory: "/backend"\n'
            "    schedule:\n"
            '      interval: "weekly"\n'
            "    ignore:\n"
            '      - dependency-name: "pyvi"\n'
            '      - dependency-name: "ruff"\n'
            '      - dependency-name: "pyyaml"\n'
        ),
        encoding="utf-8",
    )


def test_repository_lint_tool_versions_pass() -> None:
    checker = _load_checker()
    findings = checker.check_lint_tool_versions()
    assert findings == []
    assert checker.main([]) == 0


def test_valid_synthetic_repo_passes(tmp_path: Path) -> None:
    checker = _load_checker()
    _write_valid_repo(tmp_path)
    assert checker.check_lint_tool_versions(tmp_path) == []
    assert checker.main(["--repo-root", str(tmp_path)]) == 0


def test_ruff_drift_in_pyproject_fails(tmp_path: Path) -> None:
    checker = _load_checker()
    _write_valid_repo(
        tmp_path,
        pyproject_toml=(
            "[project]\n"
            'name = "BizCare"\n'
            'version = "0.1.0"\n'
            'dependencies = ["pyyaml==6.0.5"]\n'
            "[dependency-groups]\n"
            'dev = ["ruff==0.17.6"]\n'
        ),
    )

    findings = checker.check_lint_tool_versions(tmp_path)
    assert len(findings) == 1
    assert "backend/pyproject.toml" in str(findings[0])
    assert "ruff" in str(findings[0])
    assert "0.17.6" in str(findings[0])
    assert "0.17.8" in str(findings[0])
    assert checker.main(["--repo-root", str(tmp_path)]) == 1


def test_ruff_drift_in_pre_commit_rev_comment_fails(tmp_path: Path) -> None:
    checker = _load_checker()
    _write_valid_repo(tmp_path)
    pre_commit = tmp_path / ".pre-commit-config.yaml"
    pre_commit.write_text(pre_commit.read_text(encoding="utf-8").replace("# v0.17.8", "# v0.17.6"), encoding="utf-8")

    findings = checker.check_lint_tool_versions(tmp_path)
    assert len(findings) == 1
    assert ".pre-commit-config.yaml" in str(findings[0])
    assert "ruff" in str(findings[0])
    assert "0.17.6" in str(findings[0])


def test_pyyaml_drift_in_gitops_requirements_fails(tmp_path: Path) -> None:
    checker = _load_checker()
    _write_valid_repo(tmp_path, requirements_gitops="pyyaml==6.0.4\n")

    findings = checker.check_lint_tool_versions(tmp_path)
    assert len(findings) == 1
    assert ".github/requirements-gitops.txt" in str(findings[0])
    assert "pyyaml" in str(findings[0])
    assert "6.0.4" in str(findings[0])


@pytest.mark.parametrize(
    ("old_dep", "new_dep", "expected_tool"),
    [
        ("pyyaml==6.0.5", "pyyaml==6.0.4", "pyyaml"),
        ("actionlint-py==1.7.12.25", "actionlint-py==1.7.12.24", "actionlint-py"),
        ("shellcheck-py==0.12.0.1", "shellcheck-py==0.12.0.0", "shellcheck-py"),
    ],
)
def test_mismatched_additional_dependencies_fails(
    tmp_path: Path,
    old_dep: str,
    new_dep: str,
    expected_tool: str,
) -> None:
    checker = _load_checker()
    _write_valid_repo(tmp_path)
    pre_commit = tmp_path / ".pre-commit-config.yaml"
    pre_commit.write_text(pre_commit.read_text(encoding="utf-8").replace(old_dep, new_dep), encoding="utf-8")

    findings = checker.check_lint_tool_versions(tmp_path)
    assert len(findings) == 1
    assert ".pre-commit-config.yaml" in str(findings[0])
    assert "additional_dependencies" in str(findings[0])
    assert expected_tool in str(findings[0])


@pytest.mark.parametrize(
    ("bad_rev_line",),
    [
        (f"    rev: {RUFF_SHA}",),
        (f"    rev: {RUFF_SHA}  # pragma: allowlist secret",),
        (f"    rev: {RUFF_SHA}  # 0.17.8  # pragma: allowlist secret",),
        (f"    rev: {RUFF_SHA}  # v0.17  # pragma: allowlist secret",),
        (f"    rev: {RUFF_SHA}  # latest  # pragma: allowlist secret",),
        ("    rev: v0.17.8",),
    ],
)
def test_malformed_or_missing_rev_version_comment_fails(tmp_path: Path, bad_rev_line: str) -> None:
    checker = _load_checker()
    _write_valid_repo(tmp_path)
    pre_commit = tmp_path / ".pre-commit-config.yaml"
    original_line = f"    rev: {RUFF_SHA}  # v0.17.8  # pragma: allowlist secret"
    pre_commit.write_text(pre_commit.read_text(encoding="utf-8").replace(original_line, bad_rev_line), encoding="utf-8")

    findings = checker.check_lint_tool_versions(tmp_path)
    assert len(findings) == 1
    assert ".pre-commit-config.yaml" in str(findings[0])
    assert "# vX.Y.Z" in str(findings[0])


def test_untracked_sha_pinned_hook_without_version_comment_fails(tmp_path: Path) -> None:
    checker = _load_checker()
    _write_valid_repo(tmp_path)
    pre_commit = tmp_path / ".pre-commit-config.yaml"
    extra_repo = (
        "  - repo: https://github.com/pre-commit/pre-commit-hooks\n"
        f"    rev: {'a1b2c3d4' * 5}  # pragma: allowlist secret\n"
        "    hooks:\n"
        "      - id: end-of-file-fixer\n"
    )
    pre_commit.write_text(pre_commit.read_text(encoding="utf-8") + extra_repo, encoding="utf-8")

    findings = checker.check_lint_tool_versions(tmp_path)
    assert len(findings) == 1
    assert "pre-commit-hooks" in str(findings[0])
    assert "# vX.Y.Z" in str(findings[0])


@pytest.mark.parametrize(
    ("rel_path", "line_to_remove", "expected_tool"),
    [
        (".github/requirements-lint.txt", "detect-secrets==1.5.0\n", "detect-secrets"),
        (".github/requirements-gitops.txt", "pyyaml==6.0.5\n", "pyyaml"),
        ("backend/pyproject.toml", '    "ruff==0.17.8",\n', "ruff"),
        (".pre-commit-config.yaml", "          - shellcheck-py==0.12.0.1\n", "shellcheck-py"),
    ],
)
def test_missing_pin_fails(tmp_path: Path, rel_path: str, line_to_remove: str, expected_tool: str) -> None:
    checker = _load_checker()
    _write_valid_repo(tmp_path)
    target = tmp_path / rel_path
    target.write_text(target.read_text(encoding="utf-8").replace(line_to_remove, ""), encoding="utf-8")

    findings = checker.check_lint_tool_versions(tmp_path)
    assert any(rel_path in str(f) and f"missing pin for '{expected_tool}'" in str(f) for f in findings)


def test_non_exact_version_specifier_fails(tmp_path: Path) -> None:
    checker = _load_checker()
    _write_valid_repo(
        tmp_path,
        pyproject_toml=(
            "[project]\n"
            'name = "BizCare"\n'
            'version = "0.1.0"\n'
            'dependencies = ["pyyaml==6.0.5"]\n'
            "[dependency-groups]\n"
            'dev = ["ruff>=0.17.8"]\n'
        ),
    )

    findings = checker.check_lint_tool_versions(tmp_path)
    assert len(findings) == 1
    assert "backend/pyproject.toml" in str(findings[0])
    assert "exact '==' pin" in str(findings[0])


def test_missing_dependabot_yml_fails(tmp_path: Path) -> None:
    checker = _load_checker()
    _write_valid_repo(tmp_path)
    (tmp_path / ".github" / "dependabot.yml").unlink()

    findings = checker.check_lint_tool_versions(tmp_path)
    assert len(findings) == 1
    assert ".github/dependabot.yml" in str(findings[0])
    assert "failed to parse YAML" in str(findings[0])
    assert checker.main(["--repo-root", str(tmp_path)]) == 1


@pytest.mark.parametrize(
    ("target_dir", "missing_tool"),
    [
        ("/.github", "ruff"),
        ("/.github", "pyyaml"),
        ("/.github", "detect-secrets"),
        ("/.github", "actionlint-py"),
        ("/.github", "shellcheck-py"),
        ("/backend", "ruff"),
        ("/backend", "pyyaml"),
    ],
)
def test_missing_dependabot_ignore_entry_fails(tmp_path: Path, target_dir: str, missing_tool: str) -> None:
    checker = _load_checker()
    _write_valid_repo(tmp_path)
    dependabot_path = tmp_path / ".github" / "dependabot.yml"
    lines = dependabot_path.read_text(encoding="utf-8").splitlines(keepends=True)

    # Remove the ignore entry only inside the targeted directory block
    in_target = False
    filtered: list[str] = []
    removed = False
    for line in lines:
        if 'directory: "' in line:
            in_target = f'directory: "{target_dir}"' in line
        if in_target and not removed and f'dependency-name: "{missing_tool}"' in line:
            removed = True
            continue
        filtered.append(line)
    assert removed
    dependabot_path.write_text("".join(filtered), encoding="utf-8")

    findings = checker.check_lint_tool_versions(tmp_path)
    assert len(findings) == 1
    assert ".github/dependabot.yml" in str(findings[0])
    assert target_dir in str(findings[0])
    assert f"missing unconditional ignore for '{missing_tool}'" in str(findings[0])
    assert checker.main(["--repo-root", str(tmp_path)]) == 1


@pytest.mark.parametrize(
    ("restriction_key", "restriction_value"),
    [
        ("update-types", '["version-update:semver-major"]'),
        ("versions", '[">= 1.0.0"]'),
    ],
)
@pytest.mark.parametrize(
    ("target_dir", "tool"),
    [
        ("/.github", "ruff"),
        ("/backend", "pyyaml"),
    ],
)
def test_scoped_dependabot_ignore_entry_fails(
    tmp_path: Path,
    target_dir: str,
    tool: str,
    restriction_key: str,
    restriction_value: str,
) -> None:
    checker = _load_checker()
    _write_valid_repo(tmp_path)
    dependabot_path = tmp_path / ".github" / "dependabot.yml"
    lines = dependabot_path.read_text(encoding="utf-8").splitlines(keepends=True)

    in_target = False
    updated: list[str] = []
    patched = False
    for line in lines:
        if 'directory: "' in line:
            in_target = f'directory: "{target_dir}"' in line
        updated.append(line)
        if in_target and not patched and f'dependency-name: "{tool}"' in line:
            updated.append(f"        {restriction_key}: {restriction_value}\n")
            patched = True
    assert patched
    dependabot_path.write_text("".join(updated), encoding="utf-8")

    findings = checker.check_lint_tool_versions(tmp_path)
    assert len(findings) == 1
    assert ".github/dependabot.yml" in str(findings[0])
    assert target_dir in str(findings[0])
    assert tool in str(findings[0])
    assert restriction_key in str(findings[0])
    assert checker.main(["--repo-root", str(tmp_path)]) == 1


def test_dependabot_directories_list_and_pep503_normalization_pass(tmp_path: Path) -> None:
    checker = _load_checker()
    _write_valid_repo(
        tmp_path,
        dependabot_yml=(
            "version: 2\n"
            "updates:\n"
            '  - package-ecosystem: "pip"\n'
            "    directories:\n"
            '      - "/.github/"\n'
            '      - "/backend"\n'
            "    schedule:\n"
            '      interval: "weekly"\n'
            "    ignore:\n"
            '      - dependency-name: "Ruff"\n'
            '      - dependency-name: "PyYAML"\n'
            '      - dependency-name: "detect_secrets"\n'
            '      - dependency-name: "actionlint_py"\n'
            '      - dependency-name: "shellcheck.py"\n'
        ),
    )

    assert checker.check_lint_tool_versions(tmp_path) == []
    assert checker.main(["--repo-root", str(tmp_path)]) == 0


def test_missing_dependabot_pip_rule_for_directory_fails(tmp_path: Path) -> None:
    checker = _load_checker()
    _write_valid_repo(
        tmp_path,
        dependabot_yml=(
            "version: 2\n"
            "updates:\n"
            '  - package-ecosystem: "pip"\n'
            '    directory: "/.github"\n'
            "    schedule:\n"
            '      interval: "weekly"\n'
            "    ignore:\n"
            '      - dependency-name: "ruff"\n'
            '      - dependency-name: "pyyaml"\n'
            '      - dependency-name: "detect-secrets"\n'
            '      - dependency-name: "actionlint-py"\n'
            '      - dependency-name: "shellcheck-py"\n'
        ),
    )

    findings = checker.check_lint_tool_versions(tmp_path)
    assert len(findings) == 1
    assert ".github/dependabot.yml" in str(findings[0])
    assert "missing 'pip' update rule for '/backend'" in str(findings[0])
