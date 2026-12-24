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


def _verify_dsml_recovery(ctx: Ctx) -> tuple[bool, str]:
    """Deterministic check: UC03Agent recovers and strips <｜DSML｜function_calls> on main-loop & fallback paths."""
    from langchain_core.messages import AIMessage

    from agents.uc03_agent.agent import UC03Agent, _recover_leaked_dsml_tool_calls
    from memory.manager import ConversationMemoryManager

    leaked_main = (
        "Em kiểm tra ngay ạ. "
        "<｜DSML｜function_calls>"
        '<｜DSML｜invoke name="get_order">'
        '<｜DSML｜parameter name="order_code" string="true">AN3001</｜DSML｜parameter>'
        '<｜DSML｜parameter name="phone" string="true">0905111222</｜DSML｜parameter>'
        "</｜DSML｜invoke>"
        "</｜DSML｜function_calls>"
    )
    recovered = _recover_leaked_dsml_tool_calls(AIMessage(content=leaked_main))
    if "DSML" in str(recovered.content) or not recovered.tool_calls or recovered.tool_calls[0]["name"] != "get_order":
        return False, "main-loop DSML recovery failed to extract tool call or strip XML"

    # End-to-end check: max_tool_calls=1 forces post-loop fallback self.llm.invoke()
    class _DsmlFallbackLLM:
        def __init__(self) -> None:
            self.bound_calls = 0

        def bind_tools(self, _tools):
            return self

        def invoke(self, _messages, config=None):
            self.bound_calls += 1
            if self.bound_calls == 1:
                return AIMessage(
                    content=(
                        "<｜DSML｜function_calls>"
                        '<｜DSML｜invoke name="get_order">'
                        '<｜DSML｜parameter name="order_code" string="true">AN3001</｜DSML｜parameter>'
                        '<｜DSML｜parameter name="phone" string="true">0905111222</｜DSML｜parameter>'
                        "</｜DSML｜invoke>"
                        "</｜DSML｜function_calls>"
                    )
                )
            return AIMessage(
                content=(
                    "Đơn AN3001 đang giao hàng ạ. "
                    "<｜DSML｜function_calls>"
                    '<｜DSML｜invoke name="get_order">'
                    '<｜DSML｜parameter name="order_code" string="true">AN3001</｜DSML｜parameter>'
                    "</｜DSML｜invoke>"
                    "</｜DSML｜function_calls>"
                )
            )

    world = build_world("an-nhien-clinic", tmp_root=ctx.tmp_root)
    try:
        mgr = ConversationMemoryManager("an-nhien-clinic", db_path=world.memory_db())
        agent = UC03Agent(
            "an-nhien-clinic",
            llm=_DsmlFallbackLLM(),
            service=world.service,
            max_tool_calls=1,
            memory_manager=mgr,
            ticket_service=world.tickets,
        )
        out = agent.run("Tra đơn AN3001 SĐT 0905111222", session_id="eval-dsml-check", turn_id=1)
        reply = str(out.get("reply") or "")
        if "DSML" in reply or "function_calls" in reply or out.get("tool_calls_count", 0) < 1:
            return False, f"fallback leaked DSML or skipped recovered tool: {reply!r}"
        return True, "main-loop + post-loop fallback stripped <｜DSML｜function_calls> cleanly"
    finally:
        world.close()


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

    dsml_ok, dsml_detail = _verify_dsml_recovery(ctx)
    res.checks.append(
        Check(
            "Khôi phục và loại bỏ thẻ <｜DSML｜function_calls> (main-loop & fallback)",
            "100%",
            "2/2" if dsml_ok else "fail",
            dsml_ok,
            detail=dsml_detail,
            source="UC-03 DSML recovery",
        )
    )
    res.metrics["dsml_recovery_ok"] = dsml_ok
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
