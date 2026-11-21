"""Deterministic validator for an IntentResult (UC-01).

Same rules as the platform (schemas.py): enums, 1-3 unique intents, primary in intents, confidence in [0, 1],
only known entity fields, phone / date formats. Pure function of its CLI argument: no file I/O, no network,
no shell commands. Prints JSON to stdout.
"""

from __future__ import annotations

import argparse
import json
import re
import sys

INTENTS = (
    "faq",
    "pricing",
    "order_status",
    "booking",
    "reschedule_cancel",
    "complaint",
    "refund_return",
    "discount_request",
    "human_request",
    "chitchat",
    "out_of_scope",
)
ROUTES = ("answer", "lookup", "ticket", "action", "handoff", "clarify")
SENTIMENTS = ("positive", "neutral", "negative", "angry")
ENTITY_FIELDS = ("order_id", "booking_id", "phone", "email", "product", "size", "date_time", "branch")
PHONE = re.compile(r"^0[35789]\d{8}$")
DATE_TIME = re.compile(r"^\d{4}-\d{2}-\d{2}(T\d{2}:\d{2})?$")


def validate(result: dict) -> dict:
    problems: list[str] = []
    if not isinstance(result, dict):
        return {"valid": False, "problems": ["IntentResult must be a JSON object."]}

    intents = result.get("intents")
    if not isinstance(intents, list) or not 1 <= len(intents) <= 3:
        problems.append("intents: 1 to 3 items.")
        intents = []
    if any(i not in INTENTS for i in intents):
        problems.append(f"intents: each one of {', '.join(INTENTS)}.")
    if len(set(intents)) != len(intents):
        problems.append("intents: no duplicates.")
    if result.get("primary_intent") not in intents:
        problems.append("primary_intent: must be one of intents.")
    if result.get("route") not in ROUTES:
        problems.append(f"route: one of {', '.join(ROUTES)}.")
    if result.get("sentiment", "neutral") not in SENTIMENTS:
        problems.append(f"sentiment: one of {', '.join(SENTIMENTS)}.")
    confidence = result.get("confidence")
    if not isinstance(confidence, int | float) or isinstance(confidence, bool) or not 0 <= confidence <= 1:
        problems.append("confidence: a number in [0, 1].")

    entities = result.get("entities") or {}
    if not isinstance(entities, dict):
        problems.append("entities: must be an object.")
        entities = {}
    for key, value in entities.items():
        if key not in ENTITY_FIELDS:
            problems.append(f"entities.{key}: unknown field.")
        elif not isinstance(value, str):
            problems.append(f"entities.{key}: must be a string (empty when absent).")
    if entities.get("phone") and not PHONE.match(entities["phone"]):
        problems.append("entities.phone: 10-digit Vietnamese mobile number.")
    if entities.get("date_time") and not DATE_TIME.match(entities["date_time"]):
        problems.append("entities.date_time: ISO 8601 YYYY-MM-DD or YYYY-MM-DDTHH:MM.")

    missing = result.get("missing_fields", [])
    if not isinstance(missing, list) or any(m not in ENTITY_FIELDS for m in missing):
        problems.append("missing_fields: list of entity field names.")
    if missing and result.get("route") != "clarify":
        problems.append("route: must be 'clarify' while fields are missing.")
    return {"valid": not problems, "problems": problems}


def main() -> None:
    parser = argparse.ArgumentParser(description="Validate an IntentResult JSON.")
    parser.add_argument("--json", required=True, help="Serialized IntentResult.")
    args = parser.parse_args()
    try:
        data = json.loads(args.json)
    except json.JSONDecodeError as exc:
        print(json.dumps({"valid": False, "problems": [f"invalid JSON: {exc}"]}, ensure_ascii=False))
        sys.exit(1)
    result = validate(data)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    sys.exit(0 if result["valid"] else 1)


if __name__ == "__main__":
    main()
