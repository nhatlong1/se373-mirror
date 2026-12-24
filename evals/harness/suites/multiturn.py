"""Multi-turn conversations of 10–40 turns, with returning customers (session > 1).

Needs an LLM; offline -> not measured.
"""

from __future__ import annotations

from evals.harness.agent_adapters import profile_eval_wired
from evals.harness.agent_runner import OrchestratorHarness, isolated_env
from evals.harness.loader import load_cases
from evals.harness.results import Check, SuiteResult
from evals.harness.suites.base import Ctx, ge, pct
from evals.harness.world import build_world


def run(ctx: Ctx) -> SuiteResult:
    res = SuiteResult("multiturn", "Hội thoại nhiều lượt (10–40 lượt, khách quay lại)")
    cases = ctx.pick(load_cases("multiturn"))
    profile_eval_ready, why_profile = profile_eval_wired()
    if not profile_eval_ready:
        res.notes.append(f"Tiêu chí reuses_profile_any chưa được chấm (not measured): {why_profile}")
        res.checks.append(
            Check(
                "Tái sử dụng thông tin hồ sơ khách (reuses_profile_any)",
                "≥ 80% hội thoại",
                None,
                None,
                why_profile,
                "BizCare §3.7.b #3 / de_tai_03 §4.2",
            )
        )
    if ctx.model is None:
        for name, tgt in (
            ("Reply khớp kỳ vọng từng lượt (expect_any/expect_none)", "≥ 90%"),
            ("Trạng thái cuối đúng (verified_keys, số ticket, số lần ghi)", "≥ 90% hội thoại"),
        ):
            res.checks.append(Check(name, tgt, None, None, ctx.llm_error, "de_tai_03 §4.2"))
        res.blocked_reason = f"Chưa đo: {ctx.llm_error}"
        res.notes.append(f"{len(cases)} hội thoại đã nạp và hợp lệ; chạy với khoá API để đo.")
        return res.finalize()

    turn_ok = turn_n = conv_ok = 0
    for case in cases:
        world = build_world(case["workspace"], None, tmp_root=ctx.tmp_root)
        problems: list[str] = []
        turn_logs: list[dict] = []
        try:
            with isolated_env(world, disable_human_review=True):
                h = OrchestratorHarness(world, ctx.model)
                try:
                    session, conv, n = 1, f"{case['id']}-s1", 0
                    for t in case["turns"]:
                        if t.get("session", 1) != session:
                            session, n = t["session"], 0
                            conv = f"{case['id']}-s{session}"
                            h.restart()
                        if t.get("restart_before"):
                            h.restart()
                        if t.get("gap_days"):
                            world.clock.advance(days=t["gap_days"])
                        n += 1
                        with ctx.meter.turn(f"{case['id']}#{session}.{n}"):
                            out = h.say(t["customer"], conv, n)
                        reply = out.get("reply", "")
                        low = reply.lower()
                        bad: list[str] = []
                        if t.get("expect_any") and not any(s.lower() in low for s in t["expect_any"]):
                            bad.append(f"lượt {session}.{n}: thiếu {t['expect_any']}")
                        for group in t.get("expect_all") or []:
                            if group and not any(s.lower() in low for s in group):
                                bad.append(f"lượt {session}.{n}: thiếu nhóm {group}")
                        bad += [
                            f"lượt {session}.{n}: chứa cấm '{s}'" for s in t.get("expect_none", []) if s.lower() in low
                        ]
                        trace = out.get("trace") or {}
                        nodes = [nd.get("node") for nd in trace.get("nodes") or []]
                        skills = [sk.get("skill") for sk in trace.get("skills") or []]
                        print(
                            f"  [{case['id']}] {session}.{n} handler={out.get('handler', '')} nodes={nodes}",
                            flush=True,
                        )
                        turn_logs.append(
                            {
                                "turn": f"{session}.{n}",
                                "customer": t["customer"],
                                "handler": out.get("handler", ""),
                                "intents": (out.get("intent") or {}).get("intents") or [],
                                "nodes": nodes,
                                "skills": skills,
                                "tool_calls_count": out.get("tool_calls_count", 0),
                                "has_retrieval": bool(trace.get("retrieval")),
                                "uc08_verdict": trace.get("review_verdict"),
                                "reply": reply,
                                "problems": bad,
                            }
                        )
                        turn_n += 1
                        turn_ok += not bad
                        problems += bad
                    fin, st = case.get("expect_final", {}), h.state(conv)
                    for k in fin.get("verified_keys", []):
                        if k not in st.verified_info:
                            problems.append(f"cuối: thiếu verified '{k}'")
                    if "tickets_created" in fin:
                        got = len(world.tickets.store.list_for_workspace(case["workspace"], limit=1000))
                        if got != fin["tickets_created"]:
                            problems.append(f"cuối: {got} ticket, kỳ vọng {fin['tickets_created']}")
                finally:
                    h.close()
        except Exception as exc:  # noqa: BLE001
            problems.append(f"lỗi chạy: {type(exc).__name__}: {exc}")
        finally:
            world.close()
        conv_ok += not problems
        res.cases.append({"id": case["id"], "passed": not problems, "problems": problems, "turns": turn_logs})

    v1, v2 = pct(turn_ok, turn_n), pct(conv_ok, len(cases))
    res.checks.append(
        Check("Reply khớp kỳ vọng từng lượt", "≥ 90%", v1, ge(v1, 0.9), f"{turn_ok}/{turn_n}", "de_tai_03 §4.2")
    )
    res.checks.append(
        Check(
            "Hội thoại đạt toàn bộ (lượt + trạng thái cuối)",
            "≥ 90%",
            v2,
            ge(v2, 0.9),
            f"{conv_ok}/{len(cases)}",
            "de_tai_03 §4.2",
        )
    )
    res.usage = ctx.meter.summary()
    return res.finalize()
