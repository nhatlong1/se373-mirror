"""#94: the owner picks which cases wait for staff review (agent.yaml review_triggers), per workspace; fixed replies
show both the hotline and the Zalo from the portal (widget.json)."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from orch_fakes import WS, FakeUC03, build, complaint, intent

from agents.orchestrator import HOLDING_REPLY, review_reason
from core.config import ReviewTrigger, load_agent_config

SAMPLE_DATA = Path(__file__).resolve().parents[3] / "mock_apis" / "data"
IV = "iron-viet-fitness"
CONTACTS = "hotline 0292 3 868 186 / Zalo 0939 868 186"


@pytest.fixture
def config_dir(tmp_path, monkeypatch):
    for ws in (WS, IV):
        shutil.copytree(SAMPLE_DATA / ws, tmp_path / ws)
    monkeypatch.setenv("WORKSPACE_CONFIG_DIR", str(tmp_path))
    return tmp_path


def _set_triggers(config_dir: Path, ws: str, triggers: list[str]) -> None:
    path = config_dir / ws / "agent.yaml"
    path.write_text(path.read_text(encoding="utf-8") + f"review_triggers: [{', '.join(triggers)}]\n", encoding="utf-8")


# ---------------------------------------------------------------------- review_reason


def test_every_trigger_is_on_by_default():
    angry = {"primary_intent": "faq", "sentiment": "angry", "route": "answer"}

    assert review_reason({"primary_intent": "complaint", "route": "ticket"}) == "Khách khiếu nại"
    assert review_reason(angry) == "Khách đang rất bức xúc"
    assert review_reason({"primary_intent": "faq"}, ungrounded_facts=["350.000đ"]).startswith("Câu trả lời có")
    assert load_agent_config(WS).review_triggers == frozenset(ReviewTrigger)


def test_a_trigger_that_is_off_no_longer_sends_the_reply_to_review():
    rest = {t.value for t in ReviewTrigger}

    for trigger, intent_, facts in (
        ("complaint", {"primary_intent": "complaint", "route": "ticket"}, None),
        ("refund_return", {"primary_intent": "refund_return", "route": "ticket"}, None),
        ("human_request", {"primary_intent": "human_request", "route": "ticket"}, None),
        ("angry", {"primary_intent": "faq", "sentiment": "angry", "route": "answer"}, None),
        ("ungrounded_facts", {"primary_intent": "faq", "route": "answer"}, ["350.000đ"]),
    ):
        assert review_reason(intent_, ungrounded_facts=facts, triggers=rest) is not None
        assert review_reason(intent_, ungrounded_facts=facts, triggers=rest - {trigger}) is None, trigger


def test_angry_complaint_still_reviewed_while_one_of_its_triggers_is_on():
    angry_complaint = {"primary_intent": "complaint", "sentiment": "angry", "route": "ticket"}

    assert review_reason(angry_complaint, triggers={"complaint"}) == "Khách khiếu nại"
    assert review_reason(angry_complaint, triggers={"angry"}) == "Khách đang rất bức xúc"
    assert review_reason(angry_complaint, triggers=set()) is None


# ---------------------------------------------------------------------- per workspace, read every turn


def test_owner_turns_complaint_review_off_for_their_workspace_only(config_dir):
    _set_triggers(config_dir, WS, ["human_request", "angry"])
    orch, _, _ = build(complaint(), uc03=FakeUC03(reply="Dạ em đã ghi nhận phản ánh, mã ticket TK-0001 ạ."))

    res = orch.handle("Hoa giao trễ, sđt 0393826437, đơn MM10131", "trig-1")

    assert res.review_status is None
    assert res.reply == "Dạ em đã ghi nhận phản ánh, mã ticket TK-0001 ạ."
    assert load_agent_config(IV).review_triggers == frozenset(ReviewTrigger)  # the other workspace keeps all


def test_a_changed_choice_applies_to_the_next_message(config_dir):
    orch, _, _ = build(complaint(), complaint(), uc03=FakeUC03(reply="Dạ em đã ghi nhận ạ."))

    assert orch.handle("Hoa giao trễ, sđt 0393826437, đơn MM10131", "trig-2").reply == HOLDING_REPLY
    _set_triggers(config_dir, WS, [])
    assert orch.handle("Hoa lại giao trễ, sđt 0393826437, đơn MM10131", "trig-2").reply == "Dạ em đã ghi nhận ạ."


def test_a_broken_agent_yaml_keeps_every_trigger(config_dir):
    _set_triggers(config_dir, WS, ["vip"])
    orch, _, _ = build(complaint(), uc03=FakeUC03(reply="Dạ em đã ghi nhận ạ."))

    assert orch.handle("Hoa giao trễ, sđt 0393826437, đơn MM10131", "trig-3").reply == HOLDING_REPLY


# ---------------------------------------------------------------------- hotline + Zalo in fixed replies


def test_human_request_reply_gives_hotline_and_zalo():
    orch, _, _ = build(intent(["human_request"]))

    res = orch.handle("Cho em gặp nhân viên", "contact-1")

    assert '"Gặp nhân viên"' in res.reply
    assert CONTACTS in res.reply
    assert "số điện thoại" in res.reply


def test_out_of_scope_reply_gives_hotline_and_zalo():
    orch, _, _ = build(intent(["out_of_scope"]))

    res = orch.handle("Viết giúp em bài thơ", "contact-2")

    assert CONTACTS in res.reply
    assert "số điện thoại" in res.reply


def test_only_the_contacts_the_owner_set_are_shown(config_dir):
    widget = config_dir / WS / "widget.json"
    data = json.loads(widget.read_text(encoding="utf-8"))
    data["zalo"] = ""
    widget.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    orch, _, _ = build(intent(["human_request"]))

    res = orch.handle("Cho em gặp nhân viên", "contact-3")

    assert "hotline 0292 3 868 186" in res.reply
    assert "Zalo" not in res.reply
