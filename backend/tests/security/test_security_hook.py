"""Unit tests verifying zero-bypass centralized security hook across all persistence media."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from memory.customer_profile import CustomerProfile, CustomerProfileStore
from observability.storage import export_workspace_traces_jsonl, save_run_trace
from schemas.customer_profile import sanitize_profile_value
from security.constants import (
    REDACTED_CARD,
    REDACTED_CCCD,
    REDACTED_PASSWORD,
    REDACTED_SECRET,
)
from security.hook import (
    get_security_hook,
    mask_for_audit,
    mask_for_checkpoint,
    mask_for_dlq,
    mask_for_log,
    mask_for_profile,
    mask_for_trace,
    mask_profile_value,
)


def test_security_hook_intercepts_and_sanitizes_across_targets():
    hook = get_security_hook()
    hook.reset_stats()

    raw_text = "CCCD 079201012345 mật khẩu: SecretPass123"

    # 1. Checkpoint target (string payload)
    clean_chk_str = mask_for_checkpoint(raw_text)
    assert "079201012345" not in clean_chk_str
    assert "SecretPass123" not in clean_chk_str
    assert REDACTED_CCCD in clean_chk_str
    assert REDACTED_PASSWORD in clean_chk_str

    # 2. Checkpoint target (dict payload)
    clean_chk = mask_for_checkpoint({"key": "sk-proj-supersecretkey12345678", "card": "9704151234567890"})
    assert clean_chk["key"] == REDACTED_SECRET
    assert clean_chk["card"] == REDACTED_CARD

    # 3. Trace target
    clean_tr = mask_for_trace({"input": "CCCD 012345678901"})
    assert "012345678901" not in clean_tr["input"]
    assert REDACTED_CCCD in clean_tr["input"]

    # 4. Log target
    clean_lg = mask_for_log("Logging token sk-proj-1234567890abcdef")
    assert REDACTED_SECRET in clean_lg

    # 5. Audit target
    clean_audit = mask_for_audit(
        {"workspace_id": "test-ws", "customer_id": "0901234567", "reason": "CCCD 079201012345"},
        workspace_id="test-ws",
    )
    assert clean_audit["customer_id"] != "0901234567"
    assert REDACTED_CCCD in clean_audit["reason"]

    # 6. DLQ target
    clean_dlq = mask_for_dlq({"text": "CCCD 079201012345 token sk-proj-1234567890abcdef"})
    assert REDACTED_CCCD in clean_dlq["text"]
    assert REDACTED_SECRET in clean_dlq["text"]

    assert hook.total_intercepts >= 6


def test_save_run_trace_invokes_centralized_hook(tmp_path):
    hook = get_security_hook()
    hook.reset_stats()

    trace_data = {
        "run_id": "run-test-hook-01",
        "input": "Khách gửi CCCD 079201012345 và thẻ 9704151234567890",
        "api_key": "sk-proj-testkey12345678",  # pragma: allowlist secret
    }

    trace_file = save_run_trace("test-ws", trace_data, base_dir=str(tmp_path))
    assert Path(trace_file).exists()
    assert hook.total_intercepts >= 1

    content = export_workspace_traces_jsonl("test-ws", "test-ws", base_dir=str(tmp_path))
    assert "079201012345" not in content
    assert "9704151234567890" not in content
    assert "sk-proj-testkey12345678" not in content
    assert REDACTED_CCCD in content
    assert REDACTED_CARD in content
    assert REDACTED_SECRET in content


def test_mask_and_sanitize_profile_value_recursively_redacts_nested_containers():
    raw_cccd = "079201012345"
    raw_card = "9704151234567890"
    raw_secret = "sk-proj-nestedsecret12345678"  # pragma: allowlist secret

    nested = {
        "note": f"CCCD {raw_cccd}",
        "items": [
            f"Thẻ {raw_card}",
            {
                "deep_secret": f"token {raw_secret}",
                "cccd": raw_cccd,
                "password": "MyPassword123!",  # pragma: allowlist secret
            },
        ],
        "tuple_vals": (f"Mã {raw_cccd}", 42),
        "set_vals": {raw_secret, "keep-me"},
        "card_number": raw_card,
    }

    masked = mask_profile_value(nested)
    assert raw_cccd not in str(masked)
    assert raw_card not in str(masked)
    assert raw_secret not in str(masked)
    assert REDACTED_CCCD in masked["note"]
    assert REDACTED_CARD in masked["items"][0]
    assert REDACTED_SECRET in masked["items"][1]["deep_secret"]
    assert isinstance(masked["tuple_vals"], tuple)
    assert masked["tuple_vals"][1] == 42
    assert isinstance(masked["set_vals"], set)
    assert "keep-me" in masked["set_vals"]
    assert REDACTED_SECRET in masked["set_vals"]

    sanitized = sanitize_profile_value(nested)
    assert raw_cccd not in str(sanitized)
    assert raw_card not in str(sanitized)
    assert raw_secret not in str(sanitized)
    # Forbidden keys must be dropped at every nesting depth
    assert "card_number" not in sanitized
    assert "cccd" not in sanitized["items"][1]
    assert "password" not in sanitized["items"][1]
    assert REDACTED_SECRET in sanitized["items"][1]["deep_secret"]
    assert sanitized["tuple_vals"][1] == 42
    assert "keep-me" in sanitized["set_vals"]


def test_profile_hook_and_allowlist_sanitize_salutation_tickets_and_nested_attributes(tmp_path):
    raw_cccd = "079201012345"
    raw_card = "9704151234567890"
    raw_secret = "sk-proj-ticketssecret12345678"  # pragma: allowlist secret

    # 1. Direct PiiSecurityHook.sanitize(..., target="profile")
    profile_payload = {
        "full_name": "Nguyễn Văn An",
        "salutation": f"anh {raw_cccd}",
        "preferred_services": ["Hoa lan hồ điệp"],
        "ticket_history": ["TCK-MM-10131", f"TCK-CARD-{raw_card}", raw_secret],
        "attributes": {
            "delivery_notes": [
                {"note": f"Gọi trước, thẻ {raw_card}"},
                f"CCCD {raw_cccd}",
            ],
            "shoe_size": 42,
        },
    }
    cleaned_hook = mask_for_profile(profile_payload)
    assert cleaned_hook["full_name"] == "Nguyễn Văn An"
    assert cleaned_hook["preferred_services"] == ["Hoa lan hồ điệp"]
    assert raw_cccd not in cleaned_hook["salutation"]
    assert REDACTED_CCCD in cleaned_hook["salutation"]
    assert cleaned_hook["ticket_history"][0] == "TCK-MM-10131"
    assert raw_card not in cleaned_hook["ticket_history"][1]
    assert REDACTED_CARD in cleaned_hook["ticket_history"][1]
    assert raw_secret not in cleaned_hook["ticket_history"][2]
    assert REDACTED_SECRET in cleaned_hook["ticket_history"][2]
    assert raw_card not in str(cleaned_hook["attributes"])
    assert raw_cccd not in str(cleaned_hook["attributes"])
    assert cleaned_hook["attributes"]["shoe_size"] == 42

    # 2. CustomerProfile.filter_to_allowlist and SQLite CustomerProfileStore.save_profile
    profile = CustomerProfile(
        workspace_id="moc-mien-florist",
        customer_id="0901234567",
        full_name="Trần Thị Mai",
        salutation=f"chị {raw_cccd}",
        preferred_services=["Chăm sóc da chuyên sâu"],
        ticket_history=["tck-mm-10131", f"ref {raw_card}", raw_secret],
        attributes={
            "delivery_notes": {
                "instructions": [f"CCCD {raw_cccd}", f"token {raw_secret}"],
                "cccd": raw_cccd,
                "secret": raw_secret,
            },
            "preferred_branch": "Chi nhánh Quận 1",
        },
    )

    filtered = profile.filter_to_allowlist()
    assert filtered["full_name"] == "Trần Thị Mai"
    assert filtered["attributes"]["preferred_branch"] == "Chi nhánh Quận 1"
    assert raw_cccd not in filtered["salutation"]
    assert filtered["ticket_history"][0] == "TCK-MM-10131"
    assert raw_card not in filtered["ticket_history"][1]
    assert raw_secret not in filtered["ticket_history"][2]
    assert "cccd" not in filtered["attributes"]["delivery_notes"]
    assert "secret" not in filtered["attributes"]["delivery_notes"]
    assert raw_cccd not in str(filtered["attributes"])
    assert raw_secret not in str(filtered["attributes"])

    db_path = tmp_path / "profiles.db"
    store = CustomerProfileStore(db_path)
    store.save_profile(profile, base_dir=tmp_path / "audit")
    store.close()

    conn = sqlite3.connect(str(db_path))
    rows = conn.execute("SELECT data_json FROM customer_profiles").fetchall()
    conn.close()
    raw_db_dump = str(rows)
    assert raw_cccd not in raw_db_dump
    assert raw_card not in raw_db_dump
    assert raw_secret not in raw_db_dump
    assert "Trần Thị Mai" in raw_db_dump
    assert "TCK-MM-10131" in raw_db_dump
