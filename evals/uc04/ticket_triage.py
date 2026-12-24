"""UC-04 eval: does the LLM triage tickets correctly (category >= 85%, priority >= 80%) and pick the right ticket tool?

The LLM gets EXACTLY the agent's tools (7 UC-03 tools + 4 ticket tools) and the agent's real prompt, and
decides by itself which tool to call (tool_choice is NOT forced). Each case (cases.jsonl) is a conversation
with the acceptable answers (a few ambiguous cases accept two priorities / two categories).

Like the agent loop, every call really runs and the LLM sees its result (up to 5 LLM calls per case):
UC-03 tools call the mock business API in-process (fresh data per case), ticket tools an in-memory ticket
DB. So the agent may look an order / booking up before it files the ticket, and may fix a create_ticket
the validator rejected (up to 2 times). Codes and phones in the cases match the mock data.

Scoring ("action" = the first call that is not a lookup: get_order, get_booking, list_available_slots,
check_stock):
    tool       the action has the right name + the arguments the answer names; for answers without a
               tool (ask the customer back) or with a lookup, no action at all          target >= 90%
    category   the stored ticket's category is in the answer                         target >= 85%
    priority   the stored ticket's priority is in the answer                         target >= 80%
    valid      cases that need a ticket end with a stored ticket that passes the validator   target 100%
Dedup and blocked status changes are code rules, tested in backend/tests/tools/test_ticket_tools.py.

Run from the repo root with the backend Python:
    backend/.venv/Scripts/python -m evals.uc04.ticket_triage --check   # validate the cases only
    backend/.venv/Scripts/python -m evals.uc04.ticket_triage           # needs OPENAI_API_KEY or GOOGLE_API_KEY
Model: EVAL_PROVIDER=openai|google, EVAL_MODEL=<model name>. Results go to evals/results/.
Any OpenAI-compatible server works through OPENAI_BASE_URL, e.g. Groq: OPENAI_API_KEY=<groq key>,
OPENAI_BASE_URL=https://api.groq.com/openai/v1, EVAL_MODEL=openai/gpt-oss-120b.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend" / "src"))

from fastapi.testclient import TestClient  # noqa: E402
from langchain_core.messages import ToolMessage  # noqa: E402
from langchain_core.tools import BaseTool  # noqa: E402
from langchain_openai import ChatOpenAI  # noqa: E402
from openai import APIError  # noqa: E402
from pydantic import ValidationError  # noqa: E402
from schemas.ticket import Category, Priority  # noqa: E402
from tools.api_client import BusinessApiClient  # noqa: E402
from tools.ticket_rules import check_ticket  # noqa: E402
from utils.text import mask_phones  # noqa: E402

from evals.uc03.tool_selection import (  # noqa: E402
    RESULTS_DIR,
    ROOT,
    WORKSPACES,
    load_cases,
    make_model,
    to_messages,
)
from mock_apis.app import create_app  # noqa: E402
from mock_apis.store import Store  # noqa: E402
from tools import (  # noqa: E402
    ConfirmationGate,
    IdentityGuard,
    PendingActionStore,
    TicketService,
    TicketStore,
    ToolService,
    TurnContext,
    Workspace,
    build_ticket_tools,
    build_tools,
)

CASES = Path(__file__).with_name("cases.jsonl")
TARGETS = {"tool": 0.90, "category": 0.85, "priority": 0.80, "valid": 1.0}
LOOKUP_TOOLS = frozenset({"get_order", "get_booking", "list_available_slots", "check_stock"})
MAX_STEPS = 5  # LLM calls per case: lookups, create_ticket, its fixes
MAX_FIX_ROUNDS = 2  # validator errors -> the LLM may fix up to 2 times (agent_limits.max_schema_self_repair)
RATE_LIMIT_RETRIES = 10


def make_retrying_model():
    """The UC-03 eval model, but an OpenAI-compatible one waits out HTTP 429 instead of failing.

    Free-tier keys allow few tokens per minute (Groq: 8k, one agent request is ~3.6k), so a run hits 429
    often; the openai client sleeps for the server's retry-after before each retry.
    """
    model, name = make_model()
    if isinstance(model, ChatOpenAI):
        model = ChatOpenAI(
            model=model.model_name,
            temperature=model.temperature,
            max_tokens=model.max_tokens,
            max_retries=RATE_LIMIT_RETRIES,
        )
    return model, name


def agent_tools(workspace_id: str) -> tuple[dict[str, BaseTool], TicketService]:
    """The real agent tool set on fresh data: UC-03 tools reach the mock business API in-process (no
    server, nothing over the network), ticket tools write to an in-memory ticket DB."""
    store = Store(workspace_id, ":memory:")
    api = BusinessApiClient("http://testserver", http_client=TestClient(create_app(workspace_id, store)))
    service = ToolService(
        Workspace(workspace_id, api, store.meta), ConfirmationGate(PendingActionStore()), IdentityGuard()
    )
    tickets = TicketService(TicketStore(":memory:"), mask=mask_phones)
    ctx = TurnContext(workspace_id, "eval", 1, "")
    return {t.name: t for t in build_tools(ctx, service) + build_ticket_tools(ctx, tickets)}, tickets


def normalized(tool: BaseTool, args: dict) -> dict | None:
    try:
        return json.loads(tool.args_schema.model_validate(args).model_dump_json())
    except ValidationError:
        return None


def call_matches(option: dict, call: dict | None, tools: dict[str, BaseTool]) -> bool:
    if call is None or call["name"] != option["tool"]:
        return False
    got = normalized(tools[call["name"]], call["args"])
    return got is not None and all(got.get(field) == value for field, value in option.get("args", {}).items())


def first_action(calls: list[dict]) -> dict | None:
    return next((c for c in calls if c["name"] not in LOOKUP_TOOLS), None)


def option_ok(option: dict, calls: list[dict], tools: dict[str, BaseTool]) -> bool:
    action = first_action(calls)
    if option["tool"] is None:  # ask the customer back / answer: lookups are fine, no action
        return action is None
    if option["tool"] in LOOKUP_TOOLS:  # the answer is the lookup itself, not a ticket
        return action is None and any(call_matches(option, c, tools) for c in calls)
    return call_matches(option, action, tools)


def run_tool(tools: dict[str, BaseTool], call: dict) -> dict:
    if call["name"] not in tools:
        return {"status": "invalid_args", "message": f"Unknown tool {call['name']}."}
    result = tools[call["name"]].invoke(call["args"])
    return json.loads(result) if isinstance(result, str) else result  # validation errors come back as JSON


def run_case(case: dict, model) -> dict:
    tools, tickets = agent_tools(case["workspace"])
    llm = model.bind_tools(list(tools.values()))  # no tool_choice: the LLM chooses
    messages = to_messages(case)
    calls: list[dict] = []
    ticket, reply = None, None
    for _ in range(MAX_STEPS):
        reply = llm.invoke(messages)
        if not reply.tool_calls:
            break
        messages.append(reply)
        for call in reply.tool_calls:
            result = run_tool(tools, call)
            calls.append({"name": call["name"], "args": call["args"], "status": result.get("status")})
            messages.append(ToolMessage(json.dumps(result, ensure_ascii=False), tool_call_id=call["id"]))
            if call["name"] == "create_ticket" and result["status"] == "done":
                ticket = tickets.store.get(case["workspace"], result["data"]["ticket"]["ticket_id"])
        attempts = sum(c["name"] == "create_ticket" for c in calls)
        action = first_action(calls)
        if ticket or attempts > MAX_FIX_ROUNDS or (action and action["name"] != "create_ticket"):
            break  # what is scored has happened

    first_try = next((c for c in calls if c["name"] == "create_ticket"), None)
    graded = {
        "id": case["id"],
        "ev": case.get("ev"),
        "note": case.get("note"),
        "tool_ok": any(option_ok(option, calls, tools) for option in case["accept"]),
        "calls": calls,
        "reply": reply.content if reply is not None and not reply.tool_calls else None,
        "accept": case["accept"],
    }
    expected = next((o for o in case["accept"] if o.get("category")), None)
    if expected:  # the case requires a ticket
        graded |= {
            "ticket": ticket.model_dump(mode="json", exclude={"history"}) if ticket else None,
            "valid": ticket is not None and not check_ticket(ticket),
            "first_try_valid": first_try is not None and first_try["status"] == "done",
            "category_ok": ticket is not None and ticket.category in expected["category"],
            "priority_ok": ticket is not None and ticket.priority in expected["priority"],
        }
    return graded


def check_cases(cases: list[dict]) -> list[str]:
    """Answers must name real tools and real fields, and category / priority must be enum values."""
    from evals.schemas import UC04EvalCase

    problems = []
    tools_by_ws = {ws: agent_tools(ws)[0] for ws in WORKSPACES}
    for case in cases:
        try:
            UC04EvalCase.model_validate(case)
        except ValidationError as err:
            problems.append(f"{case.get('id', '?')}: {err}")
            continue
        for option in case["accept"]:
            tool = tools_by_ws[case["workspace"]].get(option["tool"]) if option["tool"] else None
            if option["tool"] and tool is None:
                problems.append(f"{case['id']}: unknown tool {option['tool']}")
                continue
            if tool and set(option.get("args", {})) - set(tool.args_schema.model_fields):
                problems.append(f"{case['id']}: unknown argument in {option['args']}")
            if set(option.get("category") or []) - set(Category):
                problems.append(f"{case['id']}: unknown category {option['category']}")
            if set(option.get("priority") or []) - set(Priority):
                problems.append(f"{case['id']}: unknown priority {option['priority']}")
            if bool(option.get("category")) != bool(option.get("priority")):
                problems.append(f"{case['id']}: give both category and priority")
    return problems


def rate(results: list[dict], key: str) -> tuple[int, int, float]:
    scored = [r[key] for r in results if key in r]
    passed = sum(scored)
    return passed, len(scored), passed / len(scored) if scored else 0.0


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--cases", type=Path, default=CASES, help="case file (default: cases.jsonl)")
    parser.add_argument("--check", action="store_true", help="only validate the case file")
    parser.add_argument("--only", help="only run cases whose id contains this text")
    args = parser.parse_args()

    cases = [
        c for c in load_cases(args.cases) if not c.get("script") and (not args.only or args.only in c["id"])
    ]  # case có "script" do evals.run chấm
    problems = check_cases(cases)
    if problems or args.check:
        print("\n".join(problems) or f"{len(cases)} valid cases.")
        sys.exit(1 if problems else 0)

    try:
        from dotenv import load_dotenv

        load_dotenv(ROOT / ".env")
    except ImportError:
        pass
    model, model_name = make_retrying_model()
    results, stopped = [], None
    for case in cases:
        try:
            result = run_case(case, model)
        except APIError as exc:  # e.g. the provider's daily token limit: keep the finished cases
            stopped = f"{case['id']}: {exc}"
            print(f"Stopped at {stopped}")
            break
        results.append(result)
        marks = "".join(
            "✓" if result.get(key, True) else "✗" for key in ("tool_ok", "category_ok", "priority_ok", "valid")
        )
        ticket = result.get("ticket") or {}
        path = " > ".join(c["name"] for c in result["calls"]) or "(reply)"
        got = f"{path} {ticket.get('category', '')} {ticket.get('priority', '')}"
        print(f"{marks} {case['id']:<28} -> {got}")

    keys = {"tool": "tool_ok", "category": "category_ok", "priority": "priority_ok", "valid": "valid"}
    metrics = {name: rate(results, key) for name, key in keys.items()}
    print()
    for name, (passed, total, value) in metrics.items():
        print(f"{name:<9} {passed}/{total} = {value:.0%} (target {TARGETS[name]:.0%})")
    first_try = rate(results, "first_try_valid")
    print(f"valid on the first create_ticket call (info only): {first_try[0]}/{first_try[1]}")

    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    out = RESULTS_DIR / f"uc04_{args.cases.stem}_{datetime.now():%Y%m%d_%H%M%S}.json"
    report = {
        "model": model_name,
        "cases_file": args.cases.name,
        "run_at": datetime.now().isoformat(timespec="seconds"),
        "stopped": stopped,
        "metrics": {name: {"passed": p, "total": t, "rate": round(v, 4)} for name, (p, t, v) in metrics.items()},
        "targets": TARGETS,
        "cases": results,
    }
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Wrote {out.relative_to(ROOT)}")
    sys.exit(0 if not stopped and all(metrics[name][2] >= TARGETS[name] for name in TARGETS) else 1)


if __name__ == "__main__":
    main()
