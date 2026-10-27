"""utils/pii_mask.py: che dữ liệu nhạy cảm bằng model PII-Tracer (mục 4.4 + UC-06 của đề tài).

Chạy với server PII-Tracer thật (llama-server, cấu hình qua PII_TRACER_URL). Server chết thì
mask_text tự hạ cấp về che SĐT bằng regex — pii_mask không bao giờ làm hỏng luồng chat.
"""

import os

import pytest

from utils.pii_mask import mask_args, mask_text, redact_text
from utils.text import mask_phones

PII_MSG = "Anh cho em xin số CCCD 079195001234 và OTP 123456, mật khẩu là abcd1234 nhé."
NAME_MSG = "Tôi là Nguyễn Văn Bình, sđt 0912345678, cần đổi lịch."


@pytest.fixture(scope="module")
def pii_tracer():
    """Server PII-Tracer phải chạy trước (PII_TRACER_URL); không có thì skip phần model."""
    endpoint = os.getenv("PII_TRACER_URL", "http://oracle-vps-arm-1:8980")
    import urllib.error
    import urllib.request

    try:
        urllib.request.urlopen(endpoint, timeout=5)
    except urllib.error.HTTPError:
        pass  # server trả HTTP (vd 415 cho GET không body): vẫn đang chạy
    except Exception:  # noqa: BLE001
        pytest.skip(f"PII-Tracer server không chạy được ở {endpoint}")
    yield endpoint


def test_cccd_otp_password_and_phone_are_masked(pii_tracer):
    masked = mask_text(PII_MSG)
    assert "079195001234" not in masked
    assert "123456" not in masked
    assert "abcd1234" not in masked
    assert "[CCCD]" in masked and "[BÍ MẬT]" in masked


def test_person_name_and_phone_are_masked(pii_tracer):
    masked = mask_text(NAME_MSG)
    assert "Nguyễn Văn Bình" not in masked
    assert "0912345678" not in masked
    assert "[TÊN]" in masked and "[SĐT]" in masked


def test_bank_card_is_masked(pii_tracer):
    masked = mask_text("Thẻ ngân hàng của tôi: 1234 5678 9012 3456")
    assert "1234 5678 9012 3456" not in masked and "9012" not in masked
    assert "[TÀI KHOẢN]" in masked


def test_email_and_address_are_masked(pii_tracer):
    masked = mask_text(
        "Email tôi là binh.nguyen@gmail.com, địa chỉ 45 Trần Văn Hoài, Cần Thơ."
    )
    assert "binh.nguyen@gmail.com" not in masked and "[EMAIL]" in masked
    assert "Trần Văn Hoài" not in masked and "[ĐỊA CHỈ]" in masked


def test_business_codes_are_kept(pii_tracer):
    text = "Đơn MM10131 và lịch BKS001 của tôi, mã hội viên MB0005, gói MS0001."
    assert mask_text(text) == text


def test_normal_text_untouched(pii_tracer):
    text = "Đơn MM10131 của tôi giao tới đâu rồi?"
    assert mask_text(text) == text


def test_masked_text_has_no_digit_leak_in_pii_span(pii_tracer):
    masked = mask_text("CCCD của tôi: 0791 9500 1234")
    assert not any(
        ch.isdigit() for ch in masked.split("CCCD của tôi:")[1].replace("[CCCD]", "")
    )


def test_redact_keeps_partial_chars(pii_tracer):
    red = redact_text("sđt 0912345678")
    assert "0912345678" not in red
    assert "0912" in red or "5678" in red  # giữ một phần để đối chiếu


def test_mask_args_recursive(pii_tracer):
    out = mask_args(
        {"msg": PII_MSG, "nested": {"note": NAME_MSG}, "num": 5, "flag": True}
    )
    assert "079195001234" not in out["msg"]
    assert "Nguyễn Văn Bình" not in out["nested"]["note"]
    assert out["num"] == 5 and out["flag"] is True


def test_degraded_fallback_masks_phone_without_server(monkeypatch):
    """Server chết: mask_text không raise, vẫn che được SĐT bằng regex (hạ cấp)."""
    import utils.pii_mask as pm

    monkeypatch.setattr(
        pm, "_get_client", lambda: (_ for _ in ()).throw(ConnectionError("down"))
    )
    masked = pm.mask_text(NAME_MSG)
    assert "0912345678" not in masked
    assert "0912 xxx 678" in masked  # cùng format với utils.text.mask_phones
    assert mask_phones(NAME_MSG) == masked or "0912 xxx 678" in masked
