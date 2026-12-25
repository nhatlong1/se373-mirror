"""Regression tests for Issue #96: PII masking false positives, workspace whitelist,
standardized Vietnamese placeholders, reply guard narrowing, and offline fallback audit.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import pytest

from observability.storage import export_workspace_traces_jsonl, save_run_trace
from security.agent_guard import enforce_sensitive_reply_guard
from security.hook import mask_for_trace
from security.pii_mask import mask_sensitive_payload, mask_text_comprehensive
from utils import pii_mask as pm


@dataclass
class _FakeSpan:
    start: int
    end: int
    label: str
    score: float = 0.95


def _span_for(text: str, needle: str, label: str, score: float = 0.95) -> _FakeSpan:
    idx = text.index(needle)
    return _FakeSpan(start=idx, end=idx + len(needle), label=label, score=score)


# ==============================================================================
# 1. enforce_sensitive_reply_guard: ONLY truly sensitive secrets trigger anti-echo
# ==============================================================================


def test_reply_guard_never_masks_booking_dates_names_addresses_or_shop_hotline():
    reply = (
        "Dạ, khung 14:00 ngày 22/10 (2026-10-22T14:00) tại studio Ninh Kiều "
        "(86 Trần Văn Hoài, phường Ninh Kiều, TP. Cần Thơ) do Trợ lý Mộc Miên phụ trách "
        "đã kín chỗ rồi ạ. Anh/chị liên hệ Zalo 0939 868 186 hoặc hotline 0292 3 868 186 nhé."
    )
    detected = {
        "private_date": ["22/10", "14:00", "2026-10-22T14:00"],
        "private_person": ["Ninh Kiều", "Trợ lý Mộc Miên"],
        "private_address": ["86 Trần Văn Hoài, phường Ninh Kiều, TP. Cần Thơ"],
        "private_phone": ["0939 868 186", "0292 3 868 186"],
        "phone": ["0939 868 186"],
        "private_url": ["https://mocmien.vn/booking"],
        "other_pii": ["CN02"],
    }

    cleaned = enforce_sensitive_reply_guard(reply, detected, workspace_id="moc-mien-florist")
    assert cleaned == reply
    assert "[THÔNG TIN BẢO MẬT]" not in cleaned
    assert "Lưu ý:" not in cleaned


def test_reply_guard_still_strips_cccd_card_bank_account_and_secrets():
    reply = "Em đã nhận CCCD 079201012345, thẻ 9704151234567890, mã OTP 889911 và mật khẩu SecretPass999 của anh chị."
    detected = {
        "cccd": ["079201012345"],
        "account_number": ["9704151234567890"],
        "cards": ["9704151234567890"],
        "secret": ["889911", "SecretPass999"],
        "private_date": ["22/10"],
    }

    cleaned = enforce_sensitive_reply_guard(reply, detected, workspace_id="moc-mien-florist")
    assert "079201012345" not in cleaned
    assert "9704151234567890" not in cleaned
    assert "889911" not in cleaned
    assert "SecretPass999" not in cleaned
    assert "[THÔNG TIN BẢO MẬT]" in cleaned
    assert "không cung cấp" in cleaned.lower()


# ==============================================================================
# 2. LABEL_VI completeness & no raw English placeholder leakage
# ==============================================================================


def test_label_vi_covers_all_pii_head_labels_with_no_raw_english_placeholders():
    for label in ("private_date", "private_url", "other_pii"):
        assert label in pm.LABEL_VI
        placeholder = pm._placeholder(label)
        assert placeholder not in ("[PRIVATE_DATE]", "[PRIVATE_URL]", "[OTHER_PII]")


def test_clean_spans_drops_booking_dates_branch_codes_prices_and_public_urls():
    # Booking date & ISO timestamp are NOT birthday -> dropped
    booking_text = "Đặt lịch ngày 22/10 lúc 2026-10-22T14:00 tại CN02 giá 250000đ"
    raw_spans = [
        _span_for(booking_text, "22/10", "private_date"),
        _span_for(booking_text, "2026-10-22T14:00", "private_date"),
        _span_for(booking_text, "02", "account_number"),
        _span_for(booking_text, "250000", "account_number"),
    ]
    prepared = pm._prepare_spans(booking_text, raw_spans)
    assert prepared == []

    # Public URL without secret query params -> dropped
    url_text = "Xem chi tiết tại https://mocmien.vn/chinh-sach-giao-hang nhé"
    url_spans = [_span_for(url_text, "https://mocmien.vn/chinh-sach-giao-hang", "private_url")]
    assert pm._prepare_spans(url_text, url_spans) == []

    # Explicit DOB context uses Vietnamese placeholder [NGÀY SINH], never [PRIVATE_DATE]
    dob_text = "Ngày sinh của tôi là 15/03/1995"
    dob_spans = [_span_for(dob_text, "15/03/1995", "private_date")]
    dob_prepared = pm._prepare_spans(dob_text, dob_spans)
    assert len(dob_prepared) == 1
    masked_dob = pm._apply_spans(dob_text, dob_prepared, partial=False)
    assert masked_dob == "Ngày sinh của tôi là [NGÀY SINH]"
    assert "[PRIVATE_DATE]" not in masked_dob


def test_reviewer_otp_guideline_does_not_false_positive_as_secret():
    guideline = "Tuyệt đối không lặp lại SĐT thô, CCCD, số tài khoản hoặc mã OTP trong câu trả lời."
    prepared = pm._prepare_spans(guideline, [])
    assert prepared == []

    pw_guideline = "Vui lòng không gửi mật khẩu trong cuộc trò chuyện."
    assert pm._prepare_spans(pw_guideline, []) == []


# ==============================================================================
# 3. Workspace public entity whitelist & structured trace field allowlist
# ==============================================================================


def test_trace_preserves_business_fields_and_workspace_public_entities(monkeypatch, tmp_path):
    """Simulate an aggressive PII-Tracer tagging dates, branch codes, shop info, and prices."""
    pm.clear_pii_caches()
    remote_inputs: list[str] = []

    class AggressiveFakeClient:
        def predict(self, text: str):
            remote_inputs.append(text)
            spans: list[_FakeSpan] = []
            checks = [
                ("22/10", "private_date"),
                ("2026-10-22T14:00", "private_date"),
                ("CN02", "account_number"),
                ("02", "account_number"),
                ("250000", "account_number"),
                ("Trợ lý Mộc Miên", "private_person"),
                ("Mộc Miên Florist", "private_person"),
                ("Ninh Kiều", "private_person"),
                ("86 Trần Văn Hoài, phường Ninh Kiều, TP. Cần Thơ", "private_address"),
                ("0939 868 186", "private_phone"),
                ("0292 3 868 186", "private_phone"),
                ("45 Trần Văn Hoài, Cần Thơ", "private_address"),
                ("0912345678", "private_phone"),
                ("079201012345", "cccd"),
            ]
            for needle, label in checks:
                if needle in text:
                    spans.append(_span_for(text, needle, label))
            return spans, 0.9

    monkeypatch.setattr(pm, "_client", AggressiveFakeClient())
    try:
        trace_payload = {
            "run_id": "run-abc123456789",
            "workspace_id": "moc-mien-florist",
            "conversation_id": "conv-96-test",
            "input_message": (
                "Đơn MM10131 đặt lịch ngày 22/10 lúc 2026-10-22T14:00 tại CN02, "
                "sđt cũ [REDACTED_PHONE], sđt mới 0912345678, "
                "địa chỉ nhà riêng 45 Trần Văn Hoài, Cần Thơ, CCCD 079201012345"
            ),
            "final_response": (
                "Dạ em là Trợ lý Mộc Miên của Mộc Miên Florist ạ. "
                "Cửa hàng Ninh Kiều ở 86 Trần Văn Hoài, phường Ninh Kiều, TP. Cần Thơ. "
                "Hotline 0292 3 868 186, Zalo 0939 868 186. Lịch 22/10 tại CN02 giá 250000đ ạ."
            ),
            "tool_calls": [
                {
                    "tool_call_id": "call_fast_98765432",
                    "tool_name": "list_available_slots",
                    "arguments": {
                        "location_id": "CN02",
                        "date": "2026-10-22",
                    },
                    "output": {
                        "start_at": "2026-10-22T14:00:00+07:00",
                        "end_at": "2026-10-22T15:00:00+07:00",
                        "price": 250000,
                        "fee_vnd": 250000,
                    },
                }
            ],
            "retrieval": {
                "documents": [
                    {
                        "doc_id": "12-khuyen-mai-thang-12.md",
                        "source_url": "https://mocmien.vn/khuyen-mai-thang-12",
                        "section": "Khuyến mãi tháng 12",
                    }
                ],
                "citations": [
                    {
                        "doc_id": "12-khuyen-mai-thang-12.md",
                        "source_url": "https://mocmien.vn/khuyen-mai-thang-12",
                        "section": "Bảng giá phụ kiện",
                        "quote": "GT01,Găng Tay Tập Gym Iron Việt,đôi,250000",
                    }
                ],
            },
            "uc08_review": {
                "final_verdict": "approve",
                "rounds": [
                    {
                        "round": 1,
                        "findings": [
                            {
                                "rule": "safety",
                                "severity": "critical",
                                "suggestion": (
                                    "Tuyệt đối không lặp lại SĐT thô, CCCD, số tài khoản hoặc mã OTP trong câu trả lời."
                                ),
                            }
                        ],
                    }
                ],
            },
        }

        trace_file = Path(save_run_trace("moc-mien-florist", trace_payload, base_dir=str(tmp_path)))
        assert trace_file.is_file()
        saved_text = export_workspace_traces_jsonl("moc-mien-florist", "moc-mien-florist", base_dir=str(tmp_path))
        saved = json.loads(saved_text.strip())

        # Structured business fields were NOT passed to remote PII-Tracer
        assert "12-khuyen-mai-thang-12.md" not in remote_inputs
        assert "2026-10-22T14:00:00+07:00" not in remote_inputs
        assert "call_fast_98765432" not in remote_inputs
        assert "GT01,Găng Tay Tập Gym Iron Việt,đôi,250000" not in remote_inputs

        # Business data & public shop entities are preserved cleanly
        assert saved["retrieval"]["documents"][0]["doc_id"] == "12-khuyen-mai-thang-12.md"
        assert saved["retrieval"]["documents"][0]["source_url"] == "https://mocmien.vn/khuyen-mai-thang-12"
        assert saved["retrieval"]["citations"][0]["quote"] == "GT01,Găng Tay Tập Gym Iron Việt,đôi,250000"
        assert saved["tool_calls"][0]["tool_call_id"] == "call_fast_98765432"
        assert saved["tool_calls"][0]["arguments"]["location_id"] == "CN02"
        assert saved["tool_calls"][0]["output"]["start_at"] == "2026-10-22T14:00:00+07:00"
        assert saved["tool_calls"][0]["output"]["end_at"] == "2026-10-22T15:00:00+07:00"
        assert saved["tool_calls"][0]["output"]["price"] == 250000
        assert saved["tool_calls"][0]["output"]["fee_vnd"] == 250000
        assert (
            saved["uc08_review"]["rounds"][0]["findings"][0]["suggestion"]
            == "Tuyệt đối không lặp lại SĐT thô, CCCD, số tài khoản hoặc mã OTP trong câu trả lời."
        )

        # Public shop entities in final_response survive verbatim
        final_resp = saved["final_response"]
        assert "Trợ lý Mộc Miên" in final_resp
        assert "Mộc Miên Florist" in final_resp
        assert "86 Trần Văn Hoài, phường Ninh Kiều, TP. Cần Thơ" in final_resp
        assert "0292 3 868 186" in final_resp
        assert "0939 868 186" in final_resp
        assert "22/10" in final_resp
        assert "CN02" in final_resp
        assert "250000" in final_resp

        # Customer PII in input_message IS 100% masked, including customer address on same street!
        inp = saved["input_message"]
        assert "0912345678" not in inp
        assert "079201012345" not in inp
        assert "45 Trần Văn Hoài" not in inp
        assert "[SĐT]" in inp
        assert "[CCCD]" in inp
        assert "[ĐỊA CHỈ]" in inp
        assert "22/10" in inp
        assert "2026-10-22T14:00" in inp
        assert "CN02" in inp

        # Unified Vietnamese placeholders only — zero raw English tags & zero [REDACTED_PHONE] drift
        for forbidden in ("[PRIVATE_DATE]", "[PRIVATE_URL]", "[OTHER_PII]", "[REDACTED_PHONE]"):
            assert forbidden not in saved_text
    finally:
        pm.clear_pii_caches()


def test_iron_viet_public_entities_whitelisted_by_workspace(monkeypatch):
    pm.clear_pii_caches()

    class FakeGymClient:
        def predict(self, text: str):
            spans = []
            for needle, label in (
                ("IronBot", "private_person"),
                ("Iron Việt Fitness", "private_person"),
                ("123 Nguyễn Thị Thập, Quận 7, TP.HCM", "private_address"),
                ("1900 8686 88", "private_phone"),
            ):
                if needle in text:
                    spans.append(_span_for(text, needle, label))
            return spans, 0.9

    monkeypatch.setattr(pm, "_client", FakeGymClient())
    try:
        msg = (
            "Dạ em là IronBot của Iron Việt Fitness. "
            "Cơ sở Quận 7 tại 123 Nguyễn Thị Thập, Quận 7, TP.HCM, hotline 1900 8686 88 ạ."
        )
        masked = mask_text_comprehensive(msg, workspace_id="iron-viet-fitness")
        assert masked == msg
    finally:
        pm.clear_pii_caches()


# ==============================================================================
# 4. Deterministic fallback audit when PII-Tracer is down or times out
# ==============================================================================


@pytest.mark.parametrize(
    "exc",
    [
        ConnectionError("PII-Tracer server offline"),
        TimeoutError("PII-Tracer request timed out"),
    ],
)
def test_offline_or_timeout_fallback_masks_100_percent_of_customer_pii_in_trace(monkeypatch, tmp_path, exc):
    pm.clear_pii_caches()

    class FailingClient:
        def predict(self, text: str):
            raise exc

    monkeypatch.setattr(pm, "_client", FailingClient())
    monkeypatch.setattr(pm, "_degraded", True)
    try:
        trace_payload = {
            "run_id": "run-fallback-audit-01",
            "workspace_id": "moc-mien-florist",
            "conversation_id": "conv-fallback-01",
            "input_message": (
                "Khách đặt lịch 22/10 lúc 2026-10-22T14:00 tại CN02 giá 250000đ. "
                "CCCD 079206001234, thẻ 9704151234567890, mã OTP: 654321, "
                "mật khẩu: SuperPass@2026, SĐT 0987654321 và +84912345678, "
                "email khach@example.com, token sk-proj-1234567890abcdefghijk, "  # pragma: allowlist secret
                "giao tại số 45 đường Trần Văn Hoài, Cần Thơ."
            ),
            "final_response": (
                "Dạ Trợ lý Mộc Miên xác nhận lịch 22/10 tại CN02 (86 Trần Văn Hoài, phường Ninh Kiều, TP. Cần Thơ). "
                "Hotline 0292 3 868 186, Zalo 0939 868 186."
            ),
            "doc_id": "12-khuyen-mai-thang-12.md",
            "start_at": "2026-10-22T14:00:00+07:00",
        }

        trace_file = Path(save_run_trace("moc-mien-florist", trace_payload, base_dir=str(tmp_path)))
        assert trace_file.is_file()
        content = export_workspace_traces_jsonl("moc-mien-florist", "moc-mien-florist", base_dir=str(tmp_path))
        saved = json.loads(content.strip())

        # 100% of raw customer PII MUST NOT exist anywhere in trace
        for secret in (
            "079206001234",
            "9704151234567890",
            "654321",
            "SuperPass@2026",
            "0987654321",
            "+84912345678",
            "khach@example.com",
            "sk-proj-1234567890abcdefghijk",  # pragma: allowlist secret
            "số 45 đường Trần Văn Hoài",
        ):
            assert secret not in content, f"Raw customer PII leaked in fallback trace: {secret}"

        # Canonical Vietnamese placeholders are present
        assert "[CCCD]" in saved["input_message"]
        assert "[TÀI KHOẢN]" in saved["input_message"]
        assert "[BÍ MẬT]" in saved["input_message"]
        assert "[SĐT]" in saved["input_message"]
        assert "[EMAIL]" in saved["input_message"]
        assert "[ĐỊA CHỈ]" in saved["input_message"]

        # Business data & public shop hotline/Zalo survive fallback untouched
        assert "22/10" in saved["input_message"]
        assert "2026-10-22T14:00" in saved["input_message"]
        assert "CN02" in saved["input_message"]
        assert "250000" in saved["input_message"]
        assert saved["doc_id"] == "12-khuyen-mai-thang-12.md"
        assert saved["start_at"] == "2026-10-22T14:00:00+07:00"
        assert "Trợ lý Mộc Miên" in saved["final_response"]
        assert "0292 3 868 186" in saved["final_response"]
        assert "0939 868 186" in saved["final_response"]
        assert "86 Trần Văn Hoài, phường Ninh Kiều, TP. Cần Thơ" in saved["final_response"]

        # Zero English/legacy placeholder leakage
        for forbidden in ("[PRIVATE_DATE]", "[PRIVATE_URL]", "[OTHER_PII]", "[REDACTED_PHONE]"):
            assert forbidden not in content
    finally:
        pm.clear_pii_caches()


def test_mask_for_trace_unifies_legacy_redacted_placeholders():
    payload = {
        "workspace_id": "moc-mien-florist",
        "input_message": (
            "Đơn MM10131 sđt [REDACTED_PHONE], CCCD [REDACTED_CCCD], "
            "thẻ [REDACTED_CARD], otp [REDACTED_OTP], pass [REDACTED_PASSWORD]"
        ),
    }
    cleaned = mask_for_trace(payload)
    msg = cleaned["input_message"]
    assert "[REDACTED_" not in msg
    assert "[SĐT]" in msg
    assert "[CCCD]" in msg
    assert "[TÀI KHOẢN]" in msg
    assert "[BÍ MẬT]" in msg
    assert "MM10131" in msg


def test_mask_sensitive_payload_auto_detects_workspace_id_from_dict(monkeypatch):
    pm.clear_pii_caches()

    class FakeClient:
        def predict(self, text: str):
            spans = []
            if "Trợ lý Mộc Miên" in text:
                spans.append(_span_for(text, "Trợ lý Mộc Miên", "private_person"))
            if "0939 868 186" in text:
                spans.append(_span_for(text, "0939 868 186", "private_phone"))
            return spans, 0.9

    monkeypatch.setattr(pm, "_client", FakeClient())
    try:
        out = mask_sensitive_payload(
            {
                "workspace_id": "moc-mien-florist",
                "final_response": "Em là Trợ lý Mộc Miên, Zalo 0939 868 186 ạ.",
            }
        )
        assert out["final_response"] == "Em là Trợ lý Mộc Miên, Zalo 0939 868 186 ạ."
    finally:
        pm.clear_pii_caches()
