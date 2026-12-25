"""Tests for container security hardening and env parity checks in backend/scripts/validate_backend_compose.py."""

from __future__ import annotations

import copy
import importlib.util
from pathlib import Path
from types import ModuleType

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
VALIDATOR_PATH = REPO_ROOT / "backend" / "scripts" / "validate_backend_compose.py"
ALL_SERVICES = (
    "qdrant",
    "fs-master",
    "fs-admin",
    "fs-volume",
    "fs-filer",
    "fs-s3",
    "valkey",
)


def _load_validator() -> ModuleType:
    spec = importlib.util.spec_from_file_location("validate_backend_compose", VALIDATOR_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_hardened_backend_compose_and_env_example_pass() -> None:
    validator = _load_validator()
    compose_text = validator.COMPOSE_FILE.read_text(encoding="utf-8")
    compose_data = validator.load_yaml(validator.COMPOSE_FILE)

    errors: list[str] = []
    validator.validate_raw_compose(compose_data, errors)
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
def test_missing_security_opt_fails_validation(service_name: str) -> None:
    validator = _load_validator()
    compose_data = copy.deepcopy(validator.load_yaml(validator.COMPOSE_FILE))
    compose_data["services"][service_name].pop("security_opt", None)

    errors: list[str] = []
    validator.validate_raw_compose(compose_data, errors)
    assert any(service_name in err and "no-new-privileges:true" in err for err in errors)


@pytest.mark.parametrize("service_name", ALL_SERVICES)
def test_missing_healthcheck_fails_validation(service_name: str) -> None:
    validator = _load_validator()
    compose_data = copy.deepcopy(validator.load_yaml(validator.COMPOSE_FILE))
    compose_data["services"][service_name].pop("healthcheck", None)

    errors: list[str] = []
    validator.validate_raw_compose(compose_data, errors)
    assert any(service_name in err and "healthcheck" in err for err in errors)


@pytest.mark.parametrize("service_name", ALL_SERVICES)
def test_missing_logging_fails_validation(service_name: str) -> None:
    validator = _load_validator()
    compose_data = copy.deepcopy(validator.load_yaml(validator.COMPOSE_FILE))
    compose_data["services"][service_name].pop("logging", None)

    errors: list[str] = []
    validator.validate_raw_compose(compose_data, errors)
    assert any(service_name in err and "logging" in err for err in errors)


@pytest.mark.parametrize("service_name", ALL_SERVICES)
def test_missing_stop_grace_period_fails_validation(service_name: str) -> None:
    validator = _load_validator()
    compose_data = copy.deepcopy(validator.load_yaml(validator.COMPOSE_FILE))
    compose_data["services"][service_name].pop("stop_grace_period", None)

    errors: list[str] = []
    validator.validate_raw_compose(compose_data, errors)
    assert any(service_name in err and "stop_grace_period" in err for err in errors)


@pytest.mark.parametrize("service_name", ALL_SERVICES)
def test_missing_image_digest_fails_validation(service_name: str) -> None:
    validator = _load_validator()
    compose_data = copy.deepcopy(validator.load_yaml(validator.COMPOSE_FILE))
    current_image: str = compose_data["services"][service_name]["image"]
    compose_data["services"][service_name]["image"] = current_image.split("@sha256:", 1)[0]

    errors: list[str] = []
    validator.validate_raw_compose(compose_data, errors)
    assert any(service_name in err and "@sha256:" in err for err in errors)


def test_floating_valkey_minor_tag_fails_validation() -> None:
    validator = _load_validator()
    compose_data = copy.deepcopy(validator.load_yaml(validator.COMPOSE_FILE))
    digest = compose_data["services"]["valkey"]["image"].split("@sha256:", 1)[1]
    compose_data["services"]["valkey"]["image"] = f"valkey/valkey:8.1-alpine@sha256:{digest}"

    errors: list[str] = []
    validator.validate_raw_compose(compose_data, errors)
    assert any("valkey" in err and "patch version tag" in err for err in errors)


def test_missing_fs_master_port_in_env_example_fails_validation(tmp_path: Path) -> None:
    validator = _load_validator()
    compose_text = validator.COMPOSE_FILE.read_text(encoding="utf-8")
    env_lines = [
        line
        for line in validator.ENV_EXAMPLE_FILE.read_text(encoding="utf-8").splitlines()
        if "FS_MASTER_PORT" not in line
    ]
    env_copy = tmp_path / "deployment.env.example"
    env_copy.write_text("\n".join(env_lines) + "\n", encoding="utf-8")

    errors: list[str] = []
    validator.validate_env_example(env_copy, compose_text, errors)
    assert any("FS_MASTER_PORT" in err for err in errors)


def test_disallowed_portainer_directives_fail_validation() -> None:
    validator = _load_validator()
    compose_data = copy.deepcopy(validator.load_yaml(validator.COMPOSE_FILE))
    compose_data["services"]["qdrant"]["build"] = "."
    compose_data["services"]["valkey"]["env_file"] = [".env"]
    compose_data["services"]["fs-master"]["volumes"] = ["./local-data:/data"]

    errors: list[str] = []
    validator.validate_raw_compose(compose_data, errors)
    assert any("qdrant" in err and "build:" in err for err in errors)
    assert any("valkey" in err and "env_file:" in err for err in errors)
    assert any("fs-master" in err and "named volume" in err for err in errors)
