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


def test_dockerfile_missing_final_stage_user_fails(tmp_path: Path) -> None:
    validator = _load_validator()
    dockerfile = tmp_path / "Dockerfile.missing_user"
    dockerfile.write_text(
        "FROM python:3.12-slim AS builder\n"
        "USER appuser\n"
        "FROM python:3.12-slim AS runtime\n"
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
        f"FROM nginxinc/nginx-unprivileged:alpine-slim\nUSER {root_spec}\nEXPOSE 8080\n",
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
        "FROM nginxinc/nginx-unprivileged:alpine-slim\n"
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
