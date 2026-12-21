"""The UC-08 reviewer must run the PII-Tracer model only once per review round.

`_check_safety` needs both raw spans (to flag unmasked PII) and the grouped
label -> values map (to avoid duplicate findings). It used to call
`detect_pii(draft)` and then `detect_sensitive_pii(draft)`, which internally
called `detect_pii` again: two remote PII-Tracer calls per round.
"""

from __future__ import annotations

import agents.uc08_reviewer.agent as reviewer_agent
from agents.uc08_reviewer import ReviewContext, ReviewerAgent

WS = "moc-mien-florist"


def test_reviewer_detects_pii_once_per_round(monkeypatch):
    detect_calls: list[str] = []
    received_spans: list[list[dict] | None] = []
    fake_spans = [
        {
            "start": 0,
            "end": 10,
            "label": "private_phone",
            "score": 0.99,
            "text": "0912345678",
        }
    ]

    def fake_detect_pii(text: str) -> list[dict]:
        detect_calls.append(text)
        return list(fake_spans)

    def fake_detect_sensitive_pii(text: str, spans: list[dict] | None = None):
        received_spans.append(spans)
        return {}

    monkeypatch.setattr(reviewer_agent, "detect_pii", fake_detect_pii)
    monkeypatch.setattr(reviewer_agent, "detect_sensitive_pii", fake_detect_sensitive_pii)

    reviewer = ReviewerAgent(workspace_id=WS)  # deterministic checks only
    reviewer.review_context(
        ReviewContext(
            workspace_id=WS,
            session_id="test-session",
            customer_message="Chào shop",
            draft="Dạ em chào anh/chị ạ.",
        )
    )

    assert len(detect_calls) == 1
    assert len(received_spans) == 1
    assert received_spans[0] is not None
    assert received_spans[0][0]["label"] == "private_phone"


def test_mask_text_and_detect_pii_share_cache(monkeypatch):
    """A draft already masked by `_remember_turn` must not trigger a second PII-Tracer call in UC-08."""
    import utils.pii_mask as pm

    pm.clear_pii_caches()
    calls: list[str] = []

    class FakeClient:
        def predict(self, text: str):
            calls.append(text)
            return [], 0.0

    monkeypatch.setattr(pm, "_get_client", lambda: FakeClient())
    draft = "Dạ phí giao hàng nội thành TP.HCM là 30.000đ ạ."
    try:
        assert pm.mask_text(draft) == draft
        assert pm.detect_pii(draft) == []
        assert len(calls) == 1
    finally:
        pm.clear_pii_caches()


def test_pii_tracer_timeout_trips_cooldown(monkeypatch):
    """After a PII-Tracer timeout, subsequent calls fall back immediately without waiting again."""
    import utils.pii_mask as pm

    pm.clear_pii_caches()
    calls: list[str] = []

    class SlowTimeoutClient:
        def predict(self, text: str):
            calls.append(text)
            raise ConnectionError("Failed to communicate with llama-server: timed out")

    monkeypatch.setattr(pm, "_get_client", lambda: SlowTimeoutClient())
    monkeypatch.setattr(pm, "_degraded", True)
    try:
        assert pm.detect_pii("Tin nhắn thứ nhất 0912345678") == []
        assert pm.detect_pii("Tin nhắn thứ hai 0987654321") == []
        masked = pm.mask_text("SĐT 0912345678 cần che ngay")
        assert "0912345678" not in masked
        assert len(calls) == 1
    finally:
        pm.clear_pii_caches()


def test_static_safe_reply_skips_remote_pii_detect(monkeypatch):
    """Known-safe static platform fallbacks skip remote PII-Tracer in `_check_safety`."""
    from agents.uc08_reviewer.prompt import SAFE_FALLBACK_REPLY

    detect_calls: list[str] = []
    monkeypatch.setattr(reviewer_agent, "detect_pii", lambda text: detect_calls.append(text) or [])

    reviewer = ReviewerAgent(workspace_id=WS)
    res = reviewer.review_context(
        ReviewContext(
            workspace_id=WS,
            session_id="test-static",
            customer_message="Hỏi gì đó",
            draft=SAFE_FALLBACK_REPLY,
        )
    )
    assert res.verdict == "approve"
    assert detect_calls == []


def test_cross_workspace_safety_check_makes_no_live_meta_http_calls(monkeypatch):
    """Checking other workspaces for leaks must never block on live `/meta` HTTP requests."""
    import tools.workspace as tw

    live_calls: list[str] = []

    def fail_if_called(workspace_id: str, **kwargs):
        live_calls.append(workspace_id)
        raise AssertionError(f"Unexpected live load_workspace({workspace_id!r}) during cross-workspace check")

    monkeypatch.setattr(reviewer_agent, "detect_pii", lambda text: [])
    monkeypatch.setattr(tw, "load_workspace", fail_if_called)

    reviewer = ReviewerAgent(workspace_id=WS)
    res = reviewer.review_context(
        ReviewContext(
            workspace_id=WS,
            session_id="test-offline-meta",
            customer_message="Shop mở cửa mấy giờ?",
            draft="Dạ shop mở cửa từ 8:00 đến 21:00 hàng ngày ạ.",
            policy={"workspace_meta": {"workspace_id": WS, "name": "Mộc Miên Florist"}},
        )
    )
    assert res.verdict == "approve"
    assert live_calls == []
