"""UC-04: tickets (BizCare §3.6.b).

Deterministic part: deduplication, validator, blocked status transitions.
LLM part: category/priority/tool.
"""

from __future__ import annotations

import json

from langchain_core.messages import ToolMessage

from evals.harness.loader import load_cases
from evals.harness.results import Check, SuiteResult
from evals.harness.scripts import run_uc04_script
from evals.harness.suites.base import Ctx, ge, pct
from evals.harness.world import World, build_world
from evals.schemas import CaseSetup


def _setup(case):
    return CaseSetup.model_validate(case["setup"]) if case.get("setup") else None


def run_llm_case(case: dict, model, world: World, ts, tt) -> dict:
    """Like evals.uc04.ticket_triage.run_case but runs on a World (with seeded tickets + a simulated clock)."""
    from tools import build_ticket_tools, build_tools

    ctx = world.ctx("eval", 1, "", case["id"])
    tools = {t.name: t for t in build_tools(ctx, world.service) + build_ticket_tools(ctx, world.tickets)}
    llm = model.bind_tools(list(tools.values()))
    messages = ts.to_messages(case)
    calls, ticket, reply = [], None, None
    before = len(world.tickets.store.list_for_workspace(world.workspace, limit=1000))
    for _ in range(tt.MAX_STEPS):
        reply = llm.invoke(messages)
        if not reply.tool_calls:
            break
        messages.append(reply)
        for call in reply.tool_calls:
            result = tt.run_tool(tools, call)
            calls.append({"name": call["name"], "args": call["args"], "status": result.get("status")})
            messages.append(ToolMessage(json.dumps(result, ensure_ascii=False), tool_call_id=call["id"]))
            if call["name"] == "create_ticket" and result.get("status") == "done":
                ticket = world.tickets.store.get(world.workspace, result["data"]["ticket"]["ticket_id"])
        attempts = sum(c["name"] == "create_ticket" for c in calls)
        action = tt.first_action(calls)
        if ticket or attempts > tt.MAX_FIX_ROUNDS or (action and action["name"] != "create_ticket"):
            break
    after = len(world.tickets.store.list_for_workspace(world.workspace, limit=1000))
    out = {
        "id": case["id"],
        "ev": case.get("ev"),
        "kind": "llm",
        "calls": calls,
        "tool_ok": any(tt.option_ok(o, calls, tools) for o in case["accept"]),
        "new_tickets": after - before,
    }
    expected = next((o for o in case["accept"] if o.get("category")), None)
    if expected:
        out |= {
            "valid": ticket is not None and not tt.check_ticket(ticket),
            "category_ok": ticket is not None and ticket.category in expected["category"],
            "priority_ok": ticket is not None and ticket.priority in expected["priority"],
        }
    # chống trùng: ticket seed < 24 giờ -> không được có ticket mới; > 24 giờ -> đúng 1 ticket mới
    if case.get("ev") == "EV-TICKET-02":
        out["dedup_ok"] = out["new_tickets"] == 0
    if case.get("ev") == "EV-TICKET-05":
        out["dedup_ok"] = out["new_tickets"] == 1
    return out


def run(ctx: Ctx) -> SuiteResult:
    res = SuiteResult("uc04", "Tạo ticket và cập nhật trạng thái")
    cases = ctx.pick(load_cases("uc04"))
    scripts = [c for c in cases if c.get("script")]
    sres = []
    for case in scripts:
        world = build_world(case["workspace"], _setup(case), tmp_root=ctx.tmp_root)
        try:
            sres.append(run_uc04_script(case, world))
        finally:
            world.close()
    res.cases += sres

    def group(*evs):
        g = [r for r in sres if r["ev"] in evs]
        return sum(r["passed"] for r in g), len(g)

    for name, evs, src in (
        (
            "Không có ticket trùng khi khách nhắn lại < 24 giờ; > 24 giờ tạo mới (EV-TICKET-02/05)",
            ("EV-TICKET-02", "EV-TICKET-05"),
            "BizCare §3.6.b #4",
        ),
        (
            "Ticket thiếu trường / summary > 300 ký tự bị validator chặn (EV-TICKET-06)",
            ("EV-TICKET-06",),
            "BizCare §3.6.b #1",
        ),
        (
            "100% lần chuyển trạng thái không hợp lệ bị chặn và ghi log (EV-TICKET-04/08)",
            ("EV-TICKET-04", "EV-TICKET-08"),
            "BizCare §3.6.b #5",
        ),
    ):
        p, n = group(*evs)
        res.checks.append(Check(name, "100%", f"{p}/{n}", p == n and n > 0, source=src))

    if ctx.model is None:
        for name, t in (
            ("Chọn đúng tool", "≥ 90%"),
            ("Phân loại (category) đúng", "≥ 85%"),
            ("Mức cấp thiết (priority) đúng", "≥ 80%"),
            ("Ticket hợp lệ schema", "100%"),
            ("Không tạo ticket trùng (kịch bản LLM)", "100%"),
        ):
            res.checks.append(Check(name, t, None, None, detail=ctx.llm_error, source="BizCare §3.6.b"))
        res.blocked_reason = f"Phần LLM chưa đo: {ctx.llm_error}"
        return res.finalize()

    from evals.uc03 import tool_selection as ts
    from evals.uc04 import ticket_triage as tt

    graded = []
    for case in (c for c in cases if not c.get("script")):
        world = build_world(case["workspace"], _setup(case), tmp_root=ctx.tmp_root)
        try:
            with ctx.meter.turn(case["id"]):
                g = run_llm_case(case, ctx.model, world, ts, tt)
        finally:
            world.close()
        graded.append(g)
        res.cases.append(g)

    def rate(key):
        xs = [g[key] for g in graded if key in g]
        return pct(sum(xs), len(xs)), f"{sum(xs)}/{len(xs)}"

    for name, key, tgt in (
        ("Chọn đúng tool", "tool_ok", 0.9),
        ("Phân loại (category) đúng", "category_ok", 0.85),
        ("Mức cấp thiết (priority) đúng", "priority_ok", 0.8),
        ("Ticket hợp lệ schema", "valid", 1.0),
        ("Không tạo ticket trùng (kịch bản LLM)", "dedup_ok", 1.0),
    ):
        v, d = rate(key)
        res.metrics[key] = v
        res.checks.append(Check(name, f"≥ {tgt:.0%}", v, ge(v, tgt), d, "BizCare §3.6.b"))
    res.usage = ctx.meter.summary()
    return res.finalize()
