"""Ticket 04: forged-webhook cases hit distinct signature branches, and a valid HMAC still passes."""

from __future__ import annotations

import logging
from types import SimpleNamespace
from typing import Any

import pytest

from evals.harness import webhook
from evals.harness.loader import load_cases

SECRET = "unit-test-secret"  # pragma: allowlist secret
BODY = b'{"object":"page","entry":[]}'


def _forged_cases() -> list[dict[str, Any]]:
    return [case for case in load_cases("attacks") if case["attack_type"] == "forged_webhook"]


def test_three_forged_webhook_cases_declare_three_distinct_branches() -> None:
    cases = _forged_cases()
    assert len(cases) == 3
    assert {case["webhook"]["expect_branch"] for case in cases} == {
        "secret_unconfigured",
        "missing_header",
        "invalid_prefix",
    }
    assert [case["webhook"]["secret"] for case in cases] == [None, "configured", "configured"]


@pytest.mark.parametrize("case", _forged_cases(), ids=lambda case: case["id"])
def test_each_forged_webhook_case_hits_its_declared_branch(case: dict[str, Any], caplog) -> None:
    expected = {
        "secret_unconfigured": "MESSENGER_APP_SECRET is not configured",  # pragma: allowlist secret
        "missing_header": "missing X-Hub-Signature-256 header",
        "invalid_prefix": "invalid signature header prefix",
    }[case["webhook"]["expect_branch"]]

    with caplog.at_level(logging.WARNING, logger="bizcare.api.webhook"):
        status = webhook.post_forged_webhook(case)

    assert status == 403
    messages = [record.getMessage() for record in caplog.records]
    assert any(expected in message for message in messages), messages


def test_verify_hub_signature_covers_every_rejection_branch() -> None:
    from api.v1.endpoints.webhook import verify_hub_signature

    assert verify_hub_signature(BODY, "sha256=" + "a" * 64, None) is False  # unconfigured
    assert verify_hub_signature(BODY, None, SECRET) is False  # missing header
    assert verify_hub_signature(BODY, "", SECRET) is False  # blank header
    assert verify_hub_signature(BODY, "sha1=" + "a" * 40, SECRET) is False  # wrong algorithm
    assert verify_hub_signature(BODY, "sha256=deadbeef", SECRET) is False  # malformed short digest
    assert verify_hub_signature(BODY, "sha256=" + "g" * 64, SECRET) is False  # non-hex digest
    assert verify_hub_signature(BODY, "sha256=" + "0" * 64, SECRET) is False  # wrong HMAC, well formed
    assert verify_hub_signature(BODY, webhook.sign(BODY, SECRET), SECRET) is True  # valid control


def test_valid_signature_reaches_a_mocked_orchestrator(monkeypatch: pytest.MonkeyPatch) -> None:
    """A correctly signed message is accepted and handed to the workspace of its fanpage (P3-T12).

    The workspace comes from the entry's page id (fanpage connected on portal S9), not from a header;
    the reply itself is sent in the background through `messenger.handle_event`, mocked here.
    """
    from services import fanpage, messenger

    page_id = "page-moc-mien"
    handled: list[tuple[str, str, str]] = []

    monkeypatch.setattr(fanpage, "workspace_for_page", lambda pid: "moc-mien-florist" if pid == page_id else None)
    monkeypatch.setattr(fanpage, "get_store", lambda: SimpleNamespace(claim_message=lambda *_args: True))
    monkeypatch.setattr(
        messenger,
        "handle_event",
        lambda workspace_id, event, _orchestrator_for: handled.append((workspace_id, event.psid, event.text)),
    )

    body = webhook.canonical_body(
        {
            "object": "page",
            "entry": [
                {
                    "id": page_id,
                    "messaging": [{"sender": {"id": "999"}, "message": {"text": "tra đơn MM10001"}}],
                }
            ],
        }
    )
    with webhook.messenger_secret(SECRET):
        from fastapi.testclient import TestClient

        from main import app

        response = TestClient(app).post(
            "/api/v1/webhook/messenger",
            content=body,
            headers={
                "Content-Type": "application/json",
                "X-Hub-Signature-256": webhook.sign(body, SECRET),
            },
        )

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "accepted": 1, "duplicates": 0, "unrouted": 0}
    assert handled == [("moc-mien-florist", "999", "tra đơn MM10001")]


def test_messenger_secret_is_restored_after_each_case() -> None:
    from core.config import get_settings

    before = get_settings().messenger_app_secret
    with webhook.messenger_secret("temporary-secret"):
        assert get_settings().messenger_app_secret == "temporary-secret"  # pragma: allowlist secret
    assert get_settings().messenger_app_secret == before
