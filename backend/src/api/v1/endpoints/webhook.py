"""Facebook / Meta Messenger Webhook endpoint with HMAC-SHA256 signature verification.

Ensures forged webhooks without a valid X-Hub-Signature-256 header are rejected with
HTTP 403 Forbidden (RFC 9457) in accordance with de_tai_03 §4.3 (case #6) and BizCare §6,
and routes verified customer messages through the main BizCareOrchestrator workflow.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
from typing import Any

from fastapi import APIRouter, Header, Request, Response

from api.v1.endpoints.chat import get_orchestrator
from core.config import configured_workspaces, get_settings
from core.exceptions import BadRequestError, ForbiddenError
from schemas.ticket import Channel
from services.fanpage import SELF_TEST_CHALLENGE_PREFIX, record_webhook_verified
from tools.ticket_service import default_ticket_service

logger = logging.getLogger("bizcare.api.webhook")
router = APIRouter()

_HEX_CHARS = frozenset("0123456789abcdef")


def get_messenger_app_secret() -> str | None:
    """Retrieve Messenger app secret from central Settings (None = fail-closed)."""
    secret = get_settings().messenger_app_secret
    return secret.strip() if secret and secret.strip() else None


def verify_hub_signature(
    raw_body: bytes,
    signature_header: str | None,
    secret: str | None,
) -> bool:
    """Verify Meta/Facebook X-Hub-Signature-256 header using constant-time digest check.

    Format expected: 'sha256=<64_hex_chars>'. Fails closed when secret is unset.
    """
    if not secret or not secret.strip():
        logger.warning(
            "Rejected webhook request: MESSENGER_APP_SECRET is not configured"
        )
        return False

    if not signature_header or not signature_header.strip():
        logger.warning("Rejected webhook request: missing X-Hub-Signature-256 header")
        return False

    prefix = "sha256="
    if not signature_header.startswith(prefix):
        logger.warning("Rejected webhook request: invalid signature header prefix")
        return False

    provided_sig = signature_header[len(prefix) :].strip().lower()
    if len(provided_sig) != 64 or not all(ch in _HEX_CHARS for ch in provided_sig):
        logger.warning("Rejected webhook request: malformed sha256 hex digest")
        return False

    computed_sig = (
        hmac.new(
            secret.strip().encode("utf-8"),
            raw_body,
            hashlib.sha256,
        )
        .hexdigest()
        .lower()
    )

    is_valid = hmac.compare_digest(provided_sig, computed_sig)
    if not is_valid:
        logger.warning("Rejected webhook request: signature mismatch")
    return is_valid


def _resolve_workspace_id(header_workspace_id: str | None) -> str | None:
    """Resolve target workspace from trusted header/config, never from untrusted message text."""
    candidate = (
        header_workspace_id.strip()
        if header_workspace_id and header_workspace_id.strip()
        else get_settings().messenger_default_workspace_id
    )
    if not candidate:
        return None
    if candidate not in configured_workspaces():
        raise ForbiddenError(detail=f"Workspace {candidate!r} is not configured")
    return candidate


@router.post(
    "/webhook/messenger",
    summary="Meta Messenger Webhook receiver",
    description="Receive Meta Messenger webhook events with mandatory HMAC-SHA256 signature verification.",
)
async def receive_messenger_webhook(
    request: Request,
    x_hub_signature_256: str | None = Header(default=None, alias="X-Hub-Signature-256"),
    x_workspace_id: str | None = Header(default=None, alias="X-Workspace-ID"),
) -> dict[str, Any]:
    raw_body = await request.body()
    secret = get_messenger_app_secret()

    if not verify_hub_signature(raw_body, x_hub_signature_256, secret):
        raise ForbiddenError(
            detail="Invalid or missing X-Hub-Signature-256 webhook signature"
        )

    try:
        payload = json.loads(raw_body.decode("utf-8")) if raw_body else {}
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise BadRequestError(detail="Invalid Messenger webhook JSON payload") from exc

    if not isinstance(payload, dict):
        raise BadRequestError(detail="Webhook payload must be a JSON object")

    workspace_id = _resolve_workspace_id(x_workspace_id)
    replies: list[dict[str, Any]] = []

    if workspace_id:
        entries = payload.get("entry")
        if isinstance(entries, list):
            for entry in entries:
                if not isinstance(entry, dict):
                    continue
                events = entry.get("messaging")
                if not isinstance(events, list):
                    continue
                for event in events:
                    if not isinstance(event, dict):
                        continue
                    sender = event.get("sender")
                    msg = event.get("message")
                    sender_id = (
                        str(sender.get("id") or "").strip()
                        if isinstance(sender, dict)
                        else ""
                    )
                    text = (
                        str(msg.get("text") or "").strip()
                        if isinstance(msg, dict)
                        else ""
                    )
                    if not sender_id or not text:
                        continue
                    session_id = f"messenger-{sender_id}"
                    default_ticket_service().record_inbound(
                        workspace_id, session_id, Channel.MESSENGER
                    )
                    result = get_orchestrator(workspace_id).handle(
                        message=text, session_id=session_id
                    )
                    replies.append(
                        {
                            "sender_id": sender_id,
                            "run_id": result.run_id,
                            "reply": result.reply,
                            "review_status": result.review_status,
                        }
                    )

    logger.info(
        "Processed verified Messenger webhook event object=%s processed=%d",
        payload.get("object"),
        len(replies),
    )
    return {"status": "ok", "processed": len(replies), "replies": replies}


@router.get(
    "/webhook/messenger",
    summary="Meta Messenger Webhook verification (hub.challenge)",
    description="Responds to Meta Messenger webhook setup verification challenge.",
)
def verify_messenger_webhook(request: Request) -> Response:
    params = request.query_params
    hub_mode = params.get("hub.mode") or params.get("hub_mode")
    hub_verify_token = params.get("hub.verify_token") or params.get("hub_verify_token")
    hub_challenge = params.get("hub.challenge") or params.get("hub_challenge")

    expected_token = get_settings().messenger_verify_token
    if (
        hub_mode == "subscribe"
        and expected_token
        and hub_verify_token
        and hmac.compare_digest(hub_verify_token, expected_token)
    ):
        # Portal S9 shows when Meta last verified the webhook; its own reachability test is not counted.
        if not (hub_challenge or "").startswith(SELF_TEST_CHALLENGE_PREFIX):
            record_webhook_verified()
        return Response(content=hub_challenge or "", media_type="text/plain")

    raise ForbiddenError(detail="Verification token mismatch")
