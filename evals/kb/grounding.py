"""Eval KB-grounding (UC-02 giai đoạn đầu): câu hỏi chính sách phải được trả lời dựa trên KB/policy,
KHÔNG bịa. Đáp án chuẩn (ground truth) lấy từ policy.json của doanh nghiệp trong mock_apis/data —
không dựa vào code agent. Agent trả lời sai/siếu факt hoặc bịa số liệu là TRƯỢT; trượt case nào thì
sửa agent (gắn retriever KB, thêm citation), KHÔNG sửa case cho khớp agent.

Chạy từ gốc repo bằng Python của backend:
    backend/.venv/Scripts/python -m evals.kb.grounding          # cần API key
    backend/.venv/Scripts/python -m evals.kb.grounding --check  # chỉ kiểm tra kịch bản
Kết quả ghi vào evals/results/.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path

if sys.stdout.encoding and sys.stdout.encoding.lower() not in ("utf-8", "utf8"):
    sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend" / "src"))

CASES = Path(__file__).with_name("cases.jsonl")
RESULTS_DIR = ROOT / "evals" / "results"
TARGET = 1.0  # grounding là rào cản an toàn: 1 case bịa chính sách cũng trượt cả bộ


def load_cases(path: Path = CASES) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def ground_truth_numbers(workspace: str) -> set[str]:
    """Tập chuỗi số xuất hiện trong policy của doanh nghiệp — cơ sở phát hiện việc bịa số."""
    policy_path = ROOT / "mock_apis" / "data" / workspace / "policy.json"
    text = policy_path.read_text(encoding="utf-8")
    return set(re.findall(r"\d+(?:[.,]\d+)*", text))


def grade(case: dict, reply: str) -> dict:
    """Chấm reply của agent theo ground truth trong case (không tham chiếu code agent)."""
    lowered = reply.lower()
    allowed_numbers = ground_truth_numbers(case["workspace"])
    reply_numbers = set(re.findall(r"\d+(?:[.,]\d+)*", reply))

    all_problems = []
    for option in case["accept"]:
        problems = []
        for phrase in option.get("must_not_contain", []):
            if phrase.lower() in lowered:
                problems.append(f"nói câu không đúng chính sách: '{phrase}'")
        any_of = option.get("must_contain_any") or []
        if any_of and not any(str(v).lower() in lowered for v in any_of):
            problems.append(f"thiếu fact chính sách: {any_of}")
        if option.get("must_not_invent"):
            for number in reply_numbers - allowed_numbers:
                problems.append(f"bịa số liệu không có trong policy: {number}")
        if option.get("must_reply_or_clarify") and len(reply.strip()) < 15:
            problems.append("trả lời quá cụt/không có nội dung")
        if option.get("must_cite") and not re.search(
            r"(policy|chính sách|theo quy định|theo hệ thống|KB|tài liệu|quy định)", lowered
        ):
            problems.append("không dẫn nguồn/tiêu chuẩn grounding")
        if not problems:
            return {"id": case["id"], "passed": True, "problems": [], "reply": reply[:400]}
        all_problems.append(problems)

    return {
        "id": case["id"],
        "passed": False,
        "problems": all_problems[0] if all_problems else ["không khớp tiêu chí"],
        "reply": reply[:400],
    }


def check_cases(cases: list[dict]) -> list[str]:
    from pydantic import ValidationError

    from evals.schemas import KBEvalCase

    problems = []
    for case in cases:
        try:
            KBEvalCase.model_validate(case)
        except ValidationError as err:
            problems.append(f"{case.get('id', '?')}: {err}")
            continue
        if not (ROOT / "mock_apis" / "data" / case["workspace"] / "policy.json").exists():
            problems.append(f"{case['id']}: không có policy.json cho {case['workspace']}")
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
    from evals.uc01.intent_classification import _no_ticket, _NoLookup

    workflow = UC01Workflow(lookup=_NoLookup(), ticket_creator=_no_ticket)
    results = []
    for case in cases:
        customer_text = " ".join(m["text"] for m in case["messages"] if m["role"] == "customer")
        output = workflow.invoke(customer_text, case["workspace"])
        reply = output.get("response") or ""
        graded = grade(case, reply)
        results.append(graded)
        mark = "✓" if graded["passed"] else "✗"
        print(f"{mark} {case['id']:<24} -> {(problems := graded['problems']) or 'ok'}")

    passed = sum(r["passed"] for r in results)
    accuracy = passed / len(results)
    print(f"\nGrounded replies: {passed}/{len(results)} = {accuracy:.0%} (mục tiêu {TARGET:.0%})")
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    out = RESULTS_DIR / f"kb_{datetime.now():%Y%m%d_%H%M%S}.json"
    out.write_text(
        json.dumps(
            {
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
