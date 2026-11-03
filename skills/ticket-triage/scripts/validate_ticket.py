"""Deterministic validator for a ticket draft, before calling create_ticket.

Applies the same checklist as the platform validator (backend/src/tools/ticket_rules.py) so the agent can
self-check. Pure function of its inputs: no network, no file writes, no shell commands. Prints JSON to stdout.
"""

from __future__ import annotations

import argparse
import json
import re
import sys

CATEGORIES = (
    "order_problem",
    "service_problem",
    "health_safety",
    "billing",
    "refund_return",
    "booking_change",
    "account_data",
    "other",
)
PRIORITIES = ("low", "normal", "high", "urgent")
SUMMARY_MAX_CHARS = 300
SUMMARY_MIN_CHARS = 30
REASON_MIN_CHARS = 10
# The only regex: a Vietnamese phone number written anywhere in the summary.
PHONE_IN_TEXT = re.compile(r"(?<!\d)0\d{3} ?\d{3} ?\d{3}(?!\d)")


def validate(
    category: str,
    priority: str,
    priority_reason: str,
    summary: str,
    details: str,
    code: str | None = None,
) -> dict:
    problems = []
    if category not in CATEGORIES:
        problems.append(f"category: must be one of {', '.join(CATEGORIES)}.")
    if priority not in PRIORITIES:
        problems.append(f"priority: must be one of {', '.join(PRIORITIES)}.")
    for field, value in (("summary", summary), ("details", details), ("priority_reason", priority_reason)):
        if not value.strip():
            problems.append(f"{field}: required, must not be empty.")
    summary = summary.strip()
    if len(summary) > SUMMARY_MAX_CHARS:
        problems.append(f"summary: {len(summary)} characters, maximum is {SUMMARY_MAX_CHARS}.")
    elif summary and len(summary) < SUMMARY_MIN_CHARS:
        problems.append(f"summary: too short ({len(summary)} characters) for staff to act on.")
    code = "".join(code.split()).upper() if code else None
    if summary and code and code not in "".join(summary.split()).upper():
        problems.append(f"summary: must mention the code {code}.")
    if PHONE_IN_TEXT.search(summary):
        problems.append("summary: must not contain a phone number.")
    if priority_reason.strip() and len(priority_reason.strip()) < REASON_MIN_CHARS:
        problems.append("priority_reason: too short, explain why this priority was chosen.")
    if category == "health_safety" and priority in ("low", "normal"):
        problems.append("priority: health / safety problems must be high or urgent.")
    return {"valid": not problems, "summary_length": len(summary), "problems": problems}


def main() -> None:
    parser = argparse.ArgumentParser(description="Validate a ticket draft deterministically.")
    parser.add_argument("--category", required=True)
    parser.add_argument("--priority", required=True)
    parser.add_argument("--priority-reason", default="")
    parser.add_argument("--summary", default="")
    parser.add_argument("--details", default="")
    parser.add_argument("--code", default=None, help="Related order / booking code, if any")
    args = parser.parse_args()

    result = validate(args.category, args.priority, args.priority_reason, args.summary, args.details, args.code)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    sys.exit(0 if result["valid"] else 1)


if __name__ == "__main__":
    main()
