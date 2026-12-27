"""Facebook / Meta Messenger Webhook endpoint with HMAC-SHA256 signature verification.

Ensures forged webhooks without a valid X-Hub-Signature-256 header are rejected with
HTTP 403 Forbidden (RFC 9457) in accordance with de_tai_03 §4.3 (case #6) and BizCare §6,
and routes verified customer messages through the main BizCareOrchestrator workflow.

P3-T12: the workspace comes from the page id of each entry (the fanpage connected on portal S9), never from a
header or the message text. Meta gets 200 right after the signature check; each message is then answered in
the background through services/messenger.py (Send API, 24-hour window).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
from collections import Counter
from typing import Annotated, Any

from fastapi import APIRouter, BackgroundTasks, Header, Request, Response
from starlette.concurrency import run_in_threadpool

from api.v1.endpoints.chat import get_orchestrator
from core.config import get_settings
from core.exceptions import BadRequestError, ForbiddenError
from core.logging import bind_workspace_context
from services import messenger
from services.fanpage import SELF_TEST_CHALLENGE_PREFIX, record_webhook_verified
from services.messenger_queue import get_messenger_queue

logger = logging.getLogger(__name__)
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
        logger.warning("Rejected webhook request: MESSENGER_APP_SECRET is not configured")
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


@router.post(
    "/webhook/messenger",
    summary="Meta Messenger Webhook receiver",
    description="Receive Meta Messenger webhook events with mandatory HMAC-SHA256 signature verification.",
)
async def receive_messenger_webhook(
    request: Request,
    background_tasks: BackgroundTasks,
    x_hub_signature_256: Annotated[str | None, Header(alias="X-Hub-Signature-256")] = None,
) -> dict[str, Any]:
    raw_body = await request.body()
    secret = get_messenger_app_secret()

    if not verify_hub_signature(raw_body, x_hub_signature_256, secret):
        raise ForbiddenError(detail="Invalid or missing X-Hub-Signature-256 webhook signature")

    try:
        payload = json.loads(raw_body.decode("utf-8")) if raw_body else {}
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise BadRequestError(detail="Invalid Messenger webhook JSON payload") from exc

    if not isinstance(payload, dict):
        raise BadRequestError(detail="Webhook payload must be a JSON object")

    batch = await run_in_threadpool(messenger.intake, payload)
    tenant_counts = dict(Counter(workspace_id for workspace_id, _ in batch.accepted))
    single_workspace_id = next(iter(tenant_counts)) if len(tenant_counts) == 1 else None

    if batch.accepted:
        queue = get_messenger_queue()
        if queue.is_running:
            if single_workspace_id is not None:
                with bind_workspace_context(single_workspace_id, request=request):
                    await run_in_threadpool(
                        queue.enqueue_webhook_batch,
                        batch.accepted,
                        orchestrator_for=get_orchestrator,
                    )
            else:
                for workspace_id, event in batch.accepted:
                    with bind_workspace_context(workspace_id):
                        logger.info(
                            "Queueing Messenger webhook event page_id=%s kind=%s",
                            event.page_id,
                            event.kind.value,
                        )
                await run_in_threadpool(
                    queue.enqueue_webhook_batch,
                    batch.accepted,
                    orchestrator_for=get_orchestrator,
                )
        else:
            for workspace_id, event in batch.accepted:
                event_request = request if single_workspace_id is not None else None
                with bind_workspace_context(workspace_id, request=event_request):
                    if single_workspace_id is None:
                        logger.info(
                            "Scheduling Messenger webhook background task page_id=%s kind=%s",
                            event.page_id,
                            event.kind.value,
                        )
                    # Fallback when lifespan has not started the async queue (e.g. TestClient without context manager).
                    background_tasks.add_task(
                        messenger.handle_event,
                        workspace_id,
                        event,
                        get_orchestrator,
                        suppress_errors=True,
                    )

    if single_workspace_id is not None:
        with bind_workspace_context(single_workspace_id, request=request):
            logger.info(
                "Verified Messenger webhook object=%s accepted=%d duplicates=%d unrouted=%d tenants=%d",
                payload.get("object"),
                len(batch.accepted),
                batch.duplicates,
                batch.unrouted,
                len(tenant_counts),
                extra={"tenant_counts": tenant_counts},
            )
    else:
        logger.info(
            "Verified Messenger webhook object=%s accepted=%d duplicates=%d unrouted=%d tenants=%d",
            payload.get("object"),
            len(batch.accepted),
            batch.duplicates,
            batch.unrouted,
            len(tenant_counts),
            extra={"tenant_counts": tenant_counts},
        )
    return {
        "status": "ok",
        "accepted": len(batch.accepted),
        "duplicates": batch.duplicates,
        "unrouted": batch.unrouted,
    }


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
