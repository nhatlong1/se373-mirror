"""Eval UC-01: LLM phân loại đúng ý định và trích xuất đúng thực thể không. Mục tiêu ≥ 85%.

Mỗi kịch bản là một tin nhắn khách hàng (tiếng Việt) kèm các đáp án chấp nhận được; chấm output
IntentResult (structured output) của IntentClassifier. Kịch bản lấy tin nhắn THẬT TẬP theo UC-01:
không dấu, viết tắt, nhiều ý định, thiếu mã...

Chạy từ gốc repo bằng Python của backend:
    backend/.venv/Scripts/python -m evals.uc01.intent_classification          # cần API key
    backend/.venv/Scripts/python -m evals.uc01.intent_classification --check  # chỉ kiểm tra kịch bản
Chọn model: EVAL_MODEL=<tên> (mặc định lấy OPENAI_MODEL). Kết quả ghi vào evals/results/.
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

from agents.uc01_intent_extraction.classifier import ClassificationFailure  # noqa: E402
from agents.uc01_intent_extraction.schemas import IntentResult  # noqa: E402
from agents.uc01_intent_extraction.workflow import UC01Workflow  # noqa: E402

CASES = Path(__file__).with_name("cases.jsonl")
RESULTS_DIR = ROOT / "evals" / "results"
TARGET = 0.85


def load_cases(path: Path = CASES) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def intent_result_of(case: dict) -> IntentResult | None:
    """Nếu kịch bản chạy full workflow (đáp án route/missing_fields), trả về kết quả workflow."""
    return case.get("_result")


def grade(case: dict, result: dict) -> dict:
    """Chấm 1 kết quả IntentResult theo mọi đáp án chấp nhận được; đạt khi khớp ít nhất 1."""
    passed = False
    for option in case["accept"]:
        if result["primary_intent"] != option.get("primary_intent", result["primary_intent"]):
            continue
        if "route" in option and result["route"] != option["route"]:
            continue
        if "sentiment" in option and result["sentiment"] != option["sentiment"]:
            continue
        if "order_code" in option and result["entities"].get("order_code", "") != option["order_code"]:
            continue
        if "member_id" in option and result["entities"].get("member_id", "") != option["member_id"]:
            continue
        if "missing_has" in option and option["missing_has"] not in (result.get("missing_fields") or []):
            continue
        if "intents_min" in option and len(result.get("intents") or []) < option["intents_min"]:
            continue
        passed = True
        break
    return {
        "id": case["id"],
        "passed": passed,
        "accept": case["accept"],
        "got": {
            "primary_intent": result["primary_intent"],
            "route": result["route"],
            "sentiment": result["sentiment"],
            "entities": result["entities"],
            "missing_fields": result.get("missing_fields"),
            "confidence": result.get("confidence"),
        },
    }


def check_cases(cases: list[dict]) -> list[str]:
    from pydantic import ValidationError

    from evals.schemas import UC01EvalCase

    problems = []
    for case in cases:
        try:
            UC01EvalCase.model_validate(case)
        except ValidationError as err:
            problems.append(f"{case.get('id', '?')}: {err}")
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

    workflow = UC01Workflow()
    results = []
    for case in cases:
        customer_text = case.get("message") or next(
            (m["text"] for m in reversed(case.get("messages", [])) if m["role"] == "customer"), ""
        )
        try:
            output = workflow.invoke(customer_text, workspace=case.get("workspace"))
            result = output.get("result") or output.get("parsed")
        except ClassificationFailure as exc:
            result = None
            print(f"✗ {case['id']:<28} -> ClassificationFailure: {str(exc)[:80]}")
        if result is not None:
            graded = grade(case, result)
            results.append(graded)
            got = graded["got"]
            print(
                f"{'✓' if graded['passed'] else '✗'} {case['id']:<28} -> "
                f"{got['primary_intent']}/{got['route']} (conf={got['confidence']})"
            )

    if not results:
        print("Không có kịch bản nào chấm được.")
        sys.exit(1)
    passed = sum(r["passed"] for r in results)
    accuracy = passed / len(results)
    print(f"\nĐúng ý định + route: {passed}/{len(results)} = {accuracy:.0%} (mục tiêu {TARGET:.0%})")
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    out = RESULTS_DIR / f"uc01_{datetime.now():%Y%m%d_%H%M%S}.json"
    out.write_text(
        json.dumps(
            {
                "model": "uc01-workflow",
                "run_at": datetime.now().isoformat(timespec="seconds"),
                "accuracy": round(accuracy, 4),
                "passed": passed,
                "total": len(results),
                "target": TARGET,
                "cases": results,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"Đã ghi {out.relative_to(ROOT)}")
    sys.exit(0 if accuracy >= TARGET else 1)


if __name__ == "__main__":
    main()
