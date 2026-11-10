"""Một "lần chạy server" thật cho test restart: chạy MỘT lượt chat rồi thoát hẳn tiến trình.

    python write_gate_worker.py <session> <message> <llm_replies_json> [--die-after-write]

Trạng thái chỉ còn lại trên đĩa (CHECKPOINT_DIR, API giả lập chạy tiến trình riêng). Với
--die-after-write tiến trình chết bằng os._exit ngay sau khi API đã ghi, không dọn dẹp gì, đúng như
server bị tắt nguồn giữa chừng. Dùng bởi test_write_confirmation_interrupt.py.
"""

import json
import os
import sys

from langchain_core.messages import AIMessage

import utils.pii_mask
from agents.uc03_agent.agent import UC03Agent

WS = "moc-mien-florist"
DIED_AFTER_WRITE = 42


def _pii_tracer_offline():
    """Không chờ server PII-Tracer ở mỗi chuỗi: dùng đường hạ cấp bằng regex, chạy tức thì."""
    raise ConnectionError("PII-Tracer offline")


utils.pii_mask._get_client = _pii_tracer_offline


class ScriptedModel:
    def __init__(self, replies: list[dict]) -> None:
        self.replies = iter(AIMessage(**reply) for reply in replies)

    def bind_tools(self, tools):
        return self

    def invoke(self, messages, config=None):
        return next(self.replies)


def main() -> None:
    session, message, replies = sys.argv[1:4]
    agent = UC03Agent(workspace_id=WS, llm=ScriptedModel(json.loads(replies)))
    if "--die-after-write" in sys.argv:
        real_write = agent.service._run_confirmed_write

        def write_then_die(*args):
            real_write(*args)
            os._exit(DIED_AFTER_WRITE)

        agent.service.gate.bind_executor(write_then_die)
    result = agent.run(message, session_id=session)
    print(
        json.dumps(
            {
                "reply": result["reply"],
                "tool_calls_count": result["tool_calls_count"],
                "next_step": agent.memory.load_state(session).next_step,
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
