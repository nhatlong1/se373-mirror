"""Shared pytest fixtures for API testing and mock businesses."""

import os
import socket
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import dotenv
import httpx
import pytest
from fastapi.testclient import TestClient
from mock_apis.app import create_app
from mock_apis.store import Store

from api.deps import HEADER_WORKSPACE_ID
from core.middleware import HEADER_REQUEST_ID
from tools.api_client import BusinessApiClient

REPO_ROOT = Path(__file__).resolve().parents[2]

TEST_MOCK_ENV = {
    "QDRANT_URL": "http://127.0.0.1:6333",
    "QDRANT_API_KEY": "test-mock-qdrant-key",  # pragma: allowlist secret
    "FS_S3_ENDPOINT": "http://127.0.0.1:8333",
    "FS_S3_REGION": "us-east-1",
    "SEAWEEDFS_ACCESS_KEY": "test-mock-access-key",
    "SEAWEEDFS_SECRET_KEY": "test-mock-secret-key",  # pragma: allowlist secret
    "EMBEDDING_ENDPOINT": "http://127.0.0.1:9379/v1",
    "EMBEDDING_MODEL": "test-mock-embed-model",
    "MODEL_PROVIDER": "openai",
    "MODEL_ID": "test-mock-model",
    "OPENAI_API_KEY": "test-mock-openai-key",  # pragma: allowlist secret
    "OPENAI_BASE_URL": "http://127.0.0.1:11434/v1",
    "WORKSPACE_API_URLS": "",
}

# Apply default mock environment at test collection time so module-level SETTINGS initialization succeeds
for _key, _val in TEST_MOCK_ENV.items():
    if _key not in os.environ or not os.environ[_key]:
        os.environ[_key] = _val


@pytest.fixture(autouse=True)
def setup_test_env(monkeypatch):
    """Ensure pytest tests are isolated from the local .env file and have default test vars."""
    monkeypatch.setattr(dotenv, "load_dotenv", lambda *args, **kwargs: None)
    for key, val in TEST_MOCK_ENV.items():
        monkeypatch.setenv(key, val)
    # .env của máy có thể bật agent UC-02 thật (gọi Qdrant / LLM qua mạng); test chỉ dùng agent giả truyền vào
    for key in ("UC02_AGENT", "EVAL_UC02_AGENT"):
        monkeypatch.delenv(key, raising=False)


@pytest.fixture(autouse=True)
def isolate_checkpoints_dir(tmp_path, monkeypatch):
    """Ensure all tests use an isolated temporary checkpoint directory instead of real disk."""
    chk_dir = tmp_path / "checkpoints"
    chk_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("CHECKPOINT_DIR", str(chk_dir))
    try:
        yield chk_dir
    finally:
        from memory.checkpoint import close_all_checkpointers

        close_all_checkpointers()


@pytest.fixture(autouse=True)
def isolate_ticket_db(monkeypatch):
    """The agent records every customer message in the ticket DB: keep tests off data/tickets.db."""
    from tools.ticket_service import default_ticket_service

    monkeypatch.setenv("TICKETS_DB_PATH", ":memory:")
    default_ticket_service.cache_clear()
    yield
    default_ticket_service.cache_clear()


@pytest.fixture
def tenant_headers() -> dict[str, str]:
    """Provide standard tenant workspace headers."""
    return {HEADER_WORKSPACE_ID: "ws_default_test"}


@pytest.fixture
def request_id_headers() -> dict[str, str]:
    """Provide client request correlation headers."""
    return {HEADER_REQUEST_ID: "req_test_fixed_12345"}


def inprocess_api(workspace: str) -> tuple[BusinessApiClient, Store]:
    store = Store(workspace, ":memory:")
    http = TestClient(create_app(workspace, store))
    return BusinessApiClient(
        "http://testserver", http_client=http, sleep=lambda _: None
    ), store


@pytest.fixture()
def mock_api():
    return inprocess_api


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("", 0))
        return s.getsockname()[1]


@pytest.fixture()
def unused_url():
    """An address with no server listening: simulates a completely dead API."""
    return f"http://127.0.0.1:{_free_port()}"


def _serve(workspace: str, db: Path):
    port = _free_port()
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "mock_apis",
            workspace,
            "--port",
            str(port),
            "--db",
            str(db),
        ],
        cwd=REPO_ROOT,
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
    )
    url = f"http://127.0.0.1:{port}"
    deadline = time.time() + 30
    while time.time() < deadline:
        try:
            if httpx.get(f"{url}/meta", timeout=1).status_code == 200:
                return proc, SimpleNamespace(url=url, workspace=workspace)
        except httpx.HTTPError:
            time.sleep(0.2)
    proc.terminate()
    raise RuntimeError(f"Mock API {workspace} không khởi động được")


@pytest.fixture(scope="module")
def moc_mien(tmp_path_factory):
    proc, api = _serve("moc-mien-florist", tmp_path_factory.mktemp("mm") / "state.db")
    yield api
    proc.terminate()
    proc.wait()


@pytest.fixture(scope="module")
def gym(tmp_path_factory):
    proc, api = _serve("iron-viet-fitness", tmp_path_factory.mktemp("gym") / "state.db")
    yield api
    proc.terminate()
    proc.wait()
