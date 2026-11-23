"""Measure how many tokens each LLM call of BizCare sends (prompt + structured-output schema + tool schemas).

Every payload is captured from the REAL code path with a fake LLM, so the numbers do not depend on how the
prompts are written inside the modules: run the same script on two commits and compare.

    cd backend
    uv run python scripts/measure_prompt_context.py                    # table (needs tiktoken + o200k_base)
    uv run python scripts/measure_prompt_context.py --json out.json    # also save the numbers
    uv run python scripts/measure_prompt_context.py --dump texts.json  # save the raw texts (count them elsewhere)

Tokens are counted with tiktoken `o200k_base` (the gpt-4o / gpt-4o-mini family tokenizer). Other models give
other absolute numbers, but the before/after ratio stays close. Per-message overhead of the chat format
(about 3-4 tokens per message) is not included.

Inputs are fixed (date, customer message, KB sources, conversation) and stored in this file, so two runs on the
same code give the same numbers. Nothing calls the network; temporary data goes to a temp folder.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TMP = Path(tempfile.mkdtemp(prefix="bizcare-measure-"))
for var, sub in (
    ("CHECKPOINT_BASE_DIR", "checkpoints"),
    ("AUDIT_DIR", "audit"),
    ("LOCAL_TRACE_DIR", "traces"),
    ("TICKETS_DB_PATH", "tickets.db"),
):
    os.environ[var] = str(TMP / sub)
os.environ["PII_TRACER_URL"] = "http://127.0.0.1:9"  # never reach the real PII server
sys.path.insert(0, str(ROOT / "backend" / "src"))
if sys.stdout.encoding and sys.stdout.encoding.lower() not in ("utf-8", "utf8"):
    sys.stdout.reconfigure(encoding="utf-8")

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage  # noqa: E402
from langchain_core.utils.function_calling import convert_to_openai_tool  # noqa: E402

from agents.uc01_intent_extraction.classifier import IntentClassifier  # noqa: E402
from agents.uc01_intent_extraction.tenant import TenantProfile  # noqa: E402
from agents.uc02_faq.agent import FaqAgent  # noqa: E402
from agents.uc03_agent.agent import UC03Agent  # noqa: E402
from agents.uc08_reviewer import prompt as uc08_prompt  # noqa: E402
from agents.uc08_reviewer.agent import ReviewerAgent, default_reviser  # noqa: E402
from business_api.contract import BusinessMeta  # noqa: E402
from memory.compaction import build_compaction_prompt  # noqa: E402
from memory.customer_profile import CustomerProfile, CustomerProfileStore  # noqa: E402
from memory.manager import ConversationMemoryManager  # noqa: E402
from memory.state import ConversationState  # noqa: E402
from schemas.reply_review import ReplyReview, ReviewContext, ReviewFinding  # noqa: E402
from tools import ConfirmationGate, IdentityGuard, PendingActionStore, ToolService  # noqa: E402
from tools.api_client import BusinessApiClient  # noqa: E402
from tools.ticket_service import TicketService  # noqa: E402
from tools.ticket_store import TicketStore  # noqa: E402
from tools.workspace import Workspace  # noqa: E402

WORKSPACES = {"moc-mien-florist": "2026-10-16", "iron-viet-fitness": "2026-10-20"}
NOW = datetime(2026, 10, 16, 9, 30)

UC01_MESSAGE = "shop oi don hom qua giao chua v, sdt 0901234567. con size 40 ko"
UC01_HISTORY = ["Khách: chào shop", "Agent: Dạ em chào anh/chị ạ."]

UC02_QUESTION = "Shop có giao hàng ngoài giờ hành chính không, phí bao nhiêu?"
UC02_HISTORY = ["Khách hỏi giờ mở cửa"]
_SOURCE_TEXTS = (
    (
        "Cửa hàng giao hàng từ 7:00 đến 21:00 mỗi ngày, kể cả Chủ nhật. Đơn đặt sau 19:00 được giao "
        "vào sáng hôm sau. Giao ngoài khung giờ trên cần báo trước ít nhất 4 giờ và phụ thu 30.000đ."
    ),
    (
        "Phí giao nội thành 20.000đ cho đơn dưới 500.000đ; miễn phí cho đơn từ 500.000đ. Ngoại thành "
        "tính theo khoảng cách, tối thiểu 35.000đ. Phí được báo trước khi khách xác nhận đơn."
    ),
    (
        "Khách có thể thanh toán tiền mặt khi nhận hàng, chuyển khoản hoặc ví điện tử. Đơn trên "
        "2.000.000đ cần đặt cọc 30% khi đặt."
    ),
)
UC02_SOURCES = [
    (1, "Chính sách giao hàng", "Khung giờ giao", _SOURCE_TEXTS[0]),
    (2, "Chính sách giao hàng", "Phí giao", _SOURCE_TEXTS[1]),
    (3, "Câu hỏi thường gặp", "Thanh toán", _SOURCE_TEXTS[2]),
]

UC03_WARM_MESSAGE = "Chị Lan đây, sđt 0901234567. Đơn hôm trước của chị giao chưa em?"
UC03_COLD_MESSAGE = "Chào shop"
UC03_INTENT_HINT = (
    "primary_intent=order_status; intents=['order_status']; sentiment=neutral; route=lookup; "
    "entities={'phone': '0901234567'}"
)

COMPACTION_MESSAGES = [
    HumanMessage("Cho em hỏi đơn MM-1001 giao chưa ạ, sđt 0901234567"),
    AIMessage("Dạ em kiểm tra giúp anh/chị ngay ạ."),
    ToolMessage(
        '{"status": "ok", "data": {"order": {"status": "shipping"}}}',
        tool_call_id="call_1",
    ),
    AIMessage("Dạ đơn MM-1001 đang được giao, dự kiến tới trong chiều nay ạ."),
    HumanMessage("Hoa bị dập mất mấy bông, em xử lý giúp chị"),
    AIMessage(
        "Dạ em đã ghi nhận phản ánh, mã ticket TK-123456, nhân viên sẽ liên hệ anh/chị ạ."
    ),
    HumanMessage("Ok em, chị muốn đặt thêm một bó hồng cho thứ bảy"),
]
COMPACTION_VERIFIED = {"order_code": "MM-1001", "phone": "0901234567"}


def load_meta(ws: str) -> BusinessMeta:
    path = ROOT / "mock_apis" / "data" / ws / "meta.json"
    return BusinessMeta.model_validate_json(path.read_text(encoding="utf-8"))


def schema_text(schema) -> str:
    return json.dumps(convert_to_openai_tool(schema), ensure_ascii=False)


def message_text(messages) -> tuple[str, str]:
    """(system text, everything else) from a list of LangChain messages or (role, text) tuples."""
    system, rest = [], []
    for m in messages:
        role, text = m if isinstance(m, tuple) else (m.type, m.content)
        (system if role == "system" else rest).append(str(text))
    return "\n".join(system), "\n".join(rest)


class _Structured:
    def __init__(self, owner, schema, reply):
        self.owner, self.schema, self.reply = owner, schema, reply

    def invoke(self, messages, *args, **kwargs):
        self.owner.calls.append((messages, schema_text(self.schema)))
        return self.reply(self.schema)


class FakeStructuredLLM:
    def __init__(self, reply):
        self.reply, self.calls = reply, []

    def with_structured_output(self, schema, **kwargs):
        return _Structured(self, schema, self.reply)


class _Bound:
    def __init__(self, owner):
        self.owner = owner

    def invoke(self, messages, *args, **kwargs):
        self.owner.calls.append(list(messages))
        return AIMessage(content="Dạ em kiểm tra ngay cho anh/chị ạ.")


class FakeToolLLM:
    """Only the agent-loop requests (made through bind_tools) are recorded, not compaction calls."""

    def __init__(self):
        self.calls, self.tools = [], []

    def bind_tools(self, tools, **kwargs):
        self.tools = list(tools)
        return _Bound(self)

    def invoke(self, messages, *args, **kwargs):
        return AIMessage(content="")


def measure_uc01(ws: str) -> dict:
    llm = FakeStructuredLLM(
        lambda schema: schema(
            intents=["order_status"], primary_intent="order_status", confidence=0.9
        )
    )
    IntentClassifier(client=llm, now=NOW).classify(
        UC01_MESSAGE, TenantProfile.from_meta(load_meta(ws)), history=UC01_HISTORY
    )
    messages, schema = llm.calls[0]
    system, user = message_text(messages)
    return {"system": system, "user": user, "schema": schema}


def measure_uc02(ws: str) -> dict:
    llm = FakeStructuredLLM(lambda schema: schema(answerable=False))
    agent = FaqAgent(ws, llm=llm, retriever=object(), business_name=load_meta(ws).name)
    agent._draft(UC02_QUESTION, UC02_HISTORY, UC02_SOURCES, "")
    messages, schema = llm.calls[0]
    system, user = message_text(messages)
    return {"system": system, "user": user, "schema": schema}


def _uc03_agent(ws: str, llm: FakeToolLLM, tag: str) -> UC03Agent:
    meta = load_meta(ws)
    workspace = Workspace(
        ws, BusinessApiClient("http://127.0.0.1:9", max_retries=0), meta
    )
    service = ToolService(
        workspace, ConfirmationGate(PendingActionStore()), IdentityGuard()
    )
    return UC03Agent(
        workspace_id=ws,
        llm=llm,
        service=service,
        memory_manager=ConversationMemoryManager(
            ws, db_path=TMP / f"{ws}-{tag}-mem.db"
        ),
        ticket_service=TicketService(TicketStore(TMP / f"{ws}-{tag}-tickets.db")),
        profile_store=CustomerProfileStore(db_path=TMP / f"{ws}-{tag}-profiles.db"),
        compaction_threshold=10_000,  # measure one plain turn, not a compaction
    )


def measure_uc03(ws: str, warm: bool) -> dict:
    llm = FakeToolLLM()
    agent = _uc03_agent(ws, llm, "warm" if warm else "cold")
    session = "measure"
    if warm:
        state = ConversationState(
            workspace_id=ws, conversation_id=session, turn_count=3
        )
        state.verified_info = {
            "order_code": "MM-1001",
            "customer_name": "Nguyễn Thị Lan",
        }
        state.summary = (
            "Khách hỏi tình trạng đơn MM-1001; đã có ticket TK-123456 về hoa bị dập."
        )
        agent.memory.save_state(
            session,
            state,
            messages=[
                HumanMessage("Đơn MM-1001 sao rồi em?"),
                AIMessage("Dạ đơn đang giao ạ."),
            ],
        )
        agent.profile_store.save_profile(
            CustomerProfile(
                workspace_id=ws,
                customer_id="0901234567",
                full_name="Nguyễn Thị Lan",
                salutation="Chị",
                preferred_services=["Bó hồng đỏ"],
                ticket_history=["TK-123456"],
            )
        )
    agent.run(
        UC03_WARM_MESSAGE if warm else UC03_COLD_MESSAGE,
        session_id=session,
        today=WORKSPACES[ws],
        intent_hint=UC03_INTENT_HINT if warm else None,
    )
    system, user = message_text(llm.calls[0])
    tools = json.dumps(
        [convert_to_openai_tool(t) for t in llm.tools], ensure_ascii=False
    )
    return {"system": system, "user": user, "schema": tools}


def measure_compaction(ws: str) -> dict:
    prompt = build_compaction_prompt(
        COMPACTION_MESSAGES, COMPACTION_VERIFIED, ["TK-123456"], previous_summary=None
    )
    return {"system": prompt, "user": "", "schema": ""}


UC08_MESSAGE = "Đơn MM-1001 giao chưa em, giao trễ thì shop có bồi thường không?"
UC08_DRAFT = (
    "Dạ đơn MM-1001 của anh/chị đang được giao, dự kiến tới trước 17:00 hôm nay ạ. Nếu giao trễ, "
    "tiệm sẽ hoàn lại 100% phí giao 30.000đ cho anh/chị nhé."
)
UC08_TOOL_OUTPUTS = [
    {
        "tool": "get_order",
        "status": "ok",
        "data": {
            "order": {
                "code": "MM-1001",
                "status": "shipping",
                "eta": "17:00",
                "shipping_fee": 20000,
            }
        },
    }
]
UC08_RAG = [{"doc_id": "giao-hang", "text": _SOURCE_TEXTS[1]}]


class FakeAnyLLM(FakeStructuredLLM):
    """Records structured calls (reviewer, extractors) and plain calls (reviser) alike."""

    def invoke(self, messages, *args, **kwargs):
        self.calls.append((messages, ""))
        return AIMessage(content="Dạ đơn MM-1001 đang được giao ạ.")


def _uc08_reply(schema):
    if schema is ReplyReview:
        return ReplyReview(verdict="approve")
    return schema()


def _uc08_ctx(ws: str) -> ReviewContext:
    return ReviewContext(
        workspace_id=ws,
        session_id="measure",
        customer_message=UC08_MESSAGE,
        draft=UC08_DRAFT,
        rag_chunks=UC08_RAG,
        tool_outputs=UC08_TOOL_OUTPUTS,
        verified_info={"order_code": "MM-1001", "phone": "0901234567"},
    )


def measure_uc08(ws: str, step: str) -> dict:
    uc08_prompt._SESSION_POLICY_CACHE.clear()
    uc08_prompt._SESSION_BRAND_VOICE_CACHE.clear()
    llm = FakeAnyLLM(_uc08_reply)
    ctx = _uc08_ctx(ws)
    if step == "revise":
        review = ReplyReview(
            verdict="revise",
            findings=[
                ReviewFinding(
                    rule="policy",
                    severity="high",
                    span="tiệm sẽ hoàn lại 100% phí giao 30.000đ cho anh/chị nhé",
                    message="Hứa hoàn phí khi chưa có nhân viên duyệt.",
                    suggestion="Bỏ lời hứa, đề nghị tạo ticket để nhân viên xem xét.",
                )
            ],
        )
        default_reviser(ctx, llm=llm)(UC08_DRAFT, review, 1)
        messages, schema = llm.calls[-1]
    else:
        ReviewerAgent(ws, llm=llm).review_context(ctx)
        wanted = {
            "policy": "ExtractedPolicyRules",
            "voice": "ExtractedBrandVoiceRules",
            "review": "ReplyReview",
        }[step]
        messages, schema = next(c for c in llm.calls if wanted in c[1])
    system, user = message_text(messages)
    return {"system": system, "user": user, "schema": schema}


CALLS = {
    "uc01_classify": measure_uc01,
    "uc02_draft": measure_uc02,
    "uc03_cold_turn": lambda ws: measure_uc03(ws, warm=False),
    "uc03_warm_turn": lambda ws: measure_uc03(ws, warm=True),
    "uc06_compaction": measure_compaction,
    "uc08_extract_policy": lambda ws: measure_uc08(ws, "policy"),
    "uc08_extract_voice": lambda ws: measure_uc08(ws, "voice"),
    "uc08_review": lambda ws: measure_uc08(ws, "review"),
    "uc08_revise": lambda ws: measure_uc08(ws, "revise"),
}


def counter():
    try:
        import tiktoken

        enc = tiktoken.get_encoding("o200k_base")
        return lambda text: len(enc.encode(text))
    except Exception as exc:  # noqa: BLE001 - offline machine: still dump the texts
        print(
            f"[warn] tiktoken o200k_base unavailable ({exc}); only characters are counted",
            file=sys.stderr,
        )
        return None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--json", type=Path, help="write the token table here")
    parser.add_argument("--dump", type=Path, help="write the captured texts here")
    args = parser.parse_args()

    texts = {f"{call}/{ws}": fn(ws) for call, fn in CALLS.items() for ws in WORKSPACES}
    if args.dump:
        args.dump.write_text(
            json.dumps(texts, ensure_ascii=False, indent=1), encoding="utf-8"
        )

    count = counter()
    table = {}
    for key, parts in texts.items():
        row = {f"{p}_chars": len(t) for p, t in parts.items()}
        if count:
            row.update({f"{p}_tokens": count(t) for p, t in parts.items()})
            row["total_tokens"] = sum(row[f"{p}_tokens"] for p in parts)
        table[key] = row
    if args.json:
        args.json.write_text(
            json.dumps(table, ensure_ascii=False, indent=1), encoding="utf-8"
        )

    unit = "tokens" if count else "chars"
    print(
        f"{'call/workspace':40} {'system':>8} {'user':>8} {'schema':>8} {'total':>8}  ({unit})"
    )
    for key, row in table.items():
        cells = [row[f"{p}_{unit}"] for p in ("system", "user", "schema")]
        print(f"{key:40} {cells[0]:>8} {cells[1]:>8} {cells[2]:>8} {sum(cells):>8}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
