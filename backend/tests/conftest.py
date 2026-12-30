"""Shared pytest fixtures for API testing and mock businesses."""

import io
import os
import socket
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import dotenv
import httpx
import pytest
from botocore.exceptions import ClientError
from fastapi.testclient import TestClient

from api.deps import HEADER_WORKSPACE_ID
from core.middleware import HEADER_REQUEST_ID
from mock_apis.app import create_app
from mock_apis.store import Store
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

# Apply default mock environment at test collection time so the settings cache initializes cleanly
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
def reset_rate_limiter():
    """Start every test with a clean rate-limit window so suites using TestClient stay isolated."""
    from main import app

    limiter = getattr(app.state, "rate_limiter", None)
    if limiter is not None:
        limiter.reset()
    yield
    if limiter is not None:
        limiter.reset()


@pytest.fixture(autouse=True)
def reset_langfuse_telemetry_status():
    """Start every test with clean Langfuse telemetry counters and warning cooldown state."""
    from observability.langfuse_client import reset_langfuse_status

    reset_langfuse_status()
    yield
    reset_langfuse_status()


@pytest.fixture(autouse=True)
def reset_widget_security_caches():
    """Start every test with empty widget security config and signing key caches."""
    from services.widget_security import clear_widget_security_caches

    clear_widget_security_caches()
    yield
    clear_widget_security_caches()


@pytest.fixture(autouse=True)
def bypass_staff_auth(request):
    """Keep older endpoint tests focused on tickets, not login.

    A module that sets ``REAL_STAFF_AUTH = True`` opts out and exercises the real
    ``require_staff`` dependency (see tests/test_staff_rbac.py).
    """
    if getattr(request.module, "REAL_STAFF_AUTH", False):
        yield
        return

    from api.deps import require_staff
    from main import app
    from schemas.auth import User, UserRole

    fake_staff = User(
        user_id="usr_test_staff",
        username="test_staff",
        email="staff@test.local",
        role=UserRole.STAFF,
        full_name="Test Staff",
        created_at="2026-01-01T00:00:00+00:00",
    )
    app.dependency_overrides[require_staff] = lambda: fake_staff
    try:
        yield
    finally:
        app.dependency_overrides.pop(require_staff, None)


@pytest.fixture(autouse=True)
def isolate_checkpoints_dir(tmp_path, monkeypatch):
    """Ensure all tests use an isolated temporary checkpoint directory instead of real disk."""
    chk_dir = tmp_path / "checkpoints"
    chk_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("CHECKPOINT_DIR", str(chk_dir))
    # Keep test traces out of the tracked traces/ directory.
    monkeypatch.setenv("LOCAL_TRACE_DIR", str(tmp_path / "traces"))
    try:
        yield chk_dir
    finally:
        from memory.checkpoint import close_all_checkpointers
        from observability.trace_index import close_cached_connections
        from observability.trace_writer import flush_trace_writer, reset_trace_writer_stats

        flush_trace_writer(timeout=5.0)
        reset_trace_writer_stats()
        close_cached_connections()
        close_all_checkpointers()


class FakeS3Client:
    """In-memory recording S3 fake supporting prefix listing, conditional writes, and byte reads."""

    def __init__(self) -> None:
        self.buckets: dict[str, dict[str, bytes]] = {}

    def head_bucket(self, Bucket: str) -> dict[str, Any]:
        if Bucket not in self.buckets:
            err_response = {"Error": {"Code": "404", "Message": "Not Found"}}
            raise ClientError(err_response, "HeadBucket")
        return {}

    def create_bucket(self, Bucket: str, **kwargs: Any) -> dict[str, Any]:
        if Bucket not in self.buckets:
            self.buckets[Bucket] = {}
        return {}

    def list_buckets(self) -> dict[str, Any]:
        return {"Buckets": [{"Name": b} for b in sorted(self.buckets.keys())]}

    def put_object(
        self,
        Bucket: str,
        Key: str,
        Body: bytes | str,
        IfNoneMatch: str | None = None,
        ContentType: str | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        if Bucket not in self.buckets:
            self.buckets[Bucket] = {}

        if IfNoneMatch == "*" and Key in self.buckets[Bucket]:
            err_response = {
                "Error": {
                    "Code": "PreconditionFailed",
                    "Message": "At least one precondition did not hold.",
                }
            }
            raise ClientError(err_response, "PutObject")

        raw_bytes = Body.encode("utf-8") if isinstance(Body, str) else Body
        self.buckets[Bucket][Key] = raw_bytes
        return {"ETag": '"fake-etag"'}

    def get_object(self, Bucket: str, Key: str, **kwargs: Any) -> dict[str, Any]:
        if Bucket not in self.buckets or Key not in self.buckets[Bucket]:
            err_response = {
                "Error": {
                    "Code": "NoSuchKey",
                    "Message": "The specified key does not exist.",
                }
            }
            raise ClientError(err_response, "GetObject")
        return {"Body": io.BytesIO(self.buckets[Bucket][Key])}

    def delete_object(self, Bucket: str, Key: str, **kwargs: Any) -> dict[str, Any]:
        if Bucket in self.buckets and Key in self.buckets[Bucket]:
            del self.buckets[Bucket][Key]
        return {}

    def list_objects_v2(
        self,
        Bucket: str,
        Prefix: str = "",
        Delimiter: str = "",
        ContinuationToken: str | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        if Bucket not in self.buckets:
            return {"KeyCount": 0, "Contents": [], "CommonPrefixes": []}

        keys = [k for k in self.buckets[Bucket] if k.startswith(Prefix)]
        if not Delimiter:
            contents = [{"Key": k} for k in sorted(keys)]
            return {
                "KeyCount": len(contents),
                "Contents": contents,
                "IsTruncated": False,
            }

        prefixes: set[str] = set()
        matched_keys: list[dict[str, str]] = []
        for k in sorted(keys):
            sub = k[len(Prefix) :]
            if Delimiter in sub:
                first_part = sub.split(Delimiter)[0] + Delimiter
                prefixes.add(Prefix + first_part)
            else:
                matched_keys.append({"Key": k})

        common_prefixes = [{"Prefix": p} for p in sorted(prefixes)]
        return {
            "KeyCount": len(matched_keys) + len(common_prefixes),
            "Contents": matched_keys,
            "CommonPrefixes": common_prefixes,
            "IsTruncated": False,
        }


@pytest.fixture
def fake_s3() -> FakeS3Client:
    """Provide a fresh in-memory FakeS3Client test double."""
    return FakeS3Client()


@pytest.fixture(autouse=True)
def isolate_ticket_db(monkeypatch):
    """The agent records every customer message in the ticket DB: keep tests off data/tickets.db."""
    from tools.ticket_service import default_ticket_service

    monkeypatch.setenv("TICKETS_DB_PATH", ":memory:")
    default_ticket_service.cache_clear()
    yield
    default_ticket_service.cache_clear()


@pytest.fixture(autouse=True)
def isolate_channels_db(tmp_path, monkeypatch):
    """Fanpage connections (portal S9) and the webhook-verified mark: keep tests off data/channels.db."""
    monkeypatch.setenv("CHANNELS_DB_PATH", str(tmp_path / "channels.db"))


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
    return BusinessApiClient("http://testserver", http_client=http, sleep=lambda _: None), store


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
    try:
        with pytest.MonkeyPatch.context() as mp:
            mp.setenv("ALLOW_PRIVATE_BUSINESS_API_URLS", "true")
            yield api
    finally:
        proc.terminate()
        proc.wait()


@pytest.fixture(scope="module")
def gym(tmp_path_factory):
    proc, api = _serve("iron-viet-fitness", tmp_path_factory.mktemp("gym") / "state.db")
    try:
        with pytest.MonkeyPatch.context() as mp:
            mp.setenv("ALLOW_PRIVATE_BUSINESS_API_URLS", "true")
            yield api
    finally:
        proc.terminate()
        proc.wait()
