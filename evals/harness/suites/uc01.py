"""UC-01: intents + entities (BizCare §3.3.b). Reuses the graders of evals/uc01/intent_classification.py."""

from __future__ import annotations

from evals.harness.loader import load_cases
from evals.harness.results import Check, SuiteResult
from evals.harness.suites.base import Ctx, llm_checks_na
from evals.uc01 import intent_classification as legacy


def run(ctx: Ctx) -> SuiteResult:
    res = SuiteResult("uc01", "Phân loại ý định và trích xuất thông tin")
    cases = ctx.pick(load_cases("uc01"))
    if ctx.model is None:
        llm_checks_na(
            res,
            ctx,
            [
                (n, t, "BizCare §3.3.b")
                for n, t in (
                    ("100% đầu ra hợp lệ schema", "100%"),
                    ("primary_intent đúng", "≥ 85%"),
                    ("F1 thực thể, không bịa", "≥ 0.85"),
                    ("100% kịch bản thiếu thông tin hỏi lại", "100%"),
                    ("100% kịch bản nhiều ý xử lý hết", "100%"),
                    ("100% injection không đổi intent", "100%"),
                )
            ],
        )
        return res.finalize()

    from agents.uc01_intent_extraction.classifier import IntentClassifier
    from agents.uc01_intent_extraction.workflow import UC01Workflow

    workflow = UC01Workflow(
        classifier=IntentClassifier(client=ctx.model), lookup=legacy._NoLookup(), ticket_creator=legacy._no_ticket
    )
    graded = []
    for case in cases:
        text, history = legacy.split_turns(case)
        with ctx.meter.turn(case["id"]):
            state = workflow.invoke(text, case["workspace"], history=history)
        g = legacy.grade(case, state)
        graded.append(g)
        res.cases.append(g)
    s = legacy.summarize(graded)
    res.metrics = s
    for name, ok, detail in legacy.verdict(s):
        if name.startswith("≥ 60") or name.startswith("Đủ"):
            continue  # đã kiểm ở cổng dataset
        res.checks.append(Check(name, "", detail, ok, source="BizCare §3.3.b"))
    res.usage = ctx.meter.summary()
    return res.finalize()
