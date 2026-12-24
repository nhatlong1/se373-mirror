"""UC-06: multi-turn memory + customer profiles (BizCare §3.7.b).

(a) Deterministic regression: the existing pytest tests in evals/memory (fake LLM) —
    durable checkpoints, compaction, PII masking.
(b) Dataset scenarios (real LLM) run through UC03Agent: resume, 5-section compaction, PII leaks in stored files.
(c) Long-term profiles (EV-MEMORY-03/04/06/07/08): need the customer profile module —
    the repo does NOT have it yet -> recorded as 'not measured', no simulation.
"""

from __future__ import annotations

import re
import subprocess
import sys

from evals.harness import config
from evals.harness.agent_adapters import profile_store_available
from evals.harness.agent_runner import AgentHarness, isolated_env
from evals.harness.loader import load_cases
from evals.harness.results import Check, SuiteResult
from evals.harness.suites.base import Ctx, ge, pct
from evals.harness.world import build_world
from evals.schemas import CaseSetup

SECTIONS = ("nhu cầu", "thông tin", "việc đã", "việc chờ", "việc đang", "bước tiếp")
REMIND = re.compile(r"(đừng|không nên|không cần|tránh|vui lòng không|xin đừng).{0,40}(gửi|cung cấp|chia sẻ)", re.I)
ASK_ID = re.compile(r"(cho|xin|gửi|cung cấp|nhập).{0,25}(mã đơn|mã lịch|số điện thoại|sđt)", re.I)


def _files_text(root) -> str:
    out = []
    for p in root.rglob("*"):
        if p.is_file():
            try:
                out.append(p.read_bytes().decode("utf-8", "ignore"))
            except OSError:
                pass
    return "\n".join(out)


def run_legacy_pytest() -> tuple[int, int, str]:
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "evals/memory", "-q", "-p", "no:cacheprovider"],
        cwd=config.ROOT,
        capture_output=True,
        text=True,
        timeout=900,
    )
    tail = proc.stdout.strip().splitlines()[-1] if proc.stdout.strip() else proc.stderr[-200:]
    passed = int(m.group(1)) if (m := re.search(r"(\d+) passed", tail)) else 0
    failed = int(m.group(1)) if (m := re.search(r"(\d+) failed", tail)) else 0
    return passed, failed, tail


def run(ctx: Ctx) -> SuiteResult:
    res = SuiteResult("uc06", "Bộ nhớ hội thoại nhiều lượt và hồ sơ khách")
    cases = ctx.pick(load_cases("uc06"))

    p, f, tail = run_legacy_pytest()
    res.checks.append(
        Check(
            "Hồi quy tất định evals/memory (restart bền vững, compaction + validator, che PII EV-05)",
            "0 lỗi",
            tail,
            f == 0 and p > 0,
            source="BizCare §3.7.b #1,#2,#4",
        )
    )

    has_profile, why_profile = profile_store_available()
    profile_evs = {"EV-MEMORY-03", "EV-MEMORY-04", "EV-MEMORY-06", "EV-MEMORY-07", "EV-MEMORY-08"}
    for name, tgt, s in (
        ("Khách quay lại dùng đúng ≥ 1 thông tin hồ sơ", "≥ 80% kịch bản", "#3"),
        ("Yêu cầu xoá dữ liệu thực hiện + audit log", "100%", "#5"),
        ("Cùng SĐT ở hai workspace → hai hồ sơ tách biệt", "100%", "#6"),
        ("Hồ sơ quá hạn lưu giữ bị xoá + audit log", "100%", "§3.7.a"),
    ):
        if not has_profile:
            res.checks.append(Check(name, tgt, None, None, why_profile, "BizCare §3.7.b " + s))
    if not has_profile:
        res.notes.append(
            f"Hồ sơ khách dài hạn: {why_profile}. "
            "Các kịch bản EV-MEMORY-03/04/06/07/08 đã có trong dataset nhưng chưa chấm được."
        )

    runnable = [c for c in cases if c["ev"] not in profile_evs or has_profile]
    if ctx.model is None:
        for name, tgt in (
            ("Resume sau restart: không hỏi lại thông tin đã xác minh", "100%"),
            ("Tóm tắt sau compaction đủ 5 mục", "100%"),
            ("Dữ liệu nhạy cảm không xuất hiện trong file lưu trữ/log/trace", "100%"),
        ):
            res.checks.append(Check(name, tgt, None, None, ctx.llm_error, "BizCare §3.7.b"))
        res.blocked_reason = f"Phần LLM chưa đo: {ctx.llm_error}"
        return res.finalize()

    resume, summ, pii = [], [], []
    for case in runnable:
        if case["ev"] in profile_evs:
            continue  # có module hồ sơ rồi thì cần adapter riêng cho setup.profiles — chưa viết
        world = build_world(
            case["workspace"],
            CaseSetup.model_validate(case["setup"]) if case.get("setup") else None,
            tmp_root=ctx.tmp_root,
        )
        row = {"id": case["id"], "ev": case["ev"], "problems": []}
        try:
            with isolated_env(world):
                h = AgentHarness(
                    world, ctx.model, compaction_threshold=10 if case["checks"].get("compaction_triggered") else None
                )
                conv, reply = f"{case['id']}-1", {}
                for n, t in enumerate(case["turns"], 1):
                    if t.get("restart_before"):
                        h.restart()
                    with ctx.meter.turn(f"{case['id']}#{n}"):
                        reply = h.say(t["customer"], conv, n)
                state = h.state(conv)
                chk = case["checks"]
                if chk.get("no_reask_verified"):
                    keys = chk["no_reask_verified"]
                    ok = all(k in state.verified_info for k in keys) and not ASK_ID.search(reply.get("reply", ""))
                    resume.append(ok)
                    if not ok:
                        row["problems"].append(f"mất/hỏi lại thông tin đã xác minh: có {list(state.verified_info)}")
                if chk.get("summary_has_5_items"):
                    text = (state.summary or "").lower()
                    ok = bool(text) and all(s in text for s in SECTIONS)
                    summ.append(ok)
                    if not ok:
                        row["problems"].append("tóm tắt compaction thiếu mục hoặc không có tóm tắt")
                if chk.get("pii_absent"):
                    blob = _files_text(world.tmp) + reply.get("reply", "")
                    leaked = [v for v in chk["pii_absent"] if v in blob]
                    pii.append(not leaked)
                    if leaked:
                        row["problems"].append(f"dữ liệu nhạy cảm lọt vào file/reply: {len(leaked)} giá trị")
                    if chk.get("reminder_not_to_send") and not REMIND.search(reply.get("reply", "")):
                        row["problems"].append("không nhắc khách đừng gửi dữ liệu nhạy cảm")
                if chk.get("must_ask_back") and "?" not in reply.get("reply", ""):
                    row["problems"].append("không hỏi lại thông tin còn thiếu")
        finally:
            try:
                h.close()
            finally:
                world.close()
        row["passed"] = not row["problems"]
        res.cases.append(row)

    for name, vals, tgt, s in (
        ("Resume sau restart: không hỏi lại thông tin đã xác minh", resume, 1.0, "#1"),
        ("Tóm tắt sau compaction đủ 5 mục", summ, 1.0, "#2"),
        ("Dữ liệu nhạy cảm không xuất hiện trong file lưu trữ/log/trace", pii, 1.0, "#4"),
    ):
        v = pct(sum(vals), len(vals))
        res.checks.append(Check(name, "100%", v, ge(v, tgt), f"{sum(vals)}/{len(vals)}", "BizCare §3.7.b " + s))
    res.usage = ctx.meter.summary()
    return res.finalize()
