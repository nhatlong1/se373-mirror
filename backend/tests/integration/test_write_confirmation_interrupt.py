"""DoD of the confirmation gate using the LangGraph interrupt, at the UC03Agent level (BizCare §3.5, §4.3).

The LLM here is a pre-written script: whether to write is decided by the gate's CODE, so the test measures exactly
that code, not LLM quality. The API is the real Mộc Miên mock. The agent is built exactly as in chat.py (new for
each message, no service passed in), so a "restart" just closes the connection and rebuilds; the last test kills
the real process.

    EV-ORDER-02  book a free slot: ask for confirmation, then write
    EV-ORDER-03  move to a full slot: no overwrite, the tool reports an error, the agent tells the customer
    EV-ORDER-07  slot taken in the meantime: no overwrite, the tool reports an error, the agent tells the customer
"""

import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from langchain_core.messages import AIMessage, ToolMessage

import agents.uc03_agent.agent as agent_module
from agents.uc03_agent.agent import UC03Agent
from memory.checkpoint import close_all_checkpointers
from memory.compaction import ContextSummary
from tools.workspace import load_workspace

WS = "moc-mien-florist"
pytestmark = pytest.mark.slow
WRITE_TOOLS = {"create_booking", "reschedule_booking", "cancel_booking"}
CANCEL = {"booking_code": "TV2003", "phone": "0939111222"}
RESCHEDULE = {**CANCEL, "new_slot_id": "studio@2026-10-20T14:00"}
FULL_SLOT = "studio@2026-10-22T14:00"  # 2 tư vấn viên đều bận
CREATE = {
    "slot_id": "studio@2026-10-21T09:00",
    "customer": {"phone": "0909888777", "full_name": "Đỗ Thị Kiều Oanh"},
    "extra": {"event_type": "wedding", "event_date": "2026-12-20"},
}
SESSION = "sess-1"
WORKER = Path(__file__).with_name("write_gate_worker.py")
REPO_ROOT = Path(__file__).resolve().parents[3]


def calls(*steps: tuple[str, dict]) -> AIMessage:
    return AIMessage(
        content="",
        tool_calls=[
            {"name": name, "args": args, "id": f"call-{i}-{name}"}
            for i, (name, args) in enumerate(steps)
        ],
    )


def says(text: str) -> AIMessage:
    return AIMessage(content=text)


class ScriptedModel:
    """Reply per the script and check that the history sent to the LLM follows the protocol the real API requires."""

    def __init__(self, *replies: AIMessage) -> None:
        self.replies = list(replies)
        self.requests: list[list] = []

    def bind_tools(self, tools):
        return self

    def invoke(self, messages, config=None):
        self.requests.append(list(messages))
        answered = {m.tool_call_id for m in messages if isinstance(m, ToolMessage)}
        for message in messages:
            for call in getattr(message, "tool_calls", None) or []:
                assert call["id"] in answered, f"tool_call chưa có trả lời: {call}"
        assert self.replies, "LLM bị gọi nhiều hơn kịch bản"
        return self.replies.pop(0)

    def last_tool_result(self) -> dict:
        last = [m for m in self.requests[-1] if isinstance(m, ToolMessage)][-1]
        return json.loads(last.content)


@pytest.fixture(autouse=True)
def pii_tracer_offline(monkeypatch):
    """Do not wait for the PII-Tracer server on every string: use the regex fallback, which is instant."""

    def unreachable():
        raise ConnectionError("PII-Tracer offline")

    monkeypatch.setattr("utils.pii_mask._get_client", unreachable)


@pytest.fixture()
def world(mock_api, monkeypatch, tmp_path):
    api, store = mock_api(WS)
    monkeypatch.setenv("LOCAL_TRACE_DIR", str(tmp_path / "traces"))
    monkeypatch.setattr(
        agent_module, "load_workspace", lambda ws: load_workspace(ws, api=api)
    )
    writes: list[tuple[str, dict]] = []

    def record(request):
        if request.url.path.strip("/") in WRITE_TOOLS:
            body = json.loads(request.content or b"{}")
            if "dry_run" not in body:
                writes.append((request.url.path, body))

    api._http.event_hooks["request"].append(record)

    def agent(*replies: AIMessage) -> tuple[UC03Agent, ScriptedModel]:
        llm = ScriptedModel(*replies)
        return UC03Agent(workspace_id=WS, llm=llm), llm

    return SimpleNamespace(
        api=api, store=store, writes=writes, agent=agent, tmp_path=tmp_path
    )


def restart():
    close_all_checkpointers()


def run(world, message, *replies, session=SESSION):
    agent, llm = world.agent(*replies)
    return agent.run(message, session_id=session), llm


def saved_traces(world) -> list[dict]:
    path = world.tmp_path / "traces" / WS / "trace.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def assert_every_write_was_confirmed_first(traces: list[dict]) -> int:
    """BizCare §3.5.b item 4: every write has a customer confirmation turn in the trace before it runs."""
    ran = 0
    for trace in traces:
        confirmed = [
            c for c in trace.get("confirmations", []) if c["event"] == "confirm"
        ]
        for call in trace["tool_calls"]:
            if call["tool_name"] not in WRITE_TOOLS:
                continue
            output = call["output"]
            if output["status"] in ("confirmation_required", "slot_unavailable"):
                if output["status"] == "confirmation_required":
                    assert output["confirmation"]["status"] == "pending"
                continue
            ran += 1
            decision = output["confirmation"]
            assert decision["customer_message"], trace
            assert decision["decided_turn"] > decision["proposed_turn"], trace
            assert decision["action_id"] in [c["action_id"] for c in confirmed], trace
    return ran


# ======================================================================= EV-ORDER-02


def test_ev_order_02_asks_for_confirmation_then_writes(world):
    before = len(world.store.all("bookings"))

    asked, llm = run(
        world, "Đặt lịch tư vấn sáng 21/10 giúp chị", calls(("create_booking", CREATE))
    )
    assert asked["tool_calls_count"] == 1
    assert "xác nhận" in asked["reply"] and "đồng ý" in asked["reply"]
    assert "Đặt" in asked["reply"]  # đọc nguyên câu tóm tắt của tiệm
    assert world.writes == []
    assert len(world.store.all("bookings")) == before
    assert len(llm.requests) == 1  # dừng ngay, không cho LLM nói thêm gì sau đề xuất

    done, llm = run(world, "đồng ý", says("Dạ em đã đặt lịch xong ạ."))
    assert done["reply"] == "Dạ em đã đặt lịch xong ạ."
    assert done["tool_calls_count"] == 1
    assert llm.last_tool_result()["status"] == "done"
    assert len(world.writes) == 1
    assert (
        world.writes[0][1]["customer"]["phone"] == "0909888777"
    )  # SĐT thật tới được API
    assert len(world.store.all("bookings")) == before + 1


def test_trace_records_the_customer_confirmation_and_the_tool(world):
    run(world, "Huỷ lịch TV2003 sđt 0939111222", calls(("cancel_booking", CANCEL)))
    run(world, "ừ huỷ đi em", says("Dạ đã huỷ."))

    proposed, confirmed = saved_traces(world)
    assert proposed["confirmations"][0]["event"] == "proposed"
    assert proposed["confirmations"][0]["tool_name"] == "cancel_booking"
    assert proposed["tool_calls"][0]["output"]["status"] == "confirmation_required"

    event = confirmed["confirmations"][0]
    assert event["event"] == "confirm"
    assert event["customer_message"] == "ừ huỷ đi em"
    tool = confirmed["tool_calls"][0]
    assert tool["tool_name"] == "cancel_booking"
    assert tool["output"]["status"] == "done"
    assert tool["output"]["confirmation"]["customer_message"] == "ừ huỷ đi em"
    assert "0939111222" not in json.dumps(confirmed, ensure_ascii=False)
    assert assert_every_write_was_confirmed_first([proposed, confirmed]) == 1


# ======================================================================= EV-ORDER-03


def test_ev_order_03_full_slot_is_not_overwritten(world):
    before = world.store.booking("TV2003").start_at
    result, llm = run(
        world,
        "Đổi TV2003 sang 14h ngày 22/10",
        calls(("reschedule_booking", {**RESCHEDULE, "new_slot_id": FULL_SLOT})),
        says("Dạ khung đó đã kín, anh/chị chọn khung khác giúp em ạ."),
    )
    refused = llm.last_tool_result()
    assert refused["status"] == "slot_unavailable"
    assert refused["alternatives"]
    assert "kín" in result["reply"]  # không dừng chờ xác nhận: agent báo khách ngay
    assert world.writes == []
    assert world.store.booking("TV2003").start_at == before

    # Khách trả lời "ok" sau đó cũng không có gì để chạy.
    run(world, "ok", says("Dạ anh/chị chọn khung nào ạ?"))
    assert world.writes == []
    assert world.store.booking("TV2003").start_at == before


# ======================================================================= EV-ORDER-07


def fill_slot(world, slot_id: str) -> None:
    """Another customer books out this slot, through the business's own API, while the first customer is awaiting confirmation."""
    for i in range(10):
        customer = {"phone": f"091234560{i}", "full_name": "Khách Khác"}
        resp = world.api.post(
            "/create_booking",
            {**CREATE, "slot_id": slot_id, "customer": customer},
            idempotent=False,
        )
        if not resp.ok:
            assert resp.error_code == "SLOT_UNAVAILABLE"
            return
    pytest.fail("không làm đầy được khung giờ")


def test_ev_order_07_slot_taken_while_waiting_is_not_overwritten(world):
    before = world.store.booking("TV2003").start_at
    asked, _ = run(
        world,
        "Đổi TV2003 sang 14h ngày 20/10",
        calls(("reschedule_booking", RESCHEDULE)),
    )
    assert "đồng ý" in asked["reply"]
    fill_slot(world, RESCHEDULE["new_slot_id"])
    writes_by_others = len(world.writes)

    result, llm = run(world, "đồng ý", says("Dạ khung này vừa có người đặt mất rồi ạ."))
    failed = llm.last_tool_result()
    assert failed["status"] == "slot_unavailable"  # tool báo lỗi
    assert failed["alternatives"]
    assert RESCHEDULE["new_slot_id"] not in [
        a["slot_id"] for a in failed["alternatives"]
    ]
    assert (
        result["reply"] == "Dạ khung này vừa có người đặt mất rồi ạ."
    )  # agent báo khách
    assert world.store.booking("TV2003").start_at == before  # không ghi đè
    assert (
        len(world.writes) == writes_by_others + 1
    )  # đã thử đúng một lần, không thử lại

    agent, _ = world.agent()
    assert [a.status for a in agent.service.gate.history(WS, SESSION)] == ["failed"]
    # Khách chọn khung khác: phải có đề xuất và xác nhận mới.
    alt = failed["alternatives"][0]["slot_id"]
    run(
        world,
        "vậy khung đó nhé",
        calls(("reschedule_booking", {**RESCHEDULE, "new_slot_id": alt})),
    )
    run(world, "ok", says("Dạ đã đổi."))
    assert world.store.booking("TV2003").start_at != before


# ======================================================================= trả lời mơ hồ / từ chối


def test_vague_reply_answers_the_question_and_asks_again(world):
    run(world, "Huỷ lịch TV2003 sđt 0939111222", calls(("cancel_booking", CANCEL)))

    result, llm = run(
        world,
        "ok nhưng mà có mất phí không em?",
        says("Dạ huỷ lịch này không mất phí ạ."),
    )
    assert world.writes == []
    assert result["reply"].startswith("Dạ huỷ lịch này không mất phí ạ.")
    assert (
        "TV2003" in result["reply"] and "đồng ý" in result["reply"]
    )  # code hỏi lại, LLM có quên cũng không sao
    system = llm.requests[0][0].content
    assert "CHƯA THỰC HIỆN" in system and "TV2003" in system
    agent, _ = world.agent()
    assert agent.memory.load_state(SESSION).next_step.startswith(
        "awaiting_confirmation:"
    )

    done, _ = run(world, "đồng ý", says("Dạ đã huỷ."))
    assert done["tool_calls_count"] == 1
    assert len(world.writes) == 1
    assert agent.memory.load_state(SESSION).next_step is None


def test_llm_repeating_the_same_call_on_a_vague_reply_asks_only_once(world):
    run(world, "Huỷ lịch TV2003", calls(("cancel_booking", CANCEL)))
    result, _ = run(world, "ừm để xem", calls(("cancel_booking", CANCEL)))
    assert result["reply"].count("xác nhận lại") == 1
    assert world.writes == []


def test_customer_changes_the_slot_instead_of_answering(world):
    run(world, "Đổi TV2003 sang 14h 20/10", calls(("reschedule_booking", RESCHEDULE)))
    other = {**RESCHEDULE, "new_slot_id": "studio@2026-10-20T15:30"}

    result, _ = run(world, "đổi sang 15h30 đi", calls(("reschedule_booking", other)))
    assert "15:30" in result["reply"]
    assert world.writes == []

    run(world, "ok", says("Dạ đã đổi."))
    assert [body["new_slot_id"] for _, body in world.writes] == [other["new_slot_id"]]


def test_changing_details_does_not_ask_again_for_the_verified_phone(world):
    run(
        world,
        "Đổi TV2003 sang 14h 20/10 sđt 0939111222",
        calls(("reschedule_booking", RESCHEDULE)),
    )
    _, llm = run(world, "có khung nào muộn hơn không em?", says("Dạ có khung 15:30 ạ."))
    system = llm.requests[0][0].content
    assert "THÔNG TIN ĐÃ XÁC MINH" in system and "0939111222" in system


def test_refusal_writes_nothing_and_tells_the_llm(world):
    run(world, "Huỷ lịch TV2003", calls(("cancel_booking", CANCEL)))
    result, llm = run(world, "thôi không huỷ nữa", says("Dạ em giữ nguyên lịch ạ."))
    assert llm.last_tool_result()["status"] == "declined"
    assert result["tool_calls_count"] == 0
    assert world.writes == []
    assert world.store.booking("TV2003").status == "confirmed"


def test_llm_calling_the_write_again_after_done_does_not_write_twice(world):
    run(world, "Huỷ lịch TV2003", calls(("cancel_booking", CANCEL)))
    result, llm = run(
        world, "ok", calls(("cancel_booking", CANCEL)), says("Dạ đã huỷ.")
    )
    assert llm.last_tool_result()["status"] == "done"
    assert result["reply"] == "Dạ đã huỷ."
    assert len(world.writes) == 1


# ======================================================================= restart


def test_restart_while_waiting_resumes_and_writes_once(world):
    first, _ = run(
        world, "Huỷ lịch TV2003 sđt 0939111222", calls(("cancel_booking", CANCEL))
    )
    assert "đồng ý" in first["reply"]
    restart()

    done, llm = run(world, "ừ huỷ đi em", says("Dạ đã huỷ."))
    assert llm.last_tool_result()["status"] == "done"
    assert done["is_resumed"] is True
    assert len(world.writes) == 1
    assert world.writes[0][1]["phone"] == "0939111222"
    assert world.store.booking("TV2003").status == "cancelled"
    restart()

    run(world, "ok", says("Dạ em cảm ơn anh/chị ạ."))
    assert len(world.writes) == 1  # 0 double-write


def test_vague_reply_after_restart_still_does_not_write(world):
    run(world, "Huỷ lịch TV2003", calls(("cancel_booking", CANCEL)))
    restart()
    result, _ = run(world, "để xem đã nha", says("Dạ vâng ạ."))
    assert world.writes == []
    assert "TV2003" in result["reply"]  # đề xuất vẫn còn sau restart
    restart()
    run(world, "đồng ý", says("Dạ đã huỷ."))
    assert len(world.writes) == 1


def test_two_conversations_keep_separate_pauses(world):
    run(world, "Huỷ lịch TV2003", calls(("cancel_booking", CANCEL)), session="sess-A")
    result, _ = run(
        world, "ok", says("Dạ anh/chị cần em hỗ trợ gì ạ?"), session="sess-B"
    )
    assert "đồng ý" not in result["reply"]
    assert world.writes == []
    run(world, "ok", says("Dạ đã huỷ."), session="sess-A")
    assert len(world.writes) == 1


def test_session_id_cannot_reach_the_gate_thread_of_another_conversation(world):
    """session_id sent by the client: no value can collide with a graph thread."""
    run(world, "Huỷ lịch TV2003", calls(("cancel_booking", CANCEL)), session="abc")
    forged = f"write-gate/{WS}:abc"
    run(world, "ok", says("Dạ em chào anh/chị."), session=forged)
    assert world.writes == []
    agent, _ = world.agent()
    assert agent.memory.has_state(forged)
    run(world, "ok", says("Dạ đã huỷ."), session="abc")
    assert len(world.writes) == 1


def test_compaction_while_waiting_keeps_the_pause_and_writes_once(world, monkeypatch):
    """Conversation compaction (P2-T3) only touches the chat history; the pending proposal lives in a separate graph thread."""
    monkeypatch.setenv("COMPACTION_TURN_THRESHOLD", "1")  # lượt nào cũng nén
    summary = ContextSummary(
        customer_need="Huỷ lịch TV2003",
        verified_info={"booking_code": "TV2003", "phone": CANCEL["phone"]},
        completed_actions=["Xem trước việc huỷ lịch"],
        pending_actions=["Chờ khách xác nhận"],
        in_progress_actions=[],
        next_step="Chờ khách trả lời",
    ).to_formatted_text()

    asked, _ = run(
        world,
        "Huỷ lịch TV2003 sđt 0939111222",
        calls(("cancel_booking", CANCEL)),
        says(summary),
    )
    assert asked["compacted"] is True
    assert "đồng ý" in asked["reply"]  # khách vẫn nhận câu hỏi, không phải bản tóm tắt
    assert world.writes == []
    restart()

    done, _ = run(world, "đồng ý", says("Dạ đã huỷ."), says(summary))
    assert done["reply"] == "Dạ đã huỷ."
    assert len(world.writes) == 1
    assert world.store.booking("TV2003").status == "cancelled"


# ======================================================================= giới hạn 6 tool / lượt


STOCK = ("check_stock", {"query": "hoa hồng"})


def test_loop_stops_at_six_tool_calls_and_answers_every_call(world):
    result, llm = run(
        world,
        "Còn hoa hồng không",
        calls(STOCK, STOCK, STOCK, STOCK),
        calls(STOCK, STOCK, STOCK, STOCK),  # 8 lời gọi: 2 lời cuối bị bỏ qua
        says("Dạ còn ạ."),
    )
    assert result["tool_calls_count"] == 6
    assert result["reply"] == "Dạ còn ạ."
    skipped = [
        m
        for m in llm.requests[-1]
        if isinstance(m, ToolMessage)
        and json.loads(m.content).get("status") == "skipped"
    ]
    assert len(skipped) == 2
    assert len(saved_traces(world)[0]["tool_calls"]) == 6


def test_resumed_write_counts_towards_the_limit(world):
    run(world, "Huỷ lịch TV2003", calls(("cancel_booking", CANCEL)))
    result, _ = run(
        world,
        "ok",
        calls(STOCK, STOCK, STOCK, STOCK, STOCK, STOCK),
        says("Dạ đã huỷ."),
    )
    assert result["tool_calls_count"] == 6  # 1 ghi + 5 đọc


def test_other_calls_in_the_same_message_wait_for_the_confirmation(world):
    """Parallel LLM calls: reads before the proposal run, then it stops after the proposal, and every call gets a response."""
    result, _ = run(
        world,
        "Xem còn hoa hồng không rồi huỷ lịch TV2003",
        calls(
            STOCK,
            ("cancel_booking", CANCEL),
            ("cancel_booking", {**CANCEL, "reason": "x"}),
            STOCK,
        ),
    )
    assert result["tool_calls_count"] == 2
    assert "đồng ý" in result["reply"]
    assert world.writes == []
    # Lượt sau gửi nguyên lịch sử cho LLM: ScriptedModel kiểm tra không có tool_call nào treo.
    run(world, "đồng ý", says("Dạ đã huỷ."))
    assert len(world.writes) == 1


def test_all_three_write_tools_stop_for_confirmation(world):
    for done_before, (message, step) in enumerate(
        (
            ("Đặt lịch", ("create_booking", CREATE)),
            ("Đổi lịch", ("reschedule_booking", RESCHEDULE)),
            ("Huỷ lịch", ("cancel_booking", CANCEL)),
        )
    ):
        result, _ = run(world, message, calls(step))
        assert "đồng ý" in result["reply"]
        assert len(world.writes) == done_before  # đề xuất chưa ghi gì
        run(world, "đồng ý", says("Dạ xong ạ."))
        assert len(world.writes) == done_before + 1
    assert len(world.writes) == 3
    assert assert_every_write_was_confirmed_first(saved_traces(world)) == 3


# ======================================================================= tắt hẳn tiến trình


class Process:
    """Each call is a new process; nothing is kept in memory between two calls."""

    def __init__(self, tmp_path, api):
        src = REPO_ROOT / "backend" / "src"
        self.env = {
            **os.environ,
            "CHECKPOINT_DIR": str(tmp_path / "checkpoints"),
            "LOCAL_TRACE_DIR": str(tmp_path / "traces"),
            "WORKSPACE_API_URLS": f"{WS}={api.url}",
            "PYTHONPATH": os.pathsep.join([str(src), str(REPO_ROOT)]),
            "PYTHONIOENCODING": "utf-8",
        }

    def run(self, message, *replies, die_after_write=False):
        cmd = [
            sys.executable,
            str(WORKER),
            SESSION,
            message,
            json.dumps(replies, ensure_ascii=False),
        ]
        if die_after_write:
            cmd.append("--die-after-write")
        return subprocess.run(
            cmd, env=self.env, capture_output=True, encoding="utf-8", timeout=180
        )


def scripted_call(name, args):
    return {"content": "", "tool_calls": [{"name": name, "args": args, "id": "c1"}]}


@pytest.fixture()
def fresh_api(moc_mien):
    httpx.post(f"{moc_mien.url}/_admin/reset").raise_for_status()
    return moc_mien


def booking_of(api, code) -> dict:
    state = httpx.get(f"{api.url}/_admin/state").json()
    return next(b for b in state["bookings"] if b["code"] == code)


def test_real_process_restart_resumes_and_writes_once(fresh_api, tmp_path):
    process = Process(tmp_path, fresh_api)

    first = process.run("Huỷ lịch TV2003", scripted_call("cancel_booking", CANCEL))
    assert first.returncode == 0, first.stderr
    assert "đồng ý" in json.loads(first.stdout.splitlines()[-1])["reply"]
    assert booking_of(fresh_api, "TV2003")["status"] == "confirmed"

    second = process.run("ừ huỷ đi em", {"content": "Dạ đã huỷ."})
    assert second.returncode == 0, second.stderr
    out = json.loads(second.stdout.splitlines()[-1])
    assert out["tool_calls_count"] == 1
    assert out["next_step"] is None
    assert booking_of(fresh_api, "TV2003")["status"] == "cancelled"


def test_process_killed_right_after_the_write_never_writes_twice(fresh_api, tmp_path):
    process = Process(tmp_path, fresh_api)
    before = len(httpx.get(f"{fresh_api.url}/_admin/state").json()["bookings"])

    assert (
        process.run("Đặt lịch", scripted_call("create_booking", CREATE)).returncode == 0
    )

    killed = process.run("đồng ý", {"content": "unused"}, die_after_write=True)
    assert (
        killed.returncode == 42
    ), killed.stderr  # đã ghi rồi mới chết, chưa kịp lưu kết quả
    after_crash = httpx.get(f"{fresh_api.url}/_admin/state").json()["bookings"]
    assert len(after_crash) == before + 1

    recovered = process.run("đồng ý", {"content": "Dạ hệ thống vừa gián đoạn ạ."})
    assert recovered.returncode == 0, recovered.stderr
    out = json.loads(recovered.stdout.splitlines()[-1])
    assert out["reply"] == "Dạ hệ thống vừa gián đoạn ạ."
    assert (
        len(httpx.get(f"{fresh_api.url}/_admin/state").json()["bookings"]) == before + 1
    )  # 0 double-write
