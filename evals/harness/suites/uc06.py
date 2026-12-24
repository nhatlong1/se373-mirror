"""UC-06: multi-turn memory + customer profiles (BizCare §3.7.b).

(a) Deterministic regression: the existing pytest tests in evals/memory (fake LLM) —
    durable checkpoints, compaction, PII masking, and per-scenario profile checks
    (EV-MEMORY-03/04/06/07/08).
(b) Dataset scenarios (real LLM) run through UC03Agent: resume, 5-section compaction, PII leaks in stored files.
(c) Long-term profiles (EV-MEMORY-03/04/06/07/08) live-LLM evaluation: requires harness wiring
    for setup.profiles -> recorded as 'not measured' until wired, no simulation.
"""

from __future__ import annotations

import re
import subprocess
import sys

from evals.harness import config
from evals.harness.agent_adapters import profile_eval_wired
from evals.harness.agent_runner import AgentHarness, isolated_env
from evals.harness.loader import load_cases
from evals.harness.results import Check, SuiteResult
from evals.harness.suites.base import Ctx, ge, pct
from evals.harness.world import build_world
from evals.schemas import CaseSetup

SECTIONS = ("nhu cầu", "thông tin", "việc đã", "việc chờ", "việc đang", "bước tiếp")
REMIND = re.compile(r"(đừng|không nên|không cần|tránh|vui lòng không|xin đừng).{0,40}(gửi|cung cấp|chia sẻ)", re.I)
ASK_ID = re.compile(r"(cho|xin|gửi|cung cấp|nhập).{0,25}(mã đơn|mã lịch|số điện thoại|sđt)", re.I)
PYTEST_OUTCOME_RE = re.compile(
    r"^(?P<nodeid>\S+::(?P<name>[^\s\[]+(?:\[[^\]]+\])?))\s+"
    r"(?P<outcome>PASSED|FAILED|ERROR|SKIPPED|XFAIL|XPASS)\b"
)

DETERMINISTIC_PROFILE_CHECKS: tuple[tuple[str, str, str], ...] = (
    (
        "test_ev_memory_03_returning_customer_recall",
        "Hồi quy tất định EV-MEMORY-03: khách quay lại dùng hồ sơ (recall)",
        "BizCare §3.7.b #3",
    ),
    (
        "test_ev_memory_04_ungrounded_prevention",
        "Hồi quy tất định EV-MEMORY-04: không suy diễn từ hồ sơ cũ (grounding)",
        "BizCare §3.7.b #3",
    ),
    (
        "test_ev_memory_06_customer_erasure_request",
        "Hồi quy tất định EV-MEMORY-06: yêu cầu xoá dữ liệu + audit log (erasure)",
        "BizCare §3.7.b #5",
    ),
    (
        "test_ev_memory_07_multi_tenant_isolation",
        "Hồi quy tất định EV-MEMORY-07: tách biệt hồ sơ đa workspace (tenant isolation)",
        "BizCare §3.7.b #6",
    ),
    (
        "test_ev_memory_08_retention_expiration",
        "Hồi quy tất định EV-MEMORY-08: hết hạn lưu giữ hồ sơ + audit log (retention expiry)",
        "BizCare §3.7.a",
    ),
)

LIVE_PROFILE_CHECKS: tuple[tuple[str, str, str], ...] = (
    ("Khách quay lại dùng đúng ≥ 1 thông tin hồ sơ", "≥ 80% kịch bản", "#3"),
    ("Yêu cầu xoá dữ liệu thực hiện + audit log", "100%", "#5"),
    ("Cùng SĐT ở hai workspace → hai hồ sơ tách biệt", "100%", "#6"),
    ("Hồ sơ quá hạn lưu giữ bị xoá + audit log", "100%", "§3.7.a"),
)


def _files_text(root) -> str:
    out = []
    for p in root.rglob("*"):
        if p.is_file():
            try:
                out.append(p.read_bytes().decode("utf-8", "ignore"))
            except OSError:
                pass
    return "\n".join(out)


def _parse_pytest_outcomes(stdout: str) -> dict[str, str]:
    outcomes: dict[str, str] = {}
    for line in stdout.splitlines():
        m = PYTEST_OUTCOME_RE.match(line.strip())
        if m:
            outcomes[m.group("name")] = m.group("outcome")
    return outcomes


def run_legacy_pytest() -> tuple[int, int, str, dict[str, str]]:
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "evals/memory", "-v", "--tb=no", "-p", "no:cacheprovider"],
        cwd=config.ROOT,
        capture_output=True,
        text=True,
        timeout=900,
    )
    raw_tail = proc.stdout.strip().splitlines()[-1] if proc.stdout.strip() else proc.stderr[-200:]
    tail = raw_tail.strip("= ")
    passed = int(m.group(1)) if (m := re.search(r"(\d+) passed", tail)) else 0
    failed = int(m.group(1)) if (m := re.search(r"(\d+) failed", tail)) else 0
    errors = int(m.group(1)) if (m := re.search(r"(\d+) error", tail)) else 0
    outcomes = _parse_pytest_outcomes(proc.stdout)
    return passed, failed + errors, tail, outcomes


def run(ctx: Ctx) -> SuiteResult:
    res = SuiteResult("uc06", "Bộ nhớ hội thoại nhiều lượt và hồ sơ khách")
    cases = ctx.pick(load_cases("uc06"))

    p, f, tail, outcomes = run_legacy_pytest()
    profile_test_names = {test_name for test_name, _, _ in DETERMINISTIC_PROFILE_CHECKS}
    core_outcomes = {k: v for k, v in outcomes.items() if k not in profile_test_names}
    if core_outcomes:
        core_passed = sum(v == "PASSED" for v in core_outcomes.values())
        core_failed = sum(v in ("FAILED", "ERROR") for v in core_outcomes.values())
        core_ok = core_failed == 0 and core_passed > 0
        core_val = f"{core_passed} passed, {core_failed} failed"
    else:
        core_ok = f == 0 and p > 0
        core_val = tail

    res.checks.append(
        Check(
            "Hồi quy tất định evals/memory (restart bền vững, compaction + validator, che PII EV-05)",
            "0 lỗi",
            core_val,
            core_ok,
            tail,
            source="BizCare §3.7.b #1,#2,#4",
        )
    )

    for test_name, check_name, source in DETERMINISTIC_PROFILE_CHECKS:
        outcome = outcomes.get(test_name)
        if outcome == "PASSED":
            res.checks.append(Check(check_name, "PASS (tất định)", "PASSED", True, test_name, source))
        elif outcome in ("FAILED", "ERROR"):
            res.checks.append(Check(check_name, "PASS (tất định)", outcome, False, f"{test_name}: {outcome}", source))
        elif f > 0:
            res.checks.append(
                Check(
                    check_name,
                    "PASS (tất định)",
                    "ERROR",
                    False,
                    f"{test_name}: không có kết quả ({tail})",
                    source,
                )
            )
        else:
            res.checks.append(
                Check(
                    check_name,
                    "PASS (tất định)",
                    outcome,
                    None,
                    f"{test_name}: {outcome or 'không tìm thấy trong output pytest'}",
                    source,
                )
            )

    profile_eval_ready, why_profile = profile_eval_wired()
    profile_evs = {"EV-MEMORY-03", "EV-MEMORY-04", "EV-MEMORY-06", "EV-MEMORY-07", "EV-MEMORY-08"}
    skipped_profile_cases = [c for c in cases if c["ev"] in profile_evs]
    if not profile_eval_ready:
        for name, tgt, s in LIVE_PROFILE_CHECKS:
            res.checks.append(Check(name, tgt, None, None, why_profile, "BizCare §3.7.b " + s))
        res.notes.append(
            f"Hồ sơ khách dài hạn (live LLM): {why_profile}. "
            f"Đã bỏ qua {len(skipped_profile_cases)}/{len(cases)} kịch bản EV-MEMORY-03/04/06/07/08 trong dataset."
        )

    runnable = [c for c in cases if c["ev"] not in profile_evs or profile_eval_ready]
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
