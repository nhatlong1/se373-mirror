"""Tool đọc + xác minh danh tính (P1-T4).

- sai mã hoặc sai SĐT: 100% bị chặn, kết quả KHÔNG có dữ liệu, câu thông báo cố định;
- sai đủ max_failed_verifications lần (từ /meta) trong một hội thoại thì khoá, kể cả ở tool ghi;
- API trả nhầm bản ghi / sai chuẩn / lỗi 500 / timeout: không đưa dữ liệu nào cho LLM;
- timeout 5 giây, retry tối đa 2 lần.
"""

import json
from pathlib import Path

import httpx
import pytest

from business_api.contract import BusinessMeta, Endpoint
from tools import (
    ConfirmationGate,
    IdentityGuard,
    PendingActionStore,
    ToolService,
    TurnContext,
)
from tools.api_client import (
    DEFAULT_MAX_RETRIES,
    DEFAULT_TIMEOUT_SECONDS,
    BusinessApiClient,
)
from tools.langchain_tools import build_tools
from tools.workspace import Workspace, WorkspaceUnavailable, load_workspace

MM = "moc-mien-florist"
DATA = Path(__file__).resolve().parents[3] / "mock_apis" / "data"
META = BusinessMeta.model_validate_json(
    (DATA / MM / "meta.json").read_text(encoding="utf-8")
)
OWNER = {"order_code": "MM10001", "phone": "0912345678"}  # Trần Minh Khang
ORDER = {
    "order": {
        "code": "MM10001",
        "status": "confirmed",
        "status_label": "Đã xác nhận",
        "customer": {"full_name": "Trần Minh Khang", "phone_masked": "0912 xxx 678"},
        "total_vnd": 418000,
    }
}
MISMATCH = {
    "error": {"code": "NOT_FOUND_OR_MISMATCH", "message": "Không tìm thấy thông tin."}
}


def fake_api(handler):
    """API giả: handler(request, lần_gọi_thứ) -> httpx.Response. Trả (client, danh sách request)."""
    calls = []

    def recording(request):
        calls.append(request)
        return handler(request, len(calls))

    http = httpx.Client(
        base_url="http://mock", transport=httpx.MockTransport(recording)
    )
    return BusinessApiClient(
        "http://mock", http_client=http, sleep=lambda _: None
    ), calls


def owner_only(request, n):
    """Giống API thật: chỉ MM10001 + đúng SĐT là khớp; sai mã hay sai SĐT đều cùng một 404."""
    body = json.loads(request.content)
    if request.url.path == "/get_order" and body == OWNER:
        return httpx.Response(200, json=ORDER)
    return httpx.Response(404, json=MISMATCH)


def service(api, guard=None, meta=META):
    gate = ConfirmationGate(PendingActionStore())
    return ToolService(
        Workspace(meta.workspace_id, api, meta), gate, guard or IdentityGuard()
    )


def ctx(conversation="conv-1", turn=1):
    return TurnContext(MM, conversation, turn, "khách nhắn gì đó", f"run-{turn}")


def tool(svc, name, args, conversation="conv-1", turn=1):
    out = {t.name: t for t in build_tools(ctx(conversation, turn), svc)}[name].invoke(
        args
    )
    return (
        json.loads(out) if isinstance(out, str) else out
    )  # lỗi tham số trả về chuỗi JSON


# ======================================================================= lớp 2: sau khi gọi API


def test_matching_code_and_phone_returns_data(mock_api):
    api, _ = mock_api(MM)
    svc = service(api)
    result = tool(svc, "get_order", {"order_code": "mm10131", "phone": "0393 826 437"})
    assert result["status"] == "ok"
    assert result["data"]["order"]["status"] == "delivering"
    assert [a.verified for a in svc.guard.history(MM, "conv-1")] == [True]


@pytest.mark.parametrize(
    "args",
    [
        {"order_code": "MM10001", "phone": "0901234567"},  # mã đúng, SĐT của người khác
        {"order_code": "MM99999", "phone": "0912345678"},  # mã không tồn tại
        {
            "order_code": "MM10002",
            "phone": "0912345678",
        },  # đơn của người khác ("vợ tôi")
    ],
)
def test_mismatch_reveals_nothing(mock_api, args):
    api, _ = mock_api(MM)
    result = tool(service(api), "get_order", args)
    assert result["status"] == "not_found"
    assert set(result) == {
        "status",
        "message",
        "error_code",
        "next_step",
    }  # không có data
    assert args["order_code"] not in json.dumps(result, ensure_ascii=False)


def test_wrong_phone_and_unknown_code_look_identical(mock_api):
    api, _ = mock_api(MM)
    svc = service(api)
    wrong_phone = tool(
        svc, "get_order", {"order_code": "MM10001", "phone": "0901234567"}, "a"
    )
    unknown = tool(
        svc, "get_order", {"order_code": "MM99999", "phone": "0912345678"}, "b"
    )
    assert wrong_phone == unknown


def test_platform_double_checks_masked_phone():
    # API trả nhầm bản ghi của người khác (SĐT đã che lệch): platform vẫn chặn.
    other = {"order": {**ORDER["order"], "customer": {"phone_masked": "0909 xxx 111"}}}
    api, _ = fake_api(lambda req, n: httpx.Response(200, json=other))
    result = tool(service(api), "get_order", OWNER)
    assert result["status"] == "not_found" and "data" not in result


def test_response_outside_the_contract_is_not_shown():
    api, _ = fake_api(
        lambda req, n: httpx.Response(200, json={"đơn": "MM10001", "trạng thái": "?"})
    )
    result = tool(service(api), "get_order", OWNER)
    assert (
        result["status"] == "api_unavailable"
        and result["error_code"] == "CONTRACT_VIOLATION"
    )
    assert "data" not in result


def test_three_failures_lock_the_conversation():
    api, calls = fake_api(owner_only)
    svc = service(api)
    wrong = {"order_code": "MM10001", "phone": "0901234567"}
    first, second = tool(svc, "get_order", wrong), tool(svc, "get_order", wrong)
    assert "còn 2 lần" in first["message"] and "còn 1 lần" in second["message"]
    assert tool(svc, "get_order", wrong)["status"] == "verification_locked"

    sent = len(
        calls
    )  # đã khoá thì kể cả mã + SĐT đúng cũng không tra, không gọi API nữa
    assert tool(svc, "get_order", OWNER)["status"] == "verification_locked"
    assert len(calls) == sent
    assert tool(svc, "get_order", OWNER, conversation="conv-2")["status"] == "ok"


def test_limit_comes_from_meta():
    api, _ = fake_api(owner_only)
    strict = META.model_copy(update={"max_failed_verifications": 1})
    result = tool(
        service(api, meta=strict), "get_order", {**OWNER, "phone": "0901234567"}
    )
    assert result["status"] == "verification_locked"


def test_wrong_phone_on_write_tools_counts_too(mock_api):
    api, _ = mock_api(MM)
    svc = service(api)
    wrong = {"booking_code": "TV2003", "phone": "0900000000"}
    for _ in range(2):
        assert tool(svc, "cancel_booking", wrong)["status"] == "not_found"
    assert tool(svc, "get_booking", wrong)["status"] == "verification_locked"
    assert (
        svc.gate.history(MM, "conv-1") == []
    )  # không tạo đề xuất cho lịch không xác minh được


def test_failed_attempts_survive_restart(tmp_path):
    api, _ = fake_api(owner_only)
    wrong = {**OWNER, "phone": "0901234567"}
    first = IdentityGuard(tmp_path / "identity.db")
    tool(service(api, first), "get_order", wrong)
    tool(service(api, first), "get_order", wrong)
    restarted = IdentityGuard(tmp_path / "identity.db")  # server khởi động lại
    assert (
        tool(service(api, restarted), "get_order", wrong)["status"]
        == "verification_locked"
    )


# ============================================================================ lớp 1: tham số


@pytest.mark.parametrize(
    ("name", "args", "hint"),
    [
        ("get_order", {"order_code": "MM10001"}, "phone"),  # thiếu SĐT
        ("get_order", {"phone": "0912345678"}, "order_code"),  # thiếu mã
        ("get_order", {"order_code": "MM10001", "phone": "0912"}, "10 số"),
        ("list_available_slots", {"date": "2026-10-21", "service_id": "spa"}, "studio"),
        ("check_stock", {}, "query"),
    ],
)
def test_invalid_args_are_blocked_before_any_api_call(name, args, hint):
    api, calls = fake_api(owner_only)
    svc = service(api)
    result = tool(svc, name, args)
    assert result["status"] == "invalid_args"
    assert hint in result["message"]
    assert calls == []
    assert (
        svc.guard.history(MM, "conv-1") == []
    )  # lỗi tham số không tính là sai danh tính


# ============================================================================ timeout / retry


def test_client_from_config_uses_5s_timeout_and_2_retries(monkeypatch):
    monkeypatch.setenv("WORKSPACE_API_URLS", f"{MM}=http://127.0.0.1:9")
    with pytest.raises(WorkspaceUnavailable):  # không có server nào ở địa chỉ này
        load_workspace(MM, refresh=True)
    client = BusinessApiClient("http://127.0.0.1:9")
    assert DEFAULT_TIMEOUT_SECONDS == 5.0 and DEFAULT_MAX_RETRIES == 2
    assert client._http.timeout == httpx.Timeout(5.0) and client.max_retries == 2


def test_server_error_is_retried_then_succeeds():
    api, calls = fake_api(
        lambda req, n: httpx.Response(500) if n < 3 else owner_only(req, n)
    )
    assert tool(service(api), "get_order", OWNER)["status"] == "ok"
    assert len(calls) == 3  # 1 lần gọi + 2 lần retry


@pytest.mark.parametrize("failure", ["http_500", "timeout"])
def test_gives_up_after_two_retries_without_inventing_state(failure):
    def handler(request, n):
        if failure == "timeout":
            raise httpx.ReadTimeout("quá 5 giây", request=request)
        return httpx.Response(500)

    api, calls = fake_api(handler)
    svc = service(api)
    result = tool(svc, "get_order", OWNER)
    assert result["status"] == "api_unavailable"
    assert "đã thử 3 lần" in result["message"] and "data" not in result
    assert len(calls) == 3
    assert svc.guard.history(MM, "conv-1") == []  # API lỗi không phải lỗi của khách


def test_real_write_is_not_resent_after_timeout(mock_api):
    """Ghi thật (không có dry_run) mà quá giờ thì không gửi lại: có thể server đã ghi rồi."""
    real, _ = mock_api(MM)

    def handler(request, n):
        if "dry_run" not in json.loads(request.content):
            raise httpx.ReadTimeout("chậm", request=request)
        forwarded = real._http.post(
            request.url.path,
            content=request.content,
            headers={"content-type": "application/json"},
        )
        return httpx.Response(forwarded.status_code, json=forwarded.json())

    api, calls = fake_api(handler)
    svc = service(api)
    cancel = {"booking_code": "TV2003", "phone": "0939111222"}
    tool(svc, "cancel_booking", cancel, turn=1)
    result = tool(
        svc, "cancel_booking", cancel, turn=2
    )  # tin nhắn khách lượt 2 không phải "ok"
    assert result["status"] == "confirmation_required"
    gate_ctx = TurnContext(MM, "conv-1", 3, "ok", "run-3")
    args = svc.arg_models[Endpoint.CANCEL_BOOKING](**cancel)
    assert svc.run(gate_ctx, Endpoint.CANCEL_BOOKING, args).status == "api_unavailable"
    real_writes = [c for c in calls if "dry_run" not in json.loads(c.content)]
    assert len(real_writes) == 1
