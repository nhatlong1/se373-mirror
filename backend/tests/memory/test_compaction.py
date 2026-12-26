"""Comprehensive unit tests for UC-06 conversation compaction and summary validator.

Verifies:
- BizCare §3.7.a (summarise when over the threshold; all 5 BizCare sections; validate before replacing)
- BizCare §3.7.b item 2 (100% of post-compaction summaries keep all five sections per the automated check)
- de_tai_03 §UC-06 (per-workspace threshold; 5 sections + a 'next step' section)
- Zero-fault history replacement: a missing section -> keep the old history unchanged + write a log/trace entry.
"""

from unittest.mock import MagicMock

from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage

from agents.uc03_agent.agent import UC03Agent
from memory.checkpoint import close_all_checkpointers
from memory.compaction import (
    COMPACTED_SUMMARY_METADATA_KEY,
    MANDATORY_SUMMARY_SECTIONS,
    SECTION_IN_PROGRESS_ACTIONS,
    SECTION_NEXT_STEP,
    ContextSummary,
    assert_summary_valid,
    compact_conversation,
    extract_pending_tickets_from_messages,
    get_workspace_compaction_thresholds,
    should_compact,
    validate_summary,
)
from memory.manager import ConversationMemoryManager
from mock_apis.app import create_app
from mock_apis.store import Store
from tools.api_client import BusinessApiClient
from tools.confirmation import ConfirmationGate, PendingActionStore
from tools.identity import IdentityGuard
from tools.service import ToolService
from tools.workspace import load_workspace


def test_context_summary_structure_contains_all_six_sections():
    """Verify ContextSummary markdown representation contains all 6 required sections."""
    summary = ContextSummary(
        customer_need="Kiểm tra tình trạng đơn hàng MM10131",
        verified_info={"order_code": "MM10131", "phone": "0393826437"},
        completed_actions=["Tra cứu đơn qua API", "Xác nhận người nhận"],
        pending_actions=["Không có việc chờ"],
        in_progress_actions=["Đang đợi giao hàng"],
        next_step="Khách chờ nhận hàng trong 30 phút",
    )
    formatted = summary.to_formatted_text()

    for sec in MANDATORY_SUMMARY_SECTIONS:
        assert sec in formatted, f"Missing required section '{sec}' in formatted text"


def test_validator_accepts_valid_summary():
    """Verify validate_summary passes on standard valid summaries."""
    summary = ContextSummary(
        customer_need="Khách muốn đổi size giày",
        verified_info={"customer_name": "Nguyễn Văn A", "phone": "0987654321"},
        completed_actions=["Kiểm tra chính sách đổi trả"],
        pending_actions=["Chờ duyệt từ quản lý kho"],
        in_progress_actions=["Lập phiếu đổi size"],
        next_step="Khách gửi giày về địa chỉ shop",
    )
    res = validate_summary(
        summary,
        expected_verified_info={"phone": "0987654321"},
    )
    assert res.is_valid is True
    assert len(res.missing_sections) == 0
    assert res.verified_preserved is True


def test_validator_rejects_missing_sections():
    """Verify validator strictly rejects summaries missing any of the 6 mandatory sections."""
    # Text missing 'Bước tiếp theo'
    raw_missing_next_step = """
    ### BẢN TÓM TẮT NGỮ CẢNH
    1. **Nhu cầu hiện tại của khách**: Tra cứu đơn
    2. **Thông tin đã xác minh**: MM10131
    3. **Việc đã làm**: Gọi tool
    4. **Việc đang chờ**: Không
    5. **Việc đang làm**: Chờ phản hồi
    """
    res1 = validate_summary(raw_missing_next_step)
    assert res1.is_valid is False
    assert SECTION_NEXT_STEP in res1.missing_sections

    # Text missing 'Việc đang làm'
    raw_missing_in_progress = """
    ### BẢN TÓM TẮT NGỮ CẢNH
    1. **Nhu cầu hiện tại của khách**: Tra cứu đơn
    2. **Thông tin đã xác minh**: MM10131
    3. **Việc đã làm**: Gọi tool
    4. **Việc đang chờ**: Không
    6. **Bước tiếp theo**: Khách nhận hàng
    """
    res2 = validate_summary(raw_missing_in_progress)
    assert res2.is_valid is False
    assert SECTION_IN_PROGRESS_ACTIONS in res2.missing_sections


def test_validator_rejects_empty_or_none():
    """Verify validator rejects empty, whitespace, or None summaries."""
    assert validate_summary(None).is_valid is False
    assert validate_summary("").is_valid is False
    assert validate_summary("   \n   ").is_valid is False


def test_validator_rejects_when_verified_info_is_lost():
    """Verify validator rejects summary if crucial verified details (phone number, order code) are missing."""
    summary = ContextSummary(
        customer_need="Kiểm tra đơn",
        verified_info={"customer_name": "Nguyễn Văn A"},  # Missed phone 0393826437
        completed_actions=["Đã tra cứu"],
        pending_actions=["Không"],
        in_progress_actions=["Không"],
        next_step="Hoàn tất",
    )
    res = validate_summary(
        summary,
        expected_verified_info={"order_code": "MM10131", "phone": "0393826437"},
    )
    assert res.is_valid is False
    assert res.verified_preserved is False
    assert any("order_code" in r or "phone" in r for r in res.reasons)


def test_validator_rejects_when_pending_ticket_is_lost():
    """Verify validator rejects summary if pending support ticket is not recorded."""
    summary = ContextSummary(
        customer_need="Khiếu nại hoa héo",
        verified_info={"order_code": "MM10131"},
        completed_actions=["Đã tiếp nhận khiếu nại"],
        pending_actions=["Đang chờ liên hệ"],  # Missed ticket ID TCK-MM-999
        in_progress_actions=["Không"],
        next_step="Chờ CSKH",
    )
    res = validate_summary(
        summary,
        expected_pending_tickets=["TCK-MM-999"],
    )
    assert res.is_valid is False
    assert res.pending_preserved is False
    assert any("TCK-MM-999" in r for r in res.reasons)


def test_workspace_compaction_thresholds_configuration(monkeypatch, tmp_path):
    """Verify thresholds read default and workspace-specific configuration (agent.yaml of the workspace)."""
    monkeypatch.delenv("COMPACTION_TURN_THRESHOLD", raising=False)
    monkeypatch.delenv("COMPACTION_MESSAGE_THRESHOLD", raising=False)
    monkeypatch.setenv("WORKSPACE_CONFIG_DIR", str(tmp_path))
    cfg_default = get_workspace_compaction_thresholds("workspace-a")
    assert cfg_default["turn_threshold"] == 30
    assert cfg_default["message_threshold"] == 40

    # Override in <WORKSPACE_CONFIG_DIR>/<workspace>/agent.yaml
    (tmp_path / "moc-mien-florist").mkdir()
    (tmp_path / "moc-mien-florist" / "agent.yaml").write_text(
        "compaction_turn_threshold: 15\ncompaction_message_threshold: 25\n",
        encoding="utf-8",
    )
    cfg_custom = get_workspace_compaction_thresholds("moc-mien-florist")
    assert cfg_custom["turn_threshold"] == 15
    assert cfg_custom["message_threshold"] == 25


def test_should_compact_logic():
    """Verify should_compact returns True when turn or message count exceeds limit."""
    assert should_compact("test-ws", turn_count=10, message_count=10, custom_threshold=20) is False
    assert should_compact("test-ws", turn_count=20, message_count=10, custom_threshold=20) is True
    assert should_compact("test-ws", turn_count=5, message_count=45, custom_threshold=30) is True


def test_compact_conversation_zero_fault_replacement():
    """Verify that if validator rejects summary, 0 messages are pruned and full history is preserved."""
    msgs = [
        HumanMessage(content="Đơn hàng MM10131 của tôi sao rồi"),
        AIMessage(content="Đang giao hàng ạ"),
    ]
    # force_invalid_test=True simulates malformed LLM output missing sections
    res = compact_conversation(
        messages=msgs,
        verified_info={"order_code": "MM10131"},
        force_invalid_test=True,
    )
    assert res.compacted is False
    assert res.summary is None
    # 0 messages pruned - full original list kept
    assert len(res.pruned_messages) == len(msgs)
    assert res.validator_result is not None
    assert res.validator_result.is_valid is False


def test_uc03_agent_compaction_preserves_context_and_tickets(tmp_path):
    """End-to-end test verifying UC03Agent triggers compaction, validates summary, and retains context across turns."""
    close_all_checkpointers()
    db_file = tmp_path / "compaction_test.db"
    mem_mgr = ConversationMemoryManager("moc-mien-florist", db_path=db_file)

    store = Store("moc-mien-florist", ":memory:")
    http = TestClient(create_app("moc-mien-florist", store))
    api_client = BusinessApiClient("http://testserver", http_client=http, sleep=lambda _: None)
    ws = load_workspace("moc-mien-florist", api=api_client)
    gate = ConfirmationGate(PendingActionStore())
    guard = IdentityGuard()
    service = ToolService(ws, gate, guard)

    mock_llm = MagicMock()
    mock_bound = MagicMock()
    mock_llm.bind_tools.return_value = mock_bound

    valid_summary_text = ContextSummary(
        customer_need="Kiểm tra đơn hàng và khiếu nại hoa héo",
        verified_info={
            "order_code": "MM10131",
            "phone": "0393826437",
            "customer_name": "Quách Yến Thảo",
        },
        completed_actions=["Tra cứu đơn hàng", "Ghi nhận khiếu nại hoa héo"],
        pending_actions=["Ticket đang chờ CSKH xử lý: TCK-MM-1234"],
        in_progress_actions=["Bộ phận CSKH đang liên hệ tiệm"],
        next_step="Chờ nhân viên CSKH phản hồi theo mã ticket TCK-MM-1234",
    ).to_formatted_text()
    mock_llm.invoke.return_value = AIMessage(content=valid_summary_text)

    # Turn 1: tra cứu đơn hàng MM10131 sđt 0393826437
    # Turn 2: khiếu nại hoa hỏng, tạo ticket TCK-MM-1234
    # Turn 3: vượt threshold compaction (compaction_threshold=2) -> trigger compaction!
    mock_bound.invoke.side_effect = [
        # Turn 1: tool call
        AIMessage(
            content="",
            tool_calls=[
                {
                    "name": "get_order",
                    "args": {"order_code": "MM10131", "phone": "0393826437"},
                    "id": "c1",
                }
            ],
        ),
        # Turn 1: final reply
        AIMessage(
            content="Dạ đơn hàng MM10131 của chị Quách Yến Thảo đang được giao ạ.",
            tool_calls=[],
        ),
        # Turn 2: LLM direct reply mentioning ticket
        AIMessage(
            content="Dạ em đã tạo ticket TCK-MM-1234 để bộ phận CSKH hỗ trợ chị ạ.",
            tool_calls=[],
        ),
        # Turn 3: LLM direct reply after compaction
        AIMessage(
            content="Dạ em vẫn đang theo dõi ticket TCK-MM-1234 cho đơn MM10131 của chị ạ.",
            tool_calls=[],
        ),
    ]

    agent = UC03Agent(
        workspace_id="moc-mien-florist",
        llm=mock_llm,
        service=service,
        memory_manager=mem_mgr,
        compaction_threshold=2,  # Compact at turn 2
    )

    sid = "sess-compact-e2e-01"

    # Turn 1
    res1 = agent.run("Kiểm tra đơn MM10131 sđt 0393826437", session_id=sid, turn_id=1)
    assert res1["verified_info"].get("phone") == "0393826437"
    assert res1["compacted"] is False

    # Turn 2: reaches threshold -> triggers compaction
    res2 = agent.run(
        "Hoa nhận được bị héo rồi em ơi, tạo khiếu nại giúp chị",
        session_id=sid,
        turn_id=2,
    )
    assert res2["compacted"] is True
    assert res2["summary"] is not None

    # Verify summary strictly adheres to 6 mandatory sections
    assert_summary_valid(
        res2["summary"],
        expected_verified_info={"order_code": "MM10131"},
        expected_pending_tickets=["TCK-MM-1234"],
    )

    # Turn 3: next turn reads compacted summary, does NOT re-ask phone or order_code
    res3 = agent.run("Tiến độ xử lý thế nào rồi em?", session_id=sid, turn_id=3)
    assert "MM10131" in res3["reply"]
    assert "TCK-MM-1234" in res3["reply"]

    close_all_checkpointers()


def test_validator_rejects_missing_order_or_booking_code_even_when_phone_placeholder_present():
    """Phone placeholders ([REDACTED_PHONE]/[SĐT]) must only satisfy the phone key, not order_code or booking_code."""
    summary_with_phone_placeholder = ContextSummary(
        customer_need="Hỏi trạng thái đơn hàng",
        verified_info={"phone": "[REDACTED_PHONE]"},
        completed_actions=["Đã tra cứu"],
        pending_actions=["Không có"],
        in_progress_actions=["Không có"],
        next_step="Hoàn tất",
    )

    res_order = validate_summary(
        summary_with_phone_placeholder,
        expected_verified_info={"order_code": "MM-2026-0099", "phone": "0901234567"},
    )
    assert res_order.is_valid is False
    assert res_order.verified_preserved is False
    assert any("order_code" in r for r in res_order.reasons)
    assert not any("phone" in r for r in res_order.reasons)

    res_booking = validate_summary(
        summary_with_phone_placeholder,
        expected_verified_info={"booking_code": "BK-2026-0042", "phone": "0901234567"},
    )
    assert res_booking.is_valid is False
    assert res_booking.verified_preserved is False
    assert any("booking_code" in r for r in res_booking.reasons)

    # When order_code is present and phone is redacted with [SĐT] or [REDACTED_PHONE], validation passes.
    summary_valid = ContextSummary(
        customer_need="Hỏi trạng thái đơn hàng",
        verified_info={"order_code": "MM-2026-0099", "phone": "[SĐT]"},
        completed_actions=["Đã tra cứu"],
        pending_actions=["Không có"],
        in_progress_actions=["Không có"],
        next_step="Hoàn tất",
    )
    res_ok = validate_summary(
        summary_valid,
        expected_verified_info={"order_code": "MM-2026-0099", "phone": "0901234567"},
    )
    assert res_ok.is_valid is True
    assert res_ok.verified_preserved is True


def test_extract_pending_tickets_matches_tk_six_digits_and_hyphenated_ids():
    """extract_pending_tickets_from_messages matches both TK + 6 digits (TicketStore) and hyphenated TK-/TCK- IDs."""
    msgs_tk: list[BaseMessage] = [
        HumanMessage(content="Em kiểm tra giúp chị ticket TK542665 nhé"),
        AIMessage(content="Dạ em đang kiểm tra mã tk542665 cho chị ạ."),
    ]
    assert extract_pending_tickets_from_messages(msgs_tk) == ["TK542665"]

    msgs_mixed: list[BaseMessage] = [
        AIMessage(content="Đã tạo ticket TK542665 và liên kết với TCK-MM-1234, TK-2026-01."),
        HumanMessage(content="Số tài khoản tk 123456789012 không phải mã ticket."),
    ]
    assert extract_pending_tickets_from_messages(msgs_mixed) == ["TK542665", "TCK-MM-1234", "TK-2026-01"]


def test_recompaction_preserves_tickets_from_previous_summary_and_marks_summary_metadata():
    """Re-compaction must retain ticket IDs appearing only in previous_summary and tag summary SystemMessage."""
    previous_summary = ContextSummary(
        customer_need="Khiếu nại giao trễ",
        verified_info={"order_code": "MM-2026-0099"},
        completed_actions=["Tạo ticket hỗ trợ"],
        pending_actions=["Ticket đang chờ CSKH: TK542665"],
        in_progress_actions=["Chờ phản hồi"],
        next_step="Theo dõi ticket TK542665",
    ).to_formatted_text()

    followup_msgs: list[BaseMessage] = [
        HumanMessage(content="Bên em đã có cập nhật gì mới chưa?"),
        AIMessage(content="Dạ bộ phận CSKH vẫn đang kiểm tra cho mình ạ."),
    ]

    # Deterministic fallback path (llm=None) must carry TK542665 from previous_summary
    res = compact_conversation(
        messages=followup_msgs,
        verified_info={"order_code": "MM-2026-0099"},
        llm=None,
        previous_summary=previous_summary,
    )
    assert res.compacted is True
    assert res.summary is not None
    assert "TK542665" in res.summary
    assert res.pruned_messages
    summary_msg = res.pruned_messages[0]
    assert isinstance(summary_msg, SystemMessage)
    assert summary_msg.additional_kwargs.get(COMPACTED_SUMMARY_METADATA_KEY) is True

    # If an LLM drops TK542665 during re-compaction, validator must reject the summary
    mock_llm = MagicMock()
    dropped_ticket_summary = ContextSummary(
        customer_need="Hỏi tiến độ",
        verified_info={"order_code": "MM-2026-0099"},
        completed_actions=["Đã trả lời khách"],
        pending_actions=["Đang chờ CSKH"],  # Dropped TK542665
        in_progress_actions=["Kiểm tra"],
        next_step="Chờ phản hồi",
    ).to_formatted_text()
    mock_llm.invoke.return_value = AIMessage(content=dropped_ticket_summary)

    rejected = compact_conversation(
        messages=followup_msgs,
        verified_info={"order_code": "MM-2026-0099"},
        llm=mock_llm,
        previous_summary=previous_summary,
    )
    assert rejected.compacted is False
    assert rejected.validator_result is not None
    assert rejected.validator_result.pending_preserved is False
    assert any("TK542665" in r for r in rejected.validator_result.reasons)


def _install_fake_langfuse_client(monkeypatch):
    from contextlib import contextmanager

    started_spans: list[dict] = []
    updated_spans: list[dict] = []

    class FakeObservation:
        def update(self, **kwargs):
            updated_spans.append(kwargs)

    class FakeLangfuseClient:
        def get_current_trace_id(self):
            return "trace-compaction-123"

        @contextmanager
        def start_as_current_observation(self, **kwargs):
            started_spans.append(kwargs)
            yield FakeObservation()

    monkeypatch.setattr("observability.langfuse_client.get_langfuse_client", lambda: FakeLangfuseClient())
    return started_spans, updated_spans


def test_compact_conversation_emits_langfuse_span_and_latency_on_success(monkeypatch):
    """compact_conversation emits a memory.compaction span with latency_ms, message counts, and DEFAULT level."""
    started_spans, updated_spans = _install_fake_langfuse_client(monkeypatch)
    msgs: list[BaseMessage] = [
        HumanMessage(content="Đơn MM10131 của tôi sao rồi?"),
        AIMessage(content="Đơn hàng MM10131 đang được giao ạ."),
    ]

    res = compact_conversation(
        messages=msgs,
        verified_info={"order_code": "MM10131"},
        llm=None,
    )

    assert res.compacted is True
    assert res.latency_ms is not None and res.latency_ms >= 0.0
    assert len(started_spans) == 1
    assert started_spans[0]["name"] == "memory.compaction"
    assert started_spans[0]["as_type"] == "span"
    assert len(updated_spans) == 1
    update_kwargs = updated_spans[0]
    assert update_kwargs["level"] == "DEFAULT"
    assert update_kwargs["output"]["compacted"] is True
    assert update_kwargs["output"]["messages_before"] == 2
    assert update_kwargs["output"]["messages_after"] == len(res.pruned_messages)
    assert update_kwargs["output"]["latency_ms"] == res.latency_ms


def test_compact_conversation_langfuse_span_masks_phone_on_validation_rejection(monkeypatch):
    """Validation rejection sets WARNING level, records latency_ms, and masks raw phone numbers in status_message."""
    started_spans, updated_spans = _install_fake_langfuse_client(monkeypatch)
    msgs: list[BaseMessage] = [
        HumanMessage(content="SĐT của tôi là 0901234567"),
        AIMessage(content="Dạ em đã ghi nhận số điện thoại ạ."),
    ]

    res = compact_conversation(
        messages=msgs,
        verified_info={"phone": "0901234567"},
        force_invalid_test=True,
    )

    assert res.compacted is False
    assert res.latency_ms is not None and res.latency_ms >= 0.0
    assert len(res.pruned_messages) == len(msgs)
    assert len(started_spans) == 1
    assert started_spans[0]["name"] == "memory.compaction"
    assert len(updated_spans) == 1
    update_kwargs = updated_spans[0]
    assert update_kwargs["level"] == "WARNING"
    assert update_kwargs["output"]["compacted"] is False
    assert update_kwargs["output"]["messages_before"] == 2
    assert update_kwargs["output"]["messages_after"] == 2
    assert update_kwargs["output"]["latency_ms"] == res.latency_ms
    assert update_kwargs["status_message"]
    assert "0901234567" not in update_kwargs["status_message"]


def test_compact_conversation_langfuse_span_records_error_level_on_llm_exception(monkeypatch):
    """LLM invocation failure sets ERROR level on memory.compaction span and masks PII in status_message."""
    _, updated_spans = _install_fake_langfuse_client(monkeypatch)
    mock_llm = MagicMock()
    mock_llm.invoke.side_effect = RuntimeError("LLM timeout for customer 0901234567")

    msgs: list[BaseMessage] = [
        HumanMessage(content="Kiểm tra giúp tôi đơn hàng"),
        AIMessage(content="Dạ em đang kiểm tra ạ."),
    ]
    res = compact_conversation(
        messages=msgs,
        verified_info={"phone": "0901234567"},
        llm=mock_llm,
    )

    assert res.compacted is False
    assert res.latency_ms is not None and res.latency_ms >= 0.0
    assert len(updated_spans) == 1
    update_kwargs = updated_spans[0]
    assert update_kwargs["level"] == "ERROR"
    assert update_kwargs["output"]["compacted"] is False
    assert update_kwargs["output"]["latency_ms"] == res.latency_ms
    assert update_kwargs["status_message"]
    assert "0901234567" not in update_kwargs["status_message"]


def test_compact_conversation_fail_open_when_langfuse_raises(monkeypatch):
    """Langfuse client outage must not break compaction or latency recording."""

    class BrokenLangfuseClient:
        def get_current_trace_id(self):
            return "trace-broken"

        def start_as_current_observation(self, **kwargs):
            raise RuntimeError("langfuse unavailable")

    monkeypatch.setattr("observability.langfuse_client.get_langfuse_client", lambda: BrokenLangfuseClient())

    msgs: list[BaseMessage] = [
        HumanMessage(content="Đơn hàng MM10131 tới đâu rồi?"),
        AIMessage(content="Đang giao ạ."),
    ]
    res = compact_conversation(
        messages=msgs,
        verified_info={"order_code": "MM10131"},
        llm=None,
    )
    assert res.compacted is True
    assert res.latency_ms is not None and res.latency_ms >= 0.0


def test_helpdesk_tracer_record_compaction_masks_pii_and_persists(tmp_path):
    """HelpdeskTraceCallbackHandler.record_compaction masks raw phone numbers and persists compaction telemetry."""
    from observability.tracer import HelpdeskTraceCallbackHandler

    tracer = HelpdeskTraceCallbackHandler(
        workspace_id="moc-mien-florist",
        conversation_id="sess-tracer-compact",
        run_id="run-tracer-compact",
        base_dir=str(tmp_path),
        async_save=False,
    )
    tracer.record_compaction(
        {
            "compacted": False,
            "rejected": "Mất thông tin đã xác minh 'phone': '0901234567' không xuất hiện trong bản tóm tắt",
            "messages_before": 12,
            "latency_ms": 14.567,
        }
    )

    trace = tracer._finalize_and_save(status="degraded")
    assert trace["status"] == "degraded"
    assert "compaction" in trace
    assert trace["compaction"]["compacted"] is False
    assert trace["compaction"]["messages_before"] == 12
    assert trace["compaction"]["latency_ms"] == 14.57
    assert "0901234567" not in trace["compaction"]["rejected"]


def test_uc03_agent_compaction_records_latency_tracer_and_degraded_status_on_rejection(tmp_path, monkeypatch):
    """UC03Agent records latency_ms, updates tracer.compaction with masked rejection, and marks trace degraded."""
    from typing import Any, cast

    monkeypatch.setenv("LOCAL_TRACE_DIR", str(tmp_path / "traces"))
    close_all_checkpointers()
    db_file = tmp_path / "compaction_rejected_test.db"
    mem_mgr = ConversationMemoryManager("moc-mien-florist", db_path=db_file)

    store = Store("moc-mien-florist", ":memory:")
    http = TestClient(create_app("moc-mien-florist", store))
    api_client = BusinessApiClient("http://testserver", http_client=cast(Any, http), sleep=lambda _: None)
    ws = load_workspace("moc-mien-florist", api=api_client)
    gate = ConfirmationGate(PendingActionStore())
    guard = IdentityGuard()
    service = ToolService(ws, gate, guard)

    mock_llm = MagicMock()
    mock_bound = MagicMock()
    mock_llm.bind_tools.return_value = mock_bound
    # Return an invalid summary that omits required sections and verified phone
    mock_llm.invoke.return_value = AIMessage(content="Bản tóm tắt thiếu mục.")
    mock_bound.invoke.side_effect = [
        AIMessage(
            content="",
            tool_calls=[
                {
                    "name": "get_order",
                    "args": {"order_code": "MM10131", "phone": "0393826437"},
                    "id": "c1",
                }
            ],
        ),
        AIMessage(
            content="Dạ đơn hàng MM10131 của chị Quách Yến Thảo đang được giao ạ.",
            tool_calls=[],
        ),
    ]

    agent = UC03Agent(
        workspace_id="moc-mien-florist",
        llm=mock_llm,
        service=service,
        memory_manager=mem_mgr,
        compaction_threshold=1,
    )

    res = agent.run("Kiểm tra đơn MM10131 sđt 0393826437", session_id="sess-compact-reject", turn_id=1)
    assert res["compacted"] is False
    assert res["compaction"]["rejected"]
    assert res["compaction"]["latency_ms"] is not None and res["compaction"]["latency_ms"] >= 0.0
    assert res["trace"] is not None
    assert res["trace"]["status"] == "degraded"
    assert res["trace"]["compaction"]["compacted"] is False
    assert res["trace"]["compaction"]["latency_ms"] is not None
    assert "0393826437" not in str(res["trace"]["compaction"])

    from observability.trace_writer import flush_trace_writer

    flush_trace_writer()
    close_all_checkpointers()
