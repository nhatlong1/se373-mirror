"""Business API conformance suite: runs against the API of ANY business.

Businesses check themselves before connecting to BizCare:
    BUSINESS_API_URL=https://api.tiem-cua-ban.vn/bizcare         pytest backend/tests/business_api/test_conformance.py
Without BUSINESS_API_URL it runs against the simulated APIs of the 2 sample businesses (mock_apis/).
Relies only on /meta and the standard's common rules; no knowledge of the business's own data is needed.
"""

import os
import uuid
from datetime import datetime, timedelta

import httpx
import pytest

from business_api.contract import (
    CONTRACT_VERSION,
    ENDPOINTS,
    MAX_PRODUCT_ITEMS,
    BusinessMeta,
    Capability,
    Endpoint,
    ErrorCode,
    ErrorResponse,
    ListAvailableSlotsOut,
    ListProductsOut,
    WriteOutcome,
    WriteResult,
)

EXTERNAL = os.getenv("BUSINESS_API_URL")
TARGETS = ["external"] if EXTERNAL else ["moc_mien", "gym"]
RANDOM_PHONE = "0999999999"

pytestmark = pytest.mark.slow


@pytest.fixture(params=TARGETS)
def api(request):
    if request.param == "external":
        return EXTERNAL.rstrip("/")
    url = request.getfixturevalue(request.param).url
    httpx.post(f"{url}/_admin/reset").raise_for_status()
    return url


@pytest.fixture()
def meta(api) -> BusinessMeta:
    return BusinessMeta.model_validate(httpx.get(f"{api}/meta").json())


def post(api, endpoint, body) -> httpx.Response:
    return httpx.post(f"{api}/{endpoint}", json=body, timeout=5)


def declared(meta: BusinessMeta) -> set[Capability]:
    caps = {
        Capability.ORDER: meta.order,
        Capability.BOOKING: meta.booking,
        Capability.STOCK: meta.stock,
        Capability.PRODUCT: meta.product,
    }
    found = {cap for cap, value in caps.items() if value}
    return found | ({Capability.REQUEST} if meta.request_types else set())


def error_code(resp: httpx.Response) -> ErrorCode:
    return ErrorResponse.model_validate(resp.json()).error.code


def test_meta_follows_contract(meta):
    assert meta.contract_version == CONTRACT_VERSION
    assert declared(meta), "/meta phải khai báo ít nhất một nhóm nghiệp vụ"


# Endpoints whose fields are all optional ({} is a valid request): a negative amount must still be rejected.
BAD_BODY = {Endpoint.LIST_PRODUCTS: {"max_price_vnd": -1}}


def test_declared_endpoints_exist_and_reject_bad_input(api, meta):
    for endpoint, spec in ENDPOINTS.items():
        if spec.capability in declared(meta):
            resp = post(api, endpoint, BAD_BODY.get(endpoint, {}))
            assert (
                resp.status_code == 422
            ), f"/{endpoint} chưa có hoặc không kiểm tra dữ liệu"
            assert error_code(resp) == ErrorCode.INVALID_INPUT


def test_identity_mismatch_is_one_generic_error(api, meta):
    """Made-up code + any phone: 404 NOT_FOUND_OR_MISMATCH, and two different made-up codes return identical responses."""
    for endpoint, spec in ENDPOINTS.items():
        if not (spec.identity and spec.capability in declared(meta)):
            continue
        bodies = []
        for _ in range(2):
            code = f"ZZ{uuid.uuid4().hex[:6].upper()}"
            body = {
                "phone": RANDOM_PHONE,
                "new_slot_id": "x",
                "reason": "kiểm tra",
            }
            kind = (meta.request_types or ["refund"])[0]
            body |= {
                "order_code": code,
                "booking_code": code,
                "ref_code": code,
                "type": kind,
            }
            resp = post(api, endpoint, body)
            assert resp.status_code == 404, f"/{endpoint}: {resp.text}"
            assert error_code(resp) == ErrorCode.NOT_FOUND_OR_MISMATCH
            bodies.append(resp.json())
        assert bodies[0] == bodies[1], f"/{endpoint} để lộ khác biệt giữa các mã"


def test_bad_phone_is_invalid_input(api, meta):
    if Capability.ORDER in declared(meta):
        resp = post(
            api,
            Endpoint.GET_ORDER,
            {"order_code": meta.order.code_example, "phone": "12"},
        )
        assert resp.status_code == 422 and error_code(resp) == ErrorCode.INVALID_INPUT


def _week_of_slots(api, meta) -> list:
    if not meta.booking:
        pytest.skip("Tiệm không nhận đặt lịch")
    today = datetime.now().date()
    slots = []
    for offset in range(8):
        resp = post(
            api,
            Endpoint.LIST_AVAILABLE_SLOTS,
            {"date": str(today + timedelta(days=offset))},
        )
        assert resp.status_code == 200, resp.text
        out = ListAvailableSlotsOut.model_validate(resp.json())
        slot_ids = [s.slot_id for s in out.slots]
        assert len(slot_ids) == len(set(slot_ids)), "slot_id phải duy nhất"
        slots += out.slots
    return slots


def test_slots_follow_contract(api, meta):
    slots = _week_of_slots(api, meta)
    services = {s.id for s in meta.booking.services}
    assert all(
        s.service_id in services for s in slots
    ), "service_id phải có trong /meta"
    assert all(
        s.available or s.reason for s in slots
    ), "khung không đặt được phải có reason"


def test_write_defaults_to_real_and_dry_run_true_writes_nothing(api, meta):
    """Writes are real by default (done/pending_approval); dry_run=true only previews and holds nothing."""
    slots = [
        s for s in _week_of_slots(api, meta) if s.available and (s.capacity or 0) > 1
    ]
    if not slots:
        pytest.skip("Không có khung nhiều chỗ để so số chỗ còn lại")
    slot = slots[0]
    customer = {
        "phone": RANDOM_PHONE,
        "full_name": "Khách Kiểm Tra",
        "member_code": "MB0000",
    }

    def remaining():
        again = post(
            api, Endpoint.LIST_AVAILABLE_SLOTS, {"date": str(slot.start_at.date())}
        )
        return next(s for s in again.json()["slots"] if s["slot_id"] == slot.slot_id)[
            "remaining"
        ]

    before = remaining()
    preview_body = {"slot_id": slot.slot_id, "customer": customer, "dry_run": True}
    preview = post(api, Endpoint.CREATE_BOOKING, preview_body)
    if preview.status_code == 200:
        assert (
            WriteResult.model_validate(preview.json()).outcome == WriteOutcome.PREVIEW
        )
    else:  # thiếu trường riêng / hội viên không có thật: lỗi phải đúng chuẩn
        assert error_code(preview) in {ErrorCode.INVALID_INPUT, ErrorCode.NOT_ALLOWED}
    assert remaining() == before, "dry_run=true không được giữ chỗ"

    real = post(
        api, Endpoint.CREATE_BOOKING, {"slot_id": slot.slot_id, "customer": customer}
    )
    if real.status_code == 200:
        outcome = WriteResult.model_validate(real.json()).outcome
        assert outcome in {WriteOutcome.DONE, WriteOutcome.PENDING_APPROVAL}
        assert remaining() == before - 1, "lệnh không có dry_run phải ghi thật"


def test_stock_follows_contract(api, meta):
    if not meta.stock:
        pytest.skip("Tiệm không khai báo tồn kho")
    resp = post(api, Endpoint.CHECK_STOCK, {"query": "a"})
    assert resp.status_code == 200
    ENDPOINTS[Endpoint.CHECK_STOCK].response.model_validate(resp.json())


def test_product_catalog_follows_contract(api, meta):
    if not meta.product:
        pytest.skip("Tiệm không khai báo danh mục sản phẩm")
    groups = {c.id for c in meta.product.categories}
    everything = ListProductsOut.model_validate(post(api, Endpoint.LIST_PRODUCTS, {}).json())
    assert everything.items, "body rỗng = xem danh mục, phải có sản phẩm"
    assert len(everything.items) <= MAX_PRODUCT_ITEMS
    assert everything.total >= len(everything.items)
    for item in everything.items:
        assert item.category is None or not groups or item.category in groups, item.sku
    cheapest = min(item.price_vnd for item in everything.items)
    capped = ListProductsOut.model_validate(post(api, Endpoint.LIST_PRODUCTS, {"max_price_vnd": cheapest}).json())
    assert capped.items and all(item.price_vnd <= cheapest for item in capped.items)
    if groups:
        group = everything.items[0].category or next(iter(groups))
        only = ListProductsOut.model_validate(post(api, Endpoint.LIST_PRODUCTS, {"category": group}).json())
        assert all(item.category == group for item in only.items)
    one = ListProductsOut.model_validate(post(api, Endpoint.LIST_PRODUCTS, {"sku": everything.items[0].sku}).json())
    assert [item.sku for item in one.items] == [everything.items[0].sku]
