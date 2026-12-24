"""End-to-end without a real LLM: HTTP API -> main workflow -> UC-01 (fake classifier) -> REAL UC03Agent
(scripted fake LLM calling tools) -> tools -> simulated Mộc Miên API (separate process, SQLite) -> UC-06 memory.

Three turns check how the use cases connect:
1. Order lookup: UC-01 classifies -> UC-03 calls get_order on the real API -> the reply matches the data.
2. Reschedule: UC-03 proposes a write -> stops waiting for customer confirmation;
   the "đồng ý" turn skips UC-01 and writes exactly once.
3. Complaint: the reply is held back -> staff approve via the API -> the widget receives it via /chat/updates.
"""

from __future__ import annotations

from typing import Any, cast
from unittest.mock import MagicMock

import httpx
import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from widget_auth_helper import widget_session_headers

from agents.orchestrator import HOLDING_REPLY, BizCareOrchestrator, FaqAnswerer
from agents.uc01_intent_extraction.schemas import LLMIntentOutput
from agents.uc01_intent_extraction.tenant import load_profile
from agents.uc01_intent_extraction.workflow import UC01Workflow
from agents.uc03_agent.agent import UC03Agent
from api.v1.endpoints import chat
from main import app
from tools.workspace import load_workspace

WS = "moc-mien-florist"
GYM = "iron-viet-fitness"
client = TestClient(app)


class ScriptedClassifier:
    def __init__(self, *outs):
        self.outs, self.calls = list(outs), 0

    def classify(self, message, profile, **_):
        self.calls += 1
        return LLMIntentOutput.model_validate(self.outs.pop(0))


def tool_call(name, **args):
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": f"call_{name}"}])


@pytest.fixture
def stack(moc_mien, gym, monkeypatch, tmp_path):
    httpx.post(f"{moc_mien.url}/_admin/reset").raise_for_status()
    httpx.post(f"{gym.url}/_admin/reset").raise_for_status()
    monkeypatch.setenv("WORKSPACE_API_URLS", f"{WS}={moc_mien.url},{GYM}={gym.url}")
    monkeypatch.setenv("TICKETS_DB_PATH", str(tmp_path / "tickets.db"))
    load_workspace(WS, refresh=True)
    load_workspace(GYM, refresh=True)

    llm = MagicMock()
    bound = MagicMock()
    llm.bind_tools.return_value = bound
    clf = ScriptedClassifier()
    orchs = {
        ws: BizCareOrchestrator(
            ws,
            uc01=UC01Workflow(classifier=cast(Any, clf), profile_loader=load_profile),
            uc03_factory=lambda w: UC03Agent(workspace_id=w, llm=llm),
            faq=FaqAnswerer(factory=None),
        )
        for ws in (WS, GYM)
    }
    monkeypatch.setattr(chat, "get_orchestrator", lambda ws: orchs[ws])
    return clf, bound, moc_mien, gym


def say(session, text, workspace=WS):
    r = client.post(
        "/api/chat/message",
        headers=widget_session_headers(workspace, session),
        json={"workspace_id": workspace, "session_id": session, "message": text},
    )
    assert r.status_code == 200, r.text
    return r.json()


def booking(api, code):
    return next(b for b in httpx.get(f"{api.url}/_admin/state").json()["bookings"] if b["code"] == code)


def test_lookup_reschedule_and_review_end_to_end(stack):
    clf, bound, _mm_api, gym_api = stack

    # 1. Tra đơn
    clf.outs.append(
        {
            "intents": ["order_status"],
            "primary_intent": "order_status",
            "entities": {"order_id": "MM10131", "phone": "0393826437"},
            "confidence": 0.95,
        }
    )
    # Deterministic read fast path calls get_order itself; the LLM only writes the reply.
    bound.invoke.side_effect = [
        AIMessage(content="Dạ đơn MM10131 đang giao trong khung 08:00–10:00 ạ."),
    ]
    out = say("e2e", "Đơn MM10131 sđt 0393826437 tới đâu rồi em")
    assert out["handler"] == "uc03" and out["intent"]["primary_intent"] == "order_status"
    assert out["tool_calls_count"] == 1 and out["review_status"] is None
    assert "08:00–10:00" in out["reply"]

    # 2. Đổi lịch (trên workspace có bật booking): đề xuất -> chờ xác nhận -> "đồng ý" ghi thật
    slots = httpx.post(
        f"{gym_api.url}/list_available_slots",
        json={"date": "2026-10-23", "service_id": "class"},
    ).json()
    slot = next(s for s in (slots.get("data") or slots)["slots"] if s["available"])
    clf.outs.append(
        {
            "intents": ["reschedule_cancel"],
            "primary_intent": "reschedule_cancel",
            "entities": {"booking_id": "BK0001", "phone": "0900000008"},
            "confidence": 0.9,
        }
    )
    bound.invoke.side_effect = [
        tool_call(
            "reschedule_booking",
            booking_code="BK0001",
            phone="0900000008",
            new_slot_id=slot["slot_id"],
        )
    ]
    asked = say("e2e-gym", f"Đổi lịch BK0001 sđt 0900000008 sang {slot['slot_id']}", workspace=GYM)
    assert asked["review_status"] is None  # câu hỏi xác nhận không phải chờ nhân viên duyệt
    assert booking(gym_api, "BK0001")["start_at"].startswith("2026-10-22T07:15")  # chưa ghi

    bound.invoke.side_effect = [AIMessage(content="Dạ em đã đổi lịch tập cho anh/chị rồi ạ.")]
    calls_before = clf.calls
    done = say("e2e-gym", "đồng ý em", workspace=GYM)
    assert clf.calls == calls_before  # lượt xác nhận đi thẳng UC-03, không phân loại lại
    assert done["tool_calls_count"] == 1
    assert booking(gym_api, "BK0001")["start_at"] == slot["start_at"]

    # 3. Khiếu nại -> nhân viên duyệt
    clf.outs.append(
        {
            "intents": ["complaint"],
            "primary_intent": "complaint",
            "entities": {"order_id": "MM10131", "phone": "0393826437"},
            "sentiment": "angry",
            "confidence": 0.9,
        }
    )
    bound.invoke.side_effect = [AIMessage(content="Dạ em rất xin lỗi anh/chị, em đã chuyển phản ánh cho tiệm ạ.")]
    held = say("e2e", "Hoa MM10131 giao tới héo hết, sđt 0393826437, quá tệ!")
    assert held["review_status"] == "pending" and held["reply"] == HOLDING_REPLY

    headers = {"X-Workspace-ID": WS}
    rid = held["review_id"]
    assert [i["review_id"] for i in client.get("/api/staff/reviews", headers=headers).json()["items"]] == [rid]
    client.post(
        f"/api/staff/reviews/{rid}/decision",
        headers=headers,
        json={"decision": "approve"},
    ).raise_for_status()
    updates = client.get(
        "/api/chat/updates",
        params={"workspace_id": WS, "session_id": "e2e"},
        headers=widget_session_headers(WS, "e2e"),
    ).json()["updates"]
    assert [u["reply"] for u in updates] == ["Dạ em rất xin lỗi anh/chị, em đã chuyển phản ánh cho tiệm ạ."]
