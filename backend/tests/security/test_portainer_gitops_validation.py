"""Tests for container security hardening checks in deploy/validate_portainer_gitops.py."""

from __future__ import annotations

import copy
import importlib.util
import json
import subprocess
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
VALIDATOR_PATH = REPO_ROOT / "deploy" / "validate_portainer_gitops.py"
ALL_SERVICES = ("api", "mock-moc", "mock-gym", "web", "demo")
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


def _load_validator() -> ModuleType:
    spec = importlib.util.spec_from_file_location("validate_portainer_gitops", VALIDATOR_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_hardened_compose_and_dockerfiles_pass() -> None:
    validator = _load_validator()
    compose_text = validator.COMPOSE_FILE.read_text(encoding="utf-8")
    compose_data = validator.load_yaml(validator.COMPOSE_FILE)
    errors: list[str] = []
    validator.validate_raw_compose(compose_data, errors)
    validator.validate_dockerfiles(errors)
    validator.validate_env_example(validator.ENV_EXAMPLE_FILE, compose_text, errors)
    assert errors == []


@pytest.mark.parametrize("service_name", ALL_SERVICES)
def test_missing_cap_drop_fails_validation(service_name: str) -> None:
    validator = _load_validator()
    compose_data = copy.deepcopy(validator.load_yaml(validator.COMPOSE_FILE))
    compose_data["services"][service_name].pop("cap_drop", None)

    errors: list[str] = []
    validator.validate_raw_compose(compose_data, errors)
    assert any(service_name in err and "cap_drop" in err for err in errors)


@pytest.mark.parametrize("service_name", ALL_SERVICES)
def test_missing_no_new_privileges_fails_validation(service_name: str) -> None:
    validator = _load_validator()
    compose_data = copy.deepcopy(validator.load_yaml(validator.COMPOSE_FILE))
    compose_data["services"][service_name].pop("security_opt", None)

    errors: list[str] = []
    validator.validate_raw_compose(compose_data, errors)
    assert any(service_name in err and "no-new-privileges:true" in err for err in errors)


@pytest.mark.parametrize("service_name", ALL_SERVICES)
def test_missing_stop_grace_period_fails_validation(service_name: str) -> None:
    validator = _load_validator()
    compose_data = copy.deepcopy(validator.load_yaml(validator.COMPOSE_FILE))
    compose_data["services"][service_name].pop("stop_grace_period", None)

    errors: list[str] = []
    validator.validate_raw_compose(compose_data, errors)
    assert any(service_name in err and "stop_grace_period" in err for err in errors)


def test_blank_stop_grace_period_fails_validation() -> None:
    validator = _load_validator()
    compose_data = copy.deepcopy(validator.load_yaml(validator.COMPOSE_FILE))
    compose_data["services"]["api"]["stop_grace_period"] = "   "

    errors: list[str] = []
    validator.validate_raw_compose(compose_data, errors)
    assert any("api" in err and "stop_grace_period" in err for err in errors)


@pytest.mark.parametrize("service_name", ALL_SERVICES)
def test_missing_healthcheck_fails_validation(service_name: str) -> None:
    validator = _load_validator()
    compose_data = copy.deepcopy(validator.load_yaml(validator.COMPOSE_FILE))
    compose_data["services"][service_name].pop("healthcheck", None)

    errors: list[str] = []
    validator.validate_raw_compose(compose_data, errors)
    assert any(service_name in err and "healthcheck" in err for err in errors)


@pytest.mark.parametrize("service_name", ALL_SERVICES)
@pytest.mark.parametrize("empty_test", [None, "", "   ", []])
def test_empty_healthcheck_test_fails_validation(service_name: str, empty_test: Any) -> None:
    validator = _load_validator()
    compose_data = copy.deepcopy(validator.load_yaml(validator.COMPOSE_FILE))
    if empty_test is None:
        compose_data["services"][service_name]["healthcheck"].pop("test", None)
    else:
        compose_data["services"][service_name]["healthcheck"]["test"] = empty_test

    errors: list[str] = []
    validator.validate_raw_compose(compose_data, errors)
    assert any(service_name in err and "healthcheck" in err and "test" in err for err in errors)


@pytest.mark.parametrize("service_name", ALL_SERVICES)
def test_missing_logging_fails_validation(service_name: str) -> None:
    validator = _load_validator()
    compose_data = copy.deepcopy(validator.load_yaml(validator.COMPOSE_FILE))
    compose_data["services"][service_name].pop("logging", None)

    errors: list[str] = []
    validator.validate_raw_compose(compose_data, errors)
    assert any(service_name in err and "logging" in err for err in errors)


@pytest.mark.parametrize(
    ("bad_logging", "expected_fragment"),
    [
        ({"driver": "local", "options": {"max-size": "10m", "max-file": "3"}}, "json-file"),
        ({"driver": "json-file"}, "options"),
        ({"driver": "json-file", "options": {"max-file": "3"}}, "max-size"),
        ({"driver": "json-file", "options": {"max-size": "  ", "max-file": "3"}}, "max-size"),
        ({"driver": "json-file", "options": {"max-size": "10m"}}, "max-file"),
        ({"driver": "json-file", "options": {"max-size": "10m", "max-file": ""}}, "max-file"),
    ],
)
def test_invalid_logging_config_fails_validation(bad_logging: dict[str, Any], expected_fragment: str) -> None:
    validator = _load_validator()
    compose_data = copy.deepcopy(validator.load_yaml(validator.COMPOSE_FILE))
    compose_data["services"]["api"]["logging"] = bad_logging

    errors: list[str] = []
    validator.validate_raw_compose(compose_data, errors)
    assert any("api" in err and expected_fragment in err for err in errors)


def test_extract_compose_env_vars_matches_repo_compose() -> None:
    validator = _load_validator()
    compose_text = validator.COMPOSE_FILE.read_text(encoding="utf-8")
    all_vars, required_vars = validator.extract_compose_env_vars(compose_text)
    assert required_vars == set(ALL_REQUIRED_VARS)
    assert required_vars <= all_vars
    assert {"BIZCARE_IMAGE_REGISTRY", "VALKEY_URL", "API_PORT"} <= all_vars
    assert len(all_vars) >= 104


def test_extract_compose_env_vars_ignores_comments_and_escaped_dollars() -> None:
    validator = _load_validator()
    sample = (
        "# COMMENTED_VAR=${IGNORED_VAR:?nope}\n"
        "services:\n"
        "  api:\n"
        "    environment:\n"
        "      ESCAPED: $${LITERAL_NOT_A_VAR}\n"
        "      OPT: ${OPTIONAL_VAR:-default}\n"
        "      REQ: ${REQUIRED_VAR:?must set}\n"
    )
    all_vars, required_vars = validator.extract_compose_env_vars(sample)
    assert all_vars == {"OPTIONAL_VAR", "REQUIRED_VAR"}
    assert required_vars == {"REQUIRED_VAR"}


@pytest.mark.parametrize("required_var", ALL_REQUIRED_VARS)
def test_missing_required_var_in_env_example_fails(tmp_path: Path, required_var: str) -> None:
    validator = _load_validator()
    compose_text = validator.COMPOSE_FILE.read_text(encoding="utf-8")
    env_lines = [
        line
        for line in validator.ENV_EXAMPLE_FILE.read_text(encoding="utf-8").splitlines()
        if not line.startswith(f"{required_var}=")
    ]
    env_copy = tmp_path / ".env.example"
    env_copy.write_text("\n".join(env_lines) + "\n", encoding="utf-8")

    errors: list[str] = []
    validator.validate_env_example(env_copy, compose_text, errors)
    assert any(required_var in err and "required variable" in err for err in errors)


@pytest.mark.parametrize("required_var", ALL_REQUIRED_VARS)
def test_commented_required_var_in_env_example_fails(tmp_path: Path, required_var: str) -> None:
    validator = _load_validator()
    compose_text = validator.COMPOSE_FILE.read_text(encoding="utf-8")
    env_lines = [
        f"# {line}" if line.startswith(f"{required_var}=") else line
        for line in validator.ENV_EXAMPLE_FILE.read_text(encoding="utf-8").splitlines()
    ]
    env_copy = tmp_path / ".env.example"
    env_copy.write_text("\n".join(env_lines) + "\n", encoding="utf-8")

    errors: list[str] = []
    validator.validate_env_example(env_copy, compose_text, errors)
    assert any(required_var in err and "required variable" in err for err in errors)


@pytest.mark.parametrize("optional_var", ["API_PORT", "LOG_FORMAT", "LANGFUSE_PUBLIC_KEY"])
def test_undocumented_optional_var_in_env_example_fails(tmp_path: Path, optional_var: str) -> None:
    validator = _load_validator()
    compose_text = validator.COMPOSE_FILE.read_text(encoding="utf-8")
    env_lines = [
        line
        for line in validator.ENV_EXAMPLE_FILE.read_text(encoding="utf-8").splitlines()
        if not line.startswith(f"{optional_var}=") and not line.lstrip().startswith(f"# {optional_var}=")
    ]
    env_copy = tmp_path / ".env.example"
    env_copy.write_text("\n".join(env_lines) + "\n", encoding="utf-8")

    errors: list[str] = []
    validator.validate_env_example(env_copy, compose_text, errors)
    assert any(optional_var in err and "interpolated variable" in err for err in errors)


def test_env_example_preserves_syntax_duplicate_and_inline_comment_checks(tmp_path: Path) -> None:
    validator = _load_validator()
    compose_text = "services:\n  api:\n    image: ${BIZCARE_IMAGE_REGISTRY:-ghcr.io/x}/api:${BIZCARE_IMAGE_TAG:?req}\n"
    env_copy = tmp_path / ".env.example"
    env_copy.write_text(
        "\n".join(
            [
                "BIZCARE_IMAGE_REGISTRY=ghcr.io/x",
                "BIZCARE_IMAGE_TAG= # inline comment",
                "BIZCARE_IMAGE_TAG=",
                "NOT_A_KEY_VALUE_LINE",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    errors: list[str] = []
    validator.validate_env_example(env_copy, compose_text, errors)
    assert any("inline `#` comment" in err for err in errors)
    assert any("duplicate key `BIZCARE_IMAGE_TAG`" in err for err in errors)
    assert any("expected KEY=VALUE format" in err for err in errors)


VALID_DIGEST = f"sha256:{'a' * 64}"


def test_dockerfile_missing_final_stage_user_fails(tmp_path: Path) -> None:
    validator = _load_validator()
    dockerfile = tmp_path / "Dockerfile.missing_user"
    dockerfile.write_text(
        f"FROM python:3.12.16-slim@{VALID_DIGEST} AS builder\n"
        "USER appuser\n"
        f"FROM python:3.12.16-slim@{VALID_DIGEST} AS runtime\n"
        'CMD ["python", "src/main.py"]\n',
        encoding="utf-8",
    )

    errors: list[str] = []
    validator.validate_dockerfiles(errors, dockerfiles=(dockerfile,))
    assert len(errors) == 1
    assert "Dockerfile.missing_user" in errors[0]
    assert "USER" in errors[0]


@pytest.mark.parametrize("root_spec", ["root", "ROOT", "0", "0:0", "root:root"])
def test_dockerfile_root_final_user_fails(tmp_path: Path, root_spec: str) -> None:
    validator = _load_validator()
    dockerfile = tmp_path / "Dockerfile.root_user"
    dockerfile.write_text(
        f"FROM nginxinc/nginx-unprivileged:1.31.7-alpine-slim@{VALID_DIGEST}\nUSER {root_spec}\nEXPOSE 8080\n",
        encoding="utf-8",
    )

    errors: list[str] = []
    validator.validate_dockerfiles(errors, dockerfiles=(dockerfile,))
    assert len(errors) == 1
    assert "non-root" in errors[0]


def test_dockerfile_root_then_non_root_user_passes(tmp_path: Path) -> None:
    validator = _load_validator()
    dockerfile = tmp_path / "Dockerfile.demo_like"
    dockerfile.write_text(
        f"FROM nginxinc/nginx-unprivileged:1.31.7-alpine-slim@{VALID_DIGEST}\n"
        "USER root\n"
        "RUN apk add --no-cache nano\n"
        "USER nginx\n"
        "EXPOSE 8080\n",
        encoding="utf-8",
    )

    errors: list[str] = []
    validator.validate_dockerfiles(errors, dockerfiles=(dockerfile,))
    assert errors == []


def test_repo_dockerignore_passes_validation() -> None:
    validator = _load_validator()
    errors: list[str] = []
    validator.validate_dockerignore(errors)
    assert errors == []


def test_dockerignore_missing_file_fails(tmp_path: Path) -> None:
    validator = _load_validator()
    errors: list[str] = []
    validator.validate_dockerignore(errors, path=tmp_path / ".dockerignore")
    assert len(errors) == 1
    assert "not found" in errors[0]


def test_dockerignore_root_only_env_fails(tmp_path: Path) -> None:
    validator = _load_validator()
    dockerignore = tmp_path / ".dockerignore"
    dockerignore.write_text(
        "\n".join(
            [
                "backend/.env",
                ".env*",
                "**/*.db",
                "**/*.db-shm",
                "**/*.db-wal",
                "**/*.sqlite",
                "**/*.sqlite3",
                "**/*.log",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    errors: list[str] = []
    validator.validate_dockerignore(errors, path=dockerignore)
    assert any("**/.env*" in err for err in errors)


@pytest.mark.parametrize(
    "negation",
    ["!.env", "!.env.local", "!frontend/.env.local", "!**/.env*", "!**/*.env", "!*"],
)
def test_dockerignore_unsafe_env_negation_fails(tmp_path: Path, negation: str) -> None:
    validator = _load_validator()
    dockerignore = tmp_path / ".dockerignore"
    dockerignore.write_text(
        "\n".join(
            [
                "**/.env*",
                negation,
                "**/*.db",
                "**/*.db-shm",
                "**/*.db-wal",
                "**/*.sqlite",
                "**/*.sqlite3",
                "**/*.log",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    errors: list[str] = []
    validator.validate_dockerignore(errors, path=dockerignore)
    assert any("negation" in err and negation in err for err in errors)


@pytest.mark.parametrize(
    "missing_pattern",
    [
        "**/*.db",
        "**/*.db-shm",
        "**/*.db-wal",
        "**/*.sqlite",
        "**/*.sqlite3",
        "**/*.log",
    ],
)
def test_dockerignore_missing_db_or_log_exclusion_fails(tmp_path: Path, missing_pattern: str) -> None:
    validator = _load_validator()
    patterns = [
        "**/.env*",
        "**/*.db",
        "**/*.db-shm",
        "**/*.db-wal",
        "**/*.sqlite",
        "**/*.sqlite3",
        "**/*.log",
    ]
    patterns.remove(missing_pattern)
    dockerignore = tmp_path / ".dockerignore"
    dockerignore.write_text("\n".join(patterns) + "\n", encoding="utf-8")

    errors: list[str] = []
    validator.validate_dockerignore(errors, path=dockerignore)
    assert any(missing_pattern in err for err in errors)


def test_dockerfile_missing_digest_fails(tmp_path: Path) -> None:
    validator = _load_validator()
    dockerfile = tmp_path / "Dockerfile.missing_digest"
    dockerfile.write_text(
        "FROM python:3.12.16-slim AS runtime\nUSER appuser\n",
        encoding="utf-8",
    )

    errors: list[str] = []
    validator.validate_dockerfiles(errors, dockerfiles=(dockerfile,))
    assert len(errors) == 1
    assert "Dockerfile.missing_digest" in errors[0]
    assert "python:3.12.16-slim" in errors[0]
    assert "@sha256:" in errors[0]


@pytest.mark.parametrize(
    "bad_digest",
    [
        "sha256:abcdef",
        f"sha256:{'A' * 64}",
        f"sha256:{'g' * 64}",
        f"sha256:{'a' * 65}",
        f"sha512:{'a' * 64}",
    ],
)
def test_dockerfile_malformed_digest_fails(tmp_path: Path, bad_digest: str) -> None:
    validator = _load_validator()
    dockerfile = tmp_path / "Dockerfile.bad_digest"
    image = f"python:3.12.16-slim@{bad_digest}"
    dockerfile.write_text(
        f"FROM {image} AS runtime\nUSER appuser\n",
        encoding="utf-8",
    )

    errors: list[str] = []
    validator.validate_dockerfiles(errors, dockerfiles=(dockerfile,))
    assert len(errors) == 1
    assert "Dockerfile.bad_digest" in errors[0]
    assert image in errors[0]
    assert "malformed" in errors[0]


@pytest.mark.parametrize(
    ("image_tag", "expected_prefix"),
    [
        ("python:3.15.2-slim", "3.12."),
        ("python:3.12-slim", "3.12."),
        ("node:26.15.1-alpine", "22."),
        ("node:22-alpine", "22."),
    ],
)
def test_dockerfile_unsupported_runtime_fails(
    tmp_path: Path,
    image_tag: str,
    expected_prefix: str,
) -> None:
    validator = _load_validator()
    dockerfile = tmp_path / "Dockerfile.unsupported_runtime"
    image = f"{image_tag}@{VALID_DIGEST}"
    dockerfile.write_text(
        f"FROM {image} AS runtime\nUSER appuser\n",
        encoding="utf-8",
    )

    errors: list[str] = []
    validator.validate_dockerfiles(errors, dockerfiles=(dockerfile,))
    assert len(errors) == 1
    assert "Dockerfile.unsupported_runtime" in errors[0]
    assert image in errors[0]
    assert expected_prefix in errors[0]


def test_dockerfile_stage_alias_from_passes(tmp_path: Path) -> None:
    validator = _load_validator()
    dockerfile = tmp_path / "Dockerfile.stage_alias"
    dockerfile.write_text(
        f"FROM --platform=linux/arm64 python:3.12.16-slim@{VALID_DIGEST} AS base\nFROM base AS runtime\nUSER appuser\n",
        encoding="utf-8",
    )

    errors: list[str] = []
    validator.validate_dockerfiles(errors, dockerfiles=(dockerfile,))
    assert errors == []


def _rendered_compose_json(validator: ModuleType, tag: str = "sha-0000000") -> str:
    reg = validator.EXPECTED_REGISTRY_DEFAULT
    return json.dumps(
        {
            "services": {
                "api": {"image": f"{reg}/api:{tag}"},
                "mock-moc": {"image": f"{reg}/api:{tag}"},
                "mock-gym": {"image": f"{reg}/api:{tag}"},
                "web": {"image": f"{reg}/web:{tag}"},
                "demo": {"image": f"{reg}/demo:{tag}"},
            }
        }
    )


def test_validate_docker_compose_checks_all_nine_required_vars(monkeypatch: pytest.MonkeyPatch) -> None:
    validator = _load_validator()
    monkeypatch.setattr(validator.shutil, "which", lambda _name: "/usr/bin/docker")
    for var in ALL_REQUIRED_VARS:
        monkeypatch.setenv(var, "leaked-from-host-env")

    recorded_missing_vars: list[str] = []

    def fake_run(
        cmd: list[str],
        *,
        capture_output: bool,
        text: bool,
        env: dict[str, str],
        check: bool,
    ) -> subprocess.CompletedProcess[str]:
        assert capture_output is True
        assert text is True
        assert check is False
        env_file_path = Path(cmd[cmd.index("--env-file") + 1])

        if "--format" in cmd:
            assert env.get("BIZCARE_IMAGE_TAG") == "sha-0000000"
            return subprocess.CompletedProcess(cmd, 0, stdout=_rendered_compose_json(validator), stderr="")

        if str(validator.HOST_PROXY_FILE) in cmd:
            assert env.get("BIZCARE_IMAGE_TAG") == "sha-0000000"
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

        if env_file_path == validator.ENV_EXAMPLE_FILE:
            # First fail-fast check: all 9 required vars stripped from host env.
            for var in ALL_REQUIRED_VARS:
                assert var not in env
            recorded_missing_vars.append("BIZCARE_IMAGE_TAG")
            return subprocess.CompletedProcess(
                cmd,
                1,
                stdout="",
                stderr="error: required variable BIZCARE_IMAGE_TAG is missing a value",
            )

        # Filtered temporary env file for one of the 8 non-tag required stack vars.
        assert env_file_path.name.startswith("missing_")
        missing_var = env_file_path.stem.removeprefix("missing_")
        assert env.get("BIZCARE_IMAGE_TAG") == "sha-0000000"
        assert missing_var not in env
        filtered_lines = env_file_path.read_text(encoding="utf-8").splitlines()
        assert not any(line.startswith(f"{missing_var}=") for line in filtered_lines)
        recorded_missing_vars.append(missing_var)
        return subprocess.CompletedProcess(
            cmd,
            1,
            stdout="",
            stderr=f"error: required variable {missing_var} is missing a value",
        )

    monkeypatch.setattr(validator.subprocess, "run", fake_run)

    errors: list[str] = []
    validator.validate_docker_compose(require_docker=True, errors=errors)
    assert errors == []
    assert recorded_missing_vars == list(ALL_REQUIRED_VARS)


@pytest.mark.parametrize("failing_var", ALL_REQUIRED_VARS)
def test_validate_docker_compose_reports_unexpected_success_for_required_var(
    monkeypatch: pytest.MonkeyPatch,
    failing_var: str,
) -> None:
    validator = _load_validator()
    monkeypatch.setattr(validator.shutil, "which", lambda _name: "/usr/bin/docker")

    def fake_run(
        cmd: list[str],
        *,
        capture_output: bool,
        text: bool,
        env: dict[str, str],
        check: bool,
    ) -> subprocess.CompletedProcess[str]:
        env_file_path = Path(cmd[cmd.index("--env-file") + 1])
        if "--format" in cmd:
            return subprocess.CompletedProcess(cmd, 0, stdout=_rendered_compose_json(validator), stderr="")
        if str(validator.HOST_PROXY_FILE) in cmd:
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        if env_file_path == validator.ENV_EXAMPLE_FILE:
            if failing_var == "BIZCARE_IMAGE_TAG":
                return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="BIZCARE_IMAGE_TAG is required")
        missing_var = env_file_path.stem.removeprefix("missing_")
        if missing_var == failing_var:
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr=f"{missing_var} is required")

    monkeypatch.setattr(validator.subprocess, "run", fake_run)

    errors: list[str] = []
    validator.validate_docker_compose(require_docker=True, errors=errors)
    assert any(failing_var in err and "unexpectedly succeeded" in err for err in errors)


@pytest.mark.parametrize("failing_var", ALL_REQUIRED_VARS)
def test_validate_docker_compose_reports_unrelated_error_for_required_var(
    monkeypatch: pytest.MonkeyPatch,
    failing_var: str,
) -> None:
    validator = _load_validator()
    monkeypatch.setattr(validator.shutil, "which", lambda _name: "/usr/bin/docker")

    def fake_run(
        cmd: list[str],
        *,
        capture_output: bool,
        text: bool,
        env: dict[str, str],
        check: bool,
    ) -> subprocess.CompletedProcess[str]:
        env_file_path = Path(cmd[cmd.index("--env-file") + 1])
        if "--format" in cmd:
            return subprocess.CompletedProcess(cmd, 0, stdout=_rendered_compose_json(validator), stderr="")
        if str(validator.HOST_PROXY_FILE) in cmd:
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        if env_file_path == validator.ENV_EXAMPLE_FILE:
            if failing_var == "BIZCARE_IMAGE_TAG":
                return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="unrelated yaml syntax error")
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="BIZCARE_IMAGE_TAG is required")
        missing_var = env_file_path.stem.removeprefix("missing_")
        if missing_var == failing_var:
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="unrelated yaml syntax error")
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr=f"{missing_var} is required")

    monkeypatch.setattr(validator.subprocess, "run", fake_run)

    errors: list[str] = []
    validator.validate_docker_compose(require_docker=True, errors=errors)
    assert any(failing_var in err and "unexpected error" in err for err in errors)


def test_repo_runtime_env_parity_passes() -> None:
    validator = _load_validator()
    compose_data = validator.load_yaml(validator.COMPOSE_FILE)
    errors: list[str] = []
    validator.validate_runtime_env_parity(compose_data, errors)
    assert errors == []


def test_runtime_env_parity_fails_when_config_var_missing_from_compose() -> None:
    validator = _load_validator()
    compose_data = copy.deepcopy(validator.load_yaml(validator.COMPOSE_FILE))
    compose_data["services"]["api"]["environment"].pop("VALKEY_URL", None)

    errors: list[str] = []
    validator.validate_runtime_env_parity(compose_data, errors)
    assert any("VALKEY_URL" in err and "services.api.environment" in err for err in errors)


def test_runtime_env_parity_fails_when_new_config_var_unmapped(tmp_path: Path) -> None:
    validator = _load_validator()
    fake_config = tmp_path / "config.py"
    fake_config.write_text(
        "import os\n"
        'UC02_TOOL_NAMES = ("search_kb",)\n'
        "def load():\n"
        '    return _env("NEW_UNMAPPED_RUNTIME_VAR", allow_empty=True), os.getenv("VALKEY_URL")\n',
        encoding="utf-8",
    )
    compose_data = {
        "services": {
            "api": {
                "environment": {
                    "VALKEY_URL": "${VALKEY_URL:-}",
                }
            }
        }
    }
    env_example = tmp_path / ".env.example"
    env_example.write_text("# VALKEY_URL=valkey://127.0.0.1:6379/0\n", encoding="utf-8")

    errors: list[str] = []
    validator.validate_runtime_env_parity(
        compose_data,
        errors,
        config_path=fake_config,
        env_example_path=env_example,
        allowlist={},
    )
    assert len(errors) == 1
    assert "NEW_UNMAPPED_RUNTIME_VAR" in errors[0]


def test_runtime_env_parity_fails_when_compose_var_missing_from_env_example(tmp_path: Path) -> None:
    validator = _load_validator()
    fake_config = tmp_path / "config.py"
    fake_config.write_text(
        "def load():\n"
        '    return _env("VALKEY_URL", allow_empty=True), _env("RATE_LIMIT_TRUSTED_PROXIES", allow_empty=True)\n',
        encoding="utf-8",
    )
    compose_data = {
        "services": {
            "api": {
                "environment": {
                    "APP_HOST": "0.0.0.0",
                    "VALKEY_URL": "${VALKEY_URL:-}",
                    "RATE_LIMIT_TRUSTED_PROXIES": "${RATE_LIMIT_TRUSTED_PROXIES:-}",
                }
            }
        }
    }
    env_example = tmp_path / ".env.example"
    env_example.write_text("# VALKEY_URL=valkey://127.0.0.1:6379/0\n", encoding="utf-8")

    errors: list[str] = []
    validator.validate_runtime_env_parity(
        compose_data,
        errors,
        config_path=fake_config,
        env_example_path=env_example,
        allowlist={},
    )
    assert len(errors) == 1
    assert "RATE_LIMIT_TRUSTED_PROXIES" in errors[0]
    assert ".env.example" in errors[0]


def test_runtime_env_parity_allows_allowlisted_dev_only_vars(tmp_path: Path) -> None:
    validator = _load_validator()
    assert "DEMO_ANCHOR_DATE" in validator.COMPOSE_ENV_ALLOWLIST

    fake_config = tmp_path / "config.py"
    fake_config.write_text(
        'def load():\n    return _env("DEMO_ANCHOR_DATE", allow_empty=True), _env("VALKEY_URL", allow_empty=True)\n',
        encoding="utf-8",
    )
    compose_data = {
        "services": {
            "api": {
                "environment": {
                    "APP_HOST": "0.0.0.0",
                    "VALKEY_URL": "${VALKEY_URL:-}",
                }
            }
        }
    }
    env_example = tmp_path / ".env.example"
    env_example.write_text("# VALKEY_URL=valkey://127.0.0.1:6379/0\n", encoding="utf-8")

    errors: list[str] = []
    validator.validate_runtime_env_parity(
        compose_data,
        errors,
        config_path=fake_config,
        env_example_path=env_example,
        allowlist={"DEMO_ANCHOR_DATE": "Demo-only date override."},
    )
    assert errors == []
