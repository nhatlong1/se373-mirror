"""Shared fakes for the main workflow tests (no LLM calls, no real API calls)."""

from __future__ import annotations

from langchain_core.messages import AIMessage, HumanMessage

from agents.orchestrator import BizCareOrchestrator, FaqAnswerer
from agents.uc01_intent_extraction.schemas import LLMIntentOutput
from agents.uc01_intent_extraction.tenant import TenantProfile
from agents.uc01_intent_extraction.workflow import UC01Workflow
from business_api.contract import BusinessMeta
from memory.manager import ConversationMemoryManager

WS = "moc-mien-florist"

PROFILE = TenantProfile.from_meta(
    BusinessMeta.model_validate(
        {
            "workspace_id": WS,
            "name": "Mộc Miên Florist",
            "industry": "florist",
            "locations": [],
            "order": {"label": "đơn hoa", "code_example": "MM10001"},
            "booking": {
                "label": "lịch tư vấn",
                "code_example": "TV2001",
                "services": [{"id": "s", "label": "s"}],
            },
            "request_types": ["refund", "exchange"],
        }
    )
)


def intent(intents, entities=None, sentiment="neutral"):
    return {
        "intents": intents,
        "primary_intent": intents[0],
        "entities": entities or {},
        "sentiment": sentiment,
        "confidence": 0.9,
    }


class FakeClassifier:
    def __init__(self, *outs):
        self.outs, self.calls = list(outs), []

    def classify(self, message, profile, *, history=None, previous=None, errors=None):
        self.calls.append({"message": message, "history": history})
        out = self.outs.pop(0)
        if isinstance(out, Exception):
            raise out
        return LLMIntentOutput.model_validate(out)


class FakeUC03:
    """Like UC03Agent in everything the orchestrator relies on: writes to memory and returns a result dict."""

    def __init__(
        self, reply="Dạ đơn MM10131 đang giao ạ.", ungrounded=None, awaiting=False, tool_calls=1, outputs=None
    ):
        self.reply, self.ungrounded, self.awaiting, self.calls = (
            reply,
            ungrounded or [],
            awaiting,
            [],
        )
        self.tool_calls, self.outputs = tool_calls, outputs or []

    def __call__(self, workspace_id):
        return self

    def run(self, message, session_id, run_id=None, intent_hint=None, **_):
        self.calls.append(
            {"message": message, "session_id": session_id, "intent_hint": intent_hint}
        )
        memory = ConversationMemoryManager(WS)
        state = memory.load_state(session_id)
        state.turn_count += 1
        state.next_step = "awaiting_confirmation:act-1" if self.awaiting else None
        memory.save_state(
            session_id,
            state,
            [
                *memory.load_messages(session_id),
                HumanMessage(content=message),
                AIMessage(content=self.reply),
            ],
            run_id=run_id,
        )
        return {
            "reply": self.reply,
            "tool_calls_count": self.tool_calls,
            "tool_outputs": self.outputs,
            "ungrounded_facts": self.ungrounded,
        }


class FakeKB:
    def __init__(self, workspace_id, kb_namespace, llm):
        self.workspace_id = workspace_id

    def answer(self, question, history):
        return {
            "reply": "Phí giao nội thành là 30.000đ.",
            "citations": [{"doc_id": "chinh-sach-giao-hang.md", "section": "Phí giao"}],
        }


def build(*outs, uc03=None, faq=None, enable_reviewer=False, profile=PROFILE):
    clf = FakeClassifier(*outs)
    uc01 = UC01Workflow(
        classifier=clf,
        profile_loader=lambda ws: profile,
        ticket_creator=lambda *a: {"ok": True, "ticket_id": "TK1"},
    )
    uc03 = uc03 or FakeUC03()
    traces: list[
        dict
    ] = []  # trace của workflow tổng ghi vào đây thay vì thư mục traces/ thật
    orch = BizCareOrchestrator(
        WS,
        enable_reviewer=enable_reviewer,
        uc01=uc01,
        uc03_factory=uc03,
        faq=faq or FaqAnswerer(factory=None),
        trace_writer=lambda ws, record: traces.append(record),
    )
    orch.traces = traces
    return orch, clf, uc03


def last_ai(orch, session):
    return [
        m.content
        for m in orch.memory.load_messages(session)
        if isinstance(m, AIMessage)
    ][-1]


def complaint():
    return intent(
        ["complaint"],
        {"order_id": "MM10131", "phone": "0393826437"},
        sentiment="negative",
    )
