#!/usr/bin/env python3
"""Validate deploy/compose.yml and deploy/.env.example for Portainer 2.45 LTS GitOps (refs/heads/main)."""

from __future__ import annotations

import argparse
import ast
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
BACKEND_CONFIG_FILE = REPO_ROOT / "backend" / "src" / "core" / "config.py"
COMPOSE_FILE = REPO_ROOT / "deploy" / "compose.yml"
HOST_PROXY_FILE = REPO_ROOT / "deploy" / "compose.host-proxy.yml"
ENV_EXAMPLE_FILE = REPO_ROOT / "deploy" / ".env.example"
GITOPS_DOC_FILE = REPO_ROOT / "deploy" / "PORTAINER_GITOPS.md"
DOCKERIGNORE_FILE = REPO_ROOT / ".dockerignore"
PRODUCTION_DOCKERFILES = (
    REPO_ROOT / "deploy" / "Dockerfile.backend",
    REPO_ROOT / "deploy" / "Dockerfile.frontend",
    REPO_ROOT / "deploy" / "Dockerfile.demo",
)

EXPECTED_REGISTRY_DEFAULT = "ghcr.io/nhatlong1/se373-mirror"
EXPECTED_GITOPS_REF = "refs/heads/main"
DISALLOWED_GITOPS_REF = "refs/heads/staging"
EXPECTED_SERVICES = ("api", "mock-moc", "mock-gym", "web", "demo")
REQUIRED_STACK_VARS = (
    "QDRANT_URL",
    "QDRANT_API_KEY",
    "FS_S3_ENDPOINT",
    "SEAWEEDFS_ACCESS_KEY",
    "SEAWEEDFS_SECRET_KEY",
    "EMBEDDING_ENDPOINT",
    "EMBEDDING_MODEL",
    "MODEL_ID",
)
ALL_REQUIRED_VARS = ("BIZCARE_IMAGE_TAG", *REQUIRED_STACK_VARS)
ENV_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
COMMENTED_ENV_RE = re.compile(r"^#\s*([A-Za-z_][A-Za-z0-9_]*)=")
COMPOSE_VAR_RE = re.compile(r"(?<!\$)\$\{([A-Za-z_][A-Za-z0-9_]*)(?::?([?\-+]))?[^}]*\}")
DOCKERIGNORE_ENV_NEGATION_RE = re.compile(r"(^|[/*])\.env")
# Primary runtime env vars in backend/src/core/config.py intentionally excluded from deploy/compose.yml.
COMPOSE_ENV_ALLOWLIST: dict[str, str] = {
    "DEMO_ANCHOR_DATE": "Demo-only date override; must not be set as an active production default.",
}
REQUIRED_DOCKERIGNORE_DB_PATTERNS = (
    "**/*.db",
    "**/*.db-shm",
    "**/*.db-wal",
    "**/*.sqlite",
    "**/*.sqlite3",
)
REQUIRED_DOCKERIGNORE_LOG_PATTERNS = ("**/*.log",)
SHA256_DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
SUPPORTED_RUNTIME_TAG_PREFIXES: dict[str, str] = {
    "python": "3.12.",
    "node": "22.",
}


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

    max_size = options.get("max-size")
    if not max_size or (isinstance(max_size, str) and not max_size.strip()):
        errors.append(f"service `{svc_name}` logging.options must define `max-size`")
    max_file = options.get("max-file")
    if max_file in (None, "", False) or (isinstance(max_file, str) and not max_file.strip()):
        errors.append(f"service `{svc_name}` logging.options must define `max-file`")


def validate_raw_compose(compose_data: dict[str, Any], errors: list[str]) -> None:
    """Enforce Portainer 2.45 LTS GitOps invariants on the raw Compose YAML."""
    if "version" in compose_data:
        errors.append("deploy/compose.yml must not declare deprecated top-level `version:`")

    services = compose_data.get("services")
    if not isinstance(services, dict) or not services:
        errors.append("deploy/compose.yml must define a non-empty `services:` mapping")
        return

    declared_volumes = set((compose_data.get("volumes") or {}).keys())

    for svc_name in EXPECTED_SERVICES:
        if svc_name not in services:
            errors.append(f"deploy/compose.yml is missing expected service `{svc_name}`")

    for svc_name, svc in services.items():
        if not isinstance(svc, dict):
            errors.append(f"service `{svc_name}` must be a YAML mapping")
            continue

        if "build" in svc:
            errors.append(f"service `{svc_name}` must not define `build:` (Portainer prebuilt-image rule)")
        if "env_file" in svc:
            errors.append(f"service `{svc_name}` must not define `env_file:` (Portainer stack env rule)")

        image = svc.get("image")
        if not isinstance(image, str) or not image.strip():
            errors.append(f"service `{svc_name}` must define a non-empty `image:`")
        else:
            if f"BIZCARE_IMAGE_REGISTRY:-{EXPECTED_REGISTRY_DEFAULT}" not in image:
                errors.append(
                    f"service `{svc_name}` image must default BIZCARE_IMAGE_REGISTRY to `{EXPECTED_REGISTRY_DEFAULT}`"
                )
            if "${BIZCARE_IMAGE_TAG:?" not in image:
                errors.append(
                    f"service `{svc_name}` image must require explicit BIZCARE_IMAGE_TAG "
                    "(`${BIZCARE_IMAGE_TAG:?...}`)"
                )

        if not svc.get("restart"):
            errors.append(f"service `{svc_name}` must define a `restart:` policy")

        stop_grace_period = svc.get("stop_grace_period")
        if not stop_grace_period or (isinstance(stop_grace_period, str) and not stop_grace_period.strip()):
            errors.append(f"service `{svc_name}` must define a `stop_grace_period:`")

        healthcheck = svc.get("healthcheck")
        healthcheck_test = healthcheck.get("test") if isinstance(healthcheck, dict) else None
        if (
            not isinstance(healthcheck, dict)
            or not healthcheck_test
            or (isinstance(healthcheck_test, str) and not healthcheck_test.strip())
        ):
            errors.append(f"service `{svc_name}` must define a `healthcheck:` block with a `test`")

        _validate_logging(svc_name, svc.get("logging"), errors)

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
    """Return (all_vars, required_vars) interpolated in non-comment lines of deploy/compose.yml."""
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


def validate_env_example(path: Path, compose_text: str, errors: list[str]) -> None:
    """Validate deploy/.env.example syntax and parity with deploy/compose.yml interpolations."""
    lines = path.read_text(encoding="utf-8").splitlines()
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
            errors.append(f"{path.name}:{lineno}: expected KEY=VALUE format, got {raw_line!r}")
            continue

        key, value = raw_line.split("=", 1)
        if not ENV_KEY_RE.match(key):
            errors.append(f"{path.name}:{lineno}: invalid environment variable name {key!r}")
            continue
        if key in active_keys:
            errors.append(f"{path.name}:{lineno}: duplicate key `{key}` (first seen on line {active_keys[key]})")
        active_keys[key] = lineno
        documented_keys.add(key)

        if " #" in value:
            errors.append(
                f"{path.name}:{lineno}: inline `#` comment on active line `{key}` breaks Portainer .env loading"
            )

    if active_keys.get("BIZCARE_IMAGE_REGISTRY") is None:
        errors.append(f"{path.name}: missing `BIZCARE_IMAGE_REGISTRY`")

    all_compose_vars, required_compose_vars = extract_compose_env_vars(compose_text)

    for var in sorted(required_compose_vars):
        if var not in active_keys:
            errors.append(f"{path.name}: missing active entry for required variable `{var}`")

    for var in sorted(all_compose_vars):
        if var not in documented_keys:
            errors.append(f"{path.name}: missing documented entry for interpolated variable `{var}`")


def _extract_uc02_tool_names(tree: ast.Module) -> list[str]:
    """Extract string literal entries from UC02_TOOL_NAMES in backend/src/core/config.py."""
    for node in ast.walk(tree):
        value_node: ast.AST | None = None
        if (
            isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Name)
            and node.target.id == "UC02_TOOL_NAMES"
        ):
            value_node = node.value
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == "UC02_TOOL_NAMES":
                    value_node = node.value
                    break
        if isinstance(value_node, ast.Tuple | ast.List):
            return [
                elt.value for elt in value_node.elts if isinstance(elt, ast.Constant) and isinstance(elt.value, str)
            ]
    return []


def _get_call_arg(node: ast.Call, pos: int, kw_name: str) -> ast.AST | None:
    """Return positional argument at `pos` or keyword argument named `kw_name`."""
    if len(node.args) > pos:
        return node.args[pos]
    for kw in node.keywords:
        if kw.arg == kw_name:
            return kw.value
    return None


def _env_call_key_node(node: ast.Call) -> ast.AST | None:
    """Return the AST node for the primary env var name in an env-lookup call, or None."""
    func = node.func
    if isinstance(func, ast.Name):
        if func.id == "_env":
            return _get_call_arg(node, 0, "primary")
        if func.id == "_parse_bool_env":
            return _get_call_arg(node, 0, "name")
        return None
    if isinstance(func, ast.Attribute):
        if func.attr == "getenv" and isinstance(func.value, ast.Name) and func.value.id == "os":
            return _get_call_arg(node, 0, "key")
        if (
            func.attr == "get"
            and isinstance(func.value, ast.Attribute)
            and func.value.attr == "environ"
            and isinstance(func.value.value, ast.Name)
            and func.value.value.id == "os"
        ):
            return _get_call_arg(node, 0, "key")
    return None


def extract_config_env_vars(config_path: Path = BACKEND_CONFIG_FILE) -> set[str]:
    """Parse backend/src/core/config.py with AST and return all primary runtime env var names."""
    tree = ast.parse(config_path.read_text(encoding="utf-8"), filename=str(config_path))
    uc02_tools = _extract_uc02_tool_names(tree)
    env_vars: set[str] = set()

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        key_node = _env_call_key_node(node)
        if key_node is None:
            continue
        if isinstance(key_node, ast.Constant) and isinstance(key_node.value, str):
            if ENV_KEY_RE.match(key_node.value):
                env_vars.add(key_node.value)
        elif isinstance(key_node, ast.JoinedStr):
            # Expand dynamic tool-flag patterns such as f"UC02_TOOL_{tool_name.upper()}_ENABLED".
            if (
                len(key_node.values) == 3
                and isinstance(key_node.values[0], ast.Constant)
                and isinstance(key_node.values[0].value, str)
                and isinstance(key_node.values[1], ast.FormattedValue)
                and isinstance(key_node.values[2], ast.Constant)
                and isinstance(key_node.values[2].value, str)
            ):
                prefix = key_node.values[0].value
                suffix = key_node.values[2].value
                for tool_name in uc02_tools:
                    candidate = f"{prefix}{tool_name.upper()}{suffix}"
                    if ENV_KEY_RE.match(candidate):
                        env_vars.add(candidate)

    return env_vars


def extract_documented_env_keys(env_path: Path) -> set[str]:
    """Return all active (KEY=...) and commented (# KEY=...) variable names in a .env.example file."""
    documented: set[str] = set()
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("#"):
            match = COMMENTED_ENV_RE.match(line)
            if match:
                documented.add(match.group(1))
            continue
        if "=" in raw_line:
            key = raw_line.split("=", 1)[0]
            if ENV_KEY_RE.match(key):
                documented.add(key)
    return documented


def _parse_api_environment(compose_data: dict[str, Any]) -> tuple[set[str], set[str]]:
    """Return (mapped_keys, non_hardcoded_vars) from services.api.environment."""
    services = compose_data.get("services")
    if not isinstance(services, dict):
        return set(), set()
    api_service = services.get("api")
    if not isinstance(api_service, dict):
        return set(), set()
    raw_env = api_service.get("environment")

    entries: list[tuple[str, str]] = []
    if isinstance(raw_env, dict):
        for key, value in raw_env.items():
            entries.append((str(key), "" if value is None else str(value)))
    elif isinstance(raw_env, list):
        for item in raw_env:
            if not isinstance(item, str):
                continue
            if "=" in item:
                key, value = item.split("=", 1)
                entries.append((key.strip(), value))
            else:
                key = item.strip()
                if key:
                    entries.append((key, f"${{{key}}}"))

    mapped_keys: set[str] = set()
    non_hardcoded_vars: set[str] = set()
    for key, value in entries:
        if ENV_KEY_RE.match(key):
            mapped_keys.add(key)
        for match in COMPOSE_VAR_RE.finditer(value):
            non_hardcoded_vars.add(match.group(1))

    return mapped_keys, non_hardcoded_vars


def validate_runtime_env_parity(
    compose_data: dict[str, Any],
    errors: list[str],
    *,
    config_path: Path = BACKEND_CONFIG_FILE,
    env_example_path: Path = ENV_EXAMPLE_FILE,
    allowlist: dict[str, str] | None = None,
) -> None:
    """Verify parity between backend/src/core/config.py, deploy/compose.yml, and deploy/.env.example."""
    effective_allowlist = COMPOSE_ENV_ALLOWLIST if allowlist is None else allowlist

    if not config_path.is_file():
        errors.append(f"{config_path}: backend config file not found for runtime env parity check")
        return
    if not env_example_path.is_file():
        errors.append(f"{env_example_path}: .env.example file not found for runtime env parity check")
        return

    config_vars = extract_config_env_vars(config_path)
    api_mapped_keys, api_non_hardcoded_vars = _parse_api_environment(compose_data)
    documented_keys = extract_documented_env_keys(env_example_path)

    for var in sorted(config_vars):
        if var not in api_mapped_keys and var not in effective_allowlist:
            errors.append(
                f"backend/src/core/config.py variable `{var}` is missing from `services.api.environment` "
                "in deploy/compose.yml (map it or add it to COMPOSE_ENV_ALLOWLIST with a reason)"
            )

    for var in sorted(api_non_hardcoded_vars):
        if var not in documented_keys:
            errors.append(
                f"{env_example_path.name}: missing documented entry (active or commented) "
                f"for `services.api.environment` variable `{var}`"
            )


def _iter_dockerfile_instructions(text: str) -> list[tuple[str, str]]:
    """Parse logical Dockerfile (INSTRUCTION, args) tuples, joining backslash continuations."""
    instructions: list[tuple[str, str]] = []
    buffer = ""
    for raw_line in text.splitlines():
        stripped = raw_line.strip()
        if not buffer and (not stripped or stripped.startswith("#")):
            continue
        if buffer and stripped.startswith("#"):
            continue
        if raw_line.rstrip().endswith("\\"):
            buffer += raw_line.rstrip()[:-1] + " "
            continue
        logical_line = (buffer + raw_line).strip()
        buffer = ""
        if not logical_line or logical_line.startswith("#"):
            continue
        parts = logical_line.split(None, 1)
        opcode = parts[0].upper()
        arg = parts[1].strip() if len(parts) > 1 else ""
        instructions.append((opcode, arg))
    if buffer.strip():
        parts = buffer.strip().split(None, 1)
        opcode = parts[0].upper()
        arg = parts[1].strip() if len(parts) > 1 else ""
        instructions.append((opcode, arg))
    return instructions


def _is_root_user(user_spec: str) -> bool:
    """Return True if a Dockerfile USER specification resolves to root (UID 0 or 'root')."""
    user_part = user_spec.split(":", 1)[0].strip().strip('"').strip("'")
    if not user_part:
        return True
    if user_part.lower() == "root":
        return True
    return user_part.isdigit() and int(user_part) == 0


def _parse_from_instruction(arg: str) -> tuple[str, str | None]:
    """Extract (image_ref, stage_alias) from a Dockerfile FROM argument string."""
    tokens = arg.split()
    idx = 0
    while idx < len(tokens) and tokens[idx].startswith("--"):
        idx += 1
    if idx >= len(tokens):
        return "", None

    image_ref = tokens[idx]
    stage_alias: str | None = None
    if idx + 2 < len(tokens) and tokens[idx + 1].upper() == "AS":
        stage_alias = tokens[idx + 2]
    return image_ref, stage_alias


def _split_image_repo_and_tag(image_without_digest: str) -> tuple[str, str]:
    """Split an image reference (without @digest) into (repository, tag)."""
    last_slash = image_without_digest.rfind("/")
    last_colon = image_without_digest.rfind(":")
    if last_colon > last_slash:
        return image_without_digest[:last_colon], image_without_digest[last_colon + 1 :]
    return image_without_digest, ""


def _matched_runtime(repo: str) -> str | None:
    """Return the supported runtime key ('python' or 'node') if repo refers to its official image."""
    repo_lower = repo.lower()
    for runtime in SUPPORTED_RUNTIME_TAG_PREFIXES:
        if repo_lower in {runtime, f"library/{runtime}"} or repo_lower.endswith(f"/library/{runtime}"):
            return runtime
    return None


def validate_dockerfiles(
    errors: list[str],
    dockerfiles: tuple[Path, ...] = PRODUCTION_DOCKERFILES,
) -> None:
    """Validate production Dockerfiles for @sha256: digests, supported runtimes, and non-root final USER."""
    for path in dockerfiles:
        try:
            rel = path.relative_to(REPO_ROOT)
        except ValueError:
            rel = path

        if not path.is_file():
            errors.append(f"{rel}: production Dockerfile not found")
            continue

        instructions = _iter_dockerfile_instructions(path.read_text(encoding="utf-8"))
        seen_from = False
        final_stage_user: str | None = None
        stage_aliases: set[str] = set()

        for opcode, arg in instructions:
            if opcode == "FROM":
                seen_from = True
                final_stage_user = None
                image_ref, stage_alias = _parse_from_instruction(arg)
                if not image_ref:
                    errors.append(f"{rel}: `FROM` instruction is missing a base image reference")
                    continue

                is_stage_alias = image_ref.lower() in stage_aliases
                if stage_alias:
                    stage_aliases.add(stage_alias.lower())

                if is_stage_alias:
                    continue

                if "@" in image_ref:
                    image_without_digest, digest = image_ref.split("@", 1)
                    if not SHA256_DIGEST_RE.match(digest):
                        errors.append(
                            f"{rel}: `FROM {image_ref}` has a malformed `@sha256:` digest "
                            "(expected 64 lowercase hexadecimal characters)"
                        )
                else:
                    image_without_digest = image_ref
                    errors.append(
                        f"{rel}: `FROM {image_ref}` must pin an explicit `@sha256:` digest "
                        "(64 lowercase hexadecimal characters)"
                    )

                repo, tag = _split_image_repo_and_tag(image_without_digest)
                runtime = _matched_runtime(repo)
                if runtime is not None:
                    expected_prefix = SUPPORTED_RUNTIME_TAG_PREFIXES[runtime]
                    if not tag.startswith(expected_prefix):
                        errors.append(
                            f"{rel}: `FROM {image_ref}` uses unsupported {runtime} runtime tag "
                            f"(expected tag prefix `{expected_prefix}`)"
                        )
            elif opcode == "USER":
                final_stage_user = arg

        if not seen_from:
            errors.append(f"{rel}: missing `FROM` instruction")
            continue

        if not final_stage_user:
            errors.append(f"{rel}: final build stage must define a non-root `USER` instruction")
            continue

        if _is_root_user(final_stage_user):
            errors.append(f"{rel}: final build stage `USER {final_stage_user}` must be non-root")


def validate_dockerignore(
    errors: list[str],
    path: Path = DOCKERIGNORE_FILE,
) -> None:
    """Ensure .dockerignore recursively excludes .env* secrets, local databases, and logs."""
    try:
        rel = path.relative_to(REPO_ROOT)
    except ValueError:
        rel = path

    if not path.is_file():
        errors.append(f"{rel}: .dockerignore file not found")
        return

    rules = [
        stripped
        for raw_line in path.read_text(encoding="utf-8").splitlines()
        if (stripped := raw_line.strip()) and not stripped.startswith("#")
    ]
    positive_rules = {rule for rule in rules if not rule.startswith("!")}
    negation_rules = [rule for rule in rules if rule.startswith("!")]

    if "**/.env*" not in positive_rules:
        errors.append(
            f"{rel}: must include recursive `**/.env*` exclusion (root-only `.env*` does not exclude nested env files)"
        )

    for rule in negation_rules:
        negated = rule[1:].strip()
        if DOCKERIGNORE_ENV_NEGATION_RE.search(negated) or negated in {"*", "**", "**/*", "/**"}:
            errors.append(f"{rel}: unsafe negation rule `{rule}` must not re-expose `.env` files")

    for pattern in REQUIRED_DOCKERIGNORE_DB_PATTERNS:
        if pattern not in positive_rules:
            errors.append(f"{rel}: missing recursive local database exclusion `{pattern}`")

    for pattern in REQUIRED_DOCKERIGNORE_LOG_PATTERNS:
        if pattern not in positive_rules:
            errors.append(f"{rel}: missing recursive local log exclusion `{pattern}`")


def validate_gitops_branch_refs(errors: list[str]) -> None:
    """Ensure Portainer GitOps config and docs track refs/heads/main rather than staging."""
    for path in (COMPOSE_FILE, ENV_EXAMPLE_FILE, GITOPS_DOC_FILE):
        text = path.read_text(encoding="utf-8")
        rel = path.relative_to(REPO_ROOT)
        if DISALLOWED_GITOPS_REF in text:
            errors.append(f"{rel}: references `{DISALLOWED_GITOPS_REF}`; expected `{EXPECTED_GITOPS_REF}`")
        if EXPECTED_GITOPS_REF not in text:
            errors.append(f"{rel}: missing expected GitOps branch reference `{EXPECTED_GITOPS_REF}`")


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
    host_proxy_file: Path = HOST_PROXY_FILE,
    env_file: Path = ENV_EXAMPLE_FILE,
) -> None:
    """Run `docker compose config` checks if Docker Compose is available."""
    docker_bin = shutil.which("docker")
    if not docker_bin:
        if require_docker:
            errors.append("`docker` executable not found in PATH (--require-docker set)")
        else:
            print("[skip] docker not installed; skipping `docker compose config` checks")
        return

    base_env = {k: v for k, v in os.environ.items() if k not in ALL_REQUIRED_VARS}

    # 1. Confirm fail-fast when BIZCARE_IMAGE_TAG is empty/unset.
    fail_fast_cmd = [
        docker_bin,
        "compose",
        "--env-file",
        str(env_file),
        "-f",
        str(compose_file),
        "config",
        "-q",
    ]
    proc_unset = subprocess.run(fail_fast_cmd, capture_output=True, text=True, env=base_env, check=False)
    if proc_unset.returncode == 0:
        errors.append("`docker compose config` unexpectedly succeeded when BIZCARE_IMAGE_TAG was empty")
    elif "BIZCARE_IMAGE_TAG" not in (proc_unset.stderr + proc_unset.stdout):
        errors.append(f"unexpected error when BIZCARE_IMAGE_TAG is empty: {proc_unset.stderr.strip()}")

    # 2. Confirm fail-fast when each of the remaining required stack variables is unset.
    test_tag = "sha-0000000"
    env_with_tag = {**base_env, "BIZCARE_IMAGE_TAG": test_tag}
    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp_path = Path(tmp_dir)
        for req_var in REQUIRED_STACK_VARS:
            partial_env = tmp_path / f"missing_{req_var}.env"
            _write_env_without_var(env_file, req_var, partial_env)
            missing_var_cmd = [
                docker_bin,
                "compose",
                "--env-file",
                str(partial_env),
                "-f",
                str(compose_file),
                "config",
                "-q",
            ]
            proc_missing = subprocess.run(
                missing_var_cmd, capture_output=True, text=True, env=env_with_tag, check=False
            )
            combined_output = proc_missing.stderr + proc_missing.stdout
            if proc_missing.returncode == 0:
                errors.append(f"`docker compose config` unexpectedly succeeded when `{req_var}` was unset")
            elif req_var not in combined_output:
                errors.append(f"unexpected error when `{req_var}` is unset: {proc_missing.stderr.strip()}")

    # 3. Confirm clean config rendering with an explicit immutable tag.
    render_cmd = [
        docker_bin,
        "compose",
        "--env-file",
        str(env_file),
        "-f",
        str(compose_file),
        "config",
        "--format",
        "json",
    ]
    proc_render = subprocess.run(render_cmd, capture_output=True, text=True, env=env_with_tag, check=False)
    if proc_render.returncode != 0:
        errors.append(f"`docker compose config` failed with BIZCARE_IMAGE_TAG={test_tag}: {proc_render.stderr.strip()}")
    else:
        rendered = json.loads(proc_render.stdout)
        rendered_services = rendered.get("services", {})
        expected_images = {
            "api": f"{EXPECTED_REGISTRY_DEFAULT}/api:{test_tag}",
            "mock-moc": f"{EXPECTED_REGISTRY_DEFAULT}/api:{test_tag}",
            "mock-gym": f"{EXPECTED_REGISTRY_DEFAULT}/api:{test_tag}",
            "web": f"{EXPECTED_REGISTRY_DEFAULT}/web:{test_tag}",
            "demo": f"{EXPECTED_REGISTRY_DEFAULT}/demo:{test_tag}",
        }
        for svc_name, expected_img in expected_images.items():
            actual_img = rendered_services.get(svc_name, {}).get("image")
            if actual_img != expected_img:
                errors.append(f"service `{svc_name}` resolved to `{actual_img}`, expected `{expected_img}`")

    # 4. Confirm optional local debug override still merges cleanly.
    override_cmd = [
        docker_bin,
        "compose",
        "--env-file",
        str(env_file),
        "-f",
        str(compose_file),
        "-f",
        str(host_proxy_file),
        "config",
        "-q",
    ]
    proc_override = subprocess.run(override_cmd, capture_output=True, text=True, env=env_with_tag, check=False)
    if proc_override.returncode != 0:
        errors.append(f"`docker compose` override check failed: {proc_override.stderr.strip()}")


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
    validate_dockerfiles(errors)
    validate_dockerignore(errors)
    validate_env_example(ENV_EXAMPLE_FILE, compose_text, errors)
    validate_runtime_env_parity(compose_data, errors)
    validate_gitops_branch_refs(errors)
    validate_docker_compose(args.require_docker, errors)

    if errors:
        print("Portainer 2.45 LTS GitOps validation FAILED:", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 1

    print("Portainer 2.45 LTS GitOps validation PASSED.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
