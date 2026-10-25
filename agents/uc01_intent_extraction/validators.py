"""Deterministic validation for extracted entities."""

import re
from datetime import datetime

PHONE_RE = re.compile(r"^0\d{9}$")
REGISTRATION_RE = re.compile(r"^MS[A-Z0-9]{8}$", re.IGNORECASE)
MEMBER_RE = re.compile(r"^MB[A-Z0-9]{8}$", re.IGNORECASE)


def validate_phone(value: str) -> bool:
    return not value or bool(PHONE_RE.fullmatch(value.strip()))


def validate_registration_code(value: str) -> bool:
    return not value or bool(REGISTRATION_RE.fullmatch(value.strip()))


def validate_member_id(value: str) -> bool:
    return not value or bool(MEMBER_RE.fullmatch(value.strip()))


def validate_datetime(value: str) -> bool:
    if not value:
        return True
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
        return True
    except ValueError:
        # Permit date-only ISO strings.
        try:
            datetime.strptime(value, "%Y-%m-%d")
            return True
        except ValueError:
            return False


def entity_validation_errors(result) -> list[str]:
    errors = []
    candidates = [
        ("entities.phone", result.entities.phone, validate_phone),
        (
            "entities.order_code",
            result.entities.order_code,
            validate_registration_code,
        ),
        (
            "entities.member_id",
            result.entities.member_id,
            validate_member_id,
        ),
        (
            "entities.date_time",
            result.entities.date_time,
            validate_datetime,
        ),
    ]

    for item in result.intents:
        prefix = f"intents[{item.intent.value}]"
        candidates += [
            (f"{prefix}.phone", item.entities.phone, validate_phone),
            (
                f"{prefix}.order_code",
                item.entities.order_code,
                validate_registration_code,
            ),
            (
                f"{prefix}.member_id",
                item.entities.member_id,
                validate_member_id,
            ),
            (
                f"{prefix}.date_time",
                item.entities.date_time,
                validate_datetime,
            ),
        ]

    for name, value, validator in candidates:
        if value and not validator(value):
            errors.append(f"{name} has invalid format")
    return errors
