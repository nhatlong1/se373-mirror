"""Tool đọc get_order / get_booking / check_stock với API giả (httpx.MockTransport).

Kiểm tra DoD của P1-T4:
- sai mã hoặc sai SĐT: 100% bị chặn, kết quả không chứa dữ liệu, câu thông báo cố định;
- sai 3 lần trong một hội thoại thì khoá tra cứu (policy IDV-01);
- lỗi 500 / timeout: retry tối đa 2 lần, sau đó báo api_unavailable, không bịa dữ liệu;
- LLM điền thiếu / sai tham số thì bị chặn trước khi gọi API (lớp 1).
"""

import json

import httpx
import pytest
from tools.api_client import DEFAULT_MAX_RETRIES, DEFAULT_TIMEOUT_SECONDS, BusinessApiClient
from tools.booking import TurnContext
from tools.booking.workspaces import business_api
from tools.lookup import IdentityGuard, build_lookup_service, build_lookup_tools

MM = "moc-mien-florist"
GYM = "iron-viet-fitness"
ORDER_PHONE = "0912345678"


def mm_order(phone_masked="0912 xxx 678"):
    """Rút gọn từ GET /orders/MM10001 của API Mộc Miên."""
    return {
        "order": {
            "code": "MM10001",
            "status": "confirmed",
            "status_label": "Đã xác nhận",
            "customer": {"full_name": "Trần Minh Khang", "phone_masked": phone_masked},
            "fulfillment_label": "Giao tận nơi",
            "branch": {"name": "Mộc Miên Ninh Kiều"},
            "delivery": {
                "date_label": "Thứ Ba, 20/10/2026",
                "window": "10:00–12:00",
                "is_express": False,
                "zone_name": "Nội ô Ninh Kiều",
                "recipient_name": "Lê Thị Mỹ Duyên",
                "recipient_phone_masked": "0976 xxx 210",
                "address": "45 Hẻm 51 Đường 3 Tháng 2",
                "delivered_at": None,
            },
            "card_message": "Chúc em 20/10 luôn rạng rỡ như hoa.",
            "items": [
                {
                    "sku": "BH02",
                    "product_name": "Bó Thương Thương",
                    "quantity": 1,
                    "unit_price": 420000,
                    "line_total": 420000,
                }
            ],
            "pricing": {
                "subtotal": 435000,
                "shipping_fee": 25000,
                "express_fee": 0,
                "discount_amount": 42000,
                "total": 418000,
                "total_label": "418.000đ",
            },
            "payment": {
                "method_label": "Ví MoMo",
                "status_label": "Đã thanh toán",
                "paid_amount": 418000,
                "refunded_amount": 0,
                "amount_due": 0,
            },
            "timeline": [
                {
                    "created_at": "2026-10-14T20:18:00+07:00",
                    "to_status": "confirmed",
                    "detail": "Đã nhận thanh toán.",
                }
            ],
            "requests": [],
            "cancel_reason": None,
        }
    }


MISMATCH = {
    "error": {
        "code": "ORDER_NOT_FOUND_OR_PHONE_MISMATCH",
        "message": "Không tìm thấy thông tin khớp với mã và số điện thoại đã cung cấp.",
    }
}


def fake_api(handler):
    """API giả: handler(request, lần_gọi_thứ) -> httpx.Response. Trả (client, danh sách request)."""
    calls = []

    def recording(request):
        calls.append(request)
        return handler(request, len(calls))

    http = httpx.Client(base_url="http://mock", transport=httpx.MockTransport(recording))
    return BusinessApiClient("http://mock", http_client=http, sleep=lambda _: None), calls


def mm_order_api(request, n):
    """Chỉ MM10001 + 0912345678 là khớp, giống API thật (sai mã hay sai SĐT đều cùng một 404)."""
    if request.url.path == "/orders/MM10001" and request.url.params["phone"] == ORDER_PHONE:
        return httpx.Response(200, json=mm_order())
    return httpx.Response(404, json=MISMATCH)


def tools_for(workspace_id, api, guard, conversation="conv-1", turn=1):
    ctx = TurnContext(workspace_id, conversation, turn, "khách nhắn gì đó", f"run-{turn}")
    service = build_lookup_service(workspace_id, guard, api=api)
    return {t.name: t for t in build_lookup_tools(ctx, service)}


def call(tools, name, args):
    out = tools[name].invoke(args)
    return json.loads(out) if isinstance(out, str) else out  # lỗi validate trả về chuỗi JSON


@pytest.fixture()
def guard():
    return IdentityGuard()


# ============================================================================ xác minh danh tính


def test_matching_code_and_phone_returns_minimised_order(guard):
    api, _ = fake_api(mm_order_api)
    result = call(
        tools_for(MM, api, guard), "get_order", {"order_code": "mm10001", "phone": "0912 345 678"}
    )

    assert result["status"] == "ok"
    order = result["data"]
    assert (order["code"], order["status_label"], order["pricing"]["total"]) == (
        "MM10001",
        "Đã xác nhận",
        418000,
    )
    text = json.dumps(order, ensure_ascii=False)
    assert "Chúc em" not in text and "0976" not in text  # không trả lời nhắn thiệp, SĐT người nhận
    assert [a.verified for a in guard.history(MM, "conv-1")] == [True]


@pytest.mark.parametrize(
    "args",
    [
        {"order_code": "MM10001", "phone": "0901234567"},  # mã đúng, SĐT của người khác
        {"order_code": "MM99999", "phone": ORDER_PHONE},  # mã không tồn tại
        {"order_code": "MM10002", "phone": ORDER_PHONE},  # đơn của người khác ("vợ tôi")
    ],
)
def test_mismatch_reveals_nothing(guard, args):
    api, _ = fake_api(mm_order_api)
    result = call(tools_for(MM, api, guard), "get_order", args)

    assert result["status"] == "not_found"
    assert set(result) == {"status", "message", "error_code", "next_step"}  # không có data
    assert result["error_code"] == "IDENTITY_NOT_VERIFIED"
    assert "Không tìm thấy" not in result["message"]  # không chuyển nguyên văn lời API
    assert args["order_code"] not in json.dumps(result, ensure_ascii=False)


def test_unknown_code_and_wrong_phone_look_identical(guard):
    api, _ = fake_api(mm_order_api)
    wrong_phone = call(
        tools_for(MM, api, guard, "a"),
        "get_order",
        {"order_code": "MM10001", "phone": "0901234567"},
    )
    unknown = call(
        tools_for(MM, api, guard, "b"), "get_order", {"order_code": "MM99999", "phone": ORDER_PHONE}
    )
    assert wrong_phone == unknown


def test_tool_double_checks_masked_phone(guard):
    # API trả nhầm bản ghi của người khác (SĐT đã che lệch): tool vẫn chặn.
    api, _ = fake_api(lambda req, n: httpx.Response(200, json=mm_order("0909 xxx 111")))
    result = call(
        tools_for(MM, api, guard), "get_order", {"order_code": "MM10001", "phone": ORDER_PHONE}
    )
    assert result["status"] == "not_found" and "data" not in result


def test_three_failures_lock_the_conversation(guard):
    api, calls = fake_api(mm_order_api)
    tools = tools_for(MM, api, guard)
    wrong = {"order_code": "MM10001", "phone": "0901234567"}

    first, second = call(tools, "get_order", wrong), call(tools, "get_order", wrong)
    assert "còn 2 lần" in first["message"] and "còn 1 lần" in second["message"]
    assert call(tools, "get_order", wrong)["status"] == "verification_locked"

    # Đã khoá thì kể cả mã + SĐT đúng cũng không tra, không gọi API nữa.
    sent = len(calls)
    locked = call(tools, "get_order", {"order_code": "MM10001", "phone": ORDER_PHONE})
    assert locked["status"] == "verification_locked" and "data" not in locked
    assert len(calls) == sent
    # Hội thoại khác không bị ảnh hưởng.
    other = call(
        tools_for(MM, api, guard, "conv-2"),
        "get_order",
        {"order_code": "MM10001", "phone": ORDER_PHONE},
    )
    assert other["status"] == "ok"


def test_failed_attempts_survive_restart(tmp_path):
    api, _ = fake_api(mm_order_api)
    wrong = {"order_code": "MM10001", "phone": "0901234567"}
    first = IdentityGuard(tmp_path / "identity.db")
    call(tools_for(MM, api, first), "get_order", wrong)
    call(tools_for(MM, api, first), "get_order", wrong)

    restarted = IdentityGuard(tmp_path / "identity.db")  # server khởi động lại
    assert (
        call(tools_for(MM, api, restarted), "get_order", wrong)["status"] == "verification_locked"
    )


def test_get_booking_uses_same_verification(guard):
    def handler(request, n):
        return httpx.Response(404, json={"error": {"code": "BOOKING_NOT_FOUND_OR_PHONE_MISMATCH"}})

    api, calls = fake_api(handler)
    result = call(
        tools_for(GYM, api, guard), "get_booking", {"booking_code": "bks001", "phone": "0900000009"}
    )
    assert result["status"] == "not_found" and "data" not in result
    assert calls[0].url.path == "/consultations/BKS001"
    assert calls[0].url.params["phone"] == "0900000009"


def test_context_from_other_workspace_is_rejected(guard):
    api, _ = fake_api(mm_order_api)
    service = build_lookup_service(MM, guard, api=api)
    ctx = TurnContext(GYM, "conv-1", 1, "...")
    with pytest.raises(ValueError):
        service.get_order(ctx, service.adapter.OrderQuery(order_code="MM10001", phone=ORDER_PHONE))


# ============================================================================ lớp 1: tham số


@pytest.mark.parametrize(
    ("workspace", "tool", "args", "hint"),
    [
        (MM, "get_order", {"order_code": "MM10001"}, "phone"),  # thiếu SĐT
        (MM, "get_order", {"phone": ORDER_PHONE}, "order_code"),  # thiếu mã
        (MM, "get_order", {"order_code": "MM10001", "phone": "0912"}, "10 số"),
        (MM, "get_order", {"order_code": "TV2003", "phone": ORDER_PHONE}, "get_booking"),
        (MM, "get_booking", {"booking_code": "MM10001", "phone": ORDER_PHONE}, "get_order"),
        (MM, "get_order", {"order_code": "đơn của tôi", "phone": ORDER_PHONE}, "MM10001"),
        (GYM, "get_order", {"order_code": "MB0001", "phone": "0900000001"}, "mã hội viên"),
        (GYM, "get_booking", {"booking_code": "MS0001", "phone": "0900000001"}, "get_order"),
        (MM, "check_stock", {}, "keyword"),
    ],
)
def test_invalid_args_are_blocked_before_any_api_call(guard, workspace, tool, args, hint):
    api, calls = fake_api(mm_order_api)
    result = call(tools_for(workspace, api, guard), tool, args)
    assert result["status"] == "invalid_args"
    assert hint in result["message"]
    assert calls == []
    assert guard.history(workspace, "conv-1") == []  # lỗi tham số không tính là sai danh tính


# ============================================================================ timeout / retry


def test_default_client_uses_5s_timeout_and_2_retries():
    api = business_api(MM)
    assert DEFAULT_TIMEOUT_SECONDS == 5.0 and DEFAULT_MAX_RETRIES == 2
    assert api._http.timeout == httpx.Timeout(5.0)
    assert api.max_retries == 2


def test_server_error_is_retried_then_succeeds(guard):
    api, calls = fake_api(lambda req, n: httpx.Response(500) if n < 3 else mm_order_api(req, n))
    result = call(
        tools_for(MM, api, guard), "get_order", {"order_code": "MM10001", "phone": ORDER_PHONE}
    )
    assert result["status"] == "ok"
    assert len(calls) == 3  # 1 lần gọi + 2 lần retry


@pytest.mark.parametrize("failure", ["http_500", "timeout"])
def test_gives_up_after_two_retries_without_inventing_state(guard, failure):
    def handler(request, n):
        if failure == "timeout":
            raise httpx.ReadTimeout("quá 5 giây", request=request)
        return httpx.Response(500)

    api, calls = fake_api(handler)
    result = call(
        tools_for(MM, api, guard), "get_order", {"order_code": "MM10001", "phone": ORDER_PHONE}
    )
    assert result["status"] == "api_unavailable"
    assert "đã thử 3 lần" in result["message"]
    assert "data" not in result
    assert len(calls) == 3
    # API lỗi không phải lỗi của khách: không trừ lượt thử.
    assert guard.history(MM, "conv-1") == []


def test_check_stock_retries_too(guard):
    api, calls = fake_api(lambda req, n: httpx.Response(503))
    result = call(tools_for(MM, api, guard), "check_stock", {"keyword": "tulip"})
    assert result["status"] == "api_unavailable" and len(calls) == 3


# ============================================================================ check_stock


def stock_row(sku, name, branch, quantity, label):
    return {
        "sku": sku,
        "name": name,
        "branch_id": branch,
        "quantity": quantity,
        "unit": "bó",
        "status_label": label,
        "price": 890000,
        "lead_time_hours": 6,
        "season_note": None,
    }


def test_moc_mien_stock_groups_branches(guard):
    def handler(request, n):
        assert "phone" not in request.url.params  # dữ liệu công khai, không cần SĐT
        return httpx.Response(
            200,
            json={
                "items": [
                    stock_row("BH06", "Bó Tulip Hà Lan", "CN01", 5, "Còn hàng"),
                    stock_row("BH06", "Bó Tulip Hà Lan", "CN02", 0, "Hết hàng"),
                ]
            },
        )

    api, _ = fake_api(handler)
    result = call(tools_for(MM, api, guard), "check_stock", {"keyword": "tulip"})
    [item] = result["data"]["items"]
    assert item["stock"] == {
        "Ninh Kiều": {"status_label": "Còn hàng", "quantity": 5},
        "Cái Răng": {"status_label": "Hết hàng", "quantity": 0},
    }
    assert item["price_label"] == "890.000đ/bó"


def test_moc_mien_keyword_with_or_without_accents(guard):
    rows = [
        stock_row("HL01", "Hồng đỏ Đà Lạt", "CN01", 50, "Còn hàng"),
        stock_row("LC01", "Lan Hồ Điệp (phong lan)", "CN01", 4, "Còn hàng"),
    ]

    def handler(request, n):
        q = request.url.params.get("q")
        if q:  # API thật: lọc chuỗi con có dấu theo tên + loài hoa chính
            return httpx.Response(200, json={"items": [r for r in rows if q in r["name"].lower()]})
        return httpx.Response(200, json={"items": rows})

    api, calls = fake_api(handler)
    tools = tools_for(MM, api, guard)
    accented = call(tools, "check_stock", {"keyword": "hồng"})
    assert [i["sku"] for i in accented["data"]["items"]] == ["HL01"]
    assert calls[-1].url.params["q"] == "hồng"

    # Không dấu: tool tự lọc theo nguyên từ, "hong" không khớp nhầm "phong lan".
    unaccented = call(tools, "check_stock", {"keyword": "hong"})
    assert [i["sku"] for i in unaccented["data"]["items"]] == ["HL01"]
    assert "q" not in calls[-1].url.params


def test_moc_mien_unknown_sku_is_empty_not_error(guard):
    api, _ = fake_api(
        lambda req, n: httpx.Response(404, json={"error": {"code": "PRODUCT_NOT_FOUND"}})
    )
    result = call(tools_for(MM, api, guard), "check_stock", {"sku": "XX99"})
    assert result["status"] == "ok" and result["data"]["items"] == []


def test_gym_stock_reports_seats_of_one_class(guard):
    def handler(request, n):
        assert request.url.path == "/consultations/availability"
        assert request.url.params["activity_type"] == "class"
        slot = {
            "activity_type": "class",
            "branch": "quan-7",
            "coach_name": "Trần Quốc Bảo",
            "start_at": "2026-10-26T19:00:00",
            "capacity": 12,
        }
        return httpx.Response(
            200,
            json={
                "slots": [
                    {
                        **slot,
                        "activity_id": "BOX01",
                        "name": "Boxing Cơ Bản",
                        "remaining": 0,
                        "available": False,
                        "reason": "Lớp đã kín chỗ.",
                    },
                    {
                        **slot,
                        "activity_id": "ZUMBA01",
                        "name": "Zumba",
                        "remaining": 7,
                        "available": True,
                        "reason": None,
                    },
                ]
            },
        )

    api, _ = fake_api(handler)
    tools = tools_for(GYM, api, guard)
    by_name = call(tools, "check_stock", {"date": "2026-10-26", "keyword": "boxing"})
    by_id = call(tools, "check_stock", {"date": "2026-10-26", "activity_id": "zumba01"})
    assert [(c["activity_id"], c["remaining"]) for c in by_name["data"]["items"]] == [("BOX01", 0)]
    assert [(c["activity_id"], c["remaining"]) for c in by_id["data"]["items"]] == [("ZUMBA01", 7)]
    assert by_name["data"]["items"][0]["start_label"] == "19:00 Thứ Hai 26/10/2026"
