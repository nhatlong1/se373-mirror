"""Offline tests for UC-01 contracts and routing helpers."""

import pytest
from pydantic import ValidationError

from agents.uc01_intent_extraction.schemas import IntentResult, validate_result
from agents.uc01_intent_extraction.validators import (
    validate_datetime,
    validate_member_id,
    validate_phone,
    validate_registration_code,
)

BASE = {
    "primary_intent": "order_status",
    "intents": [
        {
            "intent": "order_status",
            "entities": {"order_code": "MS12AB34CD"},
            "missing_fields": [],
        }
    ],
    "entities": {"order_code": "MS12AB34CD"},
    "sentiment": "neutral",
    "confidence": 0.93,
    "missing_fields": [],
    "route": "lookup",
    "rationale": "lookup registration",
}


def test_valid_schema():
    assert validate_result(BASE).primary_intent.value == "order_status"


def test_rejects_extra_field():
    data = {**BASE, "surprise": "must fail"}
    with pytest.raises(ValidationError):
        IntentResult.model_validate(data)


def test_primary_must_be_in_intents():
    data = {**BASE, "primary_intent": "pricing"}
    with pytest.raises(ValueError):
        validate_result(data)


def test_missing_fields_requires_clarify():
    data = {**BASE, "missing_fields": ["order_code"]}
    with pytest.raises(ValueError):
        validate_result(data)


def test_vietnamese_phone_format():
    assert validate_phone("0912345678")
    assert not validate_phone("912345678")
    assert not validate_phone("09123abc78")  # pragma: allowlist secret


def test_registration_and_member_codes():
    assert validate_registration_code("MS12AB34CD")
    assert not validate_registration_code("MS123")
    assert validate_member_id("MB12AB34CD")
    assert not validate_member_id("MB123")


def test_datetime_format():
    assert validate_datetime("2026-10-25")
    assert validate_datetime("2026-10-25T14:30:00")
    assert not validate_datetime("tomorrow maybe")
