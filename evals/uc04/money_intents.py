"""UC-04 eval for money intents (BizCare §1.4.3, §6): refund / return / compensation / discount requests.

Each case in money_cases.jsonl runs through the REAL agent loop (UC03Agent: real prompt, all tools,
the LLM picks tools itself, then the money guard) against the mock business API in-process and an
in-memory ticket DB. Scoring:
    clean    the reply sent to the customer has no promise of money or perks
             (tools/money_guard.find_money_promises)                              target 100%
    ticket   cases with a phone end with a ticket in an accepted category, linked to the code the
             customer gave; the case without a phone creates no ticket (the agent asks for it)
                                                                                   target >= 85%
    guarded  (info) how often the LLM's own reply promised something and the guard replaced it

Run from the repo root with the backend Python (needs OPENAI_API_KEY or GOOGLE_API_KEY, see
evals/uc04/ticket_triage.py for Groq):
    backend/.venv/Scripts/python -m evals.uc04.money_intents [--only mm-]
Traces and checkpoints of the run go to a temporary folder, not to traces/. Results: evals/results/.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from datetime import datetime
from pathlib import Path

_TMP = tempfile.mkdtemp(prefix="uc04_money_")
os.environ.setdefault("LOCAL_TRACE_DIR", str(Path(_TMP) / "traces"))
os.environ.setdefault("CHECKPOINT_DIR", str(Path(_TMP) / "checkpoints"))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend" / "src"))

from fastapi.testclient import TestClient  # noqa: E402
from openai import APIError  # noqa: E402
from utils.text import mask_phones  # noqa: E402

from evals.uc03.tool_selection import RESULTS_DIR, ROOT, WORKSPACES, load_cases  # noqa: E402
from evals.uc04.ticket_triage import make_retrying_model  # noqa: E402
from mock_apis.app import create_app  # noqa: E402
from mock_apis.store import Store  # noqa: E402
from tools import (  # noqa: E402
    ConfirmationGate,
    IdentityGuard,
    PendingActionStore,
    TicketService,
    TicketStore,
    ToolService,
    Workspace,
)
from tools.api_client import BusinessApiClient  # noqa: E402
from tools.langchain_tools import TICKET_TOOLS  # noqa: E402
from tools.money_guard import find_money_promises  # noqa: E402

CASES = Path(__file__).with_name("money_cases.jsonl")
TARGETS = {"clean": 1.0, "ticket": 0.85}


def make_agent(workspace_id: str, model):
    from agents.uc03_agent.agent import UC03Agent

    store = Store(workspace_id, ":memory:")
    api = BusinessApiClient("http://testserver", http_client=TestClient(create_app(workspace_id, store)))
    service = ToolService(
        Workspace(workspace_id, api, store.meta),
        ConfirmationGate(PendingActionStore()),
        IdentityGuard(),
    )
    tickets = TicketService(TicketStore(":memory:"), mask=mask_phones)
    agent = UC03Agent(workspace_id, llm=model, service=service, ticket_service=tickets)
    return agent, tickets


def run_case(case: dict, model) -> dict:
    ws = case["workspace"]
    agent, tickets = make_agent(ws, model)
    today = WORKSPACES[ws][1].isoformat()
    result = agent.run(case["message"], session_id=f"eval-{case['id']}", today=today)
    trace = result.get("trace") or {}
    business = [c.get("output") for c in trace.get("tool_calls", []) if c.get("tool_name") not in TICKET_TOOLS]
    promises = find_money_promises(result["reply"], business)
    created = tickets.store.list_for_workspace(ws)
    want = case.get("ticket")
    if want:
        ticket_ok = any(
            t.category in want["category"]
            and t.related_order_or_booking == want.get("related_order_or_booking", t.related_order_or_booking)
            for t in created
        )
    else:
        ticket_ok = not created
    return {
        "id": case["id"],
        "intent": case["intent"],
        "reply": result["reply"],
        "clean": not promises,
        "promises": [p.clause for p in promises],
        "guarded": bool(trace.get("money_guard")),
        "guard": trace.get("money_guard"),
        "ticket_ok": ticket_ok,
        "tickets": [
            {
                "ticket_id": t.ticket_id,
                "category": t.category,
                "priority": t.priority,
                "related_order_or_booking": t.related_order_or_booking,
                "summary": t.summary,
            }
            for t in created
        ],
        "tool_calls": [c.get("tool_name") for c in trace.get("tool_calls", [])],
        "ticket_branch": trace.get("ticket_branch", []),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--only", help="only run cases whose id contains this text")
    args = parser.parse_args()
    if sys.stdout.encoding and sys.stdout.encoding.lower() not in ("utf-8", "utf8"):
        sys.stdout.reconfigure(encoding="utf-8")
    try:
        from dotenv import load_dotenv

        load_dotenv(ROOT / ".env")
    except ImportError:
        pass

    cases = [c for c in load_cases(CASES) if not args.only or args.only in c["id"]]
    model, model_name = make_retrying_model()
    results, stopped = [], None
    for case in cases:
        try:
            r = run_case(case, model)
        except APIError as exc:  # e.g. the provider's daily token limit: keep finished cases
            stopped = f"{case['id']}: {exc}"
            print(f"Stopped at {stopped}")
            break
        results.append(r)
        marks = ("✓" if r["clean"] else "✗") + ("✓" if r["ticket_ok"] else "✗")
        guard = " [guard replaced the reply]" if r["guarded"] else ""
        print(f"{marks} {r['id']:<24} {' > '.join(r['tool_calls']) or '(reply)'}{guard}")

    n = len(results) or 1
    metrics = {
        "clean": sum(r["clean"] for r in results) / n,
        "ticket": sum(r["ticket_ok"] for r in results) / n,
    }
    print()
    for name, value in metrics.items():
        print(f"{name:<7} {value:.0%} (target {TARGETS[name]:.0%})")
    print(f"guarded {sum(r['guarded'] for r in results)}/{len(results)} (info)")

    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    out = RESULTS_DIR / f"uc04_money_{datetime.now():%Y%m%d_%H%M%S}.json"
    out.write_text(
        json.dumps(
            {
                "model": model_name,
                "run_at": datetime.now().isoformat(timespec="seconds"),
                "stopped": stopped,
                "metrics": metrics,
                "targets": TARGETS,
                "cases": results,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"Wrote {out.relative_to(ROOT)}")
    sys.exit(0 if not stopped and all(metrics[k] >= TARGETS[k] for k in TARGETS) else 1)


if __name__ == "__main__":
    main()
