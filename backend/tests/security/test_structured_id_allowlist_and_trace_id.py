"""Tests for centralized STRUCTURED_ID_ALLOWLIST_KEYS and regex-free 32-hex trace ID validation."""

from __future__ import annotations

import ast
import random
from pathlib import Path

import pytest
from langchain_core.messages import HumanMessage

from core.config import AgentConfig
from observability.pii_masker import SENSITIVE_KEYS, mask_sensitive_data
from observability.storage import save_run_trace
from observability.tracer import run_id_to_langfuse_trace_id
from security.constants import (
    REDACTED_CARD,
    REDACTED_CCCD,
    REDACTED_EMAIL,
    REDACTED_OTP,
    REDACTED_PASSWORD,
    REDACTED_PHONE,
    REDACTED_SECRET,
    SENSITIVE_DICT_KEYS,
    STRUCTURED_ID_ALLOWLIST_KEYS,
)
from security.hook import (
    TRACE_STRUCTURED_ALLOWLIST_KEYS,
    mask_for_audit,
    mask_for_dlq,
    mask_for_log,
    mask_for_trace,
)
from security.pii_mask import _STRUCTURED_ALLOWLIST_KEYS, mask_payload_local, mask_sensitive_payload
from services import trace_explorer
from services.trace_explorer import build_langfuse_trace_url, is_valid_langfuse_trace_id


def test_structured_id_allowlist_is_shared_and_disjoint_from_sensitive_keys():
    assert "langfuse_trace_id" in STRUCTURED_ID_ALLOWLIST_KEYS
    assert TRACE_STRUCTURED_ALLOWLIST_KEYS is STRUCTURED_ID_ALLOWLIST_KEYS
    assert STRUCTURED_ID_ALLOWLIST_KEYS.issubset(_STRUCTURED_ALLOWLIST_KEYS)
    assert STRUCTURED_ID_ALLOWLIST_KEYS.isdisjoint(SENSITIVE_DICT_KEYS)
    assert STRUCTURED_ID_ALLOWLIST_KEYS.isdisjoint(SENSITIVE_KEYS)


def test_10000_random_32_hex_langfuse_trace_ids_never_corrupted_across_all_three_maskers():
    rng = random.Random(42)
    hex_chars = "0123456789abcdef"
    trace_ids = ["".join(rng.choices(hex_chars, k=32)) for _ in range(10_000)]

    corrupted_trace = 0
    corrupted_payload = 0
    corrupted_obs = 0

    for tid in trace_ids:
        payload = {"langfuse_trace_id": tid}
        if mask_for_trace(payload)["langfuse_trace_id"] != tid:
            corrupted_trace += 1
        if mask_sensitive_payload(payload)["langfuse_trace_id"] != tid:
            corrupted_payload += 1
        if mask_sensitive_data(payload)["langfuse_trace_id"] != tid:
            corrupted_obs += 1

    assert corrupted_trace == 0
    assert corrupted_payload == 0
    assert corrupted_obs == 0


@pytest.mark.parametrize(
    ("label", "trace_id"),
    [
        # 10-digit Vietnamese phone-like run (starts with 0)
        ("10_digit_phone_run", "a0912345678bcdef0123456789abcdef"),  # pragma: allowlist secret
        # 12-digit CCCD-like run
        ("12_digit_cccd_run", "ab079206001234cdef0123456789abcd"),  # pragma: allowlist secret
        # 16-digit card-like run
        ("16_digit_card_run", "f9704151234567890abcdef012345678"),  # pragma: allowlist secret
    ],
)
def test_save_run_trace_persists_and_indexes_unmodified_32_hex_langfuse_trace_id(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    label: str,
    trace_id: str,
):
    monkeypatch.setenv("LOCAL_TRACE_DIR", str(tmp_path))
    workspace_id = "moc-mien-florist"
    run_id = f"run-lf-{label}"

    trace_record = {
        "run_id": run_id,
        "workspace_id": workspace_id,
        "conversation_id": "conv-lf-01",
        "node": "workflow",
        "timestamp": "2026-12-27T10:00:00+00:00",
        "status": "success",
        "langfuse_trace_id": trace_id,
        "input_message": "Cho mình hỏi giá bó hoa hồng",
        "reply": "Dạ bó hoa hồng giá 350k ạ.",
    }
    save_run_trace(workspace_id, trace_record, base_dir=str(tmp_path))

    # Portal trace search matches by exact 32-hex langfuse_trace_id
    listed = trace_explorer.list_runs(workspace_id, query=trace_id, limit=10)
    assert listed["total"] == 1
    assert listed["runs"][0]["run_id"] == run_id
    assert listed["runs"][0]["langfuse_trace_id"] == trace_id

    detail = trace_explorer.run_detail(workspace_id, run_id)
    assert detail is not None
    assert detail["langfuse_trace_id"] == trace_id


def test_mask_sensitive_data_preserves_allowlisted_ids_but_masks_pii_and_nested_containers():
    card_like_trace_id = "f9704151234567890abcdef012345678"
    payload = {
        "langfuse_trace_id": card_like_trace_id,
        "run_id": "run-0912345678-079206001234",
        # Non-allowlisted scalar fields still masked
        "customer_note": "SĐT 0912345678, CCCD 079206001234, thẻ 9704151234567890",
        "api_key": "sk-proj-12345678901234567890abcdef",  # pragma: allowlist secret
        # Nested containers under an allowlisted key still recurse for full PII redaction
        "order_id": {
            "phone": "0912345678",
            "cccd": "079206001234",
            "card": "9704151234567890",
            "secret": "my-top-secret-value",  # pragma: allowlist secret
        },
        "ticket_id": [
            "Liên hệ 0987654321",
            "CCCD 079206001234",
            {"token_note": "Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9"},
        ],
    }

    masked = mask_sensitive_data(payload)

    assert masked["langfuse_trace_id"] == card_like_trace_id
    assert masked["run_id"] == "run-0912345678-079206001234"

    assert "[REDACTED_PHONE]" in masked["customer_note"]
    assert "[REDACTED_CCCD]" in masked["customer_note"]
    assert "[REDACTED_CARD]" in masked["customer_note"]
    assert masked["api_key"] == "[REDACTED_SECRET]"

    assert masked["order_id"]["phone"] == "[REDACTED_PHONE]"
    assert masked["order_id"]["cccd"] == "[REDACTED_CCCD]"
    assert masked["order_id"]["card"] == "[REDACTED_CARD]"
    assert masked["order_id"]["secret"] == "[REDACTED_SECRET]"

    assert "[REDACTED_PHONE]" in masked["ticket_id"][0]
    assert "[REDACTED_CCCD]" in masked["ticket_id"][1]
    assert "[REDACTED_SECRET]" in masked["ticket_id"][2]["token_note"]


def test_container_recursion_and_secret_precedence_in_security_maskers():
    leaked_key = "sk-proj-12345678901234567890abcdef"  # pragma: allowlist secret
    leaked_bearer = "Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9"  # pragma: allowlist secret

    # 1. Explicit secret patterns inside allowlisted trace values are still redacted
    for fn in (mask_for_trace, mask_sensitive_payload):
        res = fn({"langfuse_trace_id": leaked_key, "run_id": leaked_bearer})
        assert leaked_key not in res["langfuse_trace_id"]
        assert REDACTED_SECRET in res["langfuse_trace_id"]
        assert "eyJhbGciOiJIUzI1NiIs" not in res["run_id"]
        assert REDACTED_SECRET in res["run_id"]

    obs_res = mask_sensitive_data({"langfuse_trace_id": leaked_key, "run_id": leaked_bearer})
    assert leaked_key not in obs_res["langfuse_trace_id"]
    assert "[REDACTED_SECRET]" in obs_res["langfuse_trace_id"]
    assert "eyJhbGciOiJIUzI1NiIs" not in obs_res["run_id"]
    assert "[REDACTED_SECRET]" in obs_res["run_id"]

    # 2. SENSITIVE_DICT_KEYS always take precedence even if passed in preserve_structured_keys
    sensitive_payload = {
        "api_key": "0123456789abcdef0123456789abcdef",  # pragma: allowlist secret
        "secret": "not-a-trace-id",  # pragma: allowlist secret
        "cccd": "079206001234",
    }
    forced = mask_sensitive_payload(
        sensitive_payload,
        preserve_structured_keys=frozenset({"api_key", "secret", "cccd"}),
    )
    assert forced["api_key"] == REDACTED_SECRET
    assert forced["secret"] == REDACTED_SECRET
    assert forced["cccd"] == REDACTED_CCCD

    # 3. Container recursion (dict, list, BaseMessage) under allowlisted key in mask_for_trace & mask_sensitive_payload
    nested_payload = {
        "langfuse_trace_id": {
            "phone": "0912345678",
            "card_number": "9704151234567890",
        },
        "run_id": [HumanMessage(content="CCCD 079206001234 và SĐT 0912345678")],
    }
    for fn in (mask_for_trace, mask_sensitive_payload):
        res = fn(nested_payload)
        assert res["langfuse_trace_id"]["phone"] == REDACTED_PHONE
        assert res["langfuse_trace_id"]["card_number"] == REDACTED_CARD
        msg = res["run_id"][0]
        assert isinstance(msg, HumanMessage)
        assert "079206001234" not in str(msg.content)
        assert "0912345678" not in str(msg.content)


def test_build_langfuse_trace_url_validates_32_hex_without_regex():
    # Ensure trace_explorer still imports no `re` module
    src = Path(trace_explorer.__file__).read_text(encoding="utf-8")
    tree = ast.parse(src)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            assert all(alias.name != "re" for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            assert node.module != "re"

    cfg = AgentConfig(
        langfuse_enabled=True,
        langfuse_host="https://langfuse.example.com",
        langfuse_project_id="proj_123",
    )

    valid_lower = "a0912345678bcdef0123456789abcdef"  # pragma: allowlist secret
    valid_upper = "A0912345678BCDEF0123456789ABCDEF"  # pragma: allowlist secret
    assert is_valid_langfuse_trace_id(valid_lower) is True
    assert is_valid_langfuse_trace_id(valid_upper) is True
    assert build_langfuse_trace_url(valid_lower, config=cfg) == (
        f"https://langfuse.example.com/project/proj_123/traces/{valid_lower}"
    )
    assert build_langfuse_trace_url(f"  {valid_upper}  ", config=cfg) == (
        f"https://langfuse.example.com/project/proj_123/traces/{valid_upper}"
    )

    invalid_ids = [
        None,
        "",
        "   ",
        "a1b2[REDACTED_PHONE]c3d4e5f67890",
        "a1b2[REDACTED_CARD]c3d4e5f678901",
        "a1b2[REDACTED_CCCD]c3d4e5f678901",
        "a1b2[SĐT]0123456789abcdef0123456",
        "a1b2[TÀI KHOẢN]0123456789abcdef0",
        "0123456789abcdef0123456789abcde",  # 31 chars  # pragma: allowlist secret
        "0123456789abcdef0123456789abcdef0",  # 33 chars  # pragma: allowlist secret
        "01234567-89ab-cdef-0123-456789abcdef",  # UUID with hyphens
        "g123456789abcdef0123456789abcdef",  # non-hex char 'g'
    ]
    for bad_id in invalid_ids:
        assert is_valid_langfuse_trace_id(bad_id) is False
        assert build_langfuse_trace_url(bad_id, config=cfg) is None  # type: ignore[arg-type]


def test_local_maskers_preserve_structured_ids_and_redact_secrets_and_containers():
    card_like_trace_id = "f9704151234567890abcdef012345678"  # pragma: allowlist secret
    phone_like_run_id = "run-0912345678-12345"
    cccd_like_conv_id = "conv-079206001234-web"
    card_like_order_id = "ORD-9704151234567890"
    leaked_key = "sk-proj-12345678901234567890abcdef"  # pragma: allowlist secret
    leaked_bearer = "Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9"  # pragma: allowlist secret

    payload = {
        "langfuse_trace_id": card_like_trace_id,
        "run_id": phone_like_run_id,
        "conversation_id": cccd_like_conv_id,
        "order_id": card_like_order_id,
        "slot_id": 123456789012,
        # Embedded secrets/emails/OTPs/passwords inside allowlisted keys must still be redacted
        "ticket_id": f"{leaked_key} {leaked_bearer}",
        "doc_id": "user@example.com OTP: 654321 password=mysecretpass",  # pragma: allowlist secret
        # Sensitive keys always take precedence
        "api_key": "0123456789abcdef0123456789abcdef",  # pragma: allowlist secret
        "secret": "not-a-trace-id",  # pragma: allowlist secret
        "cccd": "079206001234",
        # Non-allowlisted scalar fields still undergo full local digit/PII masking
        "customer_note": "SĐT 0912345678, CCCD 079206001234, thẻ 9704151234567890",
        # Containers and BaseMessage under allowlisted keys must recurse normally
        "booking_id": {
            "phone": "0912345678",
            "card_number": "9704151234567890",
            "order_code": "ORD-079206001234",
        },
        "action_id": [HumanMessage(content="CCCD 079206001234 và SĐT 0912345678")],
    }

    for fn in (mask_payload_local, mask_for_log, mask_for_audit, mask_for_dlq):
        masked = fn(payload)
        assert masked["langfuse_trace_id"] == card_like_trace_id
        assert masked["run_id"] == phone_like_run_id
        assert masked["conversation_id"] == cccd_like_conv_id
        assert masked["order_id"] == card_like_order_id
        assert masked["slot_id"] == 123456789012

        assert leaked_key not in masked["ticket_id"]
        assert "eyJhbGciOiJIUzI1NiIs" not in masked["ticket_id"]
        assert REDACTED_SECRET in masked["ticket_id"]

        assert "user@example.com" not in masked["doc_id"]
        assert "654321" not in masked["doc_id"]
        assert "mysecretpass" not in masked["doc_id"]
        assert REDACTED_EMAIL in masked["doc_id"]
        assert REDACTED_OTP in masked["doc_id"]
        assert REDACTED_PASSWORD in masked["doc_id"]

        assert masked["api_key"] == REDACTED_SECRET
        assert masked["secret"] == REDACTED_SECRET
        assert masked["cccd"] == REDACTED_CCCD

        assert REDACTED_PHONE in masked["customer_note"]
        assert REDACTED_CCCD in masked["customer_note"]
        assert REDACTED_CARD in masked["customer_note"]

        assert masked["booking_id"]["phone"] == REDACTED_PHONE
        assert masked["booking_id"]["card_number"] == REDACTED_CARD
        assert masked["booking_id"]["order_code"] == "ORD-079206001234"

        msg = masked["action_id"][0]
        assert isinstance(msg, HumanMessage)
        assert "079206001234" not in str(msg.content)
        assert "0912345678" not in str(msg.content)


def test_mask_payload_local_preserves_structured_ids_inside_verified_info():
    card_like_trace_id = "f9704151234567890abcdef012345678"  # pragma: allowlist secret
    payload = {
        "verified_info": {
            "phone": "0912345678",
            "order_id": "ORD-9704151234567890",
            "langfuse_trace_id": card_like_trace_id,
            "ticket_id": "sk-proj-12345678901234567890abcdef",  # pragma: allowlist secret
            "cccd": "079206001234",
            "booking_id": {"note": "CCCD 079206001234"},
        }
    }

    masked = mask_payload_local(payload, preserve_verified_phone=True)
    vi = masked["verified_info"]
    assert vi["phone"] == "0912345678"
    assert vi["order_id"] == "ORD-9704151234567890"
    assert vi["langfuse_trace_id"] == card_like_trace_id
    assert REDACTED_SECRET in vi["ticket_id"]
    assert vi["cccd"] == REDACTED_CCCD
    assert REDACTED_CCCD in vi["booking_id"]["note"]


def test_trace_explorer_recovers_corrupted_langfuse_trace_id_in_summarize_and_run_detail(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("LOCAL_TRACE_DIR", str(tmp_path))
    cfg = AgentConfig(
        langfuse_enabled=True,
        langfuse_host="https://langfuse.example.com",
        langfuse_project_id="proj_123",
    )
    monkeypatch.setattr(trace_explorer, "_load_langfuse_config", lambda ws=None: cfg)

    workspace_id = "moc-mien-florist"

    # Case 1: All records for the run have corrupted langfuse_trace_id -> deterministic fallback + non-null URL
    corrupted_run_id = "run-corrupted-lf-01"
    expected_fallback_id = run_id_to_langfuse_trace_id(corrupted_run_id)
    corrupted_records = [
        {
            "run_id": corrupted_run_id,
            "workspace_id": workspace_id,
            "conversation_id": "conv-lf-corrupt-1",
            "node": "workflow",
            "timestamp": "2026-12-27T10:00:00+00:00",
            "status": "success",
            "langfuse_trace_id": "a1b2[TÀI KHOẢN]0123456789abcdef0",
            "input_message": "Kiểm tra đơn hàng",
            "final_response": "Dạ đơn đang giao ạ.",
        }
    ]
    summary = trace_explorer.summarize(corrupted_run_id, corrupted_records, workspace_id=workspace_id)
    assert summary["langfuse_trace_id"] == expected_fallback_id
    assert summary["langfuse_url"] == (f"https://langfuse.example.com/project/proj_123/traces/{expected_fallback_id}")

    save_run_trace(workspace_id, corrupted_records[0], base_dir=str(tmp_path))
    detail = trace_explorer.run_detail(workspace_id, corrupted_run_id)
    assert detail is not None
    assert detail["langfuse_trace_id"] == expected_fallback_id
    assert detail["langfuse_url"] == (f"https://langfuse.example.com/project/proj_123/traces/{expected_fallback_id}")

    # Case 2: First record has corrupted ID, second record has valid 32-hex ID -> scan continues and uses valid ID
    mixed_run_id = "run-mixed-lf-02"
    valid_trace_id = "f9704151234567890abcdef012345678"  # pragma: allowlist secret
    mixed_records = [
        {
            "run_id": mixed_run_id,
            "workspace_id": workspace_id,
            "conversation_id": "conv-lf-corrupt-2",
            "node": "callback",
            "timestamp": "2026-12-27T10:01:00+00:00",
            "status": "success",
            "langfuse_trace_id": "a1b2[SĐT]0123456789abcdef0123456",
        },
        {
            "run_id": mixed_run_id,
            "workspace_id": workspace_id,
            "conversation_id": "conv-lf-corrupt-2",
            "node": "workflow",
            "timestamp": "2026-12-27T10:01:01+00:00",
            "status": "success",
            "langfuse_trace_id": valid_trace_id,
            "input_message": "Xin chào",
            "final_response": "Chào bạn ạ.",
        },
    ]
    mixed_summary = trace_explorer.summarize(mixed_run_id, mixed_records, workspace_id=workspace_id)
    assert mixed_summary["langfuse_trace_id"] == valid_trace_id
    assert mixed_summary["langfuse_url"] == (f"https://langfuse.example.com/project/proj_123/traces/{valid_trace_id}")

    for rec in mixed_records:
        save_run_trace(workspace_id, rec, base_dir=str(tmp_path))
    mixed_detail = trace_explorer.run_detail(workspace_id, mixed_run_id)
    assert mixed_detail is not None
    assert mixed_detail["langfuse_trace_id"] == valid_trace_id
    assert mixed_detail["langfuse_url"] == (f"https://langfuse.example.com/project/proj_123/traces/{valid_trace_id}")
