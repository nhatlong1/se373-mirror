"""Regression & eval tests for create_order, split capabilities (Moc Mien vs Iron Viet), and live demo edits."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from agents.orchestrator.graph import _INTENT_VI, _UNSUPPORTED_VI, UNSUPPORTED
from agents.uc01_intent_extraction.prompt import build_system_prompt
from agents.uc01_intent_extraction.router import INTENT_ROUTE, build_plan
from agents.uc01_intent_extraction.schemas import Entities, Intent, Route
from agents.uc01_intent_extraction.tenant import TenantProfile
from business_api.contract import BusinessMeta, Endpoint, OrderStatus, PaymentStatus
from mock_apis.app import create_app
from mock_apis.store import Store
from tools.confirmation import classify_confirmation

DATA_DIR = Path(__file__).resolve().parents[3] / "mock_apis" / "data"
MM = "moc-mien-florist"
GYM = "iron-viet-fitness"


def _profile(workspace: str) -> TenantProfile:
    meta = BusinessMeta.model_validate_json((DATA_DIR / workspace / "meta.json").read_text(encoding="utf-8"))
    return TenantProfile.from_meta(meta)


# ------------------------------------------------------------------ 1. UC-01 order_create & split capabilities


def test_uc01_prompt_distinguishes_order_create_booking_and_catalog():
    mm_prompt = build_system_prompt(_profile(MM))
    assert "order_create:" in mm_prompt
    assert "available slots/classes/PT hours" in mm_prompt
    assert "NOT class/appointment slot availability" in mm_prompt
    assert (
        "Catalog (route browsing, prices, comparisons, and budget filters for these to product_catalog):" in mm_prompt
    )
    assert "Bó hoa" in mm_prompt
    assert INTENT_ROUTE[Intent.ORDER_CREATE] == Route.ACTION
    assert _INTENT_VI[Intent.ORDER_CREATE.value] == "đặt đơn hàng"
    assert _UNSUPPORTED_VI[Intent.ORDER_CREATE.value] == "đặt đơn hàng"

    gym_prof = _profile(GYM)
    gym_prompt = build_system_prompt(gym_prof)
    assert "Gói tập hội viên & vé ngày" in gym_prompt
    assert "Lớp tập nhóm" in gym_prompt
    assert "Gói PT 1 kèm 1" in gym_prompt

    no_catalog_prompt = build_system_prompt(TenantProfile(workspace_id="x", name="Demo", industry="Test"))
    assert "Catalog (" not in no_catalog_prompt


def test_iron_viet_service_catalog_live_query_and_price_update():
    store = Store(GYM, ":memory:")
    api = TestClient(create_app(GYM, store))

    meta = api.get("/meta").json()
    assert meta.get("order") is None
    assert meta.get("booking") is not None
    cat_ids = {c["id"] for c in meta["product"]["categories"]}
    assert {"goi-hoi-vien", "lop-tap-nhom", "goi-pt"} <= cat_ids

    # Query membership plans under 1M VND
    res = api.post("/list_products", json={"category": "goi-hoi-vien", "max_price_vnd": 1_000_000})
    assert res.status_code == 200
    items = res.json()["items"]
    assert any(it["sku"] == "MEM-1M-B" and it["price_vnd"] == 800_000 for it in items)
    assert all(it["price_vnd"] <= 1_000_000 for it in items)

    # Query group class pricing
    cls_res = api.post("/list_products", json={"category": "lop-tap-nhom"})
    assert cls_res.status_code == 200
    assert any(it["sku"] == "CLS-01" and it["price_vnd"] == 80_000 for it in cls_res.json()["items"])

    # Live price edit via /_admin/load immediately reflects in /list_products
    raw = next(p for p in store.all("products") if p.sku == "MEM-1M-B").model_dump(mode="json")
    raw["price_vnd"] = 850_000
    assert api.post("/_admin/load", json={"products": [raw]}).status_code == 200
    updated = api.post("/list_products", json={"sku": "MEM-1M-B"}).json()["items"]
    assert updated[0]["price_vnd"] == 850_000


def test_moc_mien_supports_order_not_booking():
    prof = _profile(MM)
    assert prof.has_order is True and prof.has_booking is False
    assert prof.supports(Intent.ORDER_STATUS) is True
    assert prof.supports(Intent.ORDER_CREATE) is True
    assert prof.supports(Intent.BOOKING) is False
    assert prof.supports(Intent.RESCHEDULE_CANCEL) is False

    order_plan = build_plan([Intent.ORDER_CREATE], Intent.ORDER_CREATE, Entities(), prof)
    assert len(order_plan) == 1
    assert order_plan[0].route == Route.ACTION and not order_plan[0].blocked and order_plan[0].reason == ""

    booking_plan = build_plan([Intent.BOOKING], Intent.BOOKING, Entities(date_time="2026-12-24"), prof)
    assert booking_plan[0].reason == UNSUPPORTED


def test_iron_viet_supports_booking_not_order():
    prof = _profile(GYM)
    assert prof.has_booking is True and prof.has_order is False
    assert prof.supports(Intent.BOOKING) is True
    assert prof.supports(Intent.RESCHEDULE_CANCEL) is True
    assert prof.supports(Intent.ORDER_STATUS) is False
    assert prof.supports(Intent.ORDER_CREATE) is False

    booking_plan = build_plan([Intent.BOOKING], Intent.BOOKING, Entities(date_time="2026-10-26"), prof)
    assert booking_plan[0].route == Route.ACTION and not booking_plan[0].blocked

    order_plan = build_plan([Intent.ORDER_CREATE], Intent.ORDER_CREATE, Entities(), prof)
    assert order_plan[0].reason == UNSUPPORTED

    status_plan = build_plan([Intent.ORDER_STATUS], Intent.ORDER_STATUS, Entities(order_id="MS0001"), prof)
    assert status_plan[0].reason == UNSUPPORTED


# ------------------------------------------------------------------ 2. Confirmation gate for create_order


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("ok em, chốt đặt giúp chị nha", "confirm"),
        ("đặt đơn luôn em", "confirm"),
        ("mua luôn nhé", "confirm"),
        ("đồng ý", "confirm"),
        ("thôi không đặt nữa", "reject"),
        ("khoan đã để mình nghĩ thêm", "reject"),
        ("ok nhưng thêm 2 bó nữa nhé", "unclear"),
    ],
)
def test_confirmation_gate_classifies_create_order_replies(message, expected):
    assert classify_confirmation(message, str(Endpoint.CREATE_ORDER)) == expected


# ------------------------------------------------------------------ 3. Mock API create_order + stock + demo edit


def test_create_order_deducts_stock_and_admin_load_updates_state():
    store = Store(MM, ":memory:")
    api = TestClient(create_app(MM, store))

    before_orders = len(store.all("orders"))
    bh01_before = next(p for p in store.all("products") if p.sku == "BH01").stock["CN01"]

    payload = {
        "customer": {"phone": "0909888777", "full_name": "Đỗ Thị Kiều Oanh"},
        "items": [{"sku": "BH01", "quantity": 2}],
        "fulfillment": "delivery",
        "delivery_address": "86 Trần Văn Hoài, Ninh Kiều",
        "location_id": "CN01",
        "scheduled_date": "2026-12-23",
        "window_label": "08:00-10:00",
    }

    # Preview writes nothing and deducts no stock
    preview = api.post("/create_order", json={**payload, "dry_run": True})
    assert preview.status_code == 200 and preview.json()["outcome"] == "preview"
    assert len(store.all("orders")) == before_orders
    assert next(p for p in store.all("products") if p.sku == "BH01").stock["CN01"] == bh01_before

    # Real commit creates pending/unpaid order and deducts stock
    created = api.post("/create_order", json=payload)
    assert created.status_code == 200
    body = created.json()
    assert body["outcome"] == "done"
    order = body["order"]
    assert order["status"] == OrderStatus.PENDING
    assert order["payment_status"] == PaymentStatus.UNPAID
    assert len(store.all("orders")) == before_orders + 1
    assert next(p for p in store.all("products") if p.sku == "BH01").stock["CN01"] == bh01_before - 2

    # Demo dashboard live edit via /_admin/load (status -> delivering, payment -> paid)
    stored_order = store.order(order["code"], "0909888777")
    assert stored_order is not None
    raw_order = stored_order.model_dump(mode="json")
    raw_order["status"] = OrderStatus.DELIVERING
    raw_order["status_label"] = "Đang giao"
    raw_order["payment_status"] = PaymentStatus.PAID
    raw_order["paid_vnd"] = raw_order["total_vnd"]
    raw_order["amount_due_vnd"] = 0
    assert api.post("/_admin/load", json={"orders": [raw_order]}).status_code == 200

    # Agent's get_order immediately sees the dashboard's live edit
    looked_up = api.post("/get_order", json={"order_code": order["code"], "phone": "0909888777"}).json()["order"]
    assert looked_up["status"] == OrderStatus.DELIVERING
    assert looked_up["payment_status"] == PaymentStatus.PAID
    assert looked_up["amount_due_vnd"] == 0


def test_uc03_eval_cases_jsonl_is_valid():
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
    from evals.uc03 import tool_selection as ev

    assert ev.check_cases(ev.load_cases(ev.CASES)) == []
    assert ev.check_cases(ev.load_cases(ev.CALIB)) == []


def test_uc03_remembers_and_hydrates_nested_customer_phone_on_followup_orders():
    from agents.uc03_agent.agent import UC03Agent
    from memory.state import ConversationState

    state = ConversationState(session_id="s-order", workspace_id=MM)
    UC03Agent._remember_verified(
        state,
        {
            "customer": {"phone": "0909888777", "full_name": "Nguyễn Minh Khang"},
            "items": [{"sku": "BH01", "quantity": 1}],
        },
        {"status": "confirmation_required"},
    )
    assert state.verified_info["phone"] == "0909888777"
    assert state.verified_info["customer_name"] == "Nguyễn Minh Khang"

    # Follow-up turn where LLM copies masked placeholder from history -> restored automatically
    hydrated = UC03Agent._hydrate_verified_placeholders(
        {"customer": {"phone": "[REDACTED_PHONE]", "full_name": "[TÊN]"}, "items": [{"sku": "BH02", "quantity": 3}]},
        state.verified_info,
    )
    assert hydrated["customer"]["phone"] == "0909888777"
    assert hydrated["customer"]["full_name"] == "Nguyễn Minh Khang"

    # Masked format 0909 xxx 777 is also restored
    hydrated_mask = UC03Agent._hydrate_verified_placeholders(
        {"phone": "0909 xxx 777"},
        state.verified_info,
    )
    assert hydrated_mask["phone"] == "0909888777"

    # Genuine invalid digit input from customer is NOT overwritten
    preserved = UC03Agent._hydrate_verified_placeholders(
        {"customer": {"phone": "12345", "full_name": "An"}},
        state.verified_info,
    )
    assert preserved["customer"]["phone"] == "12345"


def test_iron_viet_booking_requires_phone_only_no_member_code():
    from tools.descriptions import describe
    from tools.schemas import build_arg_models

    store = Store(GYM, ":memory:")
    api = TestClient(create_app(GYM, store))

    meta_raw = api.get("/meta").json()
    assert meta_raw["booking"]["customer_fields"] == []

    meta = BusinessMeta.model_validate(meta_raw)
    desc = describe(Endpoint.CREATE_BOOKING, meta)
    assert "mã hội viên" not in desc.lower()
    assert "thẻ hội viên" not in desc.lower()

    models = build_arg_models(meta)
    # Valid with phone only (no member_code, no full_name)
    parsed = models[Endpoint.CREATE_BOOKING].model_validate(
        {"slot_id": "YOGA01@2026-10-26T06:00", "customer": {"phone": "0909123456"}}
    )
    assert parsed.customer.phone == "0909123456"

    # Mock API accepts any 10-digit phone without member_code
    slots = api.post("/list_available_slots", json={"date": "2026-10-22", "service_id": "class"}).json()["slots"]
    open_slot = next(s for s in slots if s["available"])
    created = api.post(
        "/create_booking",
        json={"slot_id": open_slot["slot_id"], "customer": {"phone": "0909123456"}},
    )
    assert created.status_code == 200
    assert created.json()["outcome"] == "done"


def test_verbatim_delivery_address_rule_present_in_prompt_and_tool_description():
    from agents.uc03_agent.prompt import build_uc03_system_prompt
    from tools.descriptions import describe

    mm_meta = BusinessMeta.model_validate_json((DATA_DIR / MM / "meta.json").read_text(encoding="utf-8"))
    prompt = build_uc03_system_prompt(mm_meta)
    assert "NEVER expand, autocomplete, or invent extra ward" in prompt
    desc = describe(Endpoint.CREATE_ORDER, mm_meta)
    assert "nguyên văn delivery_address" in desc


def test_recover_leaked_dsml_tool_calls_parses_xml_into_structured_tool_calls():
    from langchain_core.messages import AIMessage

    from agents.uc03_agent.agent import _recover_leaked_dsml_tool_calls

    leaked = AIMessage(
        content=(
            "Dạ, em kiểm tra lịch KH2004 cho anh/chị ngay ạ.\n\n"
            "< | DSML | calls>\n"
            '< | DSML | invoke name="get_booking">\n'
            '< | DSML | parameter name="booking_code" string="true">KH2004</ | DSML | parameter>\n'
            '< | DSML | parameter name="phone" string="true">0905222333</ | DSML | parameter>\n'
            "</ | DSML | invoke>\n"
            "</ | DSML | calls>"
        )
    )
    recovered = _recover_leaked_dsml_tool_calls(leaked)
    assert "DSML" not in recovered.content
    assert len(recovered.tool_calls) == 1
    assert recovered.tool_calls[0]["name"] == "get_booking"
    assert recovered.tool_calls[0]["args"] == {"booking_code": "KH2004", "phone": "0905222333"}
