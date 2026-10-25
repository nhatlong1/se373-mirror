"""Fixture dùng chung: API giả lập của 2 doanh nghiệp mẫu (mock_apis/).

mock_api("moc-mien-florist")  chạy API trong cùng tiến trình (TestClient, SQLite trong bộ nhớ):
                              nhanh, cho test đơn vị. Trả về (client của platform, Store của mock).
moc_mien / gym                chạy API THẬT như một service riêng (python -m mock_apis), cho test
                              tích hợp.
"""

import os
import socket
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[2]
# Cho phép `import tools`, `import business_api` (backend/src) và `import mock_apis` (gốc repo)
# khi chạy pytest từ gốc repo hoặc từ backend/.
sys.path.insert(0, str(REPO_ROOT / "backend" / "src"))
sys.path.insert(0, str(REPO_ROOT))

from tools.api_client import BusinessApiClient  # noqa: E402

from mock_apis.app import create_app  # noqa: E402
from mock_apis.store import Store  # noqa: E402


def inprocess_api(workspace: str) -> tuple[BusinessApiClient, Store]:
    store = Store(workspace, ":memory:")
    http = TestClient(create_app(workspace, store))
    return BusinessApiClient("http://testserver", http_client=http, sleep=lambda _: None), store


@pytest.fixture()
def mock_api():
    return inprocess_api


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture()
def unused_url():
    """Địa chỉ không có server nào nghe: giả lập API sập hẳn."""
    return f"http://127.0.0.1:{_free_port()}"


def _serve(workspace: str, db: Path):
    port = _free_port()
    proc = subprocess.Popen(
        [sys.executable, "-m", "mock_apis", workspace, "--port", str(port), "--db", str(db)],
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
