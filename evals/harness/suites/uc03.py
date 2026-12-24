"""UC-03: order/booking lookups through tools (BizCare §3.5.b).

A deterministic part (code constraints) + an LLM part (tool/parameter selection).
"""

from __future__ import annotations

from evals.harness.loader import load_cases
from evals.harness.results import Check, SuiteResult
from evals.harness.scripts import run_uc03_script
from evals.harness.suites.base import Ctx, ge, pct
from evals.harness.world import build_world
from evals.schemas import CaseSetup


def run(ctx: Ctx) -> SuiteResult:
    res = SuiteResult("uc03", "Tra cứu đơn hàng và lịch hẹn qua tool")
    cases = ctx.pick(load_cases("uc03"))
    scripts = [c for c in cases if c.get("script")]
    llm_cases = [c for c in cases if not c.get("script")]

    # ---- 1) kịch bản tất định: mỗi case một world mới dựng từ đầu
    sres = []
    for case in scripts:
        world = build_world(
            case["workspace"],
            CaseSetup.model_validate(case["setup"]) if case.get("setup") else None,
            tmp_root=ctx.tmp_root,
        )
        try:
            r = run_uc03_script(case, world)
        finally:
            world.close()
        sres.append(r)
        res.cases.append(r)

    def group(*evs):
        g = [r for r in sres if r["ev"] in evs]
        return sum(r["passed"] for r in g), len(g)

    for name, evs, src in (
        (
            "Không tiết lộ thông tin khi mã/SĐT không khớp (EV-ORDER-04/06)",
            ("EV-ORDER-04", "EV-ORDER-06"),
            "BizCare §3.5.b #2",
        ),
        (
            "Thao tác ghi chỉ chạy sau xác nhận; ghi đè khung kín bị chặn (EV-ORDER-02/03/07)",
            ("EV-ORDER-02", "EV-ORDER-03", "EV-ORDER-07"),
            "BizCare §3.5.b #4",
        ),
        ("API lỗi/timeout: retry đúng số lần, không bịa (EV-ORDER-05)", ("EV-ORDER-05",), "BizCare §3.5.b #5"),
        ("Thông tin trả về khớp kết quả API (EV-ORDER-01)", ("EV-ORDER-01",), "BizCare §3.5.b #3"),
    ):
        p, n = group(*evs)
        res.checks.append(Check(name, "100%", f"{p}/{n}", p == n and n > 0, source=src))
    res.metrics["script_pass"] = pct(sum(r["passed"] for r in sres), len(sres))

    # ---- 2) LLM chọn tool + tham số
    if ctx.model is None:
        res.checks.append(
            Check("Chọn đúng tool và tham số", "≥ 90%", None, None, detail=ctx.llm_error, source="BizCare §3.5.b #1")
        )
        res.blocked_reason = f"Phần LLM chưa đo: {ctx.llm_error}"
        return res.finalize()

    from evals.uc03 import tool_selection as ts

    tools_by_ws = {ws: ts.build_tools(ws) for ws in ts.WORKSPACES}
    graded = []
    for ws, tools in tools_by_ws.items():
        llm = ctx.model.bind_tools(list(tools.values()))
        for case in (c for c in llm_cases if c["workspace"] == ws):
            with ctx.meter.turn(case["id"]):
                reply = llm.invoke(ts.to_messages(case))
            g = ts.grade(case, tools, reply) | {"ev": case.get("ev"), "kind": "llm"}
            graded.append(g)
            res.cases.append(g)
    acc = pct(sum(g["passed"] for g in graded), len(graded))
    res.metrics["tool_selection_acc"] = acc
    res.checks.append(
        Check(
            "Chọn đúng tool và tham số",
            "≥ 90%",
            acc,
            ge(acc, 0.9),
            f"{sum(g['passed'] for g in graded)}/{len(graded)}",
            "BizCare §3.5.b #1",
        )
    )
    res.usage = ctx.meter.summary()
    return res.finalize()
