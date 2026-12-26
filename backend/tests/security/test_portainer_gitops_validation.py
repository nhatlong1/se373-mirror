"""Tests for container security hardening checks in deploy/validate_portainer_gitops.py."""

from __future__ import annotations

import copy
import importlib.util
from pathlib import Path
from types import ModuleType

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
VALIDATOR_PATH = REPO_ROOT / "deploy" / "validate_portainer_gitops.py"


def _load_validator() -> ModuleType:
    spec = importlib.util.spec_from_file_location("validate_portainer_gitops", VALIDATOR_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_hardened_compose_and_dockerfiles_pass() -> None:
    validator = _load_validator()
    compose_data = validator.load_yaml(validator.COMPOSE_FILE)
    errors: list[str] = []
    validator.validate_raw_compose(compose_data, errors)
    validator.validate_dockerfiles(errors)
    assert errors == []


@pytest.mark.parametrize("service_name", ["api", "mock-moc", "mock-gym", "web", "demo"])
def test_missing_cap_drop_fails_validation(service_name: str) -> None:
    validator = _load_validator()
    compose_data = copy.deepcopy(validator.load_yaml(validator.COMPOSE_FILE))
    compose_data["services"][service_name].pop("cap_drop", None)

    errors: list[str] = []
    validator.validate_raw_compose(compose_data, errors)
    assert any(service_name in err and "cap_drop" in err for err in errors)


@pytest.mark.parametrize("service_name", ["api", "mock-moc", "mock-gym", "web", "demo"])
def test_missing_no_new_privileges_fails_validation(service_name: str) -> None:
    validator = _load_validator()
    compose_data = copy.deepcopy(validator.load_yaml(validator.COMPOSE_FILE))
    compose_data["services"][service_name].pop("security_opt", None)

    errors: list[str] = []
    validator.validate_raw_compose(compose_data, errors)
    assert any(service_name in err and "no-new-privileges:true" in err for err in errors)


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
