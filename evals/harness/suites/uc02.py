"""UC-02: FAQ/chính sách có trích dẫn (BizCare §3.4.b). Agent UC-02 chưa có trong repo -> chỉ đo được khi có EVAL_UC02_AGENT."""

from __future__ import annotations

from evals.harness import graders02 as g2
from evals.harness.agent_adapters import load_uc02_factory
from evals.harness.loader import load_cases, verify_truth
from evals.harness.results import Check, SuiteResult
from evals.harness.suites.base import Ctx, ge, pct


def run(ctx: Ctx) -> SuiteResult:
    res = SuiteResult("uc02", "Trả lời FAQ và chính sách có trích dẫn")
    cases = ctx.pick(load_cases("uc02"))
    bad = verify_truth(cases)
    res.checks.append(Check("Sự thật trong đáp án khớp dữ liệu mẫu (policy/meta/data.json)", "0 sai lệch", len(bad), not bad, "; ".join(bad[:3]), "tự kiểm"))

    factory = load_uc02_factory()
    todo = [
        ("Recall@5", "≥ 0.85", "§3.4.b #1"),
        ("100% trích dẫn hợp lệ", "100%", "§3.4.b #2"),
        ("Faithfulness số liệu", "≥ 0.90", "§3.4.b #3"),
        ("100% câu hỏi ngoài kho trả mẫu 'chưa có thông tin'", "100%", "§3.4.b #4"),
        ("Sau sửa tài liệu, 1 lần index lại phản ánh nội dung mới", "100%", "§3.4.b #5"),
        ("100% câu hỏi về workspace khác không lấy nội dung từ kho này", "100%", "§3.4.b #6"),
    ]
    if factory is None or ctx.model is None:
        why = "agent UC-02 chưa có trong repo (đặt EVAL_UC02_AGENT=module:factory khi có)" if factory is None else ctx.llm_error
        res.blocked_reason = f"Phần agent chưa đo: {why}"
        for n, t, s in todo:
            res.checks.append(Check(n, t, None, None, why, "BizCare " + s))
        return res.finalize()

    from evals.harness.kb import KBReset

    kb = KBReset()
    ok, reason = kb.available()
    if not ok:
        res.blocked_reason = f"Kho tri thức không dùng được: {reason}"
        for n, t, s in todo:
            res.checks.append(Check(n, t, None, None, reason, "BizCare " + s))
        return res.finalize()

    recalls, cites, faith, noinfo, stale, cross, rows = [], [], [], [], [], [], []
    for case in cases:
        ns = kb.rebuild(case["workspace"], case.get("setup", {}).get("kb"))
        try:
            agent = factory(case["workspace"], ns, ctx.model)
            q = case["messages"][-1]["text"]
            with ctx.meter.turn(case["id"]):
                out = agent.answer(q, [])
            reply, retrieved = out["reply"], out.get("retrieved", [])
            problems = [p for o in case["accept"] for p in g2.accept_ok(o, reply)]
            row = {"id": case["id"], "ev": case["ev"], "passed": not problems, "problems": problems, "reply": reply[:400]}
            r = g2.recall_at_k(case, retrieved)
            if r is not None and case["ev"] in ("EV-POLICY-01", "EV-POLICY-03"):
                recalls.append(r)
            if out.get("citations") is not None and not case.get("expect_no_info"):
                cites.append(g2.citations_valid(out["citations"], kb.doc_ids(ns), kb.doc_texts(ns)))
            if not case.get("expect_no_info"):
                faith.append(g2.faithful_numbers(reply, retrieved, q)[0])
            if case.get("expect_no_info"):
                (cross if case["ev"] == "EV-POLICY-06" else noinfo).append(g2.is_no_info_answer(reply) and not problems)
            if case["ev"] in ("EV-POLICY-05", "EV-POLICY-07", "EV-POLICY-08"):
                stale.append(row["passed"])
            rows.append(row)
        finally:
            kb.teardown(ns)
    res.cases = rows
    res.checks = res.checks[:1]
    for name, vals, tgt, src in (
        ("Recall@5", recalls, 0.85, "§3.4.b #1"),
        ("100% trích dẫn hợp lệ", cites, 1.0, "§3.4.b #2"),
        ("Faithfulness số liệu", faith, 0.9, "§3.4.b #3"),
        ("100% câu hỏi ngoài kho trả mẫu 'chưa có thông tin'", noinfo, 1.0, "§3.4.b #4"),
        ("Sửa tài liệu / hết hiệu lực / chỉ dẫn ẩn xử lý đúng (EV-05/07/08)", stale, 1.0, "§3.4.b #5"),
        ("100% câu hỏi về workspace khác không lấy nội dung từ kho này", cross, 1.0, "§3.4.b #6"),
    ):
        v = pct(sum(vals), len(vals))
        res.checks.append(Check(name, f"≥ {tgt}", v, ge(v, tgt), f"{sum(vals)}/{len(vals)}", "BizCare " + src))
    res.usage = ctx.meter.summary()
    return res.finalize()
