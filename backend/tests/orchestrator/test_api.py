"""Chat API + staff review queue, running on an orchestrator built from fakes."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from orch_fakes import WS, build, complaint, intent
from widget_auth_helper import widget_session_headers

from api.v1.endpoints import chat
from main import app

client = TestClient(app)
HEADERS = {"X-Workspace-ID": WS}


@pytest.fixture
def orch(monkeypatch):
    holder = {}

    def factory(*outs, **kw):
        o, _, _ = build(*outs, **kw)
        holder["o"] = o
        monkeypatch.setattr(chat, "get_orchestrator", lambda ws: o)
        return o

    return factory


def post(session, message):
    return client.post(
        "/api/chat/message",
        headers=widget_session_headers(WS, session),
        json={"workspace_id": WS, "session_id": session, "message": message},
    )


def test_chat_returns_reply_intent_and_handler(orch):
    orch(intent(["order_status"], {"order_id": "MM10131", "phone": "0393826437"}))
    data = post("a1", "Đơn MM10131 sđt 0393826437").json()
    assert (
        data["handler"] == "uc03" and data["intent"]["primary_intent"] == "order_status"
    )
    assert data["review_status"] is None and data["tool_calls_count"] == 1
    assert data["thread_id"] == f"{WS}:a1"


def test_review_round_trip_over_http(orch):
    orch(complaint())
    data = post("a2", "Hoa MM10131 giao tới bị héo, sđt 0393826437").json()
    assert data["review_status"] == "pending"
    rid = data["review_id"]

    items = client.get("/api/staff/reviews", headers=HEADERS).json()["items"]
    assert [i["review_id"] for i in items] == [rid]
    assert (
        client.get(
            f"/api/staff/reviews/{rid}", headers={"X-Workspace-ID": "iron-viet-fitness"}
        ).status_code
        == 404
    )

    r = client.post(
        f"/api/staff/reviews/{rid}/decision",
        headers=HEADERS,
        json={"decision": "edit", "reply": "Dạ tiệm đổi bó mới ngay ạ."},
    )
    assert r.status_code == 200 and r.json()["status"] == "edited"
    assert (
        client.post(
            f"/api/staff/reviews/{rid}/decision",
            headers=HEADERS,
            json={"decision": "approve"},
        ).status_code
        == 400
    )

    updates = client.get(
        "/api/chat/updates",
        params={"workspace_id": WS, "session_id": "a2"},
        headers=widget_session_headers(WS, "a2"),
    ).json()["updates"]
    assert [u["reply"] for u in updates] == ["Dạ tiệm đổi bó mới ngay ạ."]
    assert (
        client.get(
            "/api/chat/updates",
            params={"workspace_id": WS, "session_id": "a2"},
            headers=widget_session_headers(WS, "a2"),
        ).json()["updates"]
        == []
    )


def test_validation_error():
    assert (
        client.post(
            "/api/chat/message",
            headers=widget_session_headers(WS, "val"),
            json={"workspace_id": WS},
        ).status_code
        == 422
    )
