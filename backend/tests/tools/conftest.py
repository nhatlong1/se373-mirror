"""Fixture dùng chung cho test tool.

moc_mien / gym: chạy API giả lập THẬT của 2 tiệm (mỗi API là một server uvicorn riêng, DB tạm).
Cần thư mục tiemhoa/ (mặc định nằm cạnh repo, đổi bằng biến TIEMHOA_DIR); không có thì bỏ qua test.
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

# Cho phép `import tools...` khi chạy pytest từ gốc repo hoặc từ backend/.
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

REPO_ROOT = Path(__file__).resolve().parents[3]
TIEMHOA = Path(os.getenv("TIEMHOA_DIR", REPO_ROOT.parent / "tiemhoa"))
MOC_MIEN_API = TIEMHOA / "moc-mien-florist" / "api"
GYM_API = TIEMHOA / "gym_center" / "api"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _start_api(api_dir: Path, env: dict, db: Path):
    if not api_dir.exists():
        pytest.skip(f"Không tìm thấy API giả lập {api_dir} (đặt biến TIEMHOA_DIR)")
    port = _free_port()
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "app.main:app",
            "--port",
            str(port),
            "--log-level",
            "warning",
        ],
        cwd=api_dir,
        env={**os.environ, "PYTHONIOENCODING": "utf-8", **env},
    )
    url = f"http://127.0.0.1:{port}"
    deadline = time.time() + 30
    while time.time() < deadline:
        try:
            if httpx.get(f"{url}/health", timeout=1).status_code == 200:
                return proc, SimpleNamespace(url=url, db=db)
        except httpx.HTTPError:
            time.sleep(0.2)
    proc.terminate()
    raise RuntimeError(f"API ở {api_dir} không khởi động được")


@pytest.fixture()
def unused_url():
    """Địa chỉ không có server nào nghe: giả lập API sập hẳn."""
    return f"http://127.0.0.1:{_free_port()}"


@pytest.fixture(scope="module")
def moc_mien(tmp_path_factory):
    db = tmp_path_factory.mktemp("mocmien") / "moc_mien.db"
    env = {"DB_PATH": str(db), "MOCK_NOW": "2026-10-16T08:00:00+07:00", "API_KEY": ""}
    if not MOC_MIEN_API.exists():
        pytest.skip(f"Không tìm thấy API giả lập {MOC_MIEN_API} (đặt biến TIEMHOA_DIR)")
    subprocess.run(
        [sys.executable, "scripts/init_db.py", "--db", str(db)],
        cwd=MOC_MIEN_API,
        env={**os.environ, "PYTHONIOENCODING": "utf-8", **env},
        check=True,
        capture_output=True,
    )
    proc, api = _start_api(MOC_MIEN_API, env, db)
    yield api
    proc.terminate()
    proc.wait()


@pytest.fixture(scope="module")
def gym(tmp_path_factory):
    db = tmp_path_factory.mktemp("gym") / "gym.db"
    proc, api = _start_api(
        GYM_API, {"GYM_DB_PATH": str(db), "GYM_MOCK_NOW": "2026-10-20T08:00:00"}, db
    )
    yield api
    proc.terminate()
    proc.wait()
