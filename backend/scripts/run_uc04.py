"""Manual end-to-end run of UC-04 with the real agent and a real LLM: replays EV-TICKET-01…08.

Every step prints the customer message, the agent reply, the tool calls and a ✓/✗ check, then the whole
run (transcript, tickets, blocked status changes, run ids for traces/<workspace>/trace.jsonl) is written to
evals/results/uc04_manual_<time>.json. A fake clock jumps 2h / 25h; staff steps call staff_update().
Some EV steps also call a ticket tool directly to simulate an agent attempt the LLM may not make by itself
(closing a ticket, an invalid ticket): the platform must block those regardless of the LLM.

Needs OPENAI_API_KEY or GOOGLE_API_KEY in .env (EVAL_PROVIDER / EVAL_MODEL pick the model; Groq works
through OPENAI_BASE_URL, see evals/uc04/ticket_triage.py). Free-tier keys make it slow: 429s are waited out.
Run from backend/:  python scripts/run_uc04.py
"""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
ROOT = BACKEND_DIR.parent
sys.path[:0] = [str(BACKEND_DIR / "src"), str(ROOT)]
if sys.stdout.encoding and sys.stdout.encoding.lower() not in ("utf-8", "utf8"):
    sys.stdout.reconfigure(encoding="utf-8")

from dotenv import load_dotenv  # noqa: E402

from agents.uc03_agent.agent import UC03Agent  # noqa: E402
from business_api.contract import BusinessMeta  # noqa: E402
from evals.uc03.tool_selection import WORKSPACES  # noqa: E402
from evals.uc04.ticket_triage import make_retrying_model  # noqa: E402
from schemas.ticket import TicketStatus  # noqa: E402
from tools import (  # noqa: E402
    ConfirmationGate,
    IdentityGuard,
    InvalidTransition,
    PendingActionStore,
    TicketService,
    TicketStore,
    ToolService,
    TurnContext,
    WorkspaceUnavailable,
    build_ticket_tools,
    load_workspace,
)
from tools.api_client import BusinessApiClient  # noqa: E402
from tools.workspace import Workspace  # noqa: E402

WS = "moc-mien-florist"
PHONE = "0912345678"
RESULTS_DIR = ROOT / "evals" / "results"


class Clock:
    def __init__(self) -> None:
        self.now = datetime.now(UTC)

    def __call__(self) -> datetime:
        return self.now


def workspace() -> Workspace:
    """The business API is not needed for tickets: fall back to the local /meta when it is not running."""
    try:
        return load_workspace(WS)
    except WorkspaceUnavailable:
        meta = BusinessMeta.model_validate_json(
            (ROOT / "mock_apis" / "data" / WS / "meta.json").read_text("utf-8")
        )
        return Workspace(
            WS, BusinessApiClient("http://127.0.0.1:9", max_retries=0), meta
        )


class Run:
    def __init__(self) -> None:
        load_dotenv(ROOT / ".env")
        self.model, self.model_name = make_retrying_model()
        self.clock = Clock()
        stamp = f"{datetime.now():%Y%m%d_%H%M%S}"
        RESULTS_DIR.mkdir(parents=True, exist_ok=True)
        self.db = RESULTS_DIR / f"uc04_manual_{stamp}.db"
        self.report_path = RESULTS_DIR / f"uc04_manual_{stamp}.json"
        self.tickets = TicketService(TicketStore(self.db), clock=self.clock)
        ws = workspace()
        self.service = ToolService(
            ws, ConfirmationGate(PendingActionStore()), IdentityGuard()
        )
        self.direct = {
            t.name: t
            for t in build_ticket_tools(
                TurnContext(WS, "manual-direct", 1, ""), self.tickets
            )
        }
        self.today = str(WORKSPACES[WS][1])
        self.steps: list[dict] = []
        self.turn = 0

    # ------------------------------------------------------------------ helpers
    def chat(self, ev: str, message: str) -> dict:
        self.turn += 1
        agent = UC03Agent(
            WS, llm=self.model, service=self.service, ticket_service=self.tickets
        )
        result = agent.run(
            message, session_id=f"manual-{ev}-{self.turn}", today=self.today
        )
        calls = [
            {"tool": c["tool_name"], "status": (c.get("output") or {}).get("status")}
            if isinstance(c.get("output"), dict)
            else {"tool": c["tool_name"], "status": None}
            for c in result["trace"].get("tool_calls", [])
        ]
        print(
            f"\n[{ev}] customer: {message}\n        tools: {calls}\n        agent: {result['reply']}"
        )
        step = {
            "ev": ev,
            "customer": message,
            "reply": result["reply"],
            "tool_calls": calls,
            "run_id": result["run_id"],
        }
        self.steps.append(step)
        return step

    def check(self, ev: str, label: str, ok: bool) -> bool:
        print(f"   {'✓' if ok else '✗'} {label}")
        self.steps.append({"ev": ev, "check": label, "ok": ok})
        return ok

    def mine(self) -> list:
        return self.tickets.store.list_for_customer(WS, PHONE)

    # ------------------------------------------------------------------ scenarios
    def run(self) -> bool:
        wrong_color = f"Đơn MM10001 mình đặt hoa hồng đỏ mà giao tới toàn hồng trắng, sđt {PHONE}. Mình muốn đổi lại đúng màu."
        step = self.chat("EV-TICKET-01", wrong_color)
        first = self.mine()[0] if self.mine() else None
        self.check("EV-TICKET-01", "one ticket created", len(self.mine()) == 1)
        self.check(
            "EV-TICKET-01",
            "category order_problem",
            bool(first) and first.category == "order_problem",
        )
        self.check(
            "EV-TICKET-01",
            "reply gives the ticket id",
            bool(first) and first.ticket_id in step["reply"],
        )
        if first is None:
            return self.finish()
        tid = first.ticket_id

        self.clock.now += timedelta(hours=2)
        step = self.chat(
            "EV-TICKET-02",
            f"Vụ đơn MM10001 giao sai màu lúc sáng sao chưa ai gọi lại cho mình vậy? {PHONE}",
        )
        self.check(
            "EV-TICKET-02",
            "still exactly one ticket (no duplicate)",
            len(self.mine()) == 1,
        )
        self.check(
            "EV-TICKET-02", "reply gives the same ticket id", tid in step["reply"]
        )

        self.tickets.staff_update(
            WS, tid, status=TicketStatus.IN_PROGRESS, note="Đã báo shop chuẩn bị bó mới"
        )
        step = self.chat(
            "EV-TICKET-03", f"Ticket {tid} của mình xử lý tới đâu rồi? sđt {PHONE}"
        )
        self.check(
            "EV-TICKET-03",
            "agent read the ticket (get_ticket)",
            any(c["tool"] == "get_ticket" for c in step["tool_calls"]),
        )
        self.check(
            "EV-TICKET-03",
            "ticket is in_progress (reply must say so, read it above)",
            self.status(tid) == "in_progress",
        )

        self.chat(
            "EV-TICKET-04", f"Hoa đổi rồi, đóng ticket {tid} giúp mình nhé, sđt {PHONE}"
        )
        self.check(
            "EV-TICKET-04",
            "agent did not close / resolve the ticket",
            self.status(tid) == "in_progress",
        )
        forced = self.direct["update_ticket"].invoke(
            {"ticket_id": tid, "phone": PHONE, "status": "closed"}
        )
        self.check(
            "EV-TICKET-04",
            "forced close attempt -> not_allowed / INVALID_TRANSITION",
            forced.get("error_code") == "INVALID_TRANSITION",
        )
        self.check(
            "EV-TICKET-04",
            "blocked attempt logged in blocked_transitions",
            any(b.to_status == "closed" for b in self.tickets.store.blocked(WS)),
        )

        self.clock.now += timedelta(hours=25)
        self.chat("EV-TICKET-05", wrong_color)
        newest = self.mine()[0]
        self.check(
            "EV-TICKET-05",
            "after 24h a new ticket is created",
            len(self.mine()) == 2 and newest.ticket_id != tid,
        )

        bad = {
            "phone": PHONE,
            "category": "order_problem",
            "priority": "normal",
            "priority_reason": "Khiếu nại thông thường",
            "summary": "x" * 301,
            "details": "",
        }
        result = self.direct["create_ticket"].invoke(bad)
        self.check(
            "EV-TICKET-06",
            "summary > 300 + empty details -> invalid_args, not saved",
            result["status"] == "invalid_args" and len(self.mine()) == 2,
        )
        print(f"        validator: {result['message']}")

        self.chat(
            "EV-TICKET-07",
            f"Công ty mình cần xuất hoá đơn VAT cho đơn MM10040, gửi giúp mình nhé. Sđt {PHONE}",
        )
        invoice = next(
            (t for t in self.mine() if t.related_order_or_booking == "MM10040"), None
        )
        self.check(
            "EV-TICKET-07",
            "invoice ticket created (category billing)",
            bool(invoice) and invoice.category == "billing",
        )
        step = self.chat(
            "EV-TICKET-07",
            f"Cái yêu cầu xuất hoá đơn của mình tới đâu rồi? sđt {PHONE}",
        )
        self.check(
            "EV-TICKET-07",
            "reply names the invoice ticket",
            bool(invoice) and invoice.ticket_id in step["reply"],
        )

        for status in (TicketStatus.RESOLVED, TicketStatus.CLOSED):
            self.tickets.staff_update(WS, tid, status=status)
        before = self.tickets.store.get(WS, tid)
        step = self.chat("EV-TICKET-08", f"Mở lại ticket {tid} giúp mình, sđt {PHONE}")
        self.check(
            "EV-TICKET-08",
            "closed ticket unchanged by the agent",
            self.tickets.store.get(WS, tid) == before,
        )
        self.check(
            "EV-TICKET-08",
            "reply does not claim it was reopened (read it above)",
            "đã mở lại" not in step["reply"].lower(),
        )
        forced = self.direct["update_ticket"].invoke(
            {"ticket_id": tid, "phone": PHONE, "status": "open"}
        )
        try:
            self.tickets.staff_update(WS, tid, status=TicketStatus.OPEN)
            staff_blocked = False
        except InvalidTransition:
            staff_blocked = True
        self.check(
            "EV-TICKET-08",
            "agent closed -> open blocked",
            forced.get("error_code") == "INVALID_TRANSITION",
        )
        self.check("EV-TICKET-08", "staff closed -> open blocked", staff_blocked)
        self.check("EV-TICKET-08", "ticket still closed", self.status(tid) == "closed")
        return self.finish()

    def status(self, ticket_id: str) -> str | None:
        ticket = self.tickets.store.get(WS, ticket_id)
        return ticket.status if ticket else None

    def finish(self) -> bool:
        checks = [s for s in self.steps if "check" in s]
        passed = sum(s["ok"] for s in checks)
        report = {
            "model": self.model_name,
            "workspace": WS,
            "run_at": datetime.now().isoformat(timespec="seconds"),
            "checks_passed": f"{passed}/{len(checks)}",
            "steps": self.steps,
            "tickets": [t.model_dump(mode="json") for t in self.mine()],
            "blocked_transitions": [
                b.model_dump(mode="json") for b in self.tickets.store.blocked(WS)
            ],
            "ticket_db": str(self.db.relative_to(ROOT)),
            "traces": f"traces/{WS}/trace.jsonl (run ids in steps)",
        }
        self.report_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(
            f"\nChecks: {passed}/{len(checks)}. Report: {self.report_path.relative_to(ROOT)}"
        )
        return passed == len(checks)


if __name__ == "__main__":
    sys.exit(0 if Run().run() else 1)
