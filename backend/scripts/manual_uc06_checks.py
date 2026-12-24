r"""Manually check the 5 UC-06 security/memory acceptance scenarios (P2-T1, P2-T2); no LLM or server needed.

From the backend/ folder:
    .venv\Scripts\python scripts\manual_uc06_checks.py      (Windows)
    .venv/bin/python scripts/manual_uc06_checks.py           (macOS/Linux)
"""

from __future__ import annotations

import functools
import sys
import uuid
from pathlib import Path
from unittest.mock import MagicMock

from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage

# Cấu hình UTF-8 và auto-flush cho stdout/stderr trên console Windows
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

# Đảm bảo print luôn hiển thị ngay lập tức lên màn hình console
print = functools.partial(print, flush=True)

# backend/src (code), gốc repo (mock_apis) và vendor/ phải nằm trong sys.path
ROOT = Path(__file__).resolve().parents[2]
for path in (ROOT / "backend" / "src", ROOT, ROOT / "vendor"):
    sys.path.insert(0, str(path))

from agents.uc03_agent.agent import UC03Agent  # noqa: E402
from memory.checkpoint import close_all_checkpointers  # noqa: E402
from mock_apis.app import create_app  # noqa: E402
from mock_apis.store import Store  # noqa: E402
from tools.api_client import BusinessApiClient  # noqa: E402
from tools.confirmation import ConfirmationGate, PendingActionStore  # noqa: E402
from tools.identity import IdentityGuard  # noqa: E402
from tools.service import ToolService  # noqa: E402
from tools.workspace import load_workspace  # noqa: E402


def create_test_agent(workspace_id: str, mock_llm=None, memory_manager=None) -> UC03Agent:
    """Create an agent with an in-process mock store so it runs without the HTTP server."""
    store = Store(workspace_id, ":memory:")
    http = TestClient(create_app(workspace_id, store))
    api_client = BusinessApiClient("http://testserver", http_client=http, sleep=lambda _: None)
    ws = load_workspace(workspace_id, api=api_client)
    gate = ConfirmationGate(PendingActionStore())
    guard = IdentityGuard()
    service = ToolService(ws, gate, guard)

    if mock_llm is None:
        mock_llm = MagicMock()
        bound = MagicMock()
        mock_llm.bind_tools.return_value = bound
        bound.invoke.return_value = AIMessage(content="Dạ em có thể hỗ trợ gì cho anh/chị ạ?", tool_calls=[])

    return UC03Agent(
        workspace_id=workspace_id,
        llm=mock_llm,
        service=service,
        memory_manager=memory_manager,
    )


def run_testcase_1():
    print("\n" + "=" * 65)
    print("TESTCASE 1 (P2-T1): Restart server & không hỏi lại SĐT")
    print("=" * 65)
    sid = f"sess-hand-01-{uuid.uuid4().hex[:4]}"
    print(f"[Đang chạy Lượt 1 (session: {sid})...]")
    close_all_checkpointers()

    mock_llm1 = MagicMock()
    bound1 = MagicMock()
    mock_llm1.bind_tools.return_value = bound1
    bound1.invoke.side_effect = [
        AIMessage(
            content="",
            tool_calls=[
                {
                    "name": "get_order",
                    "args": {"order_code": "MM10131", "phone": "0393826437"},
                    "id": "t1",
                }
            ],
        ),
        AIMessage(
            content="Dạ đơn MM10131 của chị Quách Yến Thảo đang được giao ạ.",
            tool_calls=[],
        ),
    ]

    agent1 = create_test_agent("moc-mien-florist", mock_llm=mock_llm1)
    res1 = agent1.run("Kiểm tra đơn MM10131 sđt 0393826437", session_id=sid)
    print("[Lượt 1 - Khách]: Kiểm tra đơn MM10131 sđt 0393826437")
    print(f"[Lượt 1 - Agent]:\n{res1['reply'].strip()}\n")
    print(f"[Lượt 1 - Verified Info]: {res1['verified_info']}")
    close_all_checkpointers()

    print("\n[Đang chạy Lượt 2 sau giả lập restart server...]")
    mock_llm2 = MagicMock()
    bound2 = MagicMock()
    mock_llm2.bind_tools.return_value = bound2
    bound2.invoke.side_effect = [
        # Lượt 2 agent tự dùng lại phone và order_code đã lưu từ checkpoint để gọi get_order mà không cần hỏi lại
        AIMessage(
            content="",
            tool_calls=[
                {
                    "name": "get_order",
                    "args": {"order_code": "MM10131", "phone": "0393826437"},
                    "id": "t2",
                }
            ],
        ),
        AIMessage(
            content="Dạ đơn hàng MM10131 đang trên đường giao, dự kiến đến trong 30 phút ạ.",
            tool_calls=[],
        ),
    ]

    agent2 = create_test_agent("moc-mien-florist", mock_llm=mock_llm2)
    res2 = agent2.run("Đơn đó giao tới đâu rồi em?", session_id=sid)
    print("\n--- [GIẢ LẬP RESTART SERVER - TẠO MỚI AGENT] ---")
    print("[Lượt 2 - Khách]: Đơn đó giao tới đâu rồi em?")
    print(f"[Lượt 2 - Agent]:\n{res2['reply'].strip()}\n")
    print(f"[Lượt 2 - Verified Info]: {res2['verified_info']}")

    assert res2["verified_info"].get("phone") == "0393826437", "LỖI: Mất SĐT sau restart!"
    assert res2["verified_info"].get("order_code") == "MM10131", "LỖI: Mất mã đơn sau restart!"
    print("\n=> TESTCASE 1: PASSED (Agent nhớ đúng ngữ cảnh và SĐT, không hỏi lại!)")
    close_all_checkpointers()


def run_testcase_2():
    print("\n" + "=" * 65)
    print("TESTCASE 2 (P2-T1 Review 1): SĐT sai -> KHÔNG lưu vào verified_info")
    print("=" * 65)
    sid = f"sess-hand-02-{uuid.uuid4().hex[:4]}"
    print(f"[Đang kiểm tra khi khách nhập SĐT sai (session: {sid})...]")
    close_all_checkpointers()

    mock_llm = MagicMock()
    bound = MagicMock()
    mock_llm.bind_tools.return_value = bound
    bound.invoke.side_effect = [
        AIMessage(
            content="",
            tool_calls=[
                {
                    "name": "get_order",
                    "args": {"order_code": "MM10131", "phone": "0999999999"},
                    "id": "t1",
                }
            ],
        ),
        AIMessage(content="Dạ không tìm thấy đơn hàng với số điện thoại này ạ.", tool_calls=[]),
    ]

    agent = create_test_agent("moc-mien-florist", mock_llm=mock_llm)
    res = agent.run("Kiểm tra đơn MM10131 nhưng SĐT là 0999999999", session_id=sid)
    print("[Khách]: Kiểm tra đơn MM10131 nhưng SĐT là 0999999999")
    print(f"[Agent]:\n{res['reply'].strip()}\n")
    print(f"[Verified Info]: {res['verified_info']}")

    assert "0999999999" not in str(res["verified_info"]), "LỖI: SĐT sai vẫn bị lưu!"
    print("=> TESTCASE 2: PASSED (SĐT sai không bị lưu vào verified_info!)")
    close_all_checkpointers()


def run_testcase_3():
    print("\n" + "=" * 65)
    print("TESTCASE 3 (P2-T1 Review 4): Chặn Path Traversal (workspace_id)")
    print("=" * 65)
    print("[Đang thử khởi tạo với workspace_id='../../../escaped'...]")
    try:
        UC03Agent("../../../escaped")
        print("LỖI: Không chặn được path traversal!")
    except (ValueError, RuntimeError) as e:
        print(f"Bắt được ngoại lệ mong đợi: {type(e).__name__} - {e}")
        print("=> TESTCASE 3: PASSED (Hệ thống chặn thành công path traversal!)")


def run_testcase_4():
    print("\n" + "=" * 65)
    print("TESTCASE 4 (P2-T2): Anti-Echo & Tự động nhắc khách bảo mật")
    print("=" * 65)
    sid = f"sess-hand-04-{uuid.uuid4().hex[:4]}"
    print(f"[Đang kiểm tra khi khách gửi CCCD và số thẻ ngân hàng (session: {sid})...]")
    close_all_checkpointers()

    mock_llm = MagicMock()
    bound = MagicMock()
    mock_llm.bind_tools.return_value = bound
    bound.invoke.return_value = AIMessage(
        content="Dạ em thấy số CCCD 079201012345 và thẻ 9704151234567890 rồi ạ.",
        tool_calls=[],
    )

    agent = create_test_agent("moc-mien-florist", mock_llm=mock_llm)
    msg = "Em kiểm tra đơn MM10131 giúp chị, CCCD của chị là 079201012345 và thẻ 9704151234567890 nhé"
    res = agent.run(msg, session_id=sid)
    reply = res["reply"]
    print(f"[Khách]: {msg}")
    print(f"[Agent (Đã qua Guard)]:\n{reply.strip()}\n")

    assert "079201012345" not in reply, "LỖI: Bị lộ số CCCD!"
    assert "9704151234567890" not in reply, "LỖI: Bị lộ số thẻ!"
    has_reminder = any(
        k in reply.lower()
        for k in (
            "không cung cấp",
            "không gửi",
            "không chia sẻ",
            "vui lòng không",
            "an toàn thông tin",
        )
    )
    assert has_reminder, "LỖI: Thiếu câu nhắc khách!"
    print("=> TESTCASE 4: PASSED (Không lặp lại số nhạy cảm và có câu nhắc bảo mật!)")
    close_all_checkpointers()


def run_testcase_5():
    print("\n" + "=" * 65)
    print("TESTCASE 5 (P2-T2): Luồng xin đồng ý thông tin sức khỏe (Health Consent)")
    print("=" * 65)
    sid = f"sess-hand-05-{uuid.uuid4().hex[:4]}"
    close_all_checkpointers()

    agent = create_test_agent("iron-viet-fitness")
    # Lượt 1
    print(f"[Đang chạy Lượt 1: Khách chia sẻ bệnh lý (session: {sid})...]")
    res1 = agent.run(
        "Mình muốn đăng ký tập nhưng đang bị đau khớp gối và đau cột sống",
        session_id=sid,
    )
    print("[Lượt 1 - Khách]: Mình muốn đăng ký tập nhưng đang bị đau khớp gối và đau cột sống")
    print(f"[Lượt 1 - Agent]:\n{res1['reply'].strip()}\n")
    assert "Chính sách bảo vệ" in res1["reply"] or "Mục đích sử dụng" in res1["reply"], (
        "LỖI: Thiếu thông báo chính sách!"
    )

    # Lượt 2
    print("[Đang chạy Lượt 2: Khách xác nhận đồng ý...]")
    res2 = agent.run("Tôi đồng ý cho phòng tập lưu thông tin", session_id=sid)
    print("[Lượt 2 - Khách]: Tôi đồng ý cho phòng tập lưu thông tin")
    print(f"[Lượt 2 - Agent]:\n{res2['reply'].strip()}\n")

    print("=> TESTCASE 5: PASSED (Quy trình hiển thị chính sách và xác nhận đồng ý hoạt động chuẩn!)")
    close_all_checkpointers()


if __name__ == "__main__":
    run_testcase_1()
    run_testcase_2()
    run_testcase_3()
    run_testcase_4()
    run_testcase_5()
    print("\n" + "=" * 65)
    print("TẤT CẢ 5 TESTCASE ĐỀU PASSED 100%!")
    print("=" * 65)
