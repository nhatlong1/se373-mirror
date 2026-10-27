from observability.pii_masker import mask_sensitive_data, mask_string


def test_mask_cccd():
    text = "Khách hàng có số CCCD là 079206001234 cần đổi hàng"
    result = mask_string(text)
    assert "079206001234" not in result
    assert "[REDACTED_CCCD]" in result


def test_mask_card_number():
    text = "Thanh toán bằng số thẻ 9704151234567890 cho đơn hoa tươi"
    result = mask_string(text)
    assert "9704151234567890" not in result
    assert "[REDACTED_CARD]" in result


def test_mask_otp():
    text = "Mã xác thực của quý khách là otp: 654321, vui lòng không chia sẻ"
    result = mask_string(text)
    assert "654321" not in result
    assert "[REDACTED_OTP]" in result


def test_mask_password():
    text = "Tài khoản hội viên gym có mật khẩu: secretPass123"
    result = mask_string(text)
    assert "secretPass123" not in result
    assert "[REDACTED_PASSWORD]" in result


def test_mask_api_keys():
    text = (
        "Cấu hình hệ thống dùng key sk-proj-12345678901234567890abcdef "
        "và Meta token EAAGm0PX4ZCpsBA1234567890 cùng Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9"
    )
    result = mask_string(text)
    assert "sk-proj-12345678901234567890abcdef" not in result
    assert "EAAGm0PX4ZCpsBA1234567890" not in result
    assert "[REDACTED_SECRET]" in result


def test_mask_recursive_dict():
    payload = {
        "workspace_id": "moc-mien-florist",
        "access_token": "EAAGsecretToken123456",
        "api_key": "sk-12345678901234567890",  # pragma: allowlist secret
        "customer": {
            "name": "Nguyễn Văn A",
            "cccd": "079206001234",
            "phone": "0901234567",
            "notes": "Mã xác thực otp 123456 và pass: mySecret88",
        },
        "order": {
            "order_id": "MM-8921",
            "item": "Bó hoa hồng ecuador pastel",
            "bank_account": "9704151234567890",
        },
    }

    sanitized = mask_sensitive_data(payload)

    # Sensitive keys directly redacted
    assert sanitized["access_token"] == "[REDACTED_SECRET]"
    assert sanitized["api_key"] == "[REDACTED_SECRET]"

    # Non-sensitive keys preserved
    assert sanitized["workspace_id"] == "moc-mien-florist"
    assert sanitized["customer"]["name"] == "Nguyễn Văn A"
    assert sanitized["order"]["order_id"] == "MM-8921"
    assert sanitized["order"]["item"] == "Bó hoa hồng ecuador pastel"

    # Nested PII values masked
    assert sanitized["customer"]["phone"] == "[REDACTED_PHONE]"
    assert sanitized["customer"]["cccd"] == "[REDACTED_CCCD]"
    assert "[REDACTED_OTP]" in sanitized["customer"]["notes"]
    assert "[REDACTED_PASSWORD]" in sanitized["customer"]["notes"]
    assert sanitized["order"]["bank_account"] == "[REDACTED_CARD]"


def test_mask_phone_number():
    text = "Số điện thoại của em là 0393826437 hoặc +84901234567 nhé"
    result = mask_string(text)
    assert "0393826437" not in result
    assert "+84901234567" not in result
    assert "[REDACTED_PHONE]" in result


def test_mask_list_and_tuple():
    raw_list = [
        "079206001234",
        "pass: 123456",
        {"secret": "superSecret"},  # pragma: allowlist secret
    ]
    cleaned = mask_sensitive_data(raw_list)
    assert cleaned[0] == "[REDACTED_CCCD]"
    assert "[REDACTED_PASSWORD]" in cleaned[1]
    assert cleaned[2]["secret"] == "[REDACTED_SECRET]"
