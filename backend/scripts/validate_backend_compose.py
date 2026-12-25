#!/usr/bin/env python3
"""Validate backend/compose.yml and backend/deployment.env.example for hardened infrastructure deployments."""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
COMPOSE_FILE = REPO_ROOT / "backend" / "compose.yml"
ENV_EXAMPLE_FILE = REPO_ROOT / "backend" / "deployment.env.example"

EXPECTED_SERVICES = (
    "qdrant",
    "fs-master",
    "fs-admin",
    "fs-volume",
    "fs-filer",
    "fs-s3",
    "valkey",
)

REQUIRED_SECRET_VARS = (
    "QDRANT_API_KEY",
    "FS_ADMIN_PASSWORD",
    "FS_S3_BOOTSTRAP_ACCESS_KEY",
    "FS_S3_BOOTSTRAP_SECRET_KEY",
)

ENV_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
COMMENTED_ENV_RE = re.compile(r"^#\s*([A-Za-z_][A-Za-z0-9_]*)=")
COMPOSE_VAR_RE = re.compile(r"(?<!\$)\$\{([A-Za-z_][A-Za-z0-9_]*)(?::?([?\-+]))?[^}]*\}")
IMAGE_DIGEST_RE = re.compile(r"^(?P<repo>[^:@\s]+):(?P<tag>[^@\s]+)@sha256:(?P<digest>[0-9a-f]{64})$")
PATCH_VERSION_TAG_RE = re.compile(r"^v?\d+\.\d+\.\d+(?:-[A-Za-z0-9._-]+)?$")

FLOATING_TAGS = frozenset({"latest", "main", "master", "edge", "stable", "alpine"})
EXACT_PATCH_REPOS = frozenset({"qdrant/qdrant", "valkey/valkey"})


def load_yaml(path: Path) -> dict[str, Any]:
    """Load a YAML mapping using PyYAML."""
    try:
        import yaml  # type: ignore[import-untyped]
    except ImportError as exc:
        raise RuntimeError("PyYAML is required (install with `pip install pyyaml`).") from exc

    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path} did not parse to a YAML mapping")
    return data


def _validate_image(svc_name: str, image: Any, errors: list[str]) -> None:
    if not isinstance(image, str) or not image.strip():
        errors.append(f"service `{svc_name}` must define a non-empty `image:`")
        return

    match = IMAGE_DIGEST_RE.match(image.strip())
    if not match:
        errors.append(
            f"service `{svc_name}` image `{image}` must pin an explicit version tag and `@sha256:<64-hex>` digest"
        )
        return

    repo = match.group("repo")
    tag = match.group("tag")
    if tag.lower() in FLOATING_TAGS:
        errors.append(f"service `{svc_name}` image `{image}` must not use floating tag `{tag}`")
    elif repo in EXACT_PATCH_REPOS and not PATCH_VERSION_TAG_RE.match(tag):
        errors.append(f"service `{svc_name}` image `{image}` must pin an exact patch version tag (got `{tag}`)")


def _validate_logging(svc_name: str, logging_cfg: Any, errors: list[str]) -> None:
    if not isinstance(logging_cfg, dict):
        errors.append(f"service `{svc_name}` must define a `logging:` block with rotation")
        return

    driver = logging_cfg.get("driver")
    if driver != "json-file":
        errors.append(f"service `{svc_name}` logging driver must be `json-file` (got {driver!r})")

    options = logging_cfg.get("options")
    if not isinstance(options, dict):
        errors.append(f"service `{svc_name}` logging must define `options` with `max-size` and `max-file`")
        return

    if not options.get("max-size"):
        errors.append(f"service `{svc_name}` logging.options must define `max-size`")
    if options.get("max-file") in (None, ""):
        errors.append(f"service `{svc_name}` logging.options must define `max-file`")


def validate_raw_compose(compose_data: dict[str, Any], errors: list[str]) -> None:
    """Enforce security hardening and Portainer-compatible invariants on backend/compose.yml."""
    if "version" in compose_data:
        errors.append("backend/compose.yml must not declare deprecated top-level `version:`")

    services = compose_data.get("services")
    if not isinstance(services, dict) or not services:
        errors.append("backend/compose.yml must define a non-empty `services:` mapping")
        return

    declared_volumes = set((compose_data.get("volumes") or {}).keys())

    for svc_name in EXPECTED_SERVICES:
        if svc_name not in services:
            errors.append(f"backend/compose.yml is missing expected service `{svc_name}`")

    for svc_name, svc in services.items():
        if not isinstance(svc, dict):
            errors.append(f"service `{svc_name}` must be a YAML mapping")
            continue

        if "build" in svc:
            errors.append(f"service `{svc_name}` must not define `build:` (Portainer prebuilt-image rule)")
        if "env_file" in svc:
            errors.append(f"service `{svc_name}` must not define `env_file:` (Portainer stack env rule)")

        _validate_image(svc_name, svc.get("image"), errors)

        if not svc.get("restart"):
            errors.append(f"service `{svc_name}` must define a `restart:` policy")

        stop_grace_period = svc.get("stop_grace_period")
        if not stop_grace_period or (isinstance(stop_grace_period, str) and not stop_grace_period.strip()):
            errors.append(f"service `{svc_name}` must define a `stop_grace_period:`")

        cap_drop = svc.get("cap_drop")
        if not isinstance(cap_drop, list) or not any(
            isinstance(cap, str) and cap.strip().upper() == "ALL" for cap in cap_drop
        ):
            errors.append(f"service `{svc_name}` must define `cap_drop` containing `ALL`")

        security_opt = svc.get("security_opt")
        if not isinstance(security_opt, list) or not any(
            isinstance(opt, str) and opt.strip() == "no-new-privileges:true" for opt in security_opt
        ):
            errors.append(f"service `{svc_name}` must define `security_opt` containing `no-new-privileges:true`")

        healthcheck = svc.get("healthcheck")
        if not isinstance(healthcheck, dict) or not healthcheck.get("test"):
            errors.append(f"service `{svc_name}` must define a `healthcheck:` block with a `test`")

        _validate_logging(svc_name, svc.get("logging"), errors)

        for vol in svc.get("volumes") or []:
            if isinstance(vol, str):
                source = vol.split(":", 1)[0]
            elif isinstance(vol, dict):
                source = str(vol.get("source", ""))
                if vol.get("type") == "bind":
                    errors.append(f"service `{svc_name}` uses a bind mount (`{source}`); use named volumes instead")
                    continue
            else:
                errors.append(f"service `{svc_name}` has an unsupported volume entry: {vol!r}")
                continue

            if source.startswith(("/", ".", "~")) or source not in declared_volumes:
                errors.append(
                    f"service `{svc_name}` volume `{vol}` must reference a declared named volume "
                    f"(declared: {sorted(declared_volumes)})"
                )


def extract_compose_env_vars(compose_text: str) -> tuple[set[str], set[str]]:
    """Return (all_vars, required_vars) interpolated in non-comment lines of backend/compose.yml."""
    all_vars: set[str] = set()
    required_vars: set[str] = set()

    for raw_line in compose_text.splitlines():
        if raw_line.lstrip().startswith("#"):
            continue
        for match in COMPOSE_VAR_RE.finditer(raw_line):
            var_name = match.group(1)
            operator = match.group(2)
            all_vars.add(var_name)
            if operator == "?":
                required_vars.add(var_name)

    return all_vars, required_vars


def validate_env_example(env_path: Path, compose_text: str, errors: list[str]) -> None:
    """Validate backend/deployment.env.example syntax and parity with backend/compose.yml interpolations."""
    lines = env_path.read_text(encoding="utf-8").splitlines()
    active_keys: dict[str, int] = {}
    documented_keys: set[str] = set()

    for lineno, raw_line in enumerate(lines, start=1):
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("#"):
            comment_match = COMMENTED_ENV_RE.match(line)
            if comment_match:
                documented_keys.add(comment_match.group(1))
            continue
        if "=" not in raw_line:
            errors.append(f"{env_path.name}:{lineno}: expected KEY=VALUE format, got {raw_line!r}")
            continue

        key, value = raw_line.split("=", 1)
        if not ENV_KEY_RE.match(key):
            errors.append(f"{env_path.name}:{lineno}: invalid environment variable name {key!r}")
            continue
        if key in active_keys:
            errors.append(f"{env_path.name}:{lineno}: duplicate key `{key}` (first seen on line {active_keys[key]})")
        active_keys[key] = lineno
        documented_keys.add(key)

        if " #" in value:
            errors.append(
                f"{env_path.name}:{lineno}: inline `#` comment on active line `{key}` breaks Portainer .env loading"
            )

    all_compose_vars, required_compose_vars = extract_compose_env_vars(compose_text)

    for var in sorted(required_compose_vars):
        if var not in active_keys:
            errors.append(f"{env_path.name}: missing active entry for required variable `{var}`")

    for var in sorted(all_compose_vars):
        if var not in documented_keys:
            errors.append(f"{env_path.name}: missing documented entry for interpolated variable `{var}`")


def _write_env_without_var(env_path: Path, omit_var: str, target_path: Path) -> None:
    filtered_lines: list[str] = []
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        if raw_line.startswith(f"{omit_var}="):
            continue
        filtered_lines.append(raw_line)
    target_path.write_text("\n".join(filtered_lines) + "\n", encoding="utf-8")


def validate_docker_compose(
    require_docker: bool,
    errors: list[str],
    compose_file: Path = COMPOSE_FILE,
    env_file: Path = ENV_EXAMPLE_FILE,
) -> None:
    """Run `docker compose config` and fail-fast secret checks when Docker is available."""
    docker_bin = shutil.which("docker")
    if not docker_bin:
        if require_docker:
            errors.append("`docker` executable not found in PATH (--require-docker set)")
        else:
            print("[skip] docker not installed; skipping `docker compose config` checks")
        return

    base_env = {k: v for k, v in os.environ.items() if k not in REQUIRED_SECRET_VARS}

    # 1. Confirm clean config rendering with backend/deployment.env.example.
    config_cmd = [
        docker_bin,
        "compose",
        "--env-file",
        str(env_file),
        "-f",
        str(compose_file),
        "config",
        "-q",
    ]
    proc = subprocess.run(config_cmd, capture_output=True, text=True, env=base_env, check=False)
    if proc.returncode != 0:
        errors.append(f"`docker compose config -q` failed with {env_file.name}: {proc.stderr.strip()}")

    # 2. Confirm fail-fast errors when each required secret is unset.
    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp_path = Path(tmp_dir)
        for secret_var in REQUIRED_SECRET_VARS:
            partial_env = tmp_path / f"missing_{secret_var}.env"
            _write_env_without_var(env_file, secret_var, partial_env)
            fail_fast_cmd = [
                docker_bin,
                "compose",
                "--env-file",
                str(partial_env),
                "-f",
                str(compose_file),
                "config",
                "-q",
            ]
            proc_missing = subprocess.run(fail_fast_cmd, capture_output=True, text=True, env=base_env, check=False)
            combined_output = proc_missing.stderr + proc_missing.stdout
            if proc_missing.returncode == 0:
                errors.append(f"`docker compose config` unexpectedly succeeded when `{secret_var}` was unset")
            elif secret_var not in combined_output:
                errors.append(f"unexpected error when `{secret_var}` is unset: {proc_missing.stderr.strip()}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--require-docker",
        action="store_true",
        help="Fail if the `docker` CLI is unavailable.",
    )
    args = parser.parse_args()

    errors: list[str] = []
    compose_text = COMPOSE_FILE.read_text(encoding="utf-8")
    compose_data = load_yaml(COMPOSE_FILE)
    validate_raw_compose(compose_data, errors)
    validate_env_example(ENV_EXAMPLE_FILE, compose_text, errors)
    validate_docker_compose(args.require_docker, errors)

    if errors:
        print("Backend Compose validation FAILED:", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 1

    print("Backend Compose validation PASSED.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
