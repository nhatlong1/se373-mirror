"""Unit tests verifying zero-bypass centralized security hook across all persistence media."""

from __future__ import annotations

from pathlib import Path

from observability.storage import export_workspace_traces_jsonl, save_run_trace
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
    mask_for_trace,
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
