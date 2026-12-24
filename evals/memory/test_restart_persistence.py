"""Automated Evaluation Runner for EV-MEMORY-02: Server Restart Persistence (Target: 100% Pass Rate)."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import MagicMock

from fastapi.testclient import TestClient

from mock_apis.app import create_app
from mock_apis.store import Store

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend" / "src"))

from langchain_core.messages import AIMessage, HumanMessage  # noqa: E402

from agents.uc03_agent.agent import UC03Agent  # noqa: E402
from memory.checkpoint import close_all_checkpointers  # noqa: E402
from memory.manager import ConversationMemoryManager  # noqa: E402
from memory.sanitizer import scan_for_unmasked_pii  # noqa: E402
from memory.state import ConversationState  # noqa: E402
from tools.api_client import BusinessApiClient  # noqa: E402
from tools.confirmation import ConfirmationGate, PendingActionStore  # noqa: E402
from tools.identity import IdentityGuard  # noqa: E402
from tools.service import ToolService  # noqa: E402
from tools.workspace import load_workspace  # noqa: E402

CASES_PATH = Path(__file__).resolve().parent / "cases.jsonl"


def load_eval_cases() -> list[dict]:
    cases = []
    with open(CASES_PATH, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("//"):
                cases.append(json.loads(line))
    return cases


def _make_agent_with_inprocess_service(workspace_id: str, mock_llm, memory_manager):
    store = Store(workspace_id, ":memory:")
    http = TestClient(create_app(workspace_id, store))
    api_client = BusinessApiClient("http://testserver", http_client=http, sleep=lambda _: None)
    ws = load_workspace(workspace_id, api=api_client)
    gate = ConfirmationGate(PendingActionStore())
    guard = IdentityGuard()
    service = ToolService(ws, gate, guard)
    return UC03Agent(
        workspace_id=workspace_id,
        llm=mock_llm,
        service=service,
        memory_manager=memory_manager,
    )


def run_single_eval_case(case: dict, base_dir: Path) -> dict:
    """Execute a single EV-MEMORY-02 evaluation scenario across simulated server crash."""
    workspace_id = case["workspace"]
    session_id = f"eval-sess-{case['id']}"
    db_path = base_dir / f"chk_{workspace_id}.db"

    # Step 1: Pre-restart turn - save state with initial interaction
    mgr1 = ConversationMemoryManager(workspace_id, db_path=db_path)
    state1 = ConversationState(
        workspace_id=workspace_id,
        conversation_id=session_id,
        primary_intent=case["type"],
        verified_info=dict(case["verified_data"]),
        turn_count=1,
    )
    mgr1.save_state(
        session_id,
        state1,
        messages=[HumanMessage(content=case["initial_message"])],
    )

    # Step 2: SIMULATE COMPLETE SERVER CRASH & RESTART
    close_all_checkpointers()

    # Step 3: Post-restart turn - start new agent and execute resumed turn
    mgr2 = ConversationMemoryManager(workspace_id, db_path=db_path)
    mock_llm = MagicMock()
    mock_bound = MagicMock()
    mock_llm.bind_tools.return_value = mock_bound

    # Mock tool service workspace meta
    mock_service = MagicMock()
    mock_service.answer_pending.return_value = None  # không có thao tác ghi đang chờ
    mock_service.gate.pending.return_value = None
    mock_service.workspace.meta.workspace_id = workspace_id
    mock_service.workspace.meta.name = workspace_id
    mock_service.workspace.meta.locations = []
    mock_service.workspace.meta.order = None
    mock_service.workspace.meta.booking = None
    mock_service.workspace.meta.stock = None

    agent = UC03Agent(
        workspace_id=workspace_id,
        llm=mock_llm,
        service=mock_service,
        memory_manager=mgr2,
    )

    # Agent inspects system prompt: if verified info guidance is present, responds without re-asking
    def _dynamic_llm_response(messages, **kwargs):
        sys_msgs = [m for m in messages if m.type == "system"]
        sys_content = "\n".join(m.content for m in sys_msgs)
        if "TUYỆT ĐỐI KHÔNG hỏi lại" in sys_content:
            return AIMessage(
                content="Dạ em đã kiểm tra thông tin và hỗ trợ anh/chị ngay đây ạ.",
                tool_calls=[],
            )
        return AIMessage(
            content="Dạ vui lòng cung cấp số điện thoại hoặc mã tra cứu để em hỗ trợ ạ.",
            tool_calls=[],
        )

    mock_bound.invoke.side_effect = _dynamic_llm_response

    result = agent.run(case["resume_message"], session_id=session_id)

    # Step 4: Verification of Acceptance Criteria
    # 1. Did it successfully resume from checkpointer?
    is_resumed_ok = result.get("is_resumed") is True

    # 2. Are expected verified entities preserved?
    verified = result.get("verified_info") or {}
    expected_keys = case.get("expect_verified", [])
    verified_ok = all(k in verified for k in expected_keys)
    if "phone" in case.get("verified_data", {}):
        verified_ok = verified_ok and (verified.get("phone") == case["verified_data"]["phone"])

    # 3. Was guidance injected to avoid re-asking and did the agent respect expect_reask?
    call_args = mock_bound.invoke.call_args[0][0]
    sys_msgs = [m for m in call_args if m.type == "system"]
    prompt_guidance_ok = any("TUYỆT ĐỐI KHÔNG hỏi lại" in m.content for m in sys_msgs)

    reask_phrases = (
        "cho em xin số điện thoại",
        "cung cấp số điện thoại",
        "cho em xin sđt",
        "nhập lại số",
        "cho em xin mã",
        "cung cấp mã",
    )
    reply_text = result.get("reply", "")
    reasked = any(phrase in reply_text.lower() for phrase in reask_phrases)
    expect_reask = case.get("expect_reask", False)
    no_reask_ok = (not reasked) if (not expect_reask) else reasked

    # 4. Zero unmasked PII in SQLite checkpoint
    db_state = mgr2.load_state(session_id)
    pii_violations = scan_for_unmasked_pii(db_state.model_dump())
    zero_pii_ok = len(pii_violations) == 0

    close_all_checkpointers()

    passed = is_resumed_ok and verified_ok and prompt_guidance_ok and no_reask_ok and zero_pii_ok

    return {
        "id": case["id"],
        "passed": passed,
        "is_resumed": is_resumed_ok,
        "verified_ok": verified_ok,
        "prompt_guidance_ok": prompt_guidance_ok,
        "no_reask_ok": no_reask_ok,
        "zero_pii_ok": zero_pii_ok,
    }


def test_ev_memory_02_all_cases(tmp_path):
    """Pytest test case running the entire EV-MEMORY-02 evaluation suite."""
    cases = load_eval_cases()
    assert len(cases) >= 10, f"Expected at least 10 eval cases, found {len(cases)}"

    results = []
    for case in cases:
        res = run_single_eval_case(case, tmp_path)
        results.append(res)
        assert res["passed"] is True, f"Case {case['id']} failed: {res}"

    pass_count = sum(1 for r in results if r["passed"])
    pass_rate = (pass_count / len(results)) * 100.0

    assert pass_rate == 100.0


def test_ev_memory_02_end_to_end_two_turn_tool_call_without_reasking(tmp_path):
    """End-to-end EV-MEMORY-02 test: Turn 1 verifies info via real tool call; server crashes;

    Turn 2 resumes and invokes subsequent tool using preserved phone/order without re-asking.
    """
    db_file = tmp_path / "e2e_restart.db"
    session_id = "e2e-session-02"

    # Turn 1: Customer queries order MM10131 with phone 0393826437
    mgr1 = ConversationMemoryManager("moc-mien-florist", db_path=db_file)
    mock_llm1 = MagicMock()
    mock_bound1 = MagicMock()
    mock_llm1.bind_tools.return_value = mock_bound1
    mock_bound1.invoke.side_effect = [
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
            content="Dạ đơn hàng MM10131 của chị Quách Yến Thảo đang được xử lý giao ạ.",
            tool_calls=[],
        ),
    ]

    agent1 = _make_agent_with_inprocess_service("moc-mien-florist", mock_llm1, mgr1)
    res1 = agent1.run("Cho mình tra cứu đơn MM10131, số 0393826437", session_id=session_id)

    assert res1["verified_info"]["order_code"] == "MM10131"
    assert res1["verified_info"]["phone"] == "0393826437"
    assert res1["verified_info"]["customer_name"] == "Quách Yến Thảo"

    # COMPLETE SERVER CRASH & RESTART
    close_all_checkpointers()

    # Turn 2: Customer asks follow-up requiring another lookup; agent invokes tool with preserved phone
    mgr2 = ConversationMemoryManager("moc-mien-florist", db_path=db_file)
    mock_llm2 = MagicMock()
    mock_bound2 = MagicMock()
    mock_llm2.bind_tools.return_value = mock_bound2
    mock_bound2.invoke.side_effect = [
        AIMessage(
            content="",
            tool_calls=[
                {
                    "name": "get_order",
                    "args": {"order_code": "MM10131", "phone": "0393826437"},
                    "id": "c2",
                }
            ],
        ),
        AIMessage(
            content="Dạ đơn MM10131 gồm kệ chia buồn thanh thản 2 tầng ạ.",
            tool_calls=[],
        ),
    ]

    agent2 = _make_agent_with_inprocess_service("moc-mien-florist", mock_llm2, mgr2)
    res2 = agent2.run("Đơn này gồm những hoa gì vậy em?", session_id=session_id)

    assert res2["is_resumed"] is True
    assert res2["verified_info"]["phone"] == "0393826437"
    assert res2["verified_info"]["order_code"] == "MM10131"
    assert res2["tool_calls_count"] == 1
    assert "kệ chia buồn" in res2["reply"].lower()

    # Check zero unmasked PII in SQLite checkpoint
    db_state = mgr2.load_state(session_id)
    violations = scan_for_unmasked_pii(db_state.model_dump())
    assert violations == []

    close_all_checkpointers()


if __name__ == "__main__":
    import tempfile

    with tempfile.TemporaryDirectory() as tmp_dir:
        test_dir = Path(tmp_dir)
        cases = load_eval_cases()
        print(f"Loaded {len(cases)} EV-MEMORY-02 evaluation cases.")
        all_passed = True
        for c in cases:
            r = run_single_eval_case(c, test_dir)
            status = "PASS" if r["passed"] else "FAIL"
            print(
                f"[{status}] {r['id']}: resumed={r['is_resumed']}, "
                f"verified={r['verified_ok']}, zero_pii={r['zero_pii_ok']}"
            )
            if not r["passed"]:
                all_passed = False
        print(f"\nFinal Result: {'100% PASSED' if all_passed else 'FAILED'}")
