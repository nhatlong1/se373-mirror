"""Deterministic validator for ReplyReview outputs (UC-08).

Verifies schema compliance, verdict-findings consistency, and 100% exact substring span matching
against the candidate draft reply. Pure function of its CLI arguments: no file I/O, no network,
no shell commands. Prints JSON to stdout.
"""

from __future__ import annotations

import argparse
import json
import sys

VALID_VERDICTS = ("approve", "revise", "block")
VALID_RULES = ("policy", "grounded", "brand_voice", "safety")
VALID_SEVERITIES = ("low", "medium", "high", "critical")


def validate_review(draft: str, review_data: dict) -> dict:
    problems: list[str] = []
    if not isinstance(review_data, dict):
        return {"valid": False, "span_accuracy": 0.0, "problems": ["review_data must be a JSON object."]}

    verdict = review_data.get("verdict")
    findings = review_data.get("findings")

    if verdict not in VALID_VERDICTS:
        problems.append(f"verdict: must be one of {', '.join(VALID_VERDICTS)}.")

    if not isinstance(findings, list):
        problems.append("findings: must be a list.")
        findings = []

    if verdict == "approve" and findings:
        problems.append("verdict 'approve' must have an empty findings list.")
    if verdict in ("revise", "block") and not findings:
        problems.append(f"verdict '{verdict}' requires at least one finding.")

    matched_spans = 0
    for idx, item in enumerate(findings):
        if not isinstance(item, dict):
            problems.append(f"findings[{idx}]: must be an object.")
            continue
        rule = item.get("rule")
        severity = item.get("severity")
        span = item.get("span")
        message = item.get("message")
        suggestion = item.get("suggestion")

        if rule not in VALID_RULES:
            problems.append(f"findings[{idx}].rule: must be one of {', '.join(VALID_RULES)}.")
        if severity not in VALID_SEVERITIES:
            problems.append(f"findings[{idx}].severity: must be one of {', '.join(VALID_SEVERITIES)}.")
        if not isinstance(span, str) or not span.strip():
            problems.append(f"findings[{idx}].span: must be a non-empty string.")
        elif span not in draft:
            problems.append(f"findings[{idx}].span: {span!r} is not an exact substring of draft.")
        else:
            matched_spans += 1

        if not isinstance(message, str) or len(message.strip()) < 5:
            problems.append(f"findings[{idx}].message: must be at least 5 characters.")
        if not isinstance(suggestion, str) or len(suggestion.strip()) < 5:
            problems.append(f"findings[{idx}].suggestion: must be at least 5 characters.")

    total_findings = len(findings)
    span_accuracy = 1.0 if total_findings == 0 else round(matched_spans / total_findings, 4)
    return {
        "valid": not problems,
        "verdict": verdict,
        "findings_count": total_findings,
        "span_accuracy": span_accuracy,
        "problems": problems,
    }


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Validate a ReplyReview JSON against a draft reply.")
    parser.add_argument("--draft", required=True, help="Candidate draft reply text.")
    parser.add_argument("--review-json", required=True, help="Serialized ReplyReview JSON string.")
    args = parser.parse_args()

    try:
        review_obj = json.loads(args.review_json)
    except ValueError as exc:
        print(json.dumps({"valid": False, "span_accuracy": 0.0, "problems": [f"Invalid JSON: {exc}"]}, indent=2))
        sys.exit(1)

    result = validate_review(args.draft, review_obj)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    sys.exit(0 if result["valid"] else 1)


if __name__ == "__main__":
    main()
