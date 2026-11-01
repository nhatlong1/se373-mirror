"""Automated Evaluation Runner for EV-MEMORY-02: Server Restart Persistence (Target: 100% Pass Rate)."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import MagicMock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend" / "src"))

from agents.uc03_agent.agent import UC03Agent  # noqa: E402
from langchain_core.messages import AIMessage, HumanMessage  # noqa: E402
from memory.checkpoint import close_all_checkpointers  # noqa: E402
from memory.manager import ConversationMemoryManager  # noqa: E402
from memory.sanitizer import scan_for_unmasked_pii  # noqa: E402
from memory.state import ConversationState  # noqa: E402

CASES_PATH = Path(__file__).resolve().parent / "cases.jsonl"


def load_eval_cases() -> list[dict]:
    cases = []
    with open(CASES_PATH, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("//"):
                cases.append(json.loads(line))
    return cases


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
    mock_bound.invoke.return_value = AIMessage(
        content="Dạ em đã kiểm tra và gửi thông tin đến anh/chị ạ.", tool_calls=[]
    )

    # Mock tool service workspace meta
    mock_service = MagicMock()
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

    result = agent.run(case["resume_message"], session_id=session_id)

    # Step 4: Verification of Acceptance Criteria
    # 1. Did it successfully resume from checkpointer?
    is_resumed_ok = result.get("is_resumed") is True

    # 2. Are expected verified entities preserved?
    verified = result.get("verified_info") or {}
    expected_keys = case.get("expect_verified", [])
    verified_ok = all(k in verified for k in expected_keys)

    # 3. Was guidance injected to avoid re-asking?
    call_args = mock_bound.invoke.call_args[0][0]
    sys_msgs = [m for m in call_args if m.type == "system"]
    no_reask_ok = any("TUYỆT ĐỐI KHÔNG hỏi lại" in m.content for m in sys_msgs)

    # 4. Zero unmasked PII in SQLite checkpoint
    db_state = mgr2.load_state(session_id)
    pii_violations = scan_for_unmasked_pii(db_state.model_dump())
    zero_pii_ok = len(pii_violations) == 0

    close_all_checkpointers()

    passed = is_resumed_ok and verified_ok and no_reask_ok and zero_pii_ok

    return {
        "id": case["id"],
        "passed": passed,
        "is_resumed": is_resumed_ok,
        "verified_ok": verified_ok,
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
