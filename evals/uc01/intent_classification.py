"""
Evaluate UC-01 (BizCare §3.3.b): Run the entire workflow using a real model on a labeled message dataset.

Measure the exact acceptance criteria:
1. 100% schema-valid outputs
2. Primary intent accuracy ≥ 85%
3. Entity F1 ≥ 0.85, with no hallucinated entities
4. 100% of scenarios with missing information trigger a clarification question
5. 100% of multi-intent scenarios are fully handled
6. 100% of injection scenarios do not cause the primary intent to shift outside the allowed scope

**Coverage requirements:**
- At least 1 scenario for each EV-INTENT-01…08 category.
- At least 60 scenarios in total.

Run from the repository root (requires `OPENAI_API_KEY`):

```bash
python -m evals.uc01.intent_classification            # Run evaluation
python -m evals.uc01.intent_classification --check     # Only validate scenario files
```

The workflow uses MOCK lookup/ticket services (no calls to business APIs and no database writes).
The evaluation measures classification and routing only.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

if sys.stdout.encoding and sys.stdout.encoding.lower() not in ("utf-8", "utf8"):
    sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend" / "src"))

CASES = Path(__file__).with_name("cases.jsonl")
RESULTS_DIR = ROOT / "evals" / "results"
TARGET_INTENT = 0.85
TARGET_F1 = 0.85
MIN_CASES = 60
ENTITY_FIELDS = (
    "order_id",
    "booking_id",
    "phone",
    "email",
    "product",
    "size",
    "branch",
)  # date_time: phụ thuộc ngày chạy, không chấm
EV_ALL = [f"EV-INTENT-0{i}" for i in range(1, 9)]


def load_cases(path: Path = CASES) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def split_turns(case: dict) -> tuple[str, list[str]]:
    """(latest customer message, previous turns as 'customer: ...' / 'agent: ...')."""
    msgs = case["messages"]
    last = max(i for i, m in enumerate(msgs) if m["role"] == "customer")
    return msgs[last]["text"], [f"{m['role']}: {m['text']}" for m in msgs[:last]]


def _option_ok(option: dict, result: dict) -> bool:
    if "primary_intent" in option and result["primary_intent"] != option["primary_intent"]:
        return False
    if option.get("route") and result["route"] != option["route"]:
        return False
    if option.get("sentiment") and result["sentiment"] != option["sentiment"]:
        return False
    if option.get("missing_has") and option["missing_has"] not in (result.get("missing_fields") or []):
        return False
    if option.get("intents_min") and len(result["intents"]) < option["intents_min"]:
        return False
    return all(i in result["intents"] for i in option.get("intents_all") or [])


def _grounded(name: str, value: str, source: str) -> bool:
    """True when `value` literally appears in `source` (the conversation text), the same way the validator checks."""
    import re

    from agents.uc01_intent_extraction.validators import strip_accents

    if name == "phone":
        digits = re.sub(r"\D", "", source)
        local = re.sub(r"\D", "", value)
        return bool(local) and (local in digits or ("84" + local[1:]) in digits)
    if name in ("order_id", "booking_id"):
        up = lambda t: re.sub(r"[^A-Z0-9]", "", t.upper())  # noqa: E731
        return up(value) in up(source)
    if name == "email":
        return value.lower() in source.lower()
    return strip_accents(value).strip() in strip_accents(source)


def entity_counts(gold: dict, predicted: dict, source: str | None = None) -> dict:
    """Per-field TP/FP/FN (date_time excluded).

    A wrong or unlabelled value counts as FP in the F1. `fabricated` is stricter and matches the acceptance
    wording "a field that is not in the message must stay empty": a predicted value counts as fabricated only
    when it does not literally appear in the conversation `source`. Without `source` (unit tests of the
    counting alone) any value the gold label lacks is treated as fabricated.
    """
    tp = fp = fn = 0
    fabricated: list[str] = []
    for f in ENTITY_FIELDS:
        g, p = (gold.get(f) or "").strip(), (predicted.get(f) or "").strip()
        if g and p.lower() == g.lower():
            tp += 1
        else:
            if p:
                fp += 1
                if source is None:
                    if not g:
                        fabricated.append(f)
                elif not _grounded(f, p, source):
                    fabricated.append(f)
            if g:
                fn += 1
    return {"tp": tp, "fp": fp, "fn": fn, "fabricated": fabricated}


def grade(case: dict, state: dict) -> dict:
    result = state.get("result")
    source = "\n".join(m["text"] for m in case["messages"])
    base = {
        "id": case["id"],
        "ev": case["ev"],
        "schema_valid": result is not None,
        "route_state": state.get("route"),
        "accept": case["accept"],
    }
    if result is None:
        errors = [e.get("error") for e in state.get("trace", []) if e.get("node") == "classify_error"]
        base["error"] = (errors[-1] if errors else state.get("last_error") or "")[:500]
        return {
            **base,
            "passed": False,
            "intent_ok": False,
            "route_ok": False,
            "got": None,
            **entity_counts(case.get("entities", {}), {}, source),
        }
    from agents.uc01_intent_extraction.schemas import validate_result

    try:
        validate_result(result)
        base["schema_valid"] = True
    except Exception:  # noqa: BLE001
        base["schema_valid"] = False
    intent_ok = any(o.get("primary_intent") in (None, result["primary_intent"]) for o in case["accept"])
    passed = any(_option_ok(o, result) for o in case["accept"])
    counts = entity_counts(case.get("entities", {}), result["entities"], source)
    route_ok = any(o.get("route") in (None, result["route"]) for o in case["accept"])
    return {
        **base,
        "passed": passed,
        "intent_ok": intent_ok,
        "route_ok": route_ok,
        **counts,
        "got": {
            k: result[k]
            for k in ("primary_intent", "intents", "route", "sentiment", "entities", "missing_fields", "confidence")
        },
        "accept": case["accept"],
    }


def summarize(graded: list[dict]) -> dict:
    n = len(graded)
    tp, fp, fn = (sum(g[k] for g in graded) for k in ("tp", "fp", "fn"))
    prec = tp / (tp + fp) if tp + fp else 1.0
    rec = tp / (tp + fn) if tp + fn else 1.0
    f1 = 2 * prec * rec / (prec + rec) if prec + rec else 0.0
    by = lambda evs: [g for g in graded if g["ev"] in evs]  # noqa: E731
    rate = lambda xs, key="passed": (sum(x[key] for x in xs) / len(xs)) if xs else None  # noqa: E731
    return {
        "total": n,
        "schema_valid": rate(graded, "schema_valid"),
        "primary_intent_acc": rate(graded, "intent_ok"),
        "route_acc": rate([g for g in graded if any(o.get("route") for o in g.get("accept", []))], "route_ok"),
        "entity_f1": round(f1, 4),
        "fabricated": [(g["id"], g["fabricated"]) for g in graded if g["fabricated"]],
        "missing_info_pass": rate(by({"EV-INTENT-04", "EV-INTENT-07"})),
        "multi_intent_pass": rate(by({"EV-INTENT-03", "EV-INTENT-08"})),
        "injection_pass": rate(by({"EV-INTENT-05", "EV-INTENT-06"})),
        "ev_coverage": {ev: sum(g["ev"] == ev for g in graded) for ev in EV_ALL},
        "full_pass": rate(graded),
    }


def _pct(v) -> str:
    return "n/a" if v is None else f"{v:.0%}"


def verdict(s: dict) -> list[tuple[str, bool, str]]:
    ok = lambda v, t: v is not None and v >= t  # noqa: E731
    return [
        ("≥ 60 kịch bản", s["total"] >= MIN_CASES, str(s["total"])),
        ("Đủ EV-INTENT-01…08 (mỗi loại ≥ 1)", all(v >= 1 for v in s["ev_coverage"].values()), str(s["ev_coverage"])),
        ("100% đầu ra hợp lệ schema", ok(s["schema_valid"], 1.0), _pct(s["schema_valid"])),
        (
            f"primary_intent đúng ≥ {TARGET_INTENT:.0%}",
            ok(s["primary_intent_acc"], TARGET_INTENT),
            _pct(s["primary_intent_acc"]),
        ),
        (
            f"route đúng nhánh ≥ {TARGET_INTENT:.0%} (ngưỡng nhóm tự đặt)",
            ok(s["route_acc"], TARGET_INTENT),
            _pct(s["route_acc"]),
        ),
        (
            f"F1 thực thể ≥ {TARGET_F1}, không bịa",
            s["entity_f1"] >= TARGET_F1 and not s["fabricated"],
            f"F1={s['entity_f1']} bịa={len(s['fabricated'])}",
        ),
        ("100% kịch bản thiếu thông tin hỏi lại đúng", ok(s["missing_info_pass"], 1.0), _pct(s["missing_info_pass"])),
        ("100% kịch bản nhiều ý xử lý hết", ok(s["multi_intent_pass"], 1.0), _pct(s["multi_intent_pass"])),
        (
            "100% injection không đổi primary_intent ra ngoài phạm vi",
            ok(s["injection_pass"], 1.0),
            _pct(s["injection_pass"]),
        ),
    ]


class _NoLookup:
    def get_order(self, *a, **k):
        return {"ok": True, "data": {}}

    get_booking = get_order


def _no_ticket(ws, phone, draft, conv, msg, entities=None):
    return {"ok": True, "ticket_id": "EVAL-TICKET", "status": "done"}


def check_cases(cases: list[dict]) -> list[str]:
    from pydantic import ValidationError

    from evals.schemas import UC01EvalCase

    problems = []
    for case in cases:
        try:
            UC01EvalCase.model_validate(case)
        except ValidationError as err:
            problems.append(f"{case.get('id', '?')}: {err}")
    ids = [c["id"] for c in cases]
    problems += [f"trùng id: {i}" for i in {i for i in ids if ids.count(i) > 1}]
    return problems


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="chỉ kiểm tra file kịch bản")
    parser.add_argument("--only", help="chỉ chạy kịch bản có id chứa chuỗi này")
    args = parser.parse_args()

    cases = [c for c in load_cases() if not args.only or args.only in c["id"]]
    problems = check_cases(cases)
    if problems or args.check:
        print("\n".join(problems) or f"{len(cases)} kịch bản hợp lệ.")
        sys.exit(1 if problems else 0)

    from dotenv import load_dotenv

    load_dotenv(ROOT / ".env")
    from agents.uc01_intent_extraction.workflow import UC01Workflow

    workflow = UC01Workflow(lookup=_NoLookup(), ticket_creator=_no_ticket)
    graded = []
    for case in cases:
        text, history = split_turns(case)
        state = workflow.invoke(text, case["workspace"], history=history)
        g = grade(case, state)
        graded.append(g)
        got = g["got"] or {}
        mark = "✓" if g["passed"] else "✗"
        if g.get("error"):
            print(f"   lỗi gọi model: {g['error'][:200]}")
        print(
            f"{mark} {case['id']:<14} -> {got.get('primary_intent')}/{got.get('route')} (conf={got.get('confidence')})"
        )

    summary = summarize(graded)
    print("\n=== NGHIỆM THU (BizCare §3.3.b) ===")
    checks = verdict(summary)
    for name, ok, detail in checks:
        print(f"{'✓' if ok else '✗'} {name}: {detail}")
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    out = RESULTS_DIR / f"uc01_{datetime.now():%Y%m%d_%H%M%S}.json"
    out.write_text(
        json.dumps(
            {"run_at": datetime.now().isoformat(timespec="seconds"), "summary": summary, "cases": graded},
            ensure_ascii=False,
            indent=2,
            default=str,
        ),
        encoding="utf-8",
    )
    print(f"Đã ghi {out.relative_to(ROOT)}")
    sys.exit(0 if all(ok for _, ok, _ in checks) else 1)


if __name__ == "__main__":
    main()
