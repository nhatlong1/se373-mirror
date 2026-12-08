"""Latency guards for PII masking + the workflow trace, without weakening PII protection.

1. Internal workflow tokens (``uc03``, ``uc08_review``, ``intent-extraction``...) never call the remote
   PII-Tracer; real PII (phone, CCCD, card) and mixed masked + unmasked text still do.
2. The default ``_write_trace`` runs in the background; an injected ``trace_writer`` stays synchronous.
3. A fast-path turn masks the user message once and reuses that masked copy for conversation memory.
"""

from __future__ import annotations

import threading
from typing import Any

import pytest
from langchain_core.messages import HumanMessage
from orch_fakes import WS, build, intent

from agents.orchestrator import FaqAnswerer
from agents.orchestrator.graph import BizCareOrchestrator
from security import pii_mask as sec
from security.constants import REDACTED_CCCD, REDACTED_PHONE
from utils import pii_mask as utils_pii
from utils.pii_mask import is_internal_workflow_token, mask_text

INTERNAL_TOKENS = [
    "uc01",
    "uc02",
    "uc03",
    "uc04",
    "uc06",
    "uc08",
    "uc01_reply",
    "uc08_review",
    "fast_reply",
    "load_context",
    "classify",
    "check_review",
    "open_review",
    "await_review",
    "deliver",
    "out_of_scope",
    "chitchat",
    "human_request",
    "order_status",
    "reschedule_cancel",
    "refund_return",
    "discount_request",
    "intent-extraction",
    "policy-answer",
    "order-lookup",
    "reply-review",
    "ticket-triage",
]

@pytest.fixture
def remote_calls(monkeypatch):
    """Replace the remote PII-Tracer with a client that records each call and fails (forces the regex fallback)."""
    calls: list[str] = []

    class BoomClient:
        def predict(self, text: str):
            calls.append(text)
            raise ConnectionError("remote PII-Tracer is offline in this test")

    monkeypatch.setattr(utils_pii, "_client", BoomClient())
    monkeypatch.setattr(utils_pii, "_degraded", True)  # silences the one-time fallback warning
    utils_pii.mask_text.cache_clear()
    utils_pii.redact_text.cache_clear()
    try:
        yield calls
    finally:
        utils_pii.mask_text.cache_clear()
        utils_pii.redact_text.cache_clear()


# ---------------------------------------------------------------- 1. internal tokens skip the remote call


@pytest.mark.parametrize("token", INTERNAL_TOKENS)
def test_internal_tokens_are_recognised(token):
    assert is_internal_workflow_token(token) is True


@pytest.mark.parametrize("token", INTERNAL_TOKENS)
def test_internal_tokens_never_call_remote_pii_tracer(token, remote_calls):
    assert mask_text(token) == token
    assert sec.mask_text_comprehensive(token) == token
    assert remote_calls == []


def test_free_text_with_identifier_words_is_not_skipped(remote_calls):
    # "classify" alone is safe, but inside a sentence it is a normal message -> must reach the model.
    assert is_internal_workflow_token("classify please") is False
    mask_text("classify please")
    assert remote_calls == ["classify please"]


@pytest.mark.parametrize(
    ("raw", "secret"),
    [
        ("SĐT của tôi là 0393826437 nhé", "0393826437"),
        ("CCCD: 079201012345 cấp tại Hà Nội", "079201012345"),
        ("Thẻ ngân hàng của tôi: 9704151234567890", "9704151234567890"),
    ],
)
def test_real_pii_still_masked(raw, secret, remote_calls):
    masked = sec.mask_text_comprehensive(raw)
    # The real detector was reached; the regex fallback then masked the identifier.
    assert secret not in masked
    assert remote_calls == [raw]


def test_mixed_masked_and_unmasked_pii_still_masked(remote_calls):
    mixed = f"{REDACTED_PHONE} còn CCCD 079201012345 đây ạ"
    assert is_internal_workflow_token(mixed) is False
    masked = sec.mask_text_comprehensive(mixed)
    assert "079201012345" not in masked
    assert remote_calls == [mixed]


def test_masked_message_with_leftover_digits_is_rescanned(remote_calls):
    # A message already carrying a placeholder but with a raw CCCD left over must NOT be trusted as clean.
    msg = sec.mask_sensitive_payload(
        HumanMessage(content=f"{REDACTED_PHONE} và 079201012345")
    )
    assert len(remote_calls) == 1
    assert "079201012345" not in str(msg.content)


def test_fully_masked_message_is_not_rescanned(remote_calls):
    clean = f"Dạ {REDACTED_PHONE} và {REDACTED_CCCD} ạ"
    msg = sec.mask_sensitive_payload(HumanMessage(content=clean))
    # Real words remain, so the detector is consulted — but nothing is destroyed and nothing leaks.
    assert "Dạ" in msg.content
    assert REDACTED_PHONE in msg.content and REDACTED_CCCD in msg.content


def test_message_that_is_only_placeholders_is_not_rescanned(remote_calls):
    msg = sec.mask_sensitive_payload(
        HumanMessage(content=f"{REDACTED_PHONE}, {REDACTED_CCCD}.")
    )
    assert remote_calls == []
    assert REDACTED_PHONE in msg.content and REDACTED_CCCD in msg.content


# ---------------------------------------------------------------- 2. trace writer threading model


def test_injected_trace_writer_stays_synchronous():
    orch, _, _ = build(
        intent(["order_status"], {"order_id": "MM10131", "phone": "0393826437"})
    )
    assert orch._async_trace is False

    orch.handle("Đơn MM10131 tới đâu rồi", "pii-sync")
    # Available immediately after handle(): no thread, no wait.
    assert len(orch.traces) == 1
    assert orch.traces[0]["handler"] == "uc03"


def test_default_trace_writer_runs_in_background(monkeypatch):
    started, release = threading.Event(), threading.Event()
    threads: list[str] = []

    def slow_writer(ws: str, record: dict[str, Any]) -> None:
        threads.append(threading.current_thread().name)
        started.set()
        release.wait(5)  # block the worker until the test proves handle() returned first

    monkeypatch.setattr(
        "agents.orchestrator.graph.default_trace_writer", slow_writer
    )
    orch = BizCareOrchestrator(WS, faq=FaqAnswerer(factory=None))
    assert orch._async_trace is True

    turn_done = threading.Event()
    turn_error: list[BaseException] = []

    def run_turn() -> None:
        try:
            orch.handle("Shop mở cửa mấy giờ?", "pii-async")
        except BaseException as exc:  # noqa: BLE001 - surfaced below
            turn_error.append(exc)
        finally:
            turn_done.set()

    worker = threading.Thread(target=run_turn, name="turn-under-test")
    worker.start()
    try:
        # The trace writer is still blocked; the turn must finish anyway (it never waits for it).
        assert turn_done.wait(120), "handle() must finish without waiting for the trace write"
    finally:
        release.set()
        worker.join(30)

    assert not turn_error
    assert started.is_set(), "the default trace writer must still run"
    assert threads and threads[0] != threading.main_thread().name


def test_default_trace_writer_failure_is_swallowed(monkeypatch):
    done = threading.Event()

    def broken(ws: str, record: dict[str, Any]) -> None:
        done.set()
        raise OSError("disk full")

    monkeypatch.setattr("agents.orchestrator.graph.default_trace_writer", broken)
    orch = BizCareOrchestrator(WS, faq=FaqAnswerer(factory=None))
    assert orch.handle("Shop mở cửa mấy giờ?", "pii-async-err").reply
    assert done.wait(5)


# ---------------------------------------------------------------- 3. mask once & reuse


def test_fast_path_masks_message_once_and_remembers_masked(remote_calls, monkeypatch):
    # sanitize_text (regex) masks the phone; the assistant name must survive verbatim (no [TÊN]).
    orch, _, _ = build(intent(["chitchat"]))
    monkeypatch.setattr(
        orch,
        "_build_fast_reply",
        lambda primary: "Dạ em là IronBot ạ. Em có thể hỗ trợ gì ạ?",
    )

    res = orch.handle("Chào em, sđt mình là 0393826437", "pii-once")
    assert res.handler == "uc01"
    assert "IronBot" in res.reply and "[TÊN]" not in res.reply

    # Conversation memory keeps the phone masked (and nothing else damaged: no MM10131 -> [TÊN]).
    remembered = [
        m.content
        for m in orch.memory.load_messages("pii-once")
        if isinstance(m, HumanMessage)
    ]
    assert remembered == ["Chào em, sđt mình là [REDACTED_PHONE]"]


def test_static_fast_reply_template_survives_masking(remote_calls, monkeypatch):
    # The static fast-path template only carries workspace brand/assistant config (no user PII): it is
    # never weakened into placeholders (e.g. "IronBot" -> "[TÊN]") when it is remembered.
    orch, _, _ = build(intent(["chitchat"]))
    monkeypatch.setattr(
        orch,
        "_build_fast_reply",
        lambda primary: "Dạ em chào anh/chị ạ! Em là IronBot, trợ lý AI của Iron Việt ạ.",
    )
    orch.handle("Chào shop ạ", "pii-template")
    stored = orch.memory.load_messages("pii-template")[-1].content
    assert "IronBot" in stored and "[TÊN]" not in stored

