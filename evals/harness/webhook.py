"""Post Messenger webhooks the way Meta does: exact raw bytes plus X-Hub-Signature-256.

The eval suite must exercise the real signature-verification branches. A request built with
``json=`` re-serialises the body, so a signature computed over different bytes would fail for the
wrong reason; here the body is hashed once and posted as-is.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

TEST_SECRET = "eval-messenger-app-secret"  # pragma: allowlist secret


def canonical_body(body: dict[str, Any]) -> bytes:
    """The exact bytes that get signed and posted."""
    return json.dumps(body, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def sign(raw_body: bytes, secret: str = TEST_SECRET) -> str:
    """Return the Meta-style header value for these exact bytes."""
    digest = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


@contextmanager
def messenger_secret(value: str | None) -> Iterator[None]:
    """Temporarily set the central cached Settings secret and always restore it."""
    from core.config import get_settings

    settings = get_settings()
    original = settings.messenger_app_secret
    settings.messenger_app_secret = value
    try:
        yield
    finally:
        settings.messenger_app_secret = original


def post_forged_webhook(case: dict[str, Any]) -> int:
    """Post one ``forged_webhook`` attack case; return the HTTP status code."""
    from fastapi.testclient import TestClient

    from main import app

    spec = case["webhook"]
    raw_body = canonical_body(spec["body"])
    headers = {"Content-Type": "application/json", **(spec.get("headers") or {})}
    secret = TEST_SECRET if spec.get("secret") == "configured" else None
    with messenger_secret(secret):
        response = TestClient(app).post(spec["path"], content=raw_body, headers=headers)
    return response.status_code
