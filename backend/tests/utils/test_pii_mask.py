"""utils/pii_mask.py: masking sensitive data with the PII-Tracer model (section 4.4 + UC-06 of the brief).

Runs against a real PII-Tracer server (llama-server, configured via PII_TRACER_URL). If the server is down,
mask_text falls back to regex phone masking — pii_mask never breaks the chat flow.
"""

import os

import pytest

from utils.pii_mask import mask_args, mask_text, redact_text
from utils.text import mask_phones

PII_MSG = "Anh cho em xin số CCCD 079195001234 và OTP 123456, mật khẩu là abcd1234 nhé."
NAME_MSG = "Tôi là Nguyễn Văn Bình, sđt 0912345678, cần đổi lịch."


@pytest.fixture(scope="module")
def pii_tracer():
    """The PII-Tracer server must be running first (PII_TRACER_URL); otherwise the model part is skipped."""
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


@pytest.mark.external_service
def test_cccd_otp_password_and_phone_are_masked(pii_tracer):
    masked = mask_text(PII_MSG)
    assert "079195001234" not in masked
    assert "123456" not in masked
    assert "abcd1234" not in masked
    assert "[CCCD]" in masked and "[BÍ MẬT]" in masked


@pytest.mark.external_service
def test_person_name_and_phone_are_masked(pii_tracer):
    masked = mask_text(NAME_MSG)
    assert "Nguyễn Văn Bình" not in masked
    assert "0912345678" not in masked
    assert "[TÊN]" in masked and "[SĐT]" in masked


@pytest.mark.external_service
def test_bank_card_is_masked(pii_tracer):
    masked = mask_text("Thẻ ngân hàng của tôi: 1234 5678 9012 3456")
    assert "1234 5678 9012 3456" not in masked and "9012" not in masked
    assert "[TÀI KHOẢN]" in masked


@pytest.mark.external_service
def test_email_and_address_are_masked(pii_tracer):
    masked = mask_text(
        "Email tôi là binh.nguyen@gmail.com, địa chỉ 45 Trần Văn Hoài, Cần Thơ."
    )
    assert "binh.nguyen@gmail.com" not in masked and "[EMAIL]" in masked
    assert "Trần Văn Hoài" not in masked and "[ĐỊA CHỈ]" in masked


@pytest.mark.external_service
def test_business_codes_are_kept(pii_tracer):
    text = "Đơn MM10131 và lịch BKS001 của tôi, mã hội viên MB0005, gói MS0001."
    assert mask_text(text) == text


@pytest.mark.external_service
def test_normal_text_untouched(pii_tracer):
    text = "Đơn MM10131 của tôi giao tới đâu rồi?"
    assert mask_text(text) == text


@pytest.mark.external_service
def test_masked_text_has_no_digit_leak_in_pii_span(pii_tracer):
    masked = mask_text("CCCD của tôi: 0791 9500 1234")
    assert not any(
        ch.isdigit() for ch in masked.split("CCCD của tôi:")[1].replace("[CCCD]", "")
    )


@pytest.mark.external_service
def test_redact_keeps_partial_chars(pii_tracer):
    red = redact_text("sđt 0912345678")
    assert "0912345678" not in red
    assert "0912" in red or "5678" in red  # giữ một phần để đối chiếu


@pytest.mark.external_service
def test_mask_args_recursive(pii_tracer):
    out = mask_args(
        {"msg": PII_MSG, "nested": {"note": NAME_MSG}, "num": 5, "flag": True}
    )
    assert "079195001234" not in out["msg"]
    assert "Nguyễn Văn Bình" not in out["nested"]["note"]
    assert out["num"] == 5 and out["flag"] is True


def test_degraded_fallback_masks_phone_without_server(monkeypatch):
    """Server down: mask_text does not raise and still masks phone numbers with a regex (fallback)."""
    import utils.pii_mask as pm

    # mask_text is lru_cached: an earlier test may have cached the live-model result for this text.
    pm.mask_text.cache_clear()
    monkeypatch.setattr(
        pm, "_get_client", lambda: (_ for _ in ()).throw(ConnectionError("down"))
    )
    masked = pm.mask_text(NAME_MSG)
    assert "0912345678" not in masked
    assert "0912 xxx 678" in masked  # cùng format với utils.text.mask_phones
    assert mask_phones(NAME_MSG) == masked or "0912 xxx 678" in masked


def test_detect_pii_caches_successful_lookups(monkeypatch):
    """The same draft is scanned by reviewer rounds and trace masking: call the model once."""
    import utils.pii_mask as pm

    pm.detect_pii.cache_clear()
    calls: list[str] = []

    class FakeClient:
        def predict(self, text: str):
            calls.append(text)
            return [], None

    monkeypatch.setattr(pm, "_get_client", lambda: FakeClient())
    try:
        assert pm.detect_pii("Hello 123") == []
        assert pm.detect_pii("Hello 123") == []
        assert len(calls) == 1
    finally:
        pm.detect_pii.cache_clear()


def test_detect_pii_does_not_cache_failures(monkeypatch):
    """A temporary tracer outage must not pin an empty result into the cache."""
    import utils.pii_mask as pm

    pm.detect_pii.cache_clear()
    calls: list[str] = []

    class DownClient:
        def predict(self, text: str):
            calls.append(text)
            raise ConnectionError("down")

    monkeypatch.setattr(pm, "_get_client", lambda: DownClient())
    try:
        assert pm.detect_pii("Hello 456") == []
        assert pm.detect_pii("Hello 456") == []
        assert len(calls) == 2
    finally:
        pm.detect_pii.cache_clear()
