"""Tests for GitHub Actions SHA-pinning guardrail in tools/check_workflow_action_pins.py."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
CHECKER_PATH = REPO_ROOT / "tools" / "check_workflow_action_pins.py"

VALID_SHA = "a1b2c3d4" * 5
VALID_DIGEST = "0123456789abcdef" * 4


def _load_checker() -> ModuleType:
    module_name = "check_workflow_action_pins"
    if module_name in sys.modules:
        return sys.modules[module_name]
    spec = importlib.util.spec_from_file_location(module_name, CHECKER_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


def test_repository_workflows_pass() -> None:
    checker = _load_checker()
    findings = checker.check_workflows_dir()
    assert findings == []
    assert checker.main([]) == 0


@pytest.mark.parametrize(
    "bad_uses",
    [
        "actions/cache@v6",
        "actions/checkout@main",
        "actions/setup-python@v5.1.0",
        "actions/cache@55cc834",
        f"actions/cache@{VALID_SHA.upper()}",
        "actions/cache",
    ],
)
def test_unpinned_step_uses_fails(tmp_path: Path, bad_uses: str) -> None:
    checker = _load_checker()
    workflow = tmp_path / "ci.yml"
    workflow.write_text(
        "name: Test\n"
        "on: [push]\n"
        "jobs:\n"
        "  build:\n"
        "    runs-on: ubuntu-latest\n"
        "    steps:\n"
        "      - name: Bad step\n"
        f"        uses: {bad_uses}\n",
        encoding="utf-8",
    )

    findings = checker.check_workflow_file(workflow, repo_root=tmp_path)
    assert len(findings) == 1
    assert bad_uses in str(findings[0])
    assert "Bad step" in str(findings[0])


@pytest.mark.parametrize(
    "bad_job_uses",
    [
        "org/repo/.github/workflows/reusable.yml@main",
        "org/repo/.github/workflows/reusable.yml@v2",
    ],
)
def test_unpinned_job_level_uses_fails(tmp_path: Path, bad_job_uses: str) -> None:
    checker = _load_checker()
    workflow = tmp_path / "caller.yml"
    workflow.write_text(
        f"name: Caller\non: [push]\njobs:\n  call-reusable:\n    uses: {bad_job_uses}\n",
        encoding="utf-8",
    )

    findings = checker.check_workflow_file(workflow, repo_root=tmp_path)
    assert len(findings) == 1
    assert "call-reusable" in str(findings[0])
    assert bad_job_uses in str(findings[0])


def test_pinned_job_level_uses_passes(tmp_path: Path) -> None:
    checker = _load_checker()
    workflow = tmp_path / "caller.yml"
    workflow.write_text(
        "name: Caller\n"
        "on: [push]\n"
        "jobs:\n"
        "  call-reusable:\n"
        f"    uses: org/repo/.github/workflows/reusable.yml@{VALID_SHA} # v1.0.0\n",
        encoding="utf-8",
    )

    assert checker.check_workflow_file(workflow, repo_root=tmp_path) == []


def test_uses_inside_run_block_and_comments_ignored(tmp_path: Path) -> None:
    checker = _load_checker()
    workflow = tmp_path / "run_text.yaml"
    workflow.write_text(
        "name: RunText\n"
        "on: [push]\n"
        "# uses: actions/cache@v6\n"
        "jobs:\n"
        "  lint:\n"
        "    runs-on: ubuntu-latest\n"
        "    steps:\n"
        f"      - uses: actions/checkout@{VALID_SHA} # v7.0.1\n"
        "      - name: Print example\n"
        "        run: |\n"
        "          echo 'uses: actions/cache@v6'\n"
        "          echo 'uses: actions/checkout@main'\n",
        encoding="utf-8",
    )

    assert checker.check_workflows_dir(tmp_path, repo_root=tmp_path) == []


def test_local_actions_and_reusable_workflows_allowed(tmp_path: Path) -> None:
    checker = _load_checker()
    workflow = tmp_path / "local.yml"
    workflow.write_text(
        "name: Local\n"
        "on: [push]\n"
        "jobs:\n"
        "  call-local:\n"
        "    uses: ./.github/workflows/reusable.yml\n"
        "  run-local:\n"
        "    runs-on: ubuntu-latest\n"
        "    steps:\n"
        "      - uses: ./.github/actions/setup\n",
        encoding="utf-8",
    )

    assert checker.check_workflow_file(workflow, repo_root=tmp_path) == []


def test_docker_action_requires_sha256_digest(tmp_path: Path) -> None:
    checker = _load_checker()
    valid_workflow = tmp_path / "docker_ok.yml"
    valid_workflow.write_text(
        "name: DockerOk\n"
        "on: [push]\n"
        "jobs:\n"
        "  container:\n"
        "    runs-on: ubuntu-latest\n"
        "    steps:\n"
        f"      - uses: docker://alpine@sha256:{VALID_DIGEST}\n",
        encoding="utf-8",
    )
    assert checker.check_workflow_file(valid_workflow, repo_root=tmp_path) == []

    invalid_workflow = tmp_path / "docker_bad.yml"
    invalid_workflow.write_text(
        "name: DockerBad\n"
        "on: [push]\n"
        "jobs:\n"
        "  container:\n"
        "    runs-on: ubuntu-latest\n"
        "    steps:\n"
        "      - uses: docker://alpine:3.20\n",
        encoding="utf-8",
    )
    findings = checker.check_workflow_file(invalid_workflow, repo_root=tmp_path)
    assert len(findings) == 1
    assert "sha256" in str(findings[0])
