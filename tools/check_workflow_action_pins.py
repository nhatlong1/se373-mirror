"""Fail when any GitHub Actions workflow uses an unpinned third-party action.

Parses every ``.yml`` and ``.yaml`` file under ``.github/workflows/`` with
PyYAML and inspects both job-level ``uses`` (reusable workflows) and step-level
``uses`` entries.

Allowed ``uses`` values:
  - Local action or workflow paths starting with ``./``
  - Docker references (``docker://...``) pinned with a 64-character lowercase
    hexadecimal ``@sha256:`` digest
  - Third-party ``owner/repo[/path]@<40-char lowercase hex commit SHA>``

Run from the repo root:
    python tools/check_workflow_action_pins.py
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from pathlib import Path

import yaml

_reconfigure = getattr(sys.stdout, "reconfigure", None)
if callable(_reconfigure):
    _reconfigure(encoding="utf-8")

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_WORKFLOWS_DIR = REPO_ROOT / ".github" / "workflows"

THIRD_PARTY_SHA_RE = re.compile(r"^[^/\s]+/[^/\s@]+(?:/[^\s@]+)?@[0-9a-f]{40}$")
DOCKER_DIGEST_RE = re.compile(r"^docker://[^\s@]+@sha256:[0-9a-f]{64}$")


@dataclass(frozen=True)
class Finding:
    path: str
    location: str
    uses: str
    reason: str

    def __str__(self) -> str:
        return f"{self.path} ({self.location}): {self.reason} [uses: {self.uses}]"


def validate_uses_value(uses: object) -> str | None:
    """Return an error reason if ``uses`` is not validly pinned, else ``None``."""
    if not isinstance(uses, str) or not uses.strip():
        return "uses must be a non-empty string"

    value = uses.strip()
    if value.startswith("./"):
        return None

    if value.startswith("docker://"):
        if DOCKER_DIGEST_RE.match(value):
            return None
        return "docker:// action must be pinned to a 64-char lowercase @sha256:<digest>"

    if THIRD_PARTY_SHA_RE.match(value):
        return None

    return "third-party action must be pinned to a 40-char lowercase commit SHA"


def _display_path(path: Path, repo_root: Path) -> str:
    return path.relative_to(repo_root).as_posix() if path.is_relative_to(repo_root) else str(path)


def check_workflow_file(path: Path, repo_root: Path = REPO_ROOT) -> list[Finding]:
    """Validate all job-level and step-level ``uses`` entries in a workflow file."""
    shown = _display_path(path, repo_root)
    try:
        raw_text = path.read_text(encoding="utf-8")
        data = yaml.safe_load(raw_text)
    except (OSError, yaml.YAMLError) as exc:
        return [Finding(path=shown, location="file", uses="", reason=f"failed to parse YAML: {exc}")]

    if data is None:
        return []
    if not isinstance(data, dict):
        return [Finding(path=shown, location="file", uses="", reason="workflow root must be a YAML mapping")]

    jobs = data.get("jobs")
    if not isinstance(jobs, dict):
        return []

    findings: list[Finding] = []
    for job_id, job in jobs.items():
        if not isinstance(job, dict):
            continue

        if "uses" in job:
            uses_val = job["uses"]
            reason = validate_uses_value(uses_val)
            if reason is not None:
                findings.append(
                    Finding(
                        path=shown,
                        location=f"job '{job_id}'",
                        uses=str(uses_val),
                        reason=reason,
                    )
                )

        steps = job.get("steps")
        if not isinstance(steps, list):
            continue

        for idx, step in enumerate(steps, start=1):
            if not isinstance(step, dict) or "uses" not in step:
                continue
            uses_val = step["uses"]
            reason = validate_uses_value(uses_val)
            if reason is not None:
                step_label = step.get("name") or f"step #{idx}"
                findings.append(
                    Finding(
                        path=shown,
                        location=f"job '{job_id}', step '{step_label}'",
                        uses=str(uses_val),
                        reason=reason,
                    )
                )

    return findings


def check_workflows_dir(
    workflows_dir: Path = DEFAULT_WORKFLOWS_DIR,
    repo_root: Path = REPO_ROOT,
) -> list[Finding]:
    """Validate all ``.yml`` and ``.yaml`` files under ``workflows_dir``."""
    if not workflows_dir.is_dir():
        return [
            Finding(
                path=_display_path(workflows_dir, repo_root),
                location="directory",
                uses="",
                reason="workflows directory does not exist",
            )
        ]

    workflow_files = sorted(p for p in workflows_dir.iterdir() if p.is_file() and p.suffix in {".yml", ".yaml"})
    findings: list[Finding] = []
    for workflow_file in workflow_files:
        findings.extend(check_workflow_file(workflow_file, repo_root=repo_root))
    return findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify GitHub Actions workflow uses entries are SHA-pinned.")
    parser.add_argument(
        "--workflows-dir",
        type=Path,
        default=DEFAULT_WORKFLOWS_DIR,
        help="Path to the .github/workflows directory (defaults to repo .github/workflows).",
    )
    args = parser.parse_args(argv)

    findings = check_workflows_dir(args.workflows_dir)
    if not findings:
        print("OK: all GitHub Actions workflow uses references are pinned.")
        return 0

    for finding in findings:
        print(finding)
    print(f"\nFound {len(findings)} unpinned GitHub Actions workflow reference(s).")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
