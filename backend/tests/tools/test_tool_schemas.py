"""Tools, schemas and descriptions built from /meta: not a single line of code specific to one business.

Includes a third business (Sen Mây Spa from the brief) that never existed in the code: /meta alone gives the agent
the full tool set, descriptions using the business's own terminology, and the business's custom parameters.
"""

from pathlib import Path

import pytest

from business_api.contract import ENDPOINTS, BusinessMeta, Endpoint, ProductCapability
from tools import (
    ConfirmationGate,
    IdentityGuard,
    PendingActionStore,
    ToolService,
    TurnContext,
)
from tools.api_client import BusinessApiClient
from tools.langchain_tools import build_tools
from tools.workspace import Workspace

DATA = Path(__file__).resolve().parents[3] / "mock_apis" / "data"
SPA = BusinessMeta.model_validate(
    {
        "workspace_id": "sen-may-spa",
        "name": "Sen Mây Spa",
        "industry": "Spa, chăm sóc da",
        "locations": [{"id": "son-tra", "name": "Sơn Trà, Đà Nẵng"}],
        "booking": {
            "label": "lịch hẹn liệu trình",
            "code_example": "SM1001",
            "services": [
                {"id": "facial", "label": "Chăm sóc da mặt"},
                {"id": "massage", "label": "Massage body"},
            ],
            "customer_fields": ["full_name"],
            "extra_fields": [
                {
                    "name": "skin_type",
                    "label": "Loại da",
                    "type": "choice",
                    "required": True,
                    "choices": ["dau", "kho", "hon_hop", "nhay_cam"],
                },
            ],
        },
        "stock": {"label": "mỹ phẩm bán lẻ"},
    }
)


def meta(workspace: str) -> BusinessMeta:
    return BusinessMeta.model_validate_json((DATA / workspace / "meta.json").read_text("utf-8"))


def tools_for(m: BusinessMeta) -> dict:
    api = BusinessApiClient("http://127.0.0.1:9")  # không gọi API trong các test này
    service = ToolService(
        Workspace(m.workspace_id, api, m),
        ConfirmationGate(PendingActionStore()),
        IdentityGuard(),
    )
    return {t.name: t for t in build_tools(TurnContext(m.workspace_id, "c", 1, ""), service)}


def schema(tools: dict, name: str) -> dict:
    return tools[name].args_schema.model_json_schema()


def test_tools_follow_capabilities_in_meta():
    all_tools = set(Endpoint) - {Endpoint.META, Endpoint.CREATE_REQUEST}
    assert set(tools_for(meta("moc-mien-florist"))) == {
        Endpoint.GET_ORDER,
        Endpoint.CREATE_ORDER,
        Endpoint.LIST_PRODUCTS,
        Endpoint.CHECK_STOCK,
    }  # Mộc Miên tập trung đơn hàng, sản phẩm và tồn kho (không có booking)
    assert set(tools_for(meta("iron-viet-fitness"))) == all_tools - {
        Endpoint.GET_ORDER,
        Endpoint.CREATE_ORDER,
    }  # Iron Việt tập trung đặt lịch tập, sản phẩm và tồn kho (không có order)
    assert set(tools_for(SPA)) == all_tools - {
        Endpoint.GET_ORDER,
        Endpoint.CREATE_ORDER,
        Endpoint.LIST_PRODUCTS,
    }  # spa không có tra/đặt đơn, không khai báo danh mục sản phẩm


def test_new_business_needs_only_meta():
    tools = tools_for(SPA)
    assert "lịch hẹn liệu trình" in tools["get_booking"].description
    assert "SM1001" in tools["get_booking"].description
    slots = schema(tools, "list_available_slots")["properties"]
    assert slots["service_id"]["anyOf"][0]["enum"] == ["facial", "massage"]
    create = schema(tools, "create_booking")
    assert create["$defs"]["ExtraArgs"]["properties"]["skin_type"]["enum"] == [
        "dau",
        "kho",
        "hon_hop",
        "nhay_cam",
    ]
    assert "mỹ phẩm bán lẻ" in tools["check_stock"].description


def test_values_from_meta_become_enums():
    gym = tools_for(meta("iron-viet-fitness"))
    slots = schema(gym, "list_available_slots")["properties"]
    assert slots["service_id"]["anyOf"][0]["enum"] == ["class", "pt"]
    assert slots["location_id"]["anyOf"][0]["enum"] == ["quan-7", "quan-4"]
    florist = tools_for(meta("moc-mien-florist"))
    order = schema(florist, "create_order")["properties"]
    assert order["location_id"]["anyOf"][0]["enum"] == ["CN01", "CN02"]


@pytest.mark.parametrize(
    ("meta_obj", "required"),
    [
        (SPA, {"phone", "full_name"}),
        (meta("iron-viet-fitness"), {"phone"}),
    ],
)
def test_customer_fields_follow_meta(meta_obj, required):
    customer = schema(tools_for(meta_obj), "create_booking")["$defs"]["CustomerArgs"]
    assert set(customer["required"]) == required


def test_descriptions_use_each_business_wording_and_point_to_the_right_tool():
    gym = tools_for(meta("iron-viet-fitness"))
    assert "Cần: SĐT;" in gym["create_booking"].description
    assert "mã hội viên" not in gym["create_booking"].description
    assert "BKS001" in gym["get_booking"].description
    florist = tools_for(meta("moc-mien-florist"))
    assert "đơn hoa" in florist["get_order"].description
    assert "MM10001" in florist["get_order"].description
    assert "đơn hoa" in florist["create_order"].description


def test_product_catalog_tool_follows_meta():
    florist = tools_for(meta("moc-mien-florist"))
    props = schema(florist, "list_products")["properties"]
    assert props["category"]["anyOf"][0]["enum"][:2] == ["bo-hoa", "gio-hop-hoa"]  # nhóm lấy từ /meta
    assert "hoa tươi" in florist["list_products"].description
    assert "phí giao hàng" in florist["list_products"].description  # product.note
    # Hỏi giá / mẫu -> list_products; hỏi còn hàng ở chi nhánh -> check_stock: hai mô tả chỉ sang nhau.
    assert "list_products" in florist["check_stock"].description
    assert "check_stock" in florist["list_products"].description

    catalog_only = SPA.model_copy(update={"stock": None, "product": ProductCapability(label="gói liệu trình")})
    tools = tools_for(catalog_only)
    assert "list_products" in tools and "check_stock" not in tools
    assert "gói liệu trình" in tools["list_products"].description
    assert "check_stock" not in tools["list_products"].description  # không chỉ sang tool tiệm không có
    assert schema(tools, "list_products")["properties"]["category"]["anyOf"][0]["type"] == "string"


def test_list_products_args_are_a_valid_contract_body():
    args_model = tools_for(meta("iron-viet-fitness"))["list_products"].args_schema
    args = args_model.model_validate({"query": "whey", "category": "dinh-duong", "max_price_vnd": 2000000})
    body = args.model_dump(mode="json", exclude_none=True)
    assert ENDPOINTS[Endpoint.LIST_PRODUCTS].request.model_validate(body).max_price_vnd == 2000000
    with pytest.raises(ValueError):
        args_model.model_validate({"category": "khong-co"})  # chỉ nhận nhóm có trong /meta
    with pytest.raises(ValueError):
        args_model.model_validate({"max_price_vnd": -1})


def test_write_tools_explain_the_confirmation_gate():
    assert "confirmation_required" in tools_for(meta("moc-mien-florist"))["create_order"].description
    for name in ("create_booking", "reschedule_booking", "cancel_booking"):
        assert "confirmation_required" in tools_for(meta("iron-viet-fitness"))[name].description
