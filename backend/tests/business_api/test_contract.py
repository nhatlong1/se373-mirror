"""Business API standard: the docs, examples and OpenAPI file always match contract.py."""

import json
from pathlib import Path

import pytest

from business_api.contract import (
    ENDPOINTS,
    BusinessMeta,
    Capability,
    Endpoint,
    ErrorCode,
    ErrorResponse,
    Slot,
)
from business_api.openapi import OUTPUT, render

ROOT = Path(__file__).resolve().parents[3]
DOCS = ROOT / "docs" / "business-api"
MOCK_DATA = ROOT / "mock_apis" / "data"
EXCHANGES = json.loads(
    (DOCS / "examples" / "exchanges.json").read_text(encoding="utf-8")
)


def test_openapi_file_is_generated_from_contract():
    assert (
        OUTPUT.read_text(encoding="utf-8") == render()
    ), "openapi.yaml đã cũ: chạy `python -m business_api.openapi` trong backend/src"


@pytest.mark.parametrize("workspace", ["moc-mien-florist", "iron-viet-fitness"])
def test_example_meta_is_valid(workspace):
    meta = BusinessMeta.model_validate_json(
        (MOCK_DATA / workspace / "meta.json").read_text(encoding="utf-8")
    )
    assert meta.workspace_id == workspace
    location_ids = {loc.id for loc in meta.locations}
    assert len(location_ids) == len(meta.locations)
    for field in meta.booking.extra_fields if meta.booking else []:
        assert (field.type == "choice") == bool(field.choices), field.name


def test_gym_declares_stock_so_check_stock_is_on():
    meta = BusinessMeta.model_validate_json(
        (MOCK_DATA / "iron-viet-fitness" / "meta.json").read_text(encoding="utf-8")
    )
    assert meta.stock is not None


@pytest.mark.parametrize("example", EXCHANGES, ids=[e["title"] for e in EXCHANGES])
def test_examples_match_contract(example):
    spec = ENDPOINTS[Endpoint(example["endpoint"])]
    spec.request.model_validate(example["request"])
    if example["http_status"] < 400:
        spec.response.model_validate(example["response"])
        return
    error = ErrorResponse.model_validate(example["response"]).error
    if error.code == ErrorCode.SLOT_UNAVAILABLE:
        for slot in error.details["alternatives"]:
            Slot.model_validate(slot)


def test_endpoint_rules():
    for endpoint, spec in ENDPOINTS.items():
        fields = spec.request.model_fields
        if spec.write:  # lệnh ghi: mặc định ghi thật; dry_run tuỳ chọn chỉ để xem trước
            assert fields["dry_run"].default is False, endpoint
        if spec.identity:  # cần mã + SĐT
            assert "phone" in fields, endpoint
    assert {spec.capability for spec in ENDPOINTS.values()} == set(Capability)
    assert set(ENDPOINTS) == set(Endpoint) - {Endpoint.META}
