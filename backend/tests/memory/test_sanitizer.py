"""Unit tests verifying zero unmasked PII, credentials, or secrets enter checkpointer."""

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from memory.sanitizer import (
    sanitize_conversation_state,
    sanitize_message,
    sanitize_state_dict,
    sanitize_text,
    scan_for_unmasked_pii,
)
from memory.state import ConversationState


def test_sanitize_human_message_masks_cccd_and_card_and_phone():
    raw_text = "CCCD của tôi là 079201012345, thẻ 9704151234567890, số điện thoại 0901234567"
    msg = HumanMessage(content=raw_text)
    clean_msg = sanitize_message(msg)

    assert isinstance(clean_msg, HumanMessage)
    assert "079201012345" not in clean_msg.content
    assert "9704151234567890" not in clean_msg.content
    assert "0901234567" not in clean_msg.content
    assert "[REDACTED_CCCD]" in clean_msg.content
    assert "[REDACTED_CARD]" in clean_msg.content
    assert "[REDACTED_PHONE]" in clean_msg.content

    violations = scan_for_unmasked_pii(clean_msg.content)
    assert violations == []


def test_sanitize_formatted_cccd_with_spaces_and_dots():
    raw_text = "CCCD 079 099 001 234 và số khác 079.099.001.234"
    msg = HumanMessage(content=raw_text)
    clean_msg = sanitize_message(msg)
    assert "079 099 001 234" not in clean_msg.content
    assert "079.099.001.234" not in clean_msg.content
    assert clean_msg.content.count("[REDACTED_CCCD]") == 2
    violations = scan_for_unmasked_pii(clean_msg.content)
    assert violations == []


def test_sanitize_ai_message_tool_calls_arguments():
    msg = AIMessage(
        content="Đang gọi kiểm tra",
        tool_calls=[
            {
                "name": "get_order",
                "args": {
                    "order_code": "MM10131",
                    "phone": "0393826437",
                    "secret_token": "sk-proj-1234567890abcdefghijk",
                },
                "id": "call_1",
            }
        ],
    )
    clean_msg = sanitize_message(msg)

    assert isinstance(clean_msg, AIMessage)
    clean_args = clean_msg.tool_calls[0]["args"]
    assert clean_args["phone"] == "[REDACTED_PHONE]"
    assert clean_args["secret_token"] == "[REDACTED_SECRET]"
    assert "sk-proj-1234567890" not in str(clean_args)


def test_sanitize_tool_message_output():
    msg = ToolMessage(
        content='{"status": "ok", "card": "4111222233334444", "otp": "123456"}',
        tool_call_id="call_1",
    )
    clean_msg = sanitize_message(msg)

    assert isinstance(clean_msg, ToolMessage)
    assert "4111222233334444" not in clean_msg.content
    assert "123456" not in clean_msg.content
    assert "[REDACTED_CARD]" in clean_msg.content
    assert "[REDACTED_OTP]" in clean_msg.content


def test_sanitize_conversation_state_verified_info():
    state = ConversationState(
        workspace_id="moc-mien-florist",
        conversation_id="conv-001",
        primary_intent="order_status",
        verified_info={
            "order_code": "MM10131",
            "phone": "0393826437",
            "access_token": "EAAG1234567890abcdef",
        },
        next_step="Khách gửi password: mysecretpassword",
    )
    clean_state = sanitize_conversation_state(state)

    assert clean_state.verified_info["order_code"] == "MM10131"
    # Preserves verified phone so agent can recall and invoke tools in subsequent turns
    assert clean_state.verified_info["phone"] == "0393826437"
    assert clean_state.verified_info["access_token"] == "[REDACTED_SECRET]"
    assert "mysecretpassword" not in (clean_state.next_step or "")
    assert "[REDACTED_PASSWORD]" in (clean_state.next_step or "")

    violations = scan_for_unmasked_pii(clean_state.model_dump())
    assert violations == []


def test_sanitize_state_dict_channels():
    state_dict = {
        "messages": [
            HumanMessage(content="OTP của tôi là 654321"),
            AIMessage(content="Bearer secrettoken1234567890"),
        ],
        "verified_info": {"phone": "0987654321"},
        "summary": "CCCD 123456789012 đã xác nhận",
    }
    clean_dict = sanitize_state_dict(state_dict)

    assert "[REDACTED_OTP]" in clean_dict["messages"][0].content
    assert "654321" not in clean_dict["messages"][0].content
    assert "[REDACTED_SECRET]" in clean_dict["messages"][1].content
    assert clean_dict["verified_info"]["phone"] == "0987654321"
    assert "[REDACTED_CCCD]" in clean_dict["summary"]


def test_sanitize_text_masks_cccd_and_card_when_redacted_placeholder_present():
    """Presence of [REDACTED_PHONE] must not disable CCCD or card masking, and business codes must stay intact."""
    raw = "Đơn MM10131 và MM-2026-0099, sđt [REDACTED_PHONE], CCCD 079099001234, thẻ 4111111111111111"
    first_pass = sanitize_text(raw)
    assert "079099001234" not in first_pass
    assert "4111111111111111" not in first_pass
    assert "[REDACTED_CCCD]" in first_pass
    assert "[REDACTED_CARD]" in first_pass
    assert "[REDACTED_PHONE]" in first_pass
    assert "MM10131" in first_pass
    assert "MM-2026-0099" in first_pass
    assert scan_for_unmasked_pii(first_pass) == []

    # Repeated passes must be idempotent and must not corrupt business codes or placeholders
    second_pass = sanitize_text(first_pass)
    assert second_pass == first_pass
