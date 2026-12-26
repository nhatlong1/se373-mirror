"""Unit tests verifying PII masking patterns with >= 10 distinct samples per pattern (DoD §3.7.a)."""

from __future__ import annotations

from pathlib import Path

from security.constants import (
    REDACTED_ADDRESS,
    REDACTED_CARD,
    REDACTED_CCCD,
    REDACTED_EMAIL,
    REDACTED_OTP,
    REDACTED_PASSWORD,
    REDACTED_PHONE,
    REDACTED_SECRET,
)
from security.pii_mask import (
    mask_sensitive_payload,
    mask_text_comprehensive,
    scan_for_unmasked_sensitive_data,
)

# 1. CCCD Samples (>= 10 samples)
CCCD_SAMPLES = [
    ("Số CCCD của tôi là 079201012345 ạ", "079201012345"),
    ("CCCD: 001099123456 cấp tại Hà Nội", "001099123456"),
    ("Em gửi cccd 038095000123", "038095000123"),
    ("Số CCCD 001099123456", "001099123456"),
    ("Mã định danh 082200112233", "082200112233"),
    ("Số căn cước: 092095111222", "092095111222"),
    ("077203004567 là số căn cước của mình", "077203004567"),
    ("Tra thông tin qua CCCD 031092003344", "031092003344"),
    ("Số thẻ CCCD gắn chip 040088001199", "040088001199"),
    ("Cập nhật lại CCCD 024098765432 giúp em", "024098765432"),
    ("CCCD 068202008877 số này đăng ký phòng gym", "068202008877"),
]


def test_mask_cccd_pattern_at_least_10_samples():
    assert len(CCCD_SAMPLES) >= 10
    for raw, secret in CCCD_SAMPLES:
        masked = mask_text_comprehensive(raw)
        assert secret not in masked, f"CCCD {secret} leaked in: {masked}"
        assert REDACTED_CCCD in masked


# 2. Bank Card & Account Numbers (>= 10 samples)
CARD_SAMPLES = [
    ("Số thẻ visa của mình: 9704151234567890", "9704151234567890"),
    ("Chuyển tiền vào số tài khoản 19036789123456 nhé", "19036789123456"),
    ("STK: 0071001234567 Vietcombank", "0071001234567"),
    ("Thẻ 4000 1234 5678 9010 trừ tiền chưa?", "4000 1234 5678 9010"),
    ("MasterCard 5123-4567-8901-2345", "5123-4567-8901-2345"),
    ("Hoàn tiền vào tk 102873645192837", "102873645192837"),
    ("Tài khoản nhận: 0451000123456", "0451000123456"),
    ("Số thẻ ATM 9704 2200 1234 5678", "9704 2200 1234 5678"),
    ("Tài khoản techcombank 19028889991112", "19028889991112"),
    ("Nhờ shop chuyển vào 0123456789012345 ACB", "0123456789012345"),
    ("Số thẻ: 9704360012345678", "9704360012345678"),
]


def test_mask_card_pattern_at_least_10_samples():
    assert len(CARD_SAMPLES) >= 10
    for raw, secret in CARD_SAMPLES:
        masked = mask_text_comprehensive(raw)
        digits_only = "".join(ch for ch in secret if ch.isdigit())
        assert digits_only not in masked.replace(" ", "").replace("-", ""), f"Card {secret} leaked in: {masked}"
        assert REDACTED_CARD in masked


# 3. OTP Codes (>= 10 samples)
OTP_SAMPLES = [
    ("Mã OTP của tôi là 123456", "123456"),
    ("otp: 987654 gửi lúc 10h", "987654"),
    ("Mã xác thực là: 4567", "4567"),
    ("Mã OTP là 789012", "789012"),
    ("Mã xác thực của tôi là 654321", "654321"),
    ("Mã otp: 112233", "112233"),
    ("verification code: 998877", "998877"),
    ("nhập OTP: 3344", "3344"),
    ("ma xac thuc: 556677", "556677"),
    ("mã OTP của bạn là 889900", "889900"),
    ("OTP là 246810", "246810"),
]


def test_mask_otp_pattern_at_least_10_samples():
    assert len(OTP_SAMPLES) >= 10
    for raw, secret in OTP_SAMPLES:
        masked = mask_text_comprehensive(raw)
        assert secret not in masked, f"OTP {secret} leaked in: {masked}"
        assert REDACTED_OTP in masked


# 4. Passwords (>= 10 samples)
PASSWORD_SAMPLES = [
    ("mật khẩu: Admin@123456", "Admin@123456"),
    ("password: SuperSecretPass999", "SuperSecretPass999"),
    ("mat khau của tôi là: abcxyz789", "abcxyz789"),
    ("pass: P@ssw0rd2026", "P@ssw0rd2026"),
    ("mật khẩu là: Welcome#2026", "Welcome#2026"),
    ("password là: MyStrongPassword!", "MyStrongPassword!"),
    ("pass=secret12345", "secret12345"),
    ("mat khau: Abcde@123", "Abcde@123"),
    ("Mật khẩu: qwertY#123", "qwertY#123"),
    ("password: HelloSecureWorld456", "HelloSecureWorld456"),
    ("mật khẩu của tôi là P@ssword#999", "P@ssword#999"),
]


def test_mask_password_pattern_at_least_10_samples():
    assert len(PASSWORD_SAMPLES) >= 10
    for raw, secret in PASSWORD_SAMPLES:
        masked = mask_text_comprehensive(raw)
        assert secret not in masked, f"Password {secret} leaked in: {masked}"
        assert REDACTED_PASSWORD in masked


# 5. Detailed Address Redaction (>= 10 samples)
ADDRESS_SAMPLES = [
    ("Giao tại số 144/9 đường Trần Quang Diệu", "144/9 đường Trần Quang Diệu"),
    ("Địa chỉ: 12/34/5 đường Nguyễn Huệ, Quận 1", "12/34/5"),
    ("Giao đến số 45A phố Lý Thường Kiệt", "số 45A phố Lý Thường Kiệt"),
    ("Nhà ở ngõ 123 ngách 4 số 5 Hoàng Hoa Thám", "ngõ 123"),
    ("Giao hàng tại 78/12 đường Cách Mạng Tháng 8", "78/12"),
    ("Địa chỉ nhận: hẻm 205/18 Huỳnh Tấn Phát", "hẻm 205/18"),
    ("Ship qua số 89 đường Hai Bà Trưng, Phường 6", "số 89 đường Hai Bà Trưng"),
    ("Gửi về số 12 đường Giải Phóng, Hà Nội", "số 12 đường Giải Phóng"),
    ("Địa chỉ: số 15/2A hẻm Cây Sung, Quận 8", "15/2A"),
    ("Tại số 99B phố Tràng Tiền", "số 99B phố Tràng Tiền"),
    ("Nhà mình ở ngõ 45 phố Chùa Bộc", "ngõ 45 phố Chùa Bộc"),
]


def test_mask_address_pattern_at_least_10_samples():
    assert len(ADDRESS_SAMPLES) >= 10
    for raw, _secret_sub in ADDRESS_SAMPLES:
        masked = mask_text_comprehensive(raw)
        assert REDACTED_ADDRESS in masked, f"Address was not masked in: {raw} -> {masked}"


# 6. Secret Tokens & API Keys (>= 10 samples)
SECRET_SAMPLES = [
    ("Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.token12345", "token12345"),
    ("Token: sk-proj-1234567890abcdefghijk12345", "sk-proj-1234567890abcdefghijk12345"),
    (
        "GitHub token: ghp_1234567890abcdefghij1234567890",
        "ghp_1234567890abcdefghij1234567890",
    ),
    ("FB Page Token: EAAGm0PX4ZCpsABCD1234567890", "EAAGm0PX4ZCpsABCD1234567890"),
    (
        "LangSmith key: lsv2_pt_1234567890abcdefghij_12345",
        "lsv2_pt_1234567890abcdefghij_12345",
    ),
    ("Bearer supersecrettokenstring12345678", "supersecrettokenstring12345678"),
    ("sk-test-abcdef1234567890xyz", "sk-test-abcdef1234567890xyz"),
    ("ghp_ABCDEFGHIJKLMN1234567890", "ghp_ABCDEFGHIJKLMN1234567890"),
    ("EAAG999888777666555444333", "EAAG999888777666555444333"),
    ("Authorization: Bearer secretkeyexample9999", "secretkeyexample9999"),
    ("sk-admin-key123456789012345", "sk-admin-key123456789012345"),
]


def test_mask_secret_pattern_at_least_10_samples():
    assert len(SECRET_SAMPLES) >= 10
    for raw, secret in SECRET_SAMPLES:
        masked = mask_text_comprehensive(raw)
        assert secret not in masked, f"Secret {secret} leaked in: {masked}"
        assert REDACTED_SECRET in masked


# 7. Phone Numbers (>= 10 samples)
PHONE_SAMPLES = [
    ("SĐT của em là 0918273645", "0918273645"),
    ("Gọi cho mình số 0901234567 nhé", "0901234567"),
    ("Số điện thoại +84912345678", "+84912345678"),
    ("Liên hệ: 0987654321", "0987654321"),
    ("Số 0938475610 đã nhận hoa", "0938475610"),
    ("Sđt nhận hàng: 0945678901", "0945678901"),
    ("Khách hàng 0868123456", "0868123456"),
    ("SĐT: 0777888999", "0777888999"),
    ("Hotline cá nhân: 0393826437", "0393826437"),
    ("Gặp anh Tuấn số 0912111222", "0912111222"),
    ("0888999000 số zalo", "0888999000"),
]


def test_mask_phone_pattern_at_least_10_samples():
    assert len(PHONE_SAMPLES) >= 10
    for raw, phone in PHONE_SAMPLES:
        masked = mask_text_comprehensive(raw)
        assert phone not in masked, f"Phone {phone} leaked in: {masked}"
        assert REDACTED_PHONE in masked


# 8. Email Addresses (>= 10 samples)
EMAIL_SAMPLES = [
    ("Email: user@example.com", "user@example.com"),
    ("Gửi qua mail khachhang123@gmail.com", "khachhang123@gmail.com"),
    ("Liên hệ admin@bizcare.vn nhé", "admin@bizcare.vn"),
    ("Thư điện tử: support@domain.org", "support@domain.org"),
    ("Gửi hóa đơn vào ketoan@congty.com.vn", "ketoan@congty.com.vn"),
    ("Mail: thuan.tran@uit.edu.vn", "thuan.tran@uit.edu.vn"),
    ("Contact test.user+filter@gmail.com", "test.user+filter@gmail.com"),
    ("Email cá nhân: nguyenvana@yahoo.com", "nguyenvana@yahoo.com"),
    ("Hòm thư: info@flower-shop.vn", "info@flower-shop.vn"),
    ("Gửi file đến dev@techcorp.io", "dev@techcorp.io"),
    ("customer.care@ironviet.vn", "customer.care@ironviet.vn"),
]


def test_mask_email_pattern_at_least_10_samples():
    assert len(EMAIL_SAMPLES) >= 10
    for raw, email in EMAIL_SAMPLES:
        masked = mask_text_comprehensive(raw)
        assert email not in masked, f"Email {email} leaked in: {masked}"
        assert REDACTED_EMAIL in masked


def test_scan_for_unmasked_sensitive_data_detects_all_patterns():
    payload = {
        "user_cccd": "079201012345",
        "nested": {
            "card": "9704151234567890",
            "password": "SuperSecretPassword123",
            "otp": "mã OTP: 889911",
            "api_key": "sk-proj-supersecretkey12345678",
        },
    }
    violations = scan_for_unmasked_sensitive_data(payload)
    assert len(violations) >= 5


def test_allowlisted_nested_containers_are_recursively_masked(tmp_path):
    import json

    from observability.storage import export_workspace_traces_jsonl, save_run_trace

    sample_trace = {
        "run_id": "verify-nested-allowlist-001",
        "workspace_id": "test-workspace",
        "tool_output": {
            "order_code": "ORD-0001",
            "customer_name": "Nguyễn Văn A",
            "doc_id": "12-chinh-sach-doi-tra.md",
            "customer": {
                "phone": "0905111222",
                "cccd": "012345678901",
                "email": "test.user@example.invalid",
                "api_key": "sk-test-000000000000000000000000",  # pragma: allowlist secret
            },
            "action": {"password": "inert-test-password-123"},  # pragma: allowlist secret
            "tool": [
                {
                    "phone": "0912345678",
                    "cccd": "079201012345",
                    "email": "nested.tool@example.invalid",
                    "api_key": "sk-proj-1234567890abcdefghijk",  # pragma: allowlist secret
                    "password": "ToolPassword@2026",  # pragma: allowlist secret
                }
            ],
        },
    }

    trace_file = Path(save_run_trace("test-workspace", sample_trace, base_dir=str(tmp_path)))
    assert trace_file.is_file()
    exported = export_workspace_traces_jsonl("test-workspace", "test-workspace", base_dir=str(tmp_path))
    persisted = json.loads(exported.splitlines()[-1])

    assert scan_for_unmasked_sensitive_data(persisted) == []

    tool_output = persisted["tool_output"]
    assert tool_output["order_code"] == "ORD-0001"
    assert tool_output["customer_name"] == "Nguyễn Văn A"
    assert tool_output["doc_id"] == "12-chinh-sach-doi-tra.md"

    assert tool_output["customer"]["phone"] == REDACTED_PHONE
    assert tool_output["customer"]["cccd"] == REDACTED_CCCD
    assert tool_output["customer"]["email"] == REDACTED_EMAIL
    assert tool_output["customer"]["api_key"] == REDACTED_SECRET
    assert tool_output["action"]["password"] == REDACTED_PASSWORD

    tool_item = tool_output["tool"][0]
    assert tool_item["phone"] == REDACTED_PHONE
    assert tool_item["cccd"] == REDACTED_CCCD
    assert tool_item["email"] == REDACTED_EMAIL
    assert tool_item["api_key"] == REDACTED_SECRET
    assert tool_item["password"] == REDACTED_PASSWORD


def test_allowlisted_scalar_strings_scrub_secrets_without_remote_nlp(monkeypatch):
    from utils import pii_mask as pm

    pm.clear_pii_caches()
    remote_calls: list[str] = []

    class TrackingClient:
        def predict(self, text: str):
            remote_calls.append(text)
            return [], 0.0

    monkeypatch.setattr(pm, "_client", TrackingClient())
    try:
        payload = {
            "workspace_id": "moc-mien-florist",
            "order_code": "ORD-0001",
            "customer_name": "Nguyễn Thị Mai",
            "doc_id": "05-bang-gia-hoa.md",
            "branch_id": "CN02",
            "price": 250000,
            "used": True,
            "score": None,
            "source": "token sk-proj-1234567890abcdefghijk",  # pragma: allowlist secret
            "intent": "email leak test.user@example.invalid",
            "customer": "CCCD 079201012345",
        }
        masked = mask_sensitive_payload(payload)

        # None of the allowlisted scalar strings should invoke the remote NLP PII-Tracer
        assert remote_calls == []

        # Normal business metadata and non-string scalars remain intact
        assert masked["order_code"] == "ORD-0001"
        assert masked["customer_name"] == "Nguyễn Thị Mai"
        assert masked["doc_id"] == "05-bang-gia-hoa.md"
        assert masked["branch_id"] == "CN02"
        assert masked["price"] == 250000
        assert masked["used"] is True
        assert masked["score"] is None

        # Deterministic credentials/secrets in allowlisted scalar strings are scrubbed
        assert "sk-proj-1234567890abcdefghijk" not in masked["source"]  # pragma: allowlist secret
        assert REDACTED_SECRET in masked["source"]
        assert "test.user@example.invalid" not in masked["intent"]
        assert REDACTED_EMAIL in masked["intent"]
        assert "079201012345" not in masked["customer"]
        assert REDACTED_CCCD in masked["customer"]
        assert scan_for_unmasked_sensitive_data(masked) == []
    finally:
        pm.clear_pii_caches()


def test_verified_info_customer_container_recurses_and_scalar_preserved():
    payload = {
        "workspace_id": "test-workspace",
        "verified_info": {
            "customer_name": "Trần Minh Quân",
            "order_code": "MM10131",
            "customer": {
                "name": "Trần Minh Quân",
                "phone": "0905111222",
                "cccd": "012345678901",
                "email": "quan@example.invalid",
                "api_key": "sk-test-000000000000000000000000",  # pragma: allowlist secret
            },
        },
    }
    masked = mask_sensitive_payload(payload)

    assert scan_for_unmasked_sensitive_data(masked) == []
    vi = masked["verified_info"]
    assert vi["customer_name"] == "Trần Minh Quân"
    assert vi["order_code"] == "MM10131"
    assert vi["customer"]["phone"] == REDACTED_PHONE
    assert vi["customer"]["cccd"] == REDACTED_CCCD
    assert vi["customer"]["email"] == REDACTED_EMAIL
    assert vi["customer"]["api_key"] == REDACTED_SECRET


def test_allowlisted_list_with_base_messages_preserves_message_masking():
    from langchain_core.messages import HumanMessage

    payload = {
        "workspace_id": "test-workspace",
        "action": [
            HumanMessage(content="SĐT của tôi là 0905111222 và CCCD 012345678901"),
        ],
    }
    masked = mask_sensitive_payload(payload)

    assert len(masked["action"]) == 1
    msg = masked["action"][0]
    assert isinstance(msg, HumanMessage)
    assert "0905111222" not in msg.content
    assert "012345678901" not in msg.content
    assert REDACTED_PHONE in msg.content
    assert REDACTED_CCCD in msg.content


def test_multispace_vietnamese_password_and_otp_mask_identically():
    from security.pii_mask import _apply_special_patterns
    from utils import pii_mask as pm

    samples = [
        ("mật   khẩu: SecretPass123", "SecretPass123"),
        ("mat   khau   là   MySecret999", "MySecret999"),
        ("mật  khẩu của quý  khách là Pass@2026", "Pass@2026"),
        ("mã  xác  thực của quý  khách là 654321", "654321"),
    ]
    for raw, secret in samples:
        sec_masked = _apply_special_patterns(raw)
        util_masked = pm._regex_mask(raw)
        assert sec_masked == util_masked
        assert secret not in sec_masked
        assert REDACTED_PASSWORD in sec_masked

        spans = list(pm._iter_explicit_secret_spans(raw))
        extracted = [raw[start:end] for start, end in spans]
        assert secret in extracted


def test_shared_password_stopword_guard_consistent_across_modules():
    from security.pii_mask import _apply_special_patterns
    from utils import pii_mask as pm

    # Without explicit separator, Vietnamese stopwords after "mật khẩu" are not masked
    benign = "Vui lòng không chia sẻ mật  khẩu trong đoạn chat nhé."
    assert _apply_special_patterns(benign) == benign
    assert pm._regex_mask(benign) == benign
    assert list(pm._iter_explicit_secret_spans(benign)) == []

    # With explicit separator (:, =, là), even a stopword value is masked consistently
    for raw in ("mật  khẩu: trong", "mật  khẩu = trong", "mật  khẩu là trong"):
        sec_masked = _apply_special_patterns(raw)
        util_masked = pm._regex_mask(raw)
        assert sec_masked == util_masked
        assert REDACTED_PASSWORD in sec_masked


def test_cccd_and_card_helper_respects_business_code_flag():
    from security import pii_mask as sec_pm
    from utils import pii_mask as util_pm

    # Business code containing 12 digits: preserved in _regex_mask, masked in _mask_secrets_only
    text = "Mã đơn MM-079201012345 và CCCD 079201012345"
    util_masked = util_pm._regex_mask(text)
    sec_masked = sec_pm._mask_secrets_only(text)

    assert "MM-079201012345" in util_masked
    assert util_masked.endswith(REDACTED_CCCD)
    assert "079201012345" not in sec_masked
    assert sec_masked.count(REDACTED_CCCD) == 2


def test_security_pii_mask_has_no_duplicate_secret_regex_definitions():
    from security import pii_mask as sec_pm

    for removed_attr in (
        "_CCCD_HARD_RE",
        "_CARD_HARD_RE",
        "_PASSWORD_PATTERN",
        "_SPECIAL_PATTERNS",
    ):
        assert not hasattr(sec_pm, removed_attr)


def test_mask_sensitive_payload_masks_compacted_summary_system_message_but_skips_developer_prompt(monkeypatch):
    from langchain_core.messages import SystemMessage

    from memory.compaction import COMPACTED_SUMMARY_METADATA_KEY
    from utils import pii_mask as pm

    pm.clear_pii_caches()
    remote_calls: list[str] = []

    class TrackingClient:
        def detect(self, text: str):
            remote_calls.append(text)
            return []

    monkeypatch.setattr(pm, "_client", TrackingClient())
    try:
        dev_prompt = SystemMessage(
            content="You are a helpful assistant. Never repeat OTP 123456 or CCCD 079099001234.",
        )
        masked_dev = mask_sensitive_payload(dev_prompt)
        assert masked_dev is dev_prompt
        assert remote_calls == []

        summary_msg = SystemMessage(
            content=(
                "[BẢN TÓM TẮT NGỮ CẢNH HỘI THOẠI TRƯỚC ĐÓ]:\n"
                "Khách cung cấp CCCD 079099001234 và thẻ 4111111111111111 cho đơn MM-2026-0099."
            ),
            additional_kwargs={COMPACTED_SUMMARY_METADATA_KEY: True},
        )
        masked_summary = mask_sensitive_payload(summary_msg)
        assert isinstance(masked_summary, SystemMessage)
        assert masked_summary.additional_kwargs.get(COMPACTED_SUMMARY_METADATA_KEY) is True
        assert "079099001234" not in str(masked_summary.content)
        assert "4111111111111111" not in str(masked_summary.content)
        assert REDACTED_CCCD in str(masked_summary.content)
        assert REDACTED_CARD in str(masked_summary.content)
        assert "MM-2026-0099" in str(masked_summary.content)
        assert scan_for_unmasked_sensitive_data(str(masked_summary.content)) == []
    finally:
        pm.clear_pii_caches()


def test_mask_dict_value_by_key_and_local_vs_comprehensive_parity(monkeypatch):
    from security.hook import mask_for_log
    from security.pii_mask import _mask_dict_value_by_key, mask_payload_local
    from utils import pii_mask as pm

    pm.clear_pii_caches()
    remote_calls: list[str] = []

    class TrackingClient:
        def predict(self, text: str):
            remote_calls.append(text)
            return [], 0.0

    monkeypatch.setattr(pm, "_client", TrackingClient())
    try:
        # Cover every branch of _mask_dict_value_by_key and verify parity between
        # mask_payload_local and mask_sensitive_payload.
        branch_cases: list[tuple[str, object, str | None, object]] = [
            # 1. CCCD keys
            ("cccd", "079201012345", REDACTED_CCCD, REDACTED_CCCD),
            ("so_cccd", "079201012345", REDACTED_CCCD, REDACTED_CCCD),
            ("citizen_id", "079201012345", REDACTED_CCCD, REDACTED_CCCD),
            # 2. Card / bank account keys
            ("card", "9704151234567890", REDACTED_CARD, REDACTED_CARD),
            ("card_number", "9704151234567890", REDACTED_CARD, REDACTED_CARD),
            ("so_the", "9704151234567890", REDACTED_CARD, REDACTED_CARD),
            ("bank_account", "19036789123456", REDACTED_CARD, REDACTED_CARD),
            ("so_tai_khoan", "19036789123456", REDACTED_CARD, REDACTED_CARD),
            # 3. OTP keys
            ("otp", "123456", REDACTED_OTP, REDACTED_OTP),
            ("user_otp_code", "654321", REDACTED_OTP, REDACTED_OTP),
            ("ma_otp", "987654", REDACTED_OTP, REDACTED_OTP),
            ("verification_code", "456789", REDACTED_OTP, REDACTED_OTP),
            # 4. Password keys
            ("password", "inert-pass-1", REDACTED_PASSWORD, REDACTED_PASSWORD),  # pragma: allowlist secret
            ("db_password", "inert-pass-2", REDACTED_PASSWORD, REDACTED_PASSWORD),  # pragma: allowlist secret
            ("pass", "inert-pass-3", REDACTED_PASSWORD, REDACTED_PASSWORD),  # pragma: allowlist secret
            ("mat_khau", "inert-pass-4", REDACTED_PASSWORD, REDACTED_PASSWORD),  # pragma: allowlist secret
            # 5. SENSITIVE_DICT_KEYS, secret substrings, and "key" prefix/substring rules
            ("auth_token", "tok-123", REDACTED_SECRET, REDACTED_SECRET),
            ("authorization", "Bearer tok-123", REDACTED_SECRET, REDACTED_SECRET),
            ("health_info", "allergy", REDACTED_SECRET, REDACTED_SECRET),
            ("custom_access_token", "tok-456", REDACTED_SECRET, REDACTED_SECRET),
            ("service_api_key", "val-1", REDACTED_SECRET, REDACTED_SECRET),
            ("oauth_client_secret", "val-2", REDACTED_SECRET, REDACTED_SECRET),
            ("fb_app_secret", "val-3", REDACTED_SECRET, REDACTED_SECRET),
            ("rsa_private_key", "val-4", REDACTED_SECRET, REDACTED_SECRET),
            ("jwt_secret", "val-5", REDACTED_SECRET, REDACTED_SECRET),
            ("key", "sk-short", REDACTED_SECRET, REDACTED_SECRET),
            ("key", "pk-lf-short", REDACTED_SECRET, REDACTED_SECRET),
            ("key", "my-Secret-val", REDACTED_SECRET, REDACTED_SECRET),
            ("key", "plain-key-value", None, "plain-key-value"),
            ("key", 42, None, 42),
            # 6. Phone keys vs phone_masked exclusion
            ("phone", "0901234567", REDACTED_PHONE, REDACTED_PHONE),
            ("phone_number", "0901234567", REDACTED_PHONE, REDACTED_PHONE),
            ("sdt", "0901234567", REDACTED_PHONE, REDACTED_PHONE),
            ("so_dien_thoai", "0901234567", REDACTED_PHONE, REDACTED_PHONE),
            ("customer_phone", "0901234567", REDACTED_PHONE, REDACTED_PHONE),
            ("phone_masked", "090***4567", None, "090***4567"),
            # 7. Email keys
            ("email", "user@example.invalid", REDACTED_EMAIL, REDACTED_EMAIL),
            ("mail", "user@example.invalid", REDACTED_EMAIL, REDACTED_EMAIL),
            # 8. Non-sensitive key returns None and preserves benign value
            ("note", "benign-value", None, "benign-value"),
        ]

        for key, raw_value, expected_helper, expected_payload_value in branch_cases:
            assert _mask_dict_value_by_key(key.lower().strip(), raw_value) == expected_helper

            calls_before = len(remote_calls)
            local_masked = mask_payload_local({key: raw_value})
            assert len(remote_calls) == calls_before, (
                f"mask_payload_local must never invoke remote PII-Tracer (key={key})"
            )
            comprehensive_masked = mask_sensitive_payload({key: raw_value})

            assert local_masked == {key: expected_payload_value}
            assert comprehensive_masked == {key: expected_payload_value}
            assert local_masked == comprehensive_masked

        # Verify PiiSecurityHook log target routes through mask_payload_local and redacts pk-lf-
        calls_before = len(remote_calls)
        assert mask_payload_local({"key": "pk-lf-short"}) == {"key": REDACTED_SECRET}
        assert mask_for_log({"key": "pk-lf-short"}) == {"key": REDACTED_SECRET}
        assert len(remote_calls) == calls_before
    finally:
        pm.clear_pii_caches()


def test_scan_for_unmasked_sensitive_data_ignores_uuids_and_sha256_digests():
    """UUID4 task IDs and SHA-256 hex digests with digit runs must not trigger CCCD/CARD false positives."""
    uuid_with_card_run = "b747bf61-568e-4a65-9870-4346179cfe8d"
    uuid_with_cccd_run = "a1b2c3d4-e5f6-4a7b-8c9d-797292798812"
    sha256_with_digit_run = (
        "3fdba35f04dc8c462986c992bcf875546257113072a909c162f7e470e581e278"  # pragma: allowlist secret
    )

    assert scan_for_unmasked_sensitive_data(uuid_with_card_run) == []
    assert scan_for_unmasked_sensitive_data(uuid_with_cccd_run) == []
    assert scan_for_unmasked_sensitive_data(sha256_with_digit_run) == []
    assert (
        scan_for_unmasked_sensitive_data(
            [
                (uuid_with_card_run, "channel", {"digest": sha256_with_digit_run}),
                (uuid_with_cccd_run, "channel", {"id": f"lc_run--{uuid_with_cccd_run}"}),
            ]
        )
        == []
    )

    # Real CCCD and CARD values appearing alongside UUIDs or digests must still be flagged
    mixed_cccd = scan_for_unmasked_sensitive_data(f"task={uuid_with_cccd_run} cccd=079201012345")
    assert len(mixed_cccd) == 1
    assert "CCCD" in mixed_cccd[0]

    mixed_card = scan_for_unmasked_sensitive_data(f"digest={sha256_with_digit_run} card=9704151234567890")
    assert len(mixed_card) == 1
    assert "CARD" in mixed_card[0]
