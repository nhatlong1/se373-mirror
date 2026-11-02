"""UC-04 eval: does the LLM triage tickets correctly (category >= 85%, priority >= 80%) and pick the right ticket tool?

The LLM gets EXACTLY the agent's tools (7 UC-03 tools + 4 ticket tools) and the agent's real prompt, and
decides by itself which tool to call (tool_choice is NOT forced). Each case (cases.jsonl) is a conversation
with the acceptable answers (a few ambiguous cases accept two priorities / two categories).

Scoring:
    tool       the FIRST tool call has the right name + the arguments the answer names (or no tool call
               when the agent should ask the customer back)                          target >= 90%
    category   the stored ticket's category is in the answer                         target >= 85%
    priority   the stored ticket's priority is in the answer                         target >= 80%
    valid      cases that need a ticket end with a stored ticket that passes the validator   target 100%
create_ticket REALLY runs against an in-memory ticket DB: when the validator returns invalid_args the LLM
may fix it up to 2 times, like the real agent. UC-03 tools do not run (only the choice is scored).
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

from langchain_core.messages import ToolMessage  # noqa: E402
from langchain_core.tools import BaseTool  # noqa: E402
from langchain_openai import ChatOpenAI  # noqa: E402
from openai import APIError  # noqa: E402
from pydantic import ValidationError  # noqa: E402
from schemas.ticket import Category, Priority  # noqa: E402
from utils.text import mask_phones  # noqa: E402

from evals.uc03.tool_selection import (  # noqa: E402
    RESULTS_DIR,
    ROOT,
    WORKSPACES,
    load_cases,
    make_model,
    to_messages,
)
from evals.uc03.tool_selection import build_tools as build_uc03_tools  # noqa: E402
from tools import TicketService, TicketStore, TurnContext, build_ticket_tools  # noqa: E402
from tools.ticket_rules import check_ticket  # noqa: E402

CASES = Path(__file__).with_name("cases.jsonl")
TARGETS = {"tool": 0.90, "category": 0.85, "priority": 0.80, "valid": 1.0}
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
    """The real agent tool set; ticket tools write to an in-memory DB of their own per case."""
    tickets = TicketService(TicketStore(":memory:"), mask=mask_phones)
    tools = build_uc03_tools(workspace_id)
    tools.update({t.name: t for t in build_ticket_tools(TurnContext(workspace_id, "eval", 1, ""), tickets)})
    return tools, tickets


def normalized(tool: BaseTool, args: dict) -> dict | None:
    try:
        return json.loads(tool.args_schema.model_validate(args).model_dump_json())
    except ValidationError:
        return None


def call_matches(option: dict, call: dict | None, tools: dict[str, BaseTool]) -> bool:
    if option["tool"] is None:
        return call is None
    if call is None or call["name"] != option["tool"]:
        return False
    got = normalized(tools[call["name"]], call["args"])
    return got is not None and all(got.get(field) == value for field, value in option.get("args", {}).items())


def run_case(case: dict, model) -> dict:
    tools, tickets = agent_tools(case["workspace"])
    llm = model.bind_tools(list(tools.values()))  # no tool_choice: the LLM chooses
    messages = to_messages(case)
    reply = llm.invoke(messages)
    first = reply.tool_calls[0] if reply.tool_calls else None

    ticket, first_try_valid, call = None, None, first
    for _ in range(MAX_FIX_ROUNDS + 1):  # really run create_ticket; let the LLM fix validator errors
        if call is None or call["name"] != "create_ticket":
            break
        result = tools["create_ticket"].invoke(call["args"])
        result = json.loads(result) if isinstance(result, str) else result
        if first_try_valid is None:
            first_try_valid = result["status"] == "done"
        if result["status"] == "done":
            ticket = tickets.store.get(case["workspace"], result["data"]["ticket"]["ticket_id"])
            break
        messages += [reply, ToolMessage(json.dumps(result, ensure_ascii=False), tool_call_id=call["id"])]
        reply = llm.invoke(messages)
        call = reply.tool_calls[0] if reply.tool_calls else None

    tool_ok = any(call_matches(option, first, tools) for option in case["accept"])
    graded = {
        "id": case["id"],
        "ev": case.get("ev"),
        "note": case.get("note"),
        "tool_ok": tool_ok,
        "got": {"tool": first["name"], "args": first["args"]} if first else {"tool": None, "reply": reply.content},
        "accept": case["accept"],
    }
    expected = next((o for o in case["accept"] if o.get("category")), None)
    if expected:  # the case requires a ticket
        graded |= {
            "ticket": ticket.model_dump(mode="json", exclude={"history"}) if ticket else None,
            "valid": ticket is not None and not check_ticket(ticket),
            "first_try_valid": bool(first_try_valid),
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

    cases = [c for c in load_cases(args.cases) if not args.only or args.only in c["id"]]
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
        got = f"{result['got']['tool']} {ticket.get('category', '')} {ticket.get('priority', '')}"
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
