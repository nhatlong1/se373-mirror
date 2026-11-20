"""Deterministic validation of order / booking lookup inputs (business-agnostic).

The accepted code format is derived from the sample code the business publishes in its /meta
(`order.code_example` / `booking.code_example`), the same rule as the platform (UC-01 TenantProfile.code_pattern):
same 2-letter prefix as the sample + 2-12 letters/digits. No business table lives in this script.
Pure function of its CLI arguments: no file I/O, no network, no shell commands. Prints JSON to stdout.
"""

from __future__ import annotations

import argparse
import json
import re
import sys

PHONE_RE = re.compile(r"^0[35789]\d{8}$")


def code_pattern(code_example: str | None) -> re.Pattern[str] | None:
    """Sample code ORD1234 -> ^OR[A-Z0-9]{2,12}$. None when the sample has no letter prefix (the API decides)."""
    if not code_example:
        return None
    letters = re.match(r"[A-Za-z]+", code_example)
    if not letters:
        return None
    prefix = letters.group().upper()[:2]
    return re.compile(rf"^{re.escape(prefix)}[A-Z0-9]{{2,12}}$")


def normalize_phone(raw: str) -> str:
    cleaned = re.sub(r"[\s\-\.\(\)]", "", raw)
    if cleaned.startswith("+84"):
        cleaned = "0" + cleaned[3:]
    elif cleaned.startswith("84") and len(cleaned) == 11:
        cleaned = "0" + cleaned[2:]
    return cleaned


def validate(code: str | None, phone: str | None, order_example: str | None, booking_example: str | None) -> dict:
    errors: list[str] = []
    normalized_phone = ""
    if phone:
        normalized_phone = normalize_phone(phone)
        if not PHONE_RE.match(normalized_phone):
            errors.append(f"Invalid Vietnamese phone number: '{phone}' (normalized: '{normalized_phone}').")
    else:
        errors.append("Missing required phone number.")

    code_type = None
    clean_code = (code or "").strip().upper()
    if not clean_code:
        errors.append("Missing required order or booking code.")
    else:
        patterns = {"order": code_pattern(order_example), "booking": code_pattern(booking_example)}
        known = {kind: pat for kind, pat in patterns.items() if pat is not None}
        for kind, pat in known.items():
            if pat.match(clean_code):
                code_type = kind
                break
        if known and code_type is None:
            errors.append(f"Code '{code}' does not match the business's code formats ({', '.join(known)}).")

    return {
        "valid": not errors,
        "code": clean_code,
        "code_type": code_type,
        "phone": normalized_phone,
        "errors": errors,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Validate lookup inputs deterministically.")
    parser.add_argument("--code", default=None, help="Order or booking code given by the customer")
    parser.add_argument("--phone", default=None, help="Customer phone number")
    parser.add_argument("--order-example", default=None, help="order.code_example from the workspace /meta")
    parser.add_argument("--booking-example", default=None, help="booking.code_example from the workspace /meta")
    args = parser.parse_args()

    result = validate(args.code, args.phone, args.order_example, args.booking_example)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    sys.exit(0 if result["valid"] else 1)


if __name__ == "__main__":
    main()
