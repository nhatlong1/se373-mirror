"""Deterministic validation script for order and booking lookup inputs.

Validates tenant codes, normalizes Vietnamese phone numbers, and flags missing fields.
Outputs JSON to stdout so the agent can inspect or self-correct.
"""

from __future__ import annotations

import argparse
import json
import re
import sys

TENANT_PATTERNS = {
    "iron-viet-fitness": {
        "order": re.compile(r"^MS[a-zA-Z0-9]{4,12}$", re.IGNORECASE),
        "member": re.compile(r"^MB[a-zA-Z0-9]{4,12}$", re.IGNORECASE),
        "booking": re.compile(r"^(BK|BKS)[a-zA-Z0-9]{3,12}$", re.IGNORECASE),
    },
    "moc-mien-florist": {
        "order": re.compile(r"^MM\d{4,8}$", re.IGNORECASE),
        "booking": re.compile(r"^TV\d{4,8}$", re.IGNORECASE),
    },
}

PHONE_RE = re.compile(r"^0[35789]\d{8}$")


def normalize_phone(raw: str) -> str:
    cleaned = re.sub(r"[\s\-\.\(\)]", "", raw)
    if cleaned.startswith("+84"):
        cleaned = "0" + cleaned[3:]
    elif cleaned.startswith("84") and len(cleaned) == 11:
        cleaned = "0" + cleaned[2:]
    return cleaned


def validate(workspace: str, code: str | None, phone: str | None) -> dict:
    errors = []
    normalized_phone = ""

    if phone:
        normalized_phone = normalize_phone(phone)
        if not PHONE_RE.match(normalized_phone):
            errors.append(f"Invalid Vietnamese phone number: '{phone}' (normalized: '{normalized_phone}').")
    else:
        errors.append("Missing required phone number.")

    code_type = None
    if not code:
        errors.append("Missing required order or booking code.")
    else:
        patterns = TENANT_PATTERNS.get(workspace)
        if not patterns:
            errors.append(f"Unknown workspace '{workspace}'. Supported: 'iron-viet-fitness', 'moc-mien-florist'.")
        else:
            for kind, pat in patterns.items():
                if pat.match(code.strip()):
                    code_type = kind
                    break
            if not code_type:
                errors.append(f"Code '{code}' does not match expected patterns for workspace '{workspace}'.")

    return {
        "valid": len(errors) == 0,
        "workspace": workspace,
        "code": code.strip() if code else "",
        "code_type": code_type,
        "phone": normalized_phone,
        "errors": errors,
    }


def main():
    parser = argparse.ArgumentParser(description="Validate lookup inputs deterministically.")
    parser.add_argument("--workspace", required=True, help="Tenant workspace ID")
    parser.add_argument("--code", default=None, help="Order or booking code")
    parser.add_argument("--phone", default=None, help="Customer phone number")
    args = parser.parse_args()

    result = validate(args.workspace, args.code, args.phone)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    sys.exit(0 if result["valid"] else 1)


if __name__ == "__main__":
    main()
