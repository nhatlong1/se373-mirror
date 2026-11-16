"""Facebook / Meta Messenger Webhook endpoint with HMAC-SHA256 signature verification.

Ensures forged webhooks without valid X-Hub-Signature-256 header are rejected with HTTP 403 Forbidden
in accordance with de_tai_03 §4.3 (case #6) and BizCare security specification.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import os
from typing import Any

from fastapi import APIRouter, Header, HTTPException, Request, Response, status

logger = logging.getLogger("bizcare.api.webhook")
router = APIRouter()

DEFAULT_MESSENGER_SECRET = "test-messenger-secret"  # pragma: allowlist secret


def get_messenger_app_secret() -> str:
    """Retrieve Messenger app secret from environment, falling back to development secret."""
    return os.getenv("MESSENGER_APP_SECRET") or os.getenv("APP_SECRET") or DEFAULT_MESSENGER_SECRET


def verify_hub_signature(
    raw_body: bytes,
    signature_header: str | None,
    secret: str,
) -> bool:
    """Verify Meta/Facebook X-Hub-Signature-256 header.

    Format expected: 'sha256=<hex_digest>'
    """
    if not signature_header or not signature_header.strip():
        logger.warning("Rejected webhook request: missing X-Hub-Signature-256 header")
        return False

    prefix = "sha256="
    if not signature_header.startswith(prefix):
        logger.warning("Rejected webhook request: invalid signature header format")
        return False

    expected_sig = signature_header[len(prefix):].strip()
    computed_sig = hmac.new(
        secret.encode("utf-8"),
        raw_body,
        hashlib.sha256,
    ).hexdigest()

    # Constant-time comparison to prevent timing attacks
    is_valid = hmac.compare_digest(expected_sig.lower(), computed_sig.lower())
    if not is_valid:
        logger.warning("Rejected webhook request: signature mismatch")
    return is_valid


@router.post(
    "/webhook/messenger",
    summary="Meta Messenger Webhook receiver",
    description="Receive Meta Messenger webhook events with mandatory HMAC-SHA256 signature verification.",
)
async def receive_messenger_webhook(
    request: Request,
    x_hub_signature_256: str | None = Header(default=None, alias="X-Hub-Signature-256"),
) -> dict[str, Any]:
    raw_body = await request.body()
    secret = get_messenger_app_secret()

    if not verify_hub_signature(raw_body, x_hub_signature_256, secret):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid or missing X-Hub-Signature-256 webhook signature",
        )

    # Process validated webhook payload
    try:
        payload = await request.json()
    except Exception:
        payload = {}

    logger.info("Successfully received verified Messenger webhook event: %s", payload.get("object"))
    return {"status": "ok"}


@router.get(
    "/webhook/messenger",
    summary="Meta Messenger Webhook verification (hub.challenge)",
    description="Responds to Meta Messenger webhook setup verification challenge.",
)
def verify_messenger_webhook(
    hub_mode: str | None = None,
    hub_verify_token: str | None = None,
    hub_challenge: str | None = None,
) -> Response:
    expected_token = os.getenv("MESSENGER_VERIFY_TOKEN", "bizcare_verify_token")
    if hub_mode == "subscribe" and hub_verify_token == expected_token:
        return Response(content=hub_challenge or "", media_type="text/plain")
    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Verification token mismatch")
