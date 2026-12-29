"""Unit tests verifying health data detection, policy disclosure, and consent audit logging (DoD BizCare §3.7.a)."""

from __future__ import annotations

import json

from security.consent import (
    ConsentDecision,
    classify_consent_response,
    detect_health_terms,
    filter_health_data_by_consent,
    format_health_policy_disclosure_prompt,
    log_consent_event,
)


def test_detect_health_terms_injuries_and_allergies():
    samples = [
        ("Mình bị đau khớp gối và đau lưng nhẹ", ["đau khớp gối", "đau lưng"]),
        (
            "Khách có tiền sử tim mạch và huyết áp cao",
            ["tiền sử tim mạch", "huyết áp cao"],
        ),
        ("Em bị dị ứng phấn hoa lily rất nặng", ["dị ứng phấn hoa"]),
        ("Tôi vừa phẫu thuật thoát vị đĩa đệm", ["vừa phẫu thuật"]),
        ("Chị đang mang thai tháng thứ 3", ["đang mang thai"]),
    ]

    for text, expected_subset in samples:
        detected = detect_health_terms(text)
        assert len(detected) >= 1
        assert any(exp in " ".join(detected) for exp in expected_subset)


def test_format_health_policy_disclosure_contains_three_mandatory_sections():
    prompt = format_health_policy_disclosure_prompt(["đau khớp gối"])
    # 1. Purpose / storage
    assert "Mục đích sử dụng" in prompt
    # 2. Protection / retention
    assert "Chính sách bảo vệ" in prompt
    assert "30 ngày" in prompt
    # 3. Disclosure limits
    assert "Giới hạn tiết lộ" in prompt
    assert "cấp cứu" in prompt


def test_classify_consent_responses():
    assert classify_consent_response("Tôi đồng ý cho lưu") == ConsentDecision.GRANTED
    assert classify_consent_response("Ok shop nhé") == ConsentDecision.GRANTED
    assert classify_consent_response("Được nha em") == ConsentDecision.GRANTED
    assert classify_consent_response("yes, cho phép lưu") == ConsentDecision.GRANTED

    assert classify_consent_response("Tôi không đồng ý") == ConsentDecision.DENIED
    assert classify_consent_response("Thôi đừng lưu nhé") == ConsentDecision.DENIED
    assert classify_consent_response("khỏi lưu em ơi") == ConsentDecision.DENIED
    assert classify_consent_response("no, từ chối") == ConsentDecision.DENIED

    assert classify_consent_response("Cho mình hỏi giá bao nhiêu?") == ConsentDecision.PENDING


def test_filter_health_data_by_consent_purges_unapproved_data():
    verified = {
        "customer_name": "Nguyen Van A",
        "phone": "0918273645",
        "health_condition": "đau lưng",
        "di_ung": "hoa lily",
    }

    # Denied or Pending -> purge health keys
    purged_denied = filter_health_data_by_consent(verified, ConsentDecision.DENIED)
    assert "health_condition" not in purged_denied
    assert "di_ung" not in purged_denied
    assert purged_denied["customer_name"] == "Nguyen Van A"

    purged_pending = filter_health_data_by_consent(verified, ConsentDecision.PENDING)
    assert "health_condition" not in purged_pending
    assert "di_ung" not in purged_pending

    # Granted -> retain
    retained = filter_health_data_by_consent(verified, ConsentDecision.GRANTED)
    assert retained["health_condition"] == "đau lưng"
    assert retained["di_ung"] == "hoa lily"


def test_log_consent_event_creates_audit_record(tmp_path):
    record = log_consent_event(
        workspace_id="iron-viet-fitness",
        conversation_id="sess-consent-01",
        decision=ConsentDecision.GRANTED,
        health_terms=["đau khớp gối"],
        user_message="Tôi đồng ý cho lưu thông tin",
        base_dir=str(tmp_path),
    )

    assert record["decision"] == "granted"
    assert record["workspace_id"] == "iron-viet-fitness"

    audit_file = tmp_path / "iron-viet-fitness_consent_audit.jsonl"
    assert audit_file.exists()

    content = audit_file.read_text(encoding="utf-8").strip()
    saved = json.loads(content)
    assert saved["event_type"] == "HEALTH_DATA_CONSENT"
    assert saved["decision"] == "granted"
    assert saved["health_terms"] == ["đau khớp gối"]


def test_log_consent_event_masks_pii_and_secrets_for_non_denied_decisions(tmp_path):
    raw_phone = "0912345678"
    raw_cccd = "079201012345"
    raw_card = "9704151234567890"
    raw_secret = "sk-proj-consentsecret12345678"  # pragma: allowlist secret

    for idx, msg in enumerate(
        [
            f"SĐT {raw_phone} CCCD {raw_cccd}",
            f"Thẻ {raw_card} key {raw_secret}",
        ],
        start=1,
    ):
        record = log_consent_event(
            workspace_id="iron-viet-fitness",
            conversation_id=f"sess-granted-{idx}",
            decision=ConsentDecision.GRANTED,
            health_terms=["đau khớp gối"],
            user_message=msg,
            base_dir=str(tmp_path),
        )
        assert set(record.keys()) == {
            "timestamp",
            "workspace_id",
            "conversation_id",
            "event_type",
            "decision",
            "health_terms",
            "policy_version",
            "user_message_sample",
        }
        assert record["decision"] == "granted"
        assert record["health_terms"] == ["đau khớp gối"]
        assert len(record["user_message_sample"]) <= 50
        assert raw_phone not in record["user_message_sample"]
        assert raw_cccd not in record["user_message_sample"]
        assert raw_card not in record["user_message_sample"]
        assert raw_secret not in record["user_message_sample"]

    audit_file = tmp_path / "iron-viet-fitness_consent_audit.jsonl"
    raw_disk = audit_file.read_text(encoding="utf-8")
    assert raw_phone not in raw_disk
    assert raw_cccd not in raw_disk
    assert raw_card not in raw_disk
    assert raw_secret not in raw_disk

    lines = [json.loads(line) for line in raw_disk.strip().splitlines()]
    assert len(lines) == 2
    assert "[SĐT]" in lines[0]["user_message_sample"]
    assert "[CCCD]" in lines[0]["user_message_sample"]
    assert "[TÀI KHOẢN]" in lines[1]["user_message_sample"]
    assert "[BÍ MẬT]" in lines[1]["user_message_sample"]


def test_log_consent_event_denied_persists_zero_raw_health_terms_or_message(tmp_path):
    raw_message = "Không đồng ý lưu đâu, tôi bị đau khớp gối, SĐT 0912345678 CCCD 079201012345"
    expected_keys = {
        "timestamp",
        "workspace_id",
        "conversation_id",
        "event_type",
        "decision",
        "health_terms",
        "policy_version",
        "user_message_sample",
    }
    non_granted_decisions = [
        ConsentDecision.PENDING,
        ConsentDecision.DENIED,
        ConsentDecision.NONE,
    ]

    for decision in non_granted_decisions:
        record = log_consent_event(
            workspace_id="iron-viet-fitness",
            conversation_id=f"sess-{decision.value}-01",
            decision=decision,
            health_terms=["đau khớp gối", "tiền sử tim mạch"],
            user_message=raw_message,
            base_dir=str(tmp_path),
        )

        assert set(record.keys()) == expected_keys
        assert record["decision"] == decision.value
        assert record["health_terms"] == []
        assert record["user_message_sample"] == ""

    audit_file = tmp_path / "iron-viet-fitness_consent_audit.jsonl"
    raw_disk = audit_file.read_text(encoding="utf-8")
    assert "đau khớp gối" not in raw_disk
    assert "tiền sử tim mạch" not in raw_disk
    assert "Không đồng ý" not in raw_disk
    assert "0912345678" not in raw_disk
    assert "079201012345" not in raw_disk

    lines = [json.loads(line) for line in raw_disk.strip().splitlines()]
    assert [line["decision"] for line in lines] == [d.value for d in non_granted_decisions]
    assert all(line["health_terms"] == [] for line in lines)
    assert all(line["user_message_sample"] == "" for line in lines)
