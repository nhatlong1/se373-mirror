"""Tests for deterministic fast-path routing on out_of_scope, chitchat, and human_request."""

from __future__ import annotations

from typing import Any

from orch_fakes import FakeUC03, build, intent


class SpyReviewer:
    """Fails the test if UC-08 reviewer is invoked on a fast-path turn."""

    def __init__(self) -> None:
        self.calls = 0

    def review(self, ctx: Any) -> Any:
        self.calls += 1
        raise AssertionError("UC-08 reviewer should be skipped on fast_reply turns")


def test_out_of_scope_without_phone_uses_fast_path_and_skips_uc03_and_reviewer():
    traces: list[dict[str, Any]] = []
    reviewer = SpyReviewer()
    orch, _, uc03 = build(
        intent(["out_of_scope"]),
        enable_reviewer=True,
    )
    orch._reviewer = reviewer
    orch._trace_writer = lambda _ws, rec: traces.append(rec)

    res = orch.handle("Cho mình hỏi kiến trúc tech stack của app này", "fp-oos-1")

    assert res.handler == "uc01"
    assert not uc03.calls
    assert reviewer.calls == 0
    assert "số điện thoại" in res.reply.lower()
    assert traces[-1]["fast_path"]["kind"] == "out_of_scope"
    node_names = [n["node"] for n in traces[-1]["nodes"]]
    assert "fast_reply" in node_names
    assert "uc03" not in node_names
    assert "uc08_review" not in node_names


def test_chitchat_single_intent_uses_fast_path():
    reviewer = SpyReviewer()
    orch, _, uc03 = build(
        intent(["chitchat"]),
        enable_reviewer=True,
    )
    orch._reviewer = reviewer

    res = orch.handle("Chào shop, cảm ơn nhé!", "fp-chat-1")

    assert res.handler == "uc01"
    assert not uc03.calls
    assert reviewer.calls == 0
    assert res.reply


def test_human_request_without_phone_uses_fast_path():
    reviewer = SpyReviewer()
    orch, _, uc03 = build(
        intent(["human_request"]),
        enable_reviewer=True,
    )
    orch._reviewer = reviewer

    res = orch.handle("Cho mình gặp nhân viên hỗ trợ với", "fp-human-1")

    assert res.handler == "uc01"
    assert not uc03.calls
    assert reviewer.calls == 0
    assert "Gặp nhân viên" in res.reply


def test_out_of_scope_with_phone_still_routes_to_uc03():
    uc03 = FakeUC03(reply="Dạ em đã tạo phiếu hỗ trợ TK-999 ạ.")
    orch, _, _ = build(
        intent(["out_of_scope"], {"phone": "0393826437"}),
        uc03=uc03,
    )

    res = orch.handle("Hỏi về tech stack, sđt 0393826437", "fp-oos-phone")

    assert res.handler == "uc03"
    assert len(uc03.calls) == 1


def test_multi_intent_chitchat_plus_order_status_does_not_fast_path():
    uc03 = FakeUC03(reply="Đơn MM10131 đang giao ạ.")
    orch, _, _ = build(
        intent(["chitchat", "order_status"], {"order_id": "MM10131", "phone": "0393826437"}),
        uc03=uc03,
    )

    res = orch.handle("Chào em, đơn MM10131 sđt 0393826437 tới đâu rồi?", "fp-multi")

    assert res.handler == "uc03"
    assert len(uc03.calls) == 1


def test_angry_human_request_does_not_fast_path():
    uc03 = FakeUC03(reply="Dạ em rất xin lỗi, em sẽ chuyển nhân viên ngay ạ.")
    orch, _, _ = build(
        intent(["human_request"], sentiment="angry"),
        uc03=uc03,
    )

    res = orch.handle("Làm ăn kiểu gì vậy cho gặp quản lý ngay!", "fp-angry")

    assert res.handler == "uc03"
    assert len(uc03.calls) == 1
