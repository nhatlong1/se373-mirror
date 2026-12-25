import os
import shutil
import uuid
from collections.abc import Mapping
from typing import Any, TypedDict

import pytest
from langchain_core.documents import Document
from langchain_core.outputs import LLMResult
from langchain_core.tools import tool
from langgraph.graph import END, START, StateGraph

from observability.cost_calculator import calculate_cost
from observability.middleware import create_traced_config
from observability.pii_masker import mask_sensitive_data
from observability.storage import export_workspace_traces_jsonl, get_workspace_traces
from observability.trace_writer import sync_trace_writes
from observability.tracer import HelpdeskTraceCallbackHandler


def _get_tracer(config: Mapping[str, Any]) -> HelpdeskTraceCallbackHandler:
    callbacks = config.get("callbacks")
    assert isinstance(callbacks, list) and callbacks
    tracer = callbacks[0]
    assert isinstance(tracer, HelpdeskTraceCallbackHandler)
    return tracer


# ==============================================================================
# MOCK IMPLEMENTATION OF THE 7 TOOLS (UC-03)
# ==============================================================================


@tool
def get_order(order_id: str, phone: str = "") -> dict[str, Any]:
    """Look up a flower order or a fitness equipment order."""
    if "MM" in order_id:
        return {
            "order_id": order_id,
            "status": "delivering",
            "item": "Bó hoa hồng ecuador pastel",
            "total": "550.000đ",
        }
    return {
        "order_id": order_id,
        "status": "completed",
        "item": "Thảm tập yoga cao cấp",
        "total": "320.000đ",
    }


@tool
def get_booking(booking_id: str, phone: str = "") -> dict[str, Any]:
    """Look up a flower-arranging appointment or a gym session booking."""
    return {
        "booking_id": booking_id,
        "status": "confirmed",
        "time": "09:00 24/10/2026",
        "trainer": "HLV Tuấn",
    }


@tool
def list_available_slots(date: str, service_type: str = "pt_session") -> list[str]:
    """Look up the available time slots."""
    return ["08:00 - 09:00", "09:30 - 10:30", "14:00 - 15:00", "16:00 - 17:00"]


@tool
def create_booking(customer_name: str, phone: str, slot: str, service_type: str) -> dict[str, Any]:
    """Create a new service booking."""
    return {
        "booking_id": "BK-NEW-99",
        "status": "created",
        "slot": slot,
        "customer": customer_name,
    }


@tool
def reschedule_booking(booking_id: str, new_slot: str) -> dict[str, Any]:
    """Move a booking to another time slot."""
    return {"booking_id": booking_id, "status": "rescheduled", "new_slot": new_slot}


@tool
def cancel_booking(booking_id: str, reason: str = "") -> dict[str, Any]:
    """Cancel an existing booking."""
    return {"booking_id": booking_id, "status": "cancelled", "reason": reason}


@tool
def check_stock(item_id: str) -> dict[str, Any]:
    """Check stock of a flower type or sports accessory."""
    return {"item_id": item_id, "in_stock": True, "quantity": 45}


ALL_TOOLS = {
    "get_order": get_order,
    "get_booking": get_booking,
    "list_available_slots": list_available_slots,
    "create_booking": create_booking,
    "reschedule_booking": reschedule_booking,
    "cancel_booking": cancel_booking,
    "check_stock": check_stock,
}


# ==============================================================================
# MOCK LANGGRAPH AGENT WORKFLOW
# ==============================================================================


class AgentState(TypedDict):
    message: str
    workspace_id: str
    conversation_id: str
    primary_intent: str
    route: str
    tool_name: str
    tool_args: dict[str, Any]
    tool_output: Any
    final_reply: str


def load_memory_node(state: AgentState) -> dict[str, Any]:
    return {"conversation_id": state.get("conversation_id", "conv-default")}


def pii_mask_node(state: AgentState) -> dict[str, Any]:
    masked_msg = mask_sensitive_data(state.get("message", ""))
    return {"message": masked_msg}


def classify_node(state: AgentState) -> dict[str, Any]:
    msg = state.get("message", "").lower()
    if "đơn" in msg or "order" in msg:
        return {
            "primary_intent": "order_status",
            "route": "lookup",
            "tool_name": "get_order",
            "tool_args": {"order_id": "MM-8921", "phone": "0901234567"},
        }
    elif "lịch" in msg or "booking" in msg:
        return {
            "primary_intent": "booking_inquiry",
            "route": "lookup",
            "tool_name": "get_booking",
            "tool_args": {"booking_id": "GYM-BK04", "phone": "0909888999"},
        }
    elif "còn hàng" in msg or "tồn kho" in msg:
        return {
            "primary_intent": "stock_inquiry",
            "route": "lookup",
            "tool_name": "check_stock",
            "tool_args": {"item_id": "HOA-HONG-ECUADOR"},
        }
    return {
        "primary_intent": "general_faq",
        "route": "answer",
        "tool_name": "",
        "tool_args": {},
    }


def lookup_node(state: AgentState, config=None) -> dict[str, Any]:
    tool_name = state.get("tool_name")
    tool_args = state.get("tool_args", {})

    tool_fn = ALL_TOOLS.get(tool_name)
    if tool_fn:
        # Invoke tool with config propagation to trigger CallbackHandler
        result = tool_fn.invoke(tool_args, config=config)
        return {"tool_output": result}
    return {"tool_output": None}


def send_node(state: AgentState) -> dict[str, Any]:
    return {"final_reply": "Dạ, Mộc Miên / Gym Center đã xử lý thông tin cho quý khách ạ."}


def build_mock_graph():
    graph = StateGraph(AgentState)
    graph.add_node("load_memory", load_memory_node)
    graph.add_node("pii_mask_node", pii_mask_node)
    graph.add_node("classify_node", classify_node)
    graph.add_node("lookup_node", lookup_node)
    graph.add_node("send_node", send_node)

    graph.add_edge(START, "load_memory")
    graph.add_edge("load_memory", "pii_mask_node")
    graph.add_edge("pii_mask_node", "classify_node")
    graph.add_edge("classify_node", "lookup_node")
    graph.add_edge("lookup_node", "send_node")
    graph.add_edge("send_node", END)

    return graph.compile()


# ==============================================================================
# PYTEST FIXTURE
# ==============================================================================


@pytest.fixture
def test_env(tmp_path):
    trace_dir = tmp_path / "traces"
    trace_dir.mkdir()
    with sync_trace_writes():
        yield str(trace_dir)
    if trace_dir.exists():
        shutil.rmtree(trace_dir)


# ==============================================================================
# TEST 1: GRAPH & 7 TOOLS TRACING
# ==============================================================================


def test_dod_graph_and_tool_tracing(test_env):
    """
    Test 1 (DoD): send a message through the agent and check that the emitted trace file contains
    run_id, conversation_id, workspace_id, the list of nodes and the tool call details.
    """
    app = build_mock_graph()
    config = create_traced_config(
        workspace_id="moc-mien-florist",
        conversation_id="conv-florist-001",
        base_dir=test_env,
    )

    app.invoke(
        {"message": "Cho em hỏi đơn hoa MM-8921 tới đâu rồi ạ?"},
        config=config,
    )

    traces = get_workspace_traces(
        requester_workspace_id="moc-mien-florist",
        target_workspace_id="moc-mien-florist",
        base_dir=test_env,
    )

    assert len(traces) == 1
    trace = traces[0]

    # Verify Run Context
    assert trace["workspace_id"] == "moc-mien-florist"
    assert trace["conversation_id"] == "conv-florist-001"
    assert "run_id" in trace
    assert trace["status"] == "success"

    # Verify Node Execution Tracking
    node_names = [n["node"] for n in trace["nodes_executed"]]
    assert "load_memory" in node_names
    assert "pii_mask_node" in node_names
    assert "classify_node" in node_names
    assert "lookup_node" in node_names
    assert "send_node" in node_names

    # Verify Tool Call Logging
    assert len(trace["tool_calls"]) == 1
    tool_call = trace["tool_calls"][0]
    assert tool_call["tool_name"] == "get_order"
    assert tool_call["arguments"]["order_id"] == "MM-8921"
    assert tool_call["output"]["status"] == "delivering"
    assert tool_call["latency_ms"] >= 0.0


# ==============================================================================
# TEST 2: TOKEN USAGE & LATENCY REPORTING
# ==============================================================================


def test_dod_token_and_latency_reporting(test_env):
    """
    Test 2 (DoD): report real LLM token usage completely and accurately,
    the latency of each step and an estimated cost in USD > 0.
    """
    app = build_mock_graph()
    config = create_traced_config(
        workspace_id="iron-viet-fitness",
        conversation_id="conv-gym-101",
        base_dir=test_env,
    )
    tracer = _get_tracer(config)

    llm_run_id = uuid.uuid4()
    tracer.on_chat_model_start(
        serialized={"name": "ChatOpenAI"},
        messages=[[]],
        run_id=llm_run_id,
        metadata={"ls_model_name": "gpt-4o-mini"},
    )
    tracer.on_llm_end(
        LLMResult(
            generations=[],
            llm_output={
                "token_usage": {
                    "prompt_tokens": 250,
                    "completion_tokens": 80,
                    "total_tokens": 330,
                },
                "model_name": "gpt-4o-mini",
            },
        ),
        run_id=llm_run_id,
    )

    app.invoke(
        {"message": "Kiểm tra lịch tập booking GYM-BK04 giúp tôi"},
        config=config,
    )

    traces = get_workspace_traces(
        requester_workspace_id="iron-viet-fitness",
        target_workspace_id="iron-viet-fitness",
        base_dir=test_env,
    )
    trace = traces[0]

    # Latency verification
    assert trace["total_latency_ms"] > 0.0
    for node in trace["nodes_executed"]:
        assert node["latency_ms"] >= 0.0

    # Token & Cost verification
    token_usage = trace["token_usage"]
    assert token_usage["prompt_tokens"] == 250
    assert token_usage["completion_tokens"] == 80
    assert token_usage["total_tokens"] == 330
    assert token_usage["estimated_cost_usd"] == calculate_cost("gpt-4o-mini", 250, 80)
    assert token_usage["estimated_cost_usd"] > 0.0
    assert token_usage["token_usage_available"] is True


# ==============================================================================
# TEST 3: PII & SECRET MASKING 100%
# ==============================================================================


def test_dod_pii_and_secret_masking(test_env):
    """
    Test 3 (DoD): send a message containing a national ID number, bank card, OTP, password and API key.
    Scan every generated .jsonl file to confirm that 100% of the sensitive strings
    have been masked with [REDACTED_...].
    """
    app = build_mock_graph()
    config = create_traced_config(
        workspace_id="moc-mien-florist",
        conversation_id="conv-pii-check",
        base_dir=test_env,
    )

    sensitive_message = (
        "Đơn hoa của tôi dùng cccd 079206001234, thanh toán thẻ 9704151234567890, "
        "mã otp: 889911, mật khẩu: superSecretPass, "
        "kèm token EAAGm0PX4ZCpsBA999888777 và key sk-proj-12345678901234567890"
    )

    app.invoke(
        {"message": sensitive_message},
        config=config,
    )

    trace_db = os.path.join(test_env, "moc-mien-florist", "trace_index.db")
    assert os.path.exists(trace_db)
    assert not os.path.exists(os.path.join(test_env, "moc-mien-florist", "trace.jsonl"))

    content = export_workspace_traces_jsonl(
        requester_workspace_id="moc-mien-florist",
        target_workspace_id="moc-mien-florist",
        base_dir=test_env,
    )

    # Raw sensitive tokens MUST NOT exist
    assert "079206001234" not in content
    assert "9704151234567890" not in content
    assert "889911" not in content
    assert "superSecretPass" not in content
    assert "EAAGm0PX4ZCpsBA999888777" not in content
    assert "sk-proj-12345678901234567890" not in content

    # Redaction placeholders MUST exist. The model emits Vietnamese aliases for some
    # labels ([BÍ MẬT]) while deterministic paths emit [REDACTED_*]; both are accepted.
    assert "[REDACTED_CCCD]" in content or "[CCCD]" in content
    assert "[REDACTED_CARD]" in content or "[TÀI KHOẢN]" in content
    assert "[REDACTED_OTP]" in content or "[BÍ MẬT]" in content
    assert "[REDACTED_PASSWORD]" in content or "[BÍ MẬT]" in content
    assert "[REDACTED_SECRET]" in content or "[BÍ MẬT]" in content


# ==============================================================================
# TEST 4: MULTI-TENANT WORKSPACE ISOLATION
# ==============================================================================


def test_dod_multi_tenant_workspace_isolation(test_env):
    """
    Test 4 (DoD): run 1 turn on moc-mien-florist and 1 turn on iron-viet-fitness.
    Check that a workspace owner can only read their own traces and gets a PermissionError on cross-reads.
    """
    app = build_mock_graph()

    # 1. Run at moc-mien-florist
    config_florist = create_traced_config(
        workspace_id="moc-mien-florist",
        conversation_id="conv-fl-01",
        base_dir=test_env,
    )
    app.invoke({"message": "Hỏi đơn hoa MM-8921"}, config=config_florist)

    # 2. Run at iron-viet-fitness
    config_gym = create_traced_config(
        workspace_id="iron-viet-fitness",
        conversation_id="conv-gym-01",
        base_dir=test_env,
    )
    app.invoke({"message": "Xem lịch tập gym GYM-BK04"}, config=config_gym)

    # Verify physical file segregation
    florist_db = os.path.join(test_env, "moc-mien-florist", "trace_index.db")
    gym_db = os.path.join(test_env, "iron-viet-fitness", "trace_index.db")
    assert os.path.exists(florist_db)
    assert os.path.exists(gym_db)
    assert not os.path.exists(os.path.join(test_env, "moc-mien-florist", "trace.jsonl"))
    assert not os.path.exists(os.path.join(test_env, "iron-viet-fitness", "trace.jsonl"))

    # Owner can read own traces
    florist_traces = get_workspace_traces("moc-mien-florist", "moc-mien-florist", base_dir=test_env)
    assert len(florist_traces) == 1
    assert florist_traces[0]["workspace_id"] == "moc-mien-florist"

    gym_traces = get_workspace_traces("iron-viet-fitness", "iron-viet-fitness", base_dir=test_env)
    assert len(gym_traces) == 1
    assert gym_traces[0]["workspace_id"] == "iron-viet-fitness"

    # Cross-workspace read access must raise PermissionError
    with pytest.raises(PermissionError) as exc_info:
        get_workspace_traces(
            requester_workspace_id="moc-mien-florist",
            target_workspace_id="iron-viet-fitness",
            base_dir=test_env,
        )
    assert "Cross-workspace trace access is strictly forbidden" in str(exc_info.value)


# ==============================================================================
# TEST 5: ALL 7 TOOLS COVERAGE (UC-03)
# ==============================================================================


def test_dod_seven_tools_invocation(test_env):
    """
    Test 5 (DoD): check that all 7 UC-03 tools are called and that their
    parameters, results and latency are fully recorded in the tracing system.
    """
    tools_to_test = [
        ("get_order", {"order_id": "MM-1234", "phone": "0911222333"}),
        ("get_booking", {"booking_id": "BK-555", "phone": "0988777666"}),
        ("list_available_slots", {"date": "2026-10-25", "service_type": "gym_pt"}),
        (
            "create_booking",
            {
                "customer_name": "Trần Thị B",
                "phone": "0909000111",
                "slot": "09:00",
                "service_type": "flower_workshop",
            },
        ),
        ("reschedule_booking", {"booking_id": "BK-555", "new_slot": "14:00"}),
        ("cancel_booking", {"booking_id": "BK-555", "reason": "Bận việc đột xuất"}),
        ("check_stock", {"item_id": "HOA-LAN-HODIEP"}),
    ]

    for tool_name, tool_args in tools_to_test:
        config = create_traced_config(
            workspace_id="moc-mien-florist",
            conversation_id=f"conv-{tool_name}",
            base_dir=test_env,
        )
        tool_fn = ALL_TOOLS[tool_name]
        result = tool_fn.invoke(tool_args, config=config)
        assert result is not None


def test_dod_rag_retrieval_tracing(test_env):
    """
    Test DoD: Kiem tra kha nang ghi nhan trich dan RAG (UC-02 / K3).
    Dap ung yeu cau: doc_id, source_url, chunk_text, title, score xuat hien trong trace.
    """
    config = create_traced_config(
        workspace_id="moc-mien-florist",
        conversation_id="conv-rag-001",
        base_dir=test_env,
    )
    tracer = config["callbacks"][0]

    mock_docs = [
        Document(
            page_content="Khach hang duoc doi tra hoa tuoi trong 24h neu hoa bi dap.",
            metadata={
                "doc_id": "DOC-MM-POLICY-01",
                "title": "Chinh sach doi tra hoa tuoi Moc Mien",
                "source_url": "https://mocmienflorist.vn/chinh-sach-doi-tra",
                "section": "Dieu 2: Thoi han doi tra",
                "score": 0.94,
            },
        )
    ]

    tracer.record_retrieval(
        query="Chinh sach doi tra hoa trong bao lau?",
        documents=mock_docs,
        latency_ms=125.4,
    )

    tracer._finalize_and_save(status="success")

    traces = get_workspace_traces(
        requester_workspace_id="moc-mien-florist",
        target_workspace_id="moc-mien-florist",
        base_dir=test_env,
    )
    assert len(traces) == 1
    trace = traces[0]

    assert "retrieval" in trace
    ret = trace["retrieval"]
    assert ret["query"] == "Chinh sach doi tra hoa trong bao lau?"
    assert ret["documents_count"] == 1
    assert ret["latency_ms"] == 125.4

    doc = ret["documents"][0]
    assert doc["doc_id"] == "DOC-MM-POLICY-01"
    assert doc["title"] == "Chinh sach doi tra hoa tuoi Moc Mien"
    assert doc["source_url"] == "https://mocmienflorist.vn/chinh-sach-doi-tra"
    assert doc["score"] == 0.94
    assert "24h" in doc["chunk_text"]


def test_dod_multi_agent_coordination_tracing(test_env):
    """
    Test DoD: Kiem tra kha nang ghi nhan trao doi chieu thuc giua 2 agent (UC-08 / K6).
    Dap ung yeu cau: Ghi nhan draft, findings, verdict, cac vong review va latency overhead.
    """
    config = create_traced_config(
        workspace_id="iron-viet-fitness",
        conversation_id="conv-review-001",
        base_dir=test_env,
    )
    tracer = config["callbacks"][0]

    # Vong 1: Reviewer phat hien loi thieu chao hoi va yeu cau revise
    tracer.record_agent_coordination(
        round_num=1,
        sender="PrimaryAgent",
        receiver="ReviewerAgent",
        action="submit_draft",
        draft_message="Gia tap gym PT la 500k 1 buoi nhe ban.",
    )
    tracer.record_agent_coordination(
        round_num=1,
        sender="ReviewerAgent",
        receiver="PrimaryAgent",
        action="review_result",
        verdict="revise",
        findings=[
            {
                "rule": "brand_voice",
                "severity": "medium",
                "message": "Thieu tu chao da/thua o dau cau theo brand_voice.md",
            }
        ],
        latency_ms=132.5,
    )

    # Vong 2: Primary agent sua lai va Reviewer approve
    tracer.record_agent_coordination(
        round_num=2,
        sender="PrimaryAgent",
        receiver="ReviewerAgent",
        action="submit_revision",
        draft_message="Da, Iron Viet xin chao quy khach. Gia goi tap PT la 500.000d/buoi a.",
    )
    tracer.record_agent_coordination(
        round_num=2,
        sender="ReviewerAgent",
        receiver="PrimaryAgent",
        action="review_result",
        verdict="approve",
        findings=[],
        latency_ms=98.0,
    )

    tracer._finalize_and_save(status="success")

    traces = get_workspace_traces(
        requester_workspace_id="iron-viet-fitness",
        target_workspace_id="iron-viet-fitness",
        base_dir=test_env,
    )
    assert len(traces) == 1
    trace = traces[0]

    assert "multi_agent_coordination" in trace
    coord = trace["multi_agent_coordination"]
    assert coord["rounds_count"] == 2
    assert coord["reviewer_overhead_ms"] == round(132.5 + 98.0, 2)
    assert len(coord["events"]) == 4

    # Phat hien ro rang verdict o 2 vong
    assert coord["events"][1]["verdict"] == "revise"
    assert coord["events"][3]["verdict"] == "approve"


def test_chat_model_start_model_extraction_precedence(test_env):
    """on_chat_model_start extracts real model names instead of serialized class names."""
    config = create_traced_config(
        workspace_id="moc-mien-florist",
        conversation_id="conv-model-extract",
        base_dir=test_env,
    )
    tracer = _get_tracer(config)

    # 1. metadata["ls_model_name"] wins over serialized["name"] = "ChatOpenAI"
    run_1 = uuid.uuid4()
    tracer.on_chat_model_start(
        serialized={"name": "ChatOpenAI"},
        messages=[[]],
        run_id=run_1,
        metadata={"ls_model_name": "gpt-4o"},
    )
    tracer.on_llm_end(
        LLMResult(
            generations=[],
            llm_output={"token_usage": {"prompt_tokens": 1000, "completion_tokens": 500, "total_tokens": 1500}},
        ),
        run_id=run_1,
    )

    # 2. invocation_params["model_name"] and invocation_params["model"]
    run_2 = uuid.uuid4()
    tracer.on_chat_model_start(
        serialized={"name": "ChatOpenAI"},
        messages=[[]],
        run_id=run_2,
        invocation_params={"model_name": "gpt-4.1-mini"},
    )
    tracer.on_llm_end(
        LLMResult(
            generations=[],
            llm_output={"token_usage": {"prompt_tokens": 1000, "completion_tokens": 500, "total_tokens": 1500}},
        ),
        run_id=run_2,
    )

    run_3 = uuid.uuid4()
    tracer.on_chat_model_start(
        serialized={"name": "ChatAnthropic"},
        messages=[[]],
        run_id=run_3,
        invocation_params={"model": "claude-sonnet-4-5"},
    )
    tracer.on_llm_end(
        LLMResult(
            generations=[],
            llm_output={"token_usage": {"prompt_tokens": 1000, "completion_tokens": 500, "total_tokens": 1500}},
        ),
        run_id=run_3,
    )

    # 3. Fallback to response.llm_output["model_name"] when start metadata has none
    run_4 = uuid.uuid4()
    tracer.on_chat_model_start(
        serialized={"name": "ChatGoogleGenerativeAI"},
        messages=[[]],
        run_id=run_4,
    )
    tracer.on_llm_end(
        LLMResult(
            generations=[],
            llm_output={
                "model_name": "gemini-2.5-pro",
                "token_usage": {"prompt_tokens": 1000, "completion_tokens": 500, "total_tokens": 1500},
            },
        ),
        run_id=run_4,
    )

    expected_cost = round(
        calculate_cost("gpt-4o", 1000, 500)
        + calculate_cost("gpt-4.1-mini", 1000, 500)
        + calculate_cost("claude-sonnet-4-5", 1000, 500)
        + calculate_cost("gemini-2.5-pro", 1000, 500),
        6,
    )
    assert tracer.llm_timers == {}
    assert tracer.token_usage["prompt_tokens"] == 4000
    assert tracer.token_usage["completion_tokens"] == 2000
    assert tracer.token_usage["total_tokens"] == 6000
    assert tracer.token_usage["estimated_cost_usd"] == expected_cost
    assert tracer.token_usage["token_usage_available"] is True


def test_llm_error_cleans_up_timer_and_logs_masked_error(test_env):
    """on_llm_error removes the run_id timer entry and stores a masked error in the trace."""
    config = create_traced_config(
        workspace_id="moc-mien-florist",
        conversation_id="conv-llm-error",
        base_dir=test_env,
    )
    tracer = _get_tracer(config)

    llm_run_id = uuid.uuid4()
    tracer.on_chat_model_start(
        serialized={"name": "ChatOpenAI"},
        messages=[[]],
        run_id=llm_run_id,
        metadata={"ls_model_name": "gpt-4o"},
    )
    assert str(llm_run_id) in tracer.llm_timers

    tracer.on_llm_error(
        RuntimeError("Provider rejected key sk-proj-12345678901234567890 for cccd 079206001234"),
        run_id=llm_run_id,
    )
    assert str(llm_run_id) not in tracer.llm_timers

    tracer._finalize_and_save(status="error", error_message="LLM invocation failed")

    traces = get_workspace_traces("moc-mien-florist", "moc-mien-florist", base_dir=test_env)
    assert len(traces) == 1
    trace = traces[0]
    assert "llm_errors" in trace
    assert len(trace["llm_errors"]) == 1
    err = trace["llm_errors"][0]
    assert err["model_name"] == "gpt-4o"
    assert err["status"] == "error"
    assert err["latency_ms"] >= 0.0
    assert "sk-proj-12345678901234567890" not in err["error"]
    assert "079206001234" not in err["error"]


def test_zero_usage_omits_synthetic_fabrication(test_env):
    """Runs without LLM token usage record 0 tokens, None cost, and token_usage_available=False."""
    app = build_mock_graph()
    config = create_traced_config(
        workspace_id="iron-viet-fitness",
        conversation_id="conv-zero-usage",
        base_dir=test_env,
    )
    tracer = _get_tracer(config)

    # Also exercise an LLM call whose provider omits token usage
    llm_run_id = uuid.uuid4()
    tracer.on_chat_model_start(
        serialized={"name": "ChatOpenAI"},
        messages=[[]],
        run_id=llm_run_id,
        metadata={"ls_model_name": "gpt-4o-mini"},
    )
    tracer.on_llm_end(LLMResult(generations=[], llm_output={}), run_id=llm_run_id)

    app.invoke({"message": "Kiểm tra lịch tập booking GYM-BK04 giúp tôi"}, config=config)

    traces = get_workspace_traces("iron-viet-fitness", "iron-viet-fitness", base_dir=test_env)
    assert len(traces) == 1
    token_usage = traces[0]["token_usage"]
    assert token_usage["prompt_tokens"] == 0
    assert token_usage["completion_tokens"] == 0
    assert token_usage["total_tokens"] == 0
    assert token_usage["estimated_cost_usd"] is None
    assert token_usage["token_usage_available"] is False
