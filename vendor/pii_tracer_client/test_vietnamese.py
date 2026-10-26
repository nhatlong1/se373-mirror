from __future__ import annotations

import argparse
from dataclasses import dataclass, field

from .client import PiiTracerClient
from .decoder import PredictedSpan
from .postprocess import partial_redact_span


@dataclass(frozen=True)
class ExpectedSpan:
    """Expected PII entity in a test case."""

    text: str
    category: str  # "person" | "cccd" | "phone" | "address" | "email" | "account"
    accepted_labels: tuple[str, ...]


@dataclass(frozen=True)
class VietnameseTestCase:
    """Single Vietnamese or English-Vietnamese PII test case."""

    id: str
    language_mode: str  # "vi_only" | "en_vi"
    difficulty: str  # "easy" | "medium" | "hard"
    address_format: str  # "with_district" | "without_district" | "transitional"
    text: str
    expected_spans: tuple[ExpectedSpan, ...]
    non_pii_spans: tuple[str, ...] = field(default_factory=tuple)
    notes: str = ""


PERSON_LABELS = ("private_person",)
CCCD_LABELS = ("cccd", "other_pii", "account_number", "secret")
PHONE_LABELS = ("private_phone",)
ADDRESS_LABELS = ("private_address",)
EMAIL_LABELS = ("private_email",)
ACCOUNT_LABELS = ("account_number", "other_pii")


# ---------------------------------------------------------------------------
# Part 1: 30 Vietnamese-only Test Cases (VI-01 to VI-30)
#   - VI-01 .. VI-10: Easy
#   - VI-11 .. VI-20: Medium
#   - VI-21 .. VI-30: Hard
# ---------------------------------------------------------------------------

VI_ONLY_TEST_CASES: tuple[VietnameseTestCase, ...] = (
    # --- EASY (VI-01 to VI-10) ---
    VietnameseTestCase(
        id="VI-01",
        language_mode="vi_only",
        difficulty="easy",
        address_format="with_district",
        text=(
            "Khách hàng Alice Nguyen (CCCD: 079195001234, SĐT: +84 909 123 456) "
            "đã thanh toán hóa đơn 15.000.000đ tại địa chỉ Số 120 Nguyễn Huệ, "
            "Phường Bến Nghé, Quận 1, TP. Hồ Chí Minh."
        ),
        expected_spans=(
            ExpectedSpan("Alice Nguyen", "person", PERSON_LABELS),
            ExpectedSpan("079195001234", "cccd", CCCD_LABELS),
            ExpectedSpan("+84 909 123 456", "phone", PHONE_LABELS),
            ExpectedSpan(
                "Số 120 Nguyễn Huệ, Phường Bến Nghé, Quận 1, TP. Hồ Chí Minh",
                "address",
                ADDRESS_LABELS,
            ),
        ),
        non_pii_spans=("15.000.000đ",),
        notes="Clear labels, standard 4-tier HCMC address with district.",
    ),
    VietnameseTestCase(
        id="VI-02",
        language_mode="vi_only",
        difficulty="easy",
        address_format="without_district",
        text=(
            "Hồ sơ đăng ký của anh Kevin Trần, số căn cước 001092004567, "
            "điện thoại +84 912 345 678, cư trú tại Số 18 Hoàng Diệu, "
            "Phường Ba Đình, Thành phố Hà Nội với mức phí 2.500.000 VND."
        ),
        expected_spans=(
            ExpectedSpan("Kevin Trần", "person", PERSON_LABELS),
            ExpectedSpan("001092004567", "cccd", CCCD_LABELS),
            ExpectedSpan("+84 912 345 678", "phone", PHONE_LABELS),
            ExpectedSpan(
                "Số 18 Hoàng Diệu, Phường Ba Đình, Thành phố Hà Nội",
                "address",
                ADDRESS_LABELS,
            ),
        ),
        non_pii_spans=("2.500.000 VND",),
        notes="New law 3-tier Hanoi address (no Quận Ba Đình), standard VND suffix.",
    ),
    VietnameseTestCase(
        id="VI-03",
        language_mode="vi_only",
        difficulty="easy",
        address_format="with_district",
        text=(
            "Chị Sophia Phạm (số CCCD 048198007890) xác nhận đặt cọc 50.000.000đ "
            "qua số điện thoại +84 987 654 321 cho căn hộ tại 254 Bạch Đằng, "
            "Phường Phước Ninh, Quận Hải Châu, TP. Đà Nẵng."
        ),
        expected_spans=(
            ExpectedSpan("Sophia Phạm", "person", PERSON_LABELS),
            ExpectedSpan("048198007890", "cccd", CCCD_LABELS),
            ExpectedSpan("+84 987 654 321", "phone", PHONE_LABELS),
            ExpectedSpan(
                "254 Bạch Đằng, Phường Phước Ninh, Quận Hải Châu, TP. Đà Nẵng",
                "address",
                ADDRESS_LABELS,
            ),
        ),
        non_pii_spans=("50.000.000đ",),
        notes="Da Nang 4-tier address with district.",
    ),
    VietnameseTestCase(
        id="VI-04",
        language_mode="vi_only",
        difficulty="easy",
        address_format="without_district",
        text=(
            "Người nhận hàng: David Lê, SĐT: +84 938 112 233, CCCD: 079201003456. "
            "Giao đến địa chỉ 88 Lê Lợi, Phường Sài Gòn, Thành phố Hồ Chí Minh. "
            "Thu hộ COD: 1.250.000đ."
        ),
        expected_spans=(
            ExpectedSpan("David Lê", "person", PERSON_LABELS),
            ExpectedSpan("+84 938 112 233", "phone", PHONE_LABELS),
            ExpectedSpan("079201003456", "cccd", CCCD_LABELS),
            ExpectedSpan(
                "88 Lê Lợi, Phường Sài Gòn, Thành phố Hồ Chí Minh",
                "address",
                ADDRESS_LABELS,
            ),
        ),
        non_pii_spans=("1.250.000đ",),
        notes="New merged ward Phường Sài Gòn directly under TP.HCM without district.",
    ),
    VietnameseTestCase(
        id="VI-05",
        language_mode="vi_only",
        difficulty="easy",
        address_format="with_district",
        text=(
            "Biên lai thu tiền học phí 12.800.000 VND của học viên Emily Đặng, "
            "CCCD số 031300009876, liên hệ +84 977 889 900, địa chỉ Số 45 Lạch Tray, "
            "Phường Lạch Tray, Quận Ngô Quyền, TP. Hải Phòng."
        ),
        expected_spans=(
            ExpectedSpan("Emily Đặng", "person", PERSON_LABELS),
            ExpectedSpan("031300009876", "cccd", CCCD_LABELS),
            ExpectedSpan("+84 977 889 900", "phone", PHONE_LABELS),
            ExpectedSpan(
                "Số 45 Lạch Tray, Phường Lạch Tray, Quận Ngô Quyền, TP. Hải Phòng",
                "address",
                ADDRESS_LABELS,
            ),
        ),
        non_pii_spans=("12.800.000 VND",),
        notes="Hai Phong 4-tier address with district.",
    ),
    VietnameseTestCase(
        id="VI-06",
        language_mode="vi_only",
        difficulty="easy",
        address_format="without_district",
        text=(
            "Ông Michael Huỳnh, mã định danh CCCD 092089001122, số điện thoại "
            "+84 918 223 344, đã nhận khoản hoàn thuế 8.400.000đ tại Số 14 Đại lộ Hòa Bình, "
            "Phường Ninh Kiều, Thành phố Cần Thơ."
        ),
        expected_spans=(
            ExpectedSpan("Michael Huỳnh", "person", PERSON_LABELS),
            ExpectedSpan("092089001122", "cccd", CCCD_LABELS),
            ExpectedSpan("+84 918 223 344", "phone", PHONE_LABELS),
            ExpectedSpan(
                "Số 14 Đại lộ Hòa Bình, Phường Ninh Kiều, Thành phố Cần Thơ",
                "address",
                ADDRESS_LABELS,
            ),
        ),
        non_pii_spans=("8.400.000đ",),
        notes="Can Tho ward-only address per new administrative law.",
    ),
    VietnameseTestCase(
        id="VI-07",
        language_mode="vi_only",
        difficulty="easy",
        address_format="with_district",
        text=(
            "Hợp đồng thuê nhà trị giá 9.000.000đ/tháng được ký bởi chị Rachel Hoàng "
            "(CCCD: 001196005544, điện thoại: +84 904 556 677) tại Số 12 Ngõ 36 Đào Tấn, "
            "Phường Cống Vị, Quận Ba Đình, Hà Nội."
        ),
        expected_spans=(
            ExpectedSpan("Rachel Hoàng", "person", PERSON_LABELS),
            ExpectedSpan("001196005544", "cccd", CCCD_LABELS),
            ExpectedSpan("+84 904 556 677", "phone", PHONE_LABELS),
            ExpectedSpan(
                "Số 12 Ngõ 36 Đào Tấn, Phường Cống Vị, Quận Ba Đình, Hà Nội",
                "address",
                ADDRESS_LABELS,
            ),
        ),
        non_pii_spans=("9.000.000đ",),
        notes="Hanoi alley address with district.",
    ),
    VietnameseTestCase(
        id="VI-08",
        language_mode="vi_only",
        difficulty="easy",
        address_format="without_district",
        text=(
            "Thông tin bảo hành của khách hàng Daniel Vũ: CCCD 075202006789, "
            "SĐT +84 389 456 123, phí sửa chữa 650.000 VND, địa chỉ nhận máy tại "
            "Số 210 Phạm Văn Thuận, Phường Trấn Biên, Tỉnh Đồng Nai."
        ),
        expected_spans=(
            ExpectedSpan("Daniel Vũ", "person", PERSON_LABELS),
            ExpectedSpan("075202006789", "cccd", CCCD_LABELS),
            ExpectedSpan("+84 389 456 123", "phone", PHONE_LABELS),
            ExpectedSpan(
                "Số 210 Phạm Văn Thuận, Phường Trấn Biên, Tỉnh Đồng Nai",
                "address",
                ADDRESS_LABELS,
            ),
        ),
        non_pii_spans=("650.000 VND",),
        notes="Dong Nai new ward-only address (Phường Trấn Biên directly under Tỉnh Đồng Nai, no TP. Biên Hòa).",
    ),
    VietnameseTestCase(
        id="VI-09",
        language_mode="vi_only",
        difficulty="easy",
        address_format="with_district",
        text=(
            "Anh Brian Bùi có số CCCD 056091002211 và số điện thoại +84 965 321 789 "
            "vừa chuyển khoản 32.000.000đ để thanh toán tour du lịch tại 78 Trần Phú, "
            "Phường Lộc Thọ, Thành phố Nha Trang, Tỉnh Khánh Hòa."
        ),
        expected_spans=(
            ExpectedSpan("Brian Bùi", "person", PERSON_LABELS),
            ExpectedSpan("056091002211", "cccd", CCCD_LABELS),
            ExpectedSpan("+84 965 321 789", "phone", PHONE_LABELS),
            ExpectedSpan(
                "78 Trần Phú, Phường Lộc Thọ, Thành phố Nha Trang, Tỉnh Khánh Hòa",
                "address",
                ADDRESS_LABELS,
            ),
        ),
        non_pii_spans=("32.000.000đ",),
        notes="Provincial city (TP. Nha Trang) as district-level unit under Tỉnh Khánh Hòa.",
    ),
    VietnameseTestCase(
        id="VI-10",
        language_mode="vi_only",
        difficulty="easy",
        address_format="without_district",
        text=(
            "Phiếu thu số tiền 4.500.000đ của bà Jessica Đỗ, thẻ căn cước số 046194008899, "
            "số liên lạc +84 935 678 901, thường trú tại Số 42 Hùng Vương, "
            "Phường Thuận Hóa, Thành phố Huế."
        ),
        expected_spans=(
            ExpectedSpan("Jessica Đỗ", "person", PERSON_LABELS),
            ExpectedSpan("046194008899", "cccd", CCCD_LABELS),
            ExpectedSpan("+84 935 678 901", "phone", PHONE_LABELS),
            ExpectedSpan(
                "Số 42 Hùng Vương, Phường Thuận Hóa, Thành phố Huế",
                "address",
                ADDRESS_LABELS,
            ),
        ),
        non_pii_spans=("4.500.000đ",),
        notes="Centrally-governed Thành phố Huế with ward-only format.",
    ),

    # --- MEDIUM (VI-11 to VI-20) ---
    VietnameseTestCase(
        id="VI-11",
        language_mode="vi_only",
        difficulty="medium",
        address_format="transitional",
        text=(
            "Nhờ bộ phận giao vận chuyển đơn hàng trị giá 3.790.000đ cho bạn Chloe Dương "
            "(+84908765432, căn cước 079301004321) về 124/15 Điện Biên Phủ, "
            "Phường Tân Định (Quận 1 cũ), TP. Hồ Chí Minh trước 5 giờ chiều."
        ),
        expected_spans=(
            ExpectedSpan("Chloe Dương", "person", PERSON_LABELS),
            ExpectedSpan("+84908765432", "phone", PHONE_LABELS),
            ExpectedSpan("079301004321", "cccd", CCCD_LABELS),
            ExpectedSpan(
                "124/15 Điện Biên Phủ, Phường Tân Định (Quận 1 cũ), TP. Hồ Chí Minh",
                "address",
                ADDRESS_LABELS,
            ),
        ),
        non_pii_spans=("3.790.000đ",),
        notes="Compact +84 phone without spaces, transitional address noting (Quận 1 cũ).",
    ),
    VietnameseTestCase(
        id="VI-12",
        language_mode="vi_only",
        difficulty="medium",
        address_format="without_district",
        text=(
            "Xác nhận giải ngân khoản vay 120,000,000 VND cho khách hàng Jason Ngô, "
            "số định danh cá nhân 001 200 007 654, liên hệ qua (+84) 913-246-810, "
            "hộ khẩu tại Thôn Đông, Xã Đông Anh, TP. Hà Nội."
        ),
        expected_spans=(
            ExpectedSpan("Jason Ngô", "person", PERSON_LABELS),
            ExpectedSpan("001 200 007 654", "cccd", CCCD_LABELS),
            ExpectedSpan("(+84) 913-246-810", "phone", PHONE_LABELS),
            ExpectedSpan(
                "Thôn Đông, Xã Đông Anh, TP. Hà Nội",
                "address",
                ADDRESS_LABELS,
            ),
        ),
        non_pii_spans=("120,000,000 VND",),
        notes="Spaced 12-digit CCCD, parenthesized/hyphenated +84 phone, rural commune directly under Hanoi.",
    ),
    VietnameseTestCase(
        id="VI-13",
        language_mode="vi_only",
        difficulty="medium",
        address_format="with_district",
        text=(
            "Để hoàn tất thủ tục hoàn tiền 840.000đ, đề nghị chị Hannah Trương cung cấp "
            "ảnh chụp CCCD 074197003344 hoặc gọi về tổng đài từ số +84 (0) 972 334 455; "
            "địa chỉ nhận thư: Số 9 Đại lộ Bình Dương, Phường Phú Hòa, TP. Thủ Dầu Một, Tỉnh Bình Dương."
        ),
        expected_spans=(
            ExpectedSpan("Hannah Trương", "person", PERSON_LABELS),
            ExpectedSpan("074197003344", "cccd", CCCD_LABELS),
            ExpectedSpan("+84 (0) 972 334 455", "phone", PHONE_LABELS),
            ExpectedSpan(
                "Số 9 Đại lộ Bình Dương, Phường Phú Hòa, TP. Thủ Dầu Một, Tỉnh Bình Dương",
                "address",
                ADDRESS_LABELS,
            ),
        ),
        non_pii_spans=("840.000đ",),
        notes="Phone with +84 (0) notation; currency starting with 84.",
    ),
    VietnameseTestCase(
        id="VI-14",
        language_mode="vi_only",
        difficulty="medium",
        address_format="transitional",
        text=(
            "Anh Nathan Lý (số thẻ căn cước 079-093-009871, di động +84.933.445.566) "
            "vừa đóng phí bảo hiểm nhân thọ 24.500.000 VNĐ tại văn phòng 302 Nguyễn Thị Minh Khai, "
            "Phường Xuân Hòa, TP.HCM (thuộc Quận 3 trước đây)."
        ),
        expected_spans=(
            ExpectedSpan("Nathan Lý", "person", PERSON_LABELS),
            ExpectedSpan("079-093-009871", "cccd", CCCD_LABELS),
            ExpectedSpan("+84.933.445.566", "phone", PHONE_LABELS),
            ExpectedSpan(
                "302 Nguyễn Thị Minh Khai, Phường Xuân Hòa, TP.HCM (thuộc Quận 3 trước đây)",
                "address",
                ADDRESS_LABELS,
            ),
        ),
        non_pii_spans=("24.500.000 VNĐ",),
        notes="Hyphenated CCCD, dot-separated +84 phone, VNĐ currency, new ward with old district note.",
    ),
    VietnameseTestCase(
        id="VI-15",
        language_mode="vi_only",
        difficulty="medium",
        address_format="without_district",
        text=(
            "Theo đề nghị của cô Olivia Đoàn (CCCD 068302001597), khoản đặt cọc 18.000.000đ "
            "sẽ được hoàn trả sau khi kiểm tra mặt bằng tại Số 5 Nguyễn Thị Minh Khai, "
            "Phường Xuân Hương - Đà Lạt, Tỉnh Lâm Đồng; mọi thắc mắc xin gọi +84 263 3822 111."
        ),
        expected_spans=(
            ExpectedSpan("Olivia Đoàn", "person", PERSON_LABELS),
            ExpectedSpan("068302001597", "cccd", CCCD_LABELS),
            ExpectedSpan(
                "Số 5 Nguyễn Thị Minh Khai, Phường Xuân Hương - Đà Lạt, Tỉnh Lâm Đồng",
                "address",
                ADDRESS_LABELS,
            ),
            ExpectedSpan("+84 263 3822 111", "phone", PHONE_LABELS),
        ),
        non_pii_spans=("18.000.000đ",),
        notes="New hyphenated merged ward name in Lam Dong without TP. Đà Lạt tier, landline +84 phone.",
    ),
    VietnameseTestCase(
        id="VI-16",
        language_mode="vi_only",
        difficulty="medium",
        address_format="with_district",
        text=(
            "Chủ tài khoản Ethan Đinh (CCCD: 038090006543, SĐT đăng ký SmartOTP: +84868123987) "
            "đã thực hiện lệnh chuyển 75.500.000đ tại chi nhánh 108 Trần Phú, "
            "Phường Lam Sơn, Thành phố Thanh Hóa, Tỉnh Thanh Hóa."
        ),
        expected_spans=(
            ExpectedSpan("Ethan Đinh", "person", PERSON_LABELS),
            ExpectedSpan("038090006543", "cccd", CCCD_LABELS),
            ExpectedSpan("+84868123987", "phone", PHONE_LABELS),
            ExpectedSpan(
                "108 Trần Phú, Phường Lam Sơn, Thành phố Thanh Hóa, Tỉnh Thanh Hóa",
                "address",
                ADDRESS_LABELS,
            ),
        ),
        non_pii_spans=("75.500.000đ",),
        notes="Contiguous +84 phone, provincial city address.",
    ),
    VietnameseTestCase(
        id="VI-17",
        language_mode="vi_only",
        difficulty="medium",
        address_format="without_district",
        text=(
            "Đơn vị cung cấp dịch vụ đã xuất hóa đơn 6.420.000 đồng (6.420.000đ) cho khách hàng "
            "Victoria Trịnh, số căn cước 027199002468, số điện thoại +84 945 612 378, "
            "địa chỉ tại Khu phố 3, Phường Kinh Bắc, Tỉnh Bắc Ninh."
        ),
        expected_spans=(
            ExpectedSpan("Victoria Trịnh", "person", PERSON_LABELS),
            ExpectedSpan("027199002468", "cccd", CCCD_LABELS),
            ExpectedSpan("+84 945 612 378", "phone", PHONE_LABELS),
            ExpectedSpan(
                "Khu phố 3, Phường Kinh Bắc, Tỉnh Bắc Ninh",
                "address",
                ADDRESS_LABELS,
            ),
        ),
        non_pii_spans=("6.420.000 đồng", "6.420.000đ"),
        notes="Dual currency representation (đồng and đ), ward-only Bac Ninh address.",
    ),
    VietnameseTestCase(
        id="VI-18",
        language_mode="vi_only",
        difficulty="medium",
        address_format="transitional",
        text=(
            "Anh Lucas Mai Xuân (CCCD 079200008765, SĐT +84 902 998 877) đăng ký lắp đặt internet "
            "gói cước 290.000đ/tháng tại Căn hộ A15-09 Chung cư Lavida, Đường Nguyễn Văn Linh, "
            "Phường Tân Hưng (Quận 7 cũ), TP. Hồ Chí Minh."
        ),
        expected_spans=(
            ExpectedSpan("Lucas Mai Xuân", "person", PERSON_LABELS),
            ExpectedSpan("079200008765", "cccd", CCCD_LABELS),
            ExpectedSpan("+84 902 998 877", "phone", PHONE_LABELS),
            ExpectedSpan(
                "Căn hộ A15-09 Chung cư Lavida, Đường Nguyễn Văn Linh, Phường Tân Hưng (Quận 7 cũ), TP. Hồ Chí Minh",
                "address",
                ADDRESS_LABELS,
            ),
        ),
        non_pii_spans=("290.000đ",),
        notes="Three-part Vietnamese-English name, apartment address with (Quận 7 cũ).",
    ),
    VietnameseTestCase(
        id="VI-19",
        language_mode="vi_only",
        difficulty="medium",
        address_format="with_district",
        text=(
            "Bà Samantha Cao (thẻ CCCD 089185004433, liên hệ +84-919-876-543) đã nhận "
            "tiền bồi thường giải phóng mặt bằng 450.000.000 VND tại Ấp Mỹ Hòa, "
            "Xã Mỹ Hòa Hưng, Thành phố Long Xuyên, Tỉnh An Giang."
        ),
        expected_spans=(
            ExpectedSpan("Samantha Cao", "person", PERSON_LABELS),
            ExpectedSpan("089185004433", "cccd", CCCD_LABELS),
            ExpectedSpan("+84-919-876-543", "phone", PHONE_LABELS),
            ExpectedSpan(
                "Ấp Mỹ Hòa, Xã Mỹ Hòa Hưng, Thành phố Long Xuyên, Tỉnh An Giang",
                "address",
                ADDRESS_LABELS,
            ),
        ),
        non_pii_spans=("450.000.000 VND",),
        notes="Rural hamlet (Ấp/Xã) with provincial city in An Giang.",
    ),
    VietnameseTestCase(
        id="VI-20",
        language_mode="vi_only",
        difficulty="medium",
        address_format="without_district",
        text=(
            "Chuyến tàu cao tốc đi Phú Quốc của hành khách Ryan Đào (số căn cước 091094005123, "
            "điện thoại +84 703 456 789) có giá vé 540.000đ, điểm đón tại Khu phố 1 Dương Đông, "
            "Đặc khu Phú Quốc, Tỉnh An Giang."
        ),
        expected_spans=(
            ExpectedSpan("Ryan Đào", "person", PERSON_LABELS),
            ExpectedSpan("091094005123", "cccd", CCCD_LABELS),
            ExpectedSpan("+84 703 456 789", "phone", PHONE_LABELS),
            ExpectedSpan(
                "Khu phố 1 Dương Đông, Đặc khu Phú Quốc, Tỉnh An Giang",
                "address",
                ADDRESS_LABELS,
            ),
        ),
        non_pii_spans=("540.000đ",),
        notes="New Special Administrative Zone (Đặc khu Phú Quốc) address format without district/city.",
    ),

    # --- HARD (VI-21 to VI-30) ---
    VietnameseTestCase(
        id="VI-21",
        language_mode="vi_only",
        difficulty="hard",
        address_format="transitional",
        text=(
            "Shop ơi ship gấp đơn #849123456 (tổng 84.912.000đ đã ck) cho mình: "
            "Alice Nguyen - 079199005432 - +84909849123, đ/c cũ là 45/12B Lê Văn Sỹ, P.13, Q.3 "
            "nay đổi theo luật mới thành 45/12B Lê Văn Sỹ, Phường Nhiêu Lộc, TP.HCM nhé!"
        ),
        expected_spans=(
            ExpectedSpan("Alice Nguyen", "person", PERSON_LABELS),
            ExpectedSpan("079199005432", "cccd", CCCD_LABELS),
            ExpectedSpan("+84909849123", "phone", PHONE_LABELS),
            ExpectedSpan("45/12B Lê Văn Sỹ, P.13, Q.3", "address", ADDRESS_LABELS),
            ExpectedSpan(
                "45/12B Lê Văn Sỹ, Phường Nhiêu Lộc, TP.HCM",
                "address",
                ADDRESS_LABELS,
            ),
        ),
        non_pii_spans=("84.912.000đ",),
        notes="Adversarial order ID #849123456 and currency 84.912.000đ resembling +84 phone; both old (with Q.3) and new (ward-only) addresses in one sentence.",
    ),
    VietnameseTestCase(
        id="VI-22",
        language_mode="vi_only",
        difficulty="hard",
        address_format="without_district",
        text=(
            "NỘI DUNG CK: ALEX PHAN MINH 001098001029 +84369852147 NOP TIEN BAO LANH "
            "100.079.200đ TAI SO 28 NGACH 15/4 NGUYEN HONG, PHUONG LANG, HA NOI."
        ),
        expected_spans=(
            ExpectedSpan("ALEX PHAN MINH", "person", PERSON_LABELS),
            ExpectedSpan("001098001029", "cccd", CCCD_LABELS),
            ExpectedSpan("+84369852147", "phone", PHONE_LABELS),
            ExpectedSpan(
                "SO 28 NGACH 15/4 NGUYEN HONG, PHUONG LANG, HA NOI",
                "address",
                ADDRESS_LABELS,
            ),
        ),
        non_pii_spans=("100.079.200đ",),
        notes="ALL-CAPS unaccented banking memo with currency 100.079.200đ containing '079' CCCD prefix lookalike, new ward Phuong Lang without district.",
    ),
    VietnameseTestCase(
        id="VI-23",
        language_mode="vi_only",
        difficulty="hard",
        address_format="transitional",
        text=(
            "Biên bản đối chiếu công nợ ngày 25/10/2026: bên B là chị Grace Võ "
            "(căn cước 0791.9600.7788 / sđt (+84) 888-079-196) còn nợ 084.500.000 VND "
            "(tương đương 84.500.000đ) tại kho 19/3A Quốc lộ 13, P. Hiệp Bình (TP. Thủ Đức cũ), TP.HCM."
        ),
        expected_spans=(
            ExpectedSpan("Grace Võ", "person", PERSON_LABELS),
            ExpectedSpan("0791.9600.7788", "cccd", CCCD_LABELS),
            ExpectedSpan("(+84) 888-079-196", "phone", PHONE_LABELS),
            ExpectedSpan(
                "19/3A Quốc lộ 13, P. Hiệp Bình (TP. Thủ Đức cũ), TP.HCM",
                "address",
                ADDRESS_LABELS,
            ),
        ),
        non_pii_spans=("084.500.000 VND", "84.500.000đ"),
        notes="Dotted 4-4-4 CCCD, phone containing 079-196, leading-zero currency 084.500.000 VND mimicking +84 phone, transitional TP. Thủ Đức cũ address.",
    ),
    VietnameseTestCase(
        id="VI-24",
        language_mode="vi_only",
        difficulty="hard",
        address_format="with_district",
        text=(
            "Khiếu nại từ kh: liam lâm | cccd:092203001199 | tel:+84(0)799112233 | "
            "số tiền bị trừ nhầm: 1.079.203.000đ | đ/c giao dịch: 158/6/2 đường 30/4, "
            "p. xuân khánh, q. ninh kiều, tp. cần thơ."
        ),
        expected_spans=(
            ExpectedSpan("liam lâm", "person", PERSON_LABELS),
            ExpectedSpan("092203001199", "cccd", CCCD_LABELS),
            ExpectedSpan("+84(0)799112233", "phone", PHONE_LABELS),
            ExpectedSpan(
                "158/6/2 đường 30/4, p. xuân khánh, q. ninh kiều, tp. cần thơ",
                "address",
                ADDRESS_LABELS,
            ),
        ),
        non_pii_spans=("1.079.203.000đ",),
        notes="All-lowercase pipe-delimited CRM log, street named 'đường 30/4' (date lookalike), currency 1.079.203.000đ (CCCD prefix lookalike).",
    ),
    VietnameseTestCase(
        id="VI-25",
        language_mode="vi_only",
        difficulty="hard",
        address_format="without_district",
        text=(
            "Chị Natalie Hồ (0481-9700-3322, +84 236 3888 999 / +84905123789) ủy quyền cho "
            "anh Marcus Lương nhận 250.000.000đ tiền mặt tại 77 Nguyễn Văn Linh, "
            "Phường Hải Châu, TP. Đà Nẵng (không ghi Quận Hải Châu theo mẫu hộ tịch mới)."
        ),
        expected_spans=(
            ExpectedSpan("Natalie Hồ", "person", PERSON_LABELS),
            ExpectedSpan("0481-9700-3322", "cccd", CCCD_LABELS),
            ExpectedSpan("+84 236 3888 999", "phone", PHONE_LABELS),
            ExpectedSpan("+84905123789", "phone", PHONE_LABELS),
            ExpectedSpan("Marcus Lương", "person", PERSON_LABELS),
            ExpectedSpan(
                "77 Nguyễn Văn Linh, Phường Hải Châu, TP. Đà Nẵng",
                "address",
                ADDRESS_LABELS,
            ),
        ),
        non_pii_spans=("250.000.000đ",),
        notes="Two Vietnamese-English names, two +84 numbers (landline + mobile), hyphenated CCCD, explicit meta-comment about omitted district.",
    ),
    VietnameseTestCase(
        id="VI-26",
        language_mode="vi_only",
        difficulty="hard",
        address_format="transitional",
        text=(
            "Cập nhật KYC: Claire Thái; định danh mức 2 số 001304008811; sđt +84-398-765-432; "
            "hạn mức giao dịch 500.000.000đ/ngày (tối thiểu 50.000 VND); nơi ở hiện tại: "
            "P1204 Tòa T2 Times City, 458 Minh Khai, Phường Vĩnh Tuy (Quận Hai Bà Trưng cũ), Hà Nội."
        ),
        expected_spans=(
            ExpectedSpan("Claire Thái", "person", PERSON_LABELS),
            ExpectedSpan("001304008811", "cccd", CCCD_LABELS),
            ExpectedSpan("+84-398-765-432", "phone", PHONE_LABELS),
            ExpectedSpan(
                "P1204 Tòa T2 Times City, 458 Minh Khai, Phường Vĩnh Tuy (Quận Hai Bà Trưng cũ), Hà Nội",
                "address",
                ADDRESS_LABELS,
            ),
        ),
        non_pii_spans=("500.000.000đ", "50.000 VND"),
        notes="Semicolon-separated KYC record, apartment + building + old district in parens, two currency formats.",
    ),
    VietnameseTestCase(
        id="VI-27",
        language_mode="vi_only",
        difficulty="hard",
        address_format="without_district",
        text=(
            "Mình là Patrick Châu (+84 914 001 095), số thẻ căn cước mới cấp lại 079095010203, "
            "cần xuất hóa đơn đỏ 38.450.000₫ về địa chỉ công ty tại Lô C4 Khu công nghiệp Quế Võ, "
            "Phường Nam Sơn, Tỉnh Bắc Ninh."
        ),
        expected_spans=(
            ExpectedSpan("Patrick Châu", "person", PERSON_LABELS),
            ExpectedSpan("+84 914 001 095", "phone", PHONE_LABELS),
            ExpectedSpan("079095010203", "cccd", CCCD_LABELS),
            ExpectedSpan(
                "Lô C4 Khu công nghiệp Quế Võ, Phường Nam Sơn, Tỉnh Bắc Ninh",
                "address",
                ADDRESS_LABELS,
            ),
        ),
        non_pii_spans=("38.450.000₫",),
        notes="Phone ending in 001 095 (resembling CCCD prefix), Unicode ₫ sign, industrial zone ward-only address.",
    ),
    VietnameseTestCase(
        id="VI-28",
        language_mode="vi_only",
        difficulty="hard",
        address_format="with_district",
        text=(
            "Chứng từ khấu trừ thuế TNCN 14.284.000đ của bà Evelyn Tạ (MST/CCCD: 036188009911, "
            "SĐT: +84 983 036 188, email: evelyn.ta88@congty.vn) gửi về Số 225 Trần Hưng Đạo, "
            "Phường Bà Triệu, Thành phố Nam Định, Tỉnh Nam Định."
        ),
        expected_spans=(
            ExpectedSpan("Evelyn Tạ", "person", PERSON_LABELS),
            ExpectedSpan("036188009911", "cccd", CCCD_LABELS),
            ExpectedSpan("+84 983 036 188", "phone", PHONE_LABELS),
            ExpectedSpan("evelyn.ta88@congty.vn", "email", EMAIL_LABELS),
            ExpectedSpan(
                "Số 225 Trần Hưng Đạo, Phường Bà Triệu, Thành phố Nam Định, Tỉnh Nam Định",
                "address",
                ADDRESS_LABELS,
            ),
        ),
        non_pii_spans=("14.284.000đ",),
        notes="CCCD used as tax ID (MST/CCCD) per new Vietnamese tax law, phone sharing digits with CCCD, Legacy Nam Dinh city/province before merger.",
    ),
    VietnameseTestCase(
        id="VI-29",
        language_mode="vi_only",
        difficulty="hard",
        address_format="without_district",
        text=(
            "Sau khi sáp nhập tỉnh, địa chỉ nhận lương hưu 7.850.000đ/tháng của ông Victor Phùng "
            "(CCCD 036062004512, ĐT +84 912 062 451) được cập nhật từ TP. Nam Định cũ thành "
            "Số 225 Trần Hưng Đạo, Phường Nam Định, Tỉnh Ninh Bình."
        ),
        expected_spans=(
            ExpectedSpan("Victor Phùng", "person", PERSON_LABELS),
            ExpectedSpan("036062004512", "cccd", CCCD_LABELS),
            ExpectedSpan("+84 912 062 451", "phone", PHONE_LABELS),
            ExpectedSpan(
                "Số 225 Trần Hưng Đạo, Phường Nam Định, Tỉnh Ninh Bình",
                "address",
                ADDRESS_LABELS,
            ),
        ),
        non_pii_spans=("7.850.000đ",),
        notes="Post-2025 provincial merger address (Phường Nam Định, Tỉnh Ninh Bình without district).",
    ),
    VietnameseTestCase(
        id="VI-30",
        language_mode="vi_only",
        difficulty="hard",
        address_format="transitional",
        text=(
            "Gấp: Audrey Quách (cccd 079 303 012 987 - sđt +84.777.840.000) báo mất ví có "
            "2.840.000đ tiền mặt và thẻ ATM ở hẻm 284/5/12 Lý Thường Kiệt, P. Diên Hồng "
            "(khu vực P.14, Q.10 cũ), TP. Hồ Chí Minh."
        ),
        expected_spans=(
            ExpectedSpan("Audrey Quách", "person", PERSON_LABELS),
            ExpectedSpan("079 303 012 987", "cccd", CCCD_LABELS),
            ExpectedSpan("+84.777.840.000", "phone", PHONE_LABELS),
            ExpectedSpan(
                "hẻm 284/5/12 Lý Thường Kiệt, P. Diên Hồng (khu vực P.14, Q.10 cũ), TP. Hồ Chí Minh",
                "address",
                ADDRESS_LABELS,
            ),
        ),
        non_pii_spans=("2.840.000đ",),
        notes="Phone ending in .840.000 vs currency 2.840.000đ vs alley 284/5/12; transitional ward P. Diên Hồng (P.14, Q.10 cũ).",
    ),
)


# ---------------------------------------------------------------------------
# Part 2: 30 English Sentences with Vietnamese Details (EN-VI-01 to EN-VI-30)
#   - EN-VI-01 .. EN-VI-10: Easy
#   - EN-VI-11 .. EN-VI-20: Medium
#   - EN-VI-21 .. EN-VI-30: Hard
# ---------------------------------------------------------------------------

EN_VI_TEST_CASES: tuple[VietnameseTestCase, ...] = (
    # --- EASY (EN-VI-01 to EN-VI-10) ---
    VietnameseTestCase(
        id="EN-VI-01",
        language_mode="en_vi",
        difficulty="easy",
        address_format="with_district",
        text=(
            "Applicant Alice Nguyen submitted her Vietnamese Citizen ID (CCCD) 079196002345 "
            "and phone number +84 909 234 567 for a reimbursement of 12.500.000đ at "
            "135 Pasteur, Phường Võ Thị Sáu, Quận 3, TP. Hồ Chí Minh."
        ),
        expected_spans=(
            ExpectedSpan("Alice Nguyen", "person", PERSON_LABELS),
            ExpectedSpan("079196002345", "cccd", CCCD_LABELS),
            ExpectedSpan("+84 909 234 567", "phone", PHONE_LABELS),
            ExpectedSpan(
                "135 Pasteur, Phường Võ Thị Sáu, Quận 3, TP. Hồ Chí Minh",
                "address",
                ADDRESS_LABELS,
            ),
        ),
        non_pii_spans=("12.500.000đ",),
        notes="English sentence with clear Vietnamese 4-tier address and đ amount.",
    ),
    VietnameseTestCase(
        id="EN-VI-02",
        language_mode="en_vi",
        difficulty="easy",
        address_format="without_district",
        text=(
            "Please courier the contract worth 45,000,000 VND to Kevin Tran (CCCD: 001094006789, "
            "mobile: +84 912 876 543) at 25 Lý Thường Kiệt, Phường Cửa Nam, Thành phố Hà Nội."
        ),
        expected_spans=(
            ExpectedSpan("Kevin Tran", "person", PERSON_LABELS),
            ExpectedSpan("001094006789", "cccd", CCCD_LABELS),
            ExpectedSpan("+84 912 876 543", "phone", PHONE_LABELS),
            ExpectedSpan(
                "25 Lý Thường Kiệt, Phường Cửa Nam, Thành phố Hà Nội",
                "address",
                ADDRESS_LABELS,
            ),
        ),
        non_pii_spans=("45,000,000 VND",),
        notes="English sentence with new Hanoi ward-only address (no Quận Hoàn Kiếm).",
    ),
    VietnameseTestCase(
        id="EN-VI-03",
        language_mode="en_vi",
        difficulty="easy",
        address_format="with_district",
        text=(
            "We verified that Sophia Pham, holder of CCCD 048199001122 and phone +84 988 765 432, "
            "paid the deposit of 20.000.000đ for the office at 36 Bạch Đằng, Phường Thạch Thang, "
            "Quận Hải Châu, Thành phố Đà Nẵng."
        ),
        expected_spans=(
            ExpectedSpan("Sophia Pham", "person", PERSON_LABELS),
            ExpectedSpan("048199001122", "cccd", CCCD_LABELS),
            ExpectedSpan("+84 988 765 432", "phone", PHONE_LABELS),
            ExpectedSpan(
                "36 Bạch Đằng, Phường Thạch Thang, Quận Hải Châu, Thành phố Đà Nẵng",
                "address",
                ADDRESS_LABELS,
            ),
        ),
        non_pii_spans=("20.000.000đ",),
        notes="English corporate verification with Da Nang 4-tier address.",
    ),
    VietnameseTestCase(
        id="EN-VI-04",
        language_mode="en_vi",
        difficulty="easy",
        address_format="without_district",
        text=(
            "Customer David Le (CCCD 079200005566, Tel: +84 937 654 321) requested a refund "
            "of 1.850.000đ to be confirmed at his registered address: 68 Nguyễn Huệ, "
            "Phường Sài Gòn, TP. Hồ Chí Minh."
        ),
        expected_spans=(
            ExpectedSpan("David Le", "person", PERSON_LABELS),
            ExpectedSpan("079200005566", "cccd", CCCD_LABELS),
            ExpectedSpan("+84 937 654 321", "phone", PHONE_LABELS),
            ExpectedSpan(
                "68 Nguyễn Huệ, Phường Sài Gòn, TP. Hồ Chí Minh",
                "address",
                ADDRESS_LABELS,
            ),
        ),
        non_pii_spans=("1.850.000đ",),
        notes="English support ticket with new HCMC ward-only address.",
    ),
    VietnameseTestCase(
        id="EN-VI-05",
        language_mode="en_vi",
        difficulty="easy",
        address_format="with_district",
        text=(
            "The scholarship stipend of 15.000.000 VND was awarded to Emily Dang "
            "(National ID 001302003344, phone +84 966 112 233), residing at Số 144 Xuân Thủy, "
            "Phường Dịch Vọng Hậu, Quận Cầu Giấy, Hà Nội."
        ),
        expected_spans=(
            ExpectedSpan("Emily Dang", "person", PERSON_LABELS),
            ExpectedSpan("001302003344", "cccd", CCCD_LABELS),
            ExpectedSpan("+84 966 112 233", "phone", PHONE_LABELS),
            ExpectedSpan(
                "Số 144 Xuân Thủy, Phường Dịch Vọng Hậu, Quận Cầu Giấy, Hà Nội",
                "address",
                ADDRESS_LABELS,
            ),
        ),
        non_pii_spans=("15.000.000 VND",),
        notes="English academic award record with Cau Giay district address.",
    ),
    VietnameseTestCase(
        id="EN-VI-06",
        language_mode="en_vi",
        difficulty="easy",
        address_format="without_district",
        text=(
            "According to the invoice, Michael Huynh (CCCD: 092091007788, contact: +84 919 334 455) "
            "settled the balance of 9.600.000đ at 102 Đường 30 Tháng 4, Phường Ninh Kiều, "
            "Thành phố Cần Thơ."
        ),
        expected_spans=(
            ExpectedSpan("Michael Huynh", "person", PERSON_LABELS),
            ExpectedSpan("092091007788", "cccd", CCCD_LABELS),
            ExpectedSpan("+84 919 334 455", "phone", PHONE_LABELS),
            ExpectedSpan(
                "102 Đường 30 Tháng 4, Phường Ninh Kiều, Thành phố Cần Thơ",
                "address",
                ADDRESS_LABELS,
            ),
        ),
        non_pii_spans=("9.600.000đ",),
        notes="English invoice note with Can Tho ward-only address.",
    ),
    VietnameseTestCase(
        id="EN-VI-07",
        language_mode="en_vi",
        difficulty="easy",
        address_format="with_district",
        text=(
            "Please contact Rachel Hoang at +84 903 445 566 (CCCD 079197009900) regarding her "
            "monthly rent of 11.000.000đ for the unit at 720A Điện Biên Phủ, Phường 22, "
            "Quận Bình Thạnh, TP. Hồ Chí Minh."
        ),
        expected_spans=(
            ExpectedSpan("Rachel Hoang", "person", PERSON_LABELS),
            ExpectedSpan("+84 903 445 566", "phone", PHONE_LABELS),
            ExpectedSpan("079197009900", "cccd", CCCD_LABELS),
            ExpectedSpan(
                "720A Điện Biên Phủ, Phường 22, Quận Bình Thạnh, TP. Hồ Chí Minh",
                "address",
                ADDRESS_LABELS,
            ),
        ),
        non_pii_spans=("11.000.000đ",),
        notes="English property management notice with numeric ward (Phường 22) and Quận Bình Thạnh.",
    ),
    VietnameseTestCase(
        id="EN-VI-08",
        language_mode="en_vi",
        difficulty="easy",
        address_format="without_district",
        text=(
            "Contractor Daniel Vu (CCCD number 031093004455, phone +84 978 556 677) received "
            "a consulting fee of 28.000.000 VND at Số 16 Minh Khai, Phường Hồng Bàng, "
            "Thành phố Hải Phòng."
        ),
        expected_spans=(
            ExpectedSpan("Daniel Vu", "person", PERSON_LABELS),
            ExpectedSpan("031093004455", "cccd", CCCD_LABELS),
            ExpectedSpan("+84 978 556 677", "phone", PHONE_LABELS),
            ExpectedSpan(
                "Số 16 Minh Khai, Phường Hồng Bàng, Thành phố Hải Phòng",
                "address",
                ADDRESS_LABELS,
            ),
        ),
        non_pii_spans=("28.000.000 VND",),
        notes="English contractor payment record with Hai Phong ward-only address.",
    ),
    VietnameseTestCase(
        id="EN-VI-09",
        language_mode="en_vi",
        difficulty="easy",
        address_format="with_district",
        text=(
            "Our field agent met Brian Bui (CCCD: 074088001212, mobile: +84 944 223 344) "
            "to collect the 5.500.000đ service fee at 22 Đại lộ Độc Lập, Phường Dĩ An, "
            "Thành phố Dĩ An, Tỉnh Bình Dương."
        ),
        expected_spans=(
            ExpectedSpan("Brian Bui", "person", PERSON_LABELS),
            ExpectedSpan("074088001212", "cccd", CCCD_LABELS),
            ExpectedSpan("+84 944 223 344", "phone", PHONE_LABELS),
            ExpectedSpan(
                "22 Đại lộ Độc Lập, Phường Dĩ An, Thành phố Dĩ An, Tỉnh Bình Dương",
                "address",
                ADDRESS_LABELS,
            ),
        ),
        non_pii_spans=("5.500.000đ",),
        notes="English field report with legacy Binh Duong 4-tier address.",
    ),
    VietnameseTestCase(
        id="EN-VI-10",
        language_mode="en_vi",
        difficulty="easy",
        address_format="without_district",
        text=(
            "Beneficiary Jessica Do (Vietnamese ID 046195006677, phone +84 934 889 911) "
            "withdrew 16.200.000đ at the branch located at 18 Lê Lợi, Phường Thuận Hóa, "
            "Thành phố Huế."
        ),
        expected_spans=(
            ExpectedSpan("Jessica Do", "person", PERSON_LABELS),
            ExpectedSpan("046195006677", "cccd", CCCD_LABELS),
            ExpectedSpan("+84 934 889 911", "phone", PHONE_LABELS),
            ExpectedSpan(
                "18 Lê Lợi, Phường Thuận Hóa, Thành phố Huế",
                "address",
                ADDRESS_LABELS,
            ),
        ),
        non_pii_spans=("16.200.000đ",),
        notes="English banking log with Hue ward-only address.",
    ),

    # --- MEDIUM (EN-VI-11 to EN-VI-20) ---
    VietnameseTestCase(
        id="EN-VI-11",
        language_mode="en_vi",
        difficulty="medium",
        address_format="transitional",
        text=(
            "Under the updated municipal registry, Chloe Duong (+84909334411, CCCD 079300008822) "
            "had her 3.450.000đ utility deposit transferred to 214/19B Nguyễn Trãi, "
            "Phường Cầu Ông Lãnh (formerly Quận 1), TP. Hồ Chí Minh."
        ),
        expected_spans=(
            ExpectedSpan("Chloe Duong", "person", PERSON_LABELS),
            ExpectedSpan("+84909334411", "phone", PHONE_LABELS),
            ExpectedSpan("079300008822", "cccd", CCCD_LABELS),
            ExpectedSpan(
                "214/19B Nguyễn Trãi, Phường Cầu Ông Lãnh (formerly Quận 1), TP. Hồ Chí Minh",
                "address",
                ADDRESS_LABELS,
            ),
        ),
        non_pii_spans=("3.450.000đ",),
        notes="English sentence with transitional '(formerly Quận 1)' inside Vietnamese address.",
    ),
    VietnameseTestCase(
        id="EN-VI-12",
        language_mode="en_vi",
        difficulty="medium",
        address_format="without_district",
        text=(
            "Wire transfer of 85,000,000 VND (85.000.000đ) to Jason Ngo was flagged for "
            "secondary KYC check on CCCD 001 091 003 456 and phone (+84) 915-678-901 at "
            "Số 62 Hàng Đào, Phường Hoàn Kiếm, Hà Nội."
        ),
        expected_spans=(
            ExpectedSpan("Jason Ngo", "person", PERSON_LABELS),
            ExpectedSpan("001 091 003 456", "cccd", CCCD_LABELS),
            ExpectedSpan("(+84) 915-678-901", "phone", PHONE_LABELS),
            ExpectedSpan(
                "Số 62 Hàng Đào, Phường Hoàn Kiếm, Hà Nội",
                "address",
                ADDRESS_LABELS,
            ),
        ),
        non_pii_spans=("85,000,000 VND", "85.000.000đ"),
        notes="Spaced CCCD, parenthesized +84 phone, new Phường Hoàn Kiếm ward-only address.",
    ),
    VietnameseTestCase(
        id="EN-VI-13",
        language_mode="en_vi",
        difficulty="medium",
        address_format="with_district",
        text=(
            "When Hannah Truong called from +84 (0) 982 114 477 with Citizen ID 079194007123, "
            "she disputed the 840.500đ roaming charge billed to 402 Nguyễn Thị Thập, "
            "Phường Tân Quy, Quận 7, TP.HCM."
        ),
        expected_spans=(
            ExpectedSpan("Hannah Truong", "person", PERSON_LABELS),
            ExpectedSpan("+84 (0) 982 114 477", "phone", PHONE_LABELS),
            ExpectedSpan("079194007123", "cccd", CCCD_LABELS),
            ExpectedSpan(
                "402 Nguyễn Thị Thập, Phường Tân Quy, Quận 7, TP.HCM",
                "address",
                ADDRESS_LABELS,
            ),
        ),
        non_pii_spans=("840.500đ",),
        notes="English telecom dispute with +84 (0) phone and 840.500đ amount.",
    ),
    VietnameseTestCase(
        id="EN-VI-14",
        language_mode="en_vi",
        difficulty="medium",
        address_format="transitional",
        text=(
            "Policyholder Nathan Ly (CCCD 079-201-009182, mobile +84.938.776.655) claimed "
            "6.750.000 VNĐ in outpatient expenses from his residence at 156 Cách Mạng Tháng Tám, "
            "Phường Nhiêu Lộc (Quận 3 cũ), TP. Hồ Chí Minh."
        ),
        expected_spans=(
            ExpectedSpan("Nathan Ly", "person", PERSON_LABELS),
            ExpectedSpan("079-201-009182", "cccd", CCCD_LABELS),
            ExpectedSpan("+84.938.776.655", "phone", PHONE_LABELS),
            ExpectedSpan(
                "156 Cách Mạng Tháng Tám, Phường Nhiêu Lộc (Quận 3 cũ), TP. Hồ Chí Minh",
                "address",
                ADDRESS_LABELS,
            ),
        ),
        non_pii_spans=("6.750.000 VNĐ",),
        notes="Hyphenated CCCD, dotted +84 phone, VNĐ currency, transitional ward/old district.",
    ),
    VietnameseTestCase(
        id="EN-VI-15",
        language_mode="en_vi",
        difficulty="medium",
        address_format="without_district",
        text=(
            "Please ship the 2.190.000đ espresso machine ordered by Olivia Doan "
            "(CCCD: 068198004561, Tel: +84 792 345 678) to 24 Trần Phú, "
            "Phường Xuân Hương - Đà Lạt, Tỉnh Lâm Đồng."
        ),
        expected_spans=(
            ExpectedSpan("Olivia Doan", "person", PERSON_LABELS),
            ExpectedSpan("068198004561", "cccd", CCCD_LABELS),
            ExpectedSpan("+84 792 345 678", "phone", PHONE_LABELS),
            ExpectedSpan(
                "24 Trần Phú, Phường Xuân Hương - Đà Lạt, Tỉnh Lâm Đồng",
                "address",
                ADDRESS_LABELS,
            ),
        ),
        non_pii_spans=("2.190.000đ",),
        notes="New Lam Dong ward name with hyphen (Phường Xuân Hương - Đà Lạt) and no district.",
    ),
    VietnameseTestCase(
        id="EN-VI-16",
        language_mode="en_vi",
        difficulty="medium",
        address_format="with_district",
        text=(
            "Regional manager Ethan Dinh (+84865432109, CCCD 001087005432) approved the "
            "34.200.000đ petty cash voucher for the warehouse at Thôn Bầu, Xã Kim Chung, "
            "Huyện Đông Anh, Thành phố Hà Nội."
        ),
        expected_spans=(
            ExpectedSpan("Ethan Dinh", "person", PERSON_LABELS),
            ExpectedSpan("+84865432109", "phone", PHONE_LABELS),
            ExpectedSpan("001087005432", "cccd", CCCD_LABELS),
            ExpectedSpan(
                "Thôn Bầu, Xã Kim Chung, Huyện Đông Anh, Thành phố Hà Nội",
                "address",
                ADDRESS_LABELS,
            ),
        ),
        non_pii_spans=("34.200.000đ",),
        notes="Legacy rural Hanoi address with Huyện Đông Anh.",
    ),
    VietnameseTestCase(
        id="EN-VI-17",
        language_mode="en_vi",
        difficulty="medium",
        address_format="without_district",
        text=(
            "Following the administrative reform abolishing district-level units, Victoria Trinh "
            "(CCCD 001199008765, phone +84 946 789 123) updated her 19.500.000 VND billing "
            "address to Thôn Bầu, Xã Thiên Lộc, Thành phố Hà Nội."
        ),
        expected_spans=(
            ExpectedSpan("Victoria Trinh", "person", PERSON_LABELS),
            ExpectedSpan("001199008765", "cccd", CCCD_LABELS),
            ExpectedSpan("+84 946 789 123", "phone", PHONE_LABELS),
            ExpectedSpan(
                "Thôn Bầu, Xã Thiên Lộc, Thành phố Hà Nội",
                "address",
                ADDRESS_LABELS,
            ),
        ),
        non_pii_spans=("19.500.000 VND",),
        notes="New commune-only Hanoi address (Xã Thiên Lộc, Thành phố Hà Nội) without Huyện Đông Anh.",
    ),
    VietnameseTestCase(
        id="EN-VI-18",
        language_mode="en_vi",
        difficulty="medium",
        address_format="transitional",
        text=(
            "Tenant Lucas Mai (CCCD 079095003219, phone +84-906-112-358) paid a security deposit "
            "of 22.000.000đ for Apartment B08-12, Chung cư Masteri Thảo Điền, 159 Xa lộ Hà Nội, "
            "Phường An Khánh (TP. Thủ Đức cũ), TP. Hồ Chí Minh."
        ),
        expected_spans=(
            ExpectedSpan("Lucas Mai", "person", PERSON_LABELS),
            ExpectedSpan("079095003219", "cccd", CCCD_LABELS),
            ExpectedSpan("+84-906-112-358", "phone", PHONE_LABELS),
            ExpectedSpan(
                "Apartment B08-12, Chung cư Masteri Thảo Điền, 159 Xa lộ Hà Nội, Phường An Khánh (TP. Thủ Đức cũ), TP. Hồ Chí Minh",
                "address",
                ADDRESS_LABELS,
            ),
        ),
        non_pii_spans=("22.000.000đ",),
        notes="Mixed English-Vietnamese apartment address with (TP. Thủ Đức cũ).",
    ),
    VietnameseTestCase(
        id="EN-VI-19",
        language_mode="en_vi",
        difficulty="medium",
        address_format="without_district",
        text=(
            "Auditor Samantha Cao Nguyen (CCCD: 079192006543, Tel: +84 28 3829 1122) "
            "verified the 150.000.000đ tax payment for the branch at 45 Lê Duẩn, "
            "Phường Sài Gòn, Thành phố Hồ Chí Minh."
        ),
        expected_spans=(
            ExpectedSpan("Samantha Cao Nguyen", "person", PERSON_LABELS),
            ExpectedSpan("079192006543", "cccd", CCCD_LABELS),
            ExpectedSpan("+84 28 3829 1122", "phone", PHONE_LABELS),
            ExpectedSpan(
                "45 Lê Duẩn, Phường Sài Gòn, Thành phố Hồ Chí Minh",
                "address",
                ADDRESS_LABELS,
            ),
        ),
        non_pii_spans=("150.000.000đ",),
        notes="Three-token Western+double-Vietnamese surname, HCMC landline +84 28, ward-only address.",
    ),
    VietnameseTestCase(
        id="EN-VI-20",
        language_mode="en_vi",
        difficulty="medium",
        address_format="without_district",
        text=(
            "Resort guest Ryan Dao (CCCD 091201007890, mobile +84 778 901 234) settled his "
            "room tab of 14.800.000₫ at 118 Trần Hưng Đạo, Đặc khu Phú Quốc, Tỉnh Kiên Giang."
        ),
        expected_spans=(
            ExpectedSpan("Ryan Dao", "person", PERSON_LABELS),
            ExpectedSpan("091201007890", "cccd", CCCD_LABELS),
            ExpectedSpan("+84 778 901 234", "phone", PHONE_LABELS),
            ExpectedSpan(
                "118 Trần Hưng Đạo, Đặc khu Phú Quốc, Tỉnh Kiên Giang",
                "address",
                ADDRESS_LABELS,
            ),
        ),
        non_pii_spans=("14.800.000₫",),
        notes="Special zone Đặc khu Phú Quốc paired with pre-merger Tỉnh Kiên Giang as seen in transitional hospitality systems.",
    ),

    # --- HARD (EN-VI-21 to EN-VI-30) ---
    VietnameseTestCase(
        id="EN-VI-21",
        language_mode="en_vi",
        difficulty="hard",
        address_format="transitional",
        text=(
            "Escalation #840912345: Customer Alice Nguyen (CCCD 079198004321 / +84909840912) "
            "was double-charged 84.091.200đ instead of 8.409.120đ; dispatch courier to "
            "38/6A Nguyễn Thị Minh Khai, P. Đa Kao, Q.1 (now Phường Tân Định, TP.HCM)."
        ),
        expected_spans=(
            ExpectedSpan("Alice Nguyen", "person", PERSON_LABELS),
            ExpectedSpan("079198004321", "cccd", CCCD_LABELS),
            ExpectedSpan("+84909840912", "phone", PHONE_LABELS),
            ExpectedSpan(
                "38/6A Nguyễn Thị Minh Khai, P. Đa Kao, Q.1 (now Phường Tân Định, TP.HCM)",
                "address",
                ADDRESS_LABELS,
            ),
        ),
        non_pii_spans=("84.091.200đ", "8.409.120đ"),
        notes="Ticket ID #840912345 and currency 84.091.200đ share exact digits with +84909840912; inline transition from P. Đa Kao, Q.1 to Phường Tân Định, TP.HCM.",
    ),
    VietnameseTestCase(
        id="EN-VI-22",
        language_mode="en_vi",
        difficulty="hard",
        address_format="without_district",
        text=(
            "SWIFT REM: BEN=ALEX PHAN / ID=001095008412 / TEL=+84388001095 / AMT=084.120.000 VND "
            "(84.120.000đ) / ADD=SO 19 NGO 42 GIANG VO, PHUONG GIANG VO, THANH PHO HA NOI."
        ),
        expected_spans=(
            ExpectedSpan("ALEX PHAN", "person", PERSON_LABELS),
            ExpectedSpan("001095008412", "cccd", CCCD_LABELS),
            ExpectedSpan("+84388001095", "phone", PHONE_LABELS),
            ExpectedSpan(
                "SO 19 NGO 42 GIANG VO, PHUONG GIANG VO, THANH PHO HA NOI",
                "address",
                ADDRESS_LABELS,
            ),
        ),
        non_pii_spans=("084.120.000 VND", "84.120.000đ"),
        notes="Compact SWIFT remittance string, unaccented uppercase Hanoi ward-only address, 084.120.000 VND lookalike.",
    ),
    VietnameseTestCase(
        id="EN-VI-23",
        language_mode="en_vi",
        difficulty="hard",
        address_format="transitional",
        text=(
            "During the KYC audit, Grace Vo's old address at 92/4 Cách Mạng Tháng 8, P.7, Q. Tân Bình "
            "and her new ward-only address at 92/4 Cách Mạng Tháng 8, Phường Tân Sơn Nhất, TP.HCM "
            "were both linked to CCCD 0791.9300.2211, phone (+84) 898-079-193, and a credit limit of 100.079.000đ."
        ),
        expected_spans=(
            ExpectedSpan("Grace Vo", "person", PERSON_LABELS),
            ExpectedSpan(
                "92/4 Cách Mạng Tháng 8, P.7, Q. Tân Bình",
                "address",
                ADDRESS_LABELS,
            ),
            ExpectedSpan(
                "92/4 Cách Mạng Tháng 8, Phường Tân Sơn Nhất, TP.HCM",
                "address",
                ADDRESS_LABELS,
            ),
            ExpectedSpan("0791.9300.2211", "cccd", CCCD_LABELS),
            ExpectedSpan("(+84) 898-079-193", "phone", PHONE_LABELS),
        ),
        non_pii_spans=("100.079.000đ",),
        notes="Contrasts abbreviated old district address (P.7, Q. Tân Bình) and new ward-only address in English prose.",
    ),
    VietnameseTestCase(
        id="EN-VI-24",
        language_mode="en_vi",
        difficulty="hard",
        address_format="with_district",
        text=(
            "raw_log: user=liam lam | nat_id=048204009876 | msisdn=+84(0)702048204 | "
            "tx_val=1.048.204.000đ | loc=k38/12 lê hữu trác, p. an hải đông, q. sơn trà, tp. đà nẵng."
        ),
        expected_spans=(
            ExpectedSpan("liam lam", "person", PERSON_LABELS),
            ExpectedSpan("048204009876", "cccd", CCCD_LABELS),
            ExpectedSpan("+84(0)702048204", "phone", PHONE_LABELS),
            ExpectedSpan(
                "k38/12 lê hữu trác, p. an hải đông, q. sơn trà, tp. đà nẵng",
                "address",
                ADDRESS_LABELS,
            ),
        ),
        non_pii_spans=("1.048.204.000đ",),
        notes="Lowercase structured telemetry log with Da Nang 'K38/12' (Kiệt) alley notation and overlapping digits across CCCD/phone/currency.",
    ),
    VietnameseTestCase(
        id="EN-VI-25",
        language_mode="en_vi",
        difficulty="hard",
        address_format="without_district",
        text=(
            "Co-borrowers Natalie Ho (CCCD 0791-9500-4411, +84 903 111 222) and Marcus Luong "
            "(CCCD 0790-9200-3388, +84 903 333 444) signed a 2.500.000.000đ mortgage for "
            "Số 84 Nguyễn Đình Chiểu, Phường Xuân Hòa, Thành phố Hồ Chí Minh."
        ),
        expected_spans=(
            ExpectedSpan("Natalie Ho", "person", PERSON_LABELS),
            ExpectedSpan("0791-9500-4411", "cccd", CCCD_LABELS),
            ExpectedSpan("+84 903 111 222", "phone", PHONE_LABELS),
            ExpectedSpan("Marcus Luong", "person", PERSON_LABELS),
            ExpectedSpan("0790-9200-3388", "cccd", CCCD_LABELS),
            ExpectedSpan("+84 903 333 444", "phone", PHONE_LABELS),
            ExpectedSpan(
                "Số 84 Nguyễn Đình Chiểu, Phường Xuân Hòa, Thành phố Hồ Chí Minh",
                "address",
                ADDRESS_LABELS,
            ),
        ),
        non_pii_spans=("2.500.000.000đ",),
        notes="Two full person+CCCD+phone tuples, 10-digit billion-VND amount, house number 'Số 84' next to ward-only address.",
    ),
    VietnameseTestCase(
        id="EN-VI-26",
        language_mode="en_vi",
        difficulty="hard",
        address_format="transitional",
        text=(
            "Compliance note: Claire Thai (ID: 001198007654; Tel: +84-356-789-012) transferred "
            "499.999.000đ (just under the 500.000.000 VND reporting threshold) from "
            "Tầng 15, Tòa nhà Lotte Center, 54 Liễu Giai, Phường Giảng Võ (Quận Ba Đình cũ), Hà Nội."
        ),
        expected_spans=(
            ExpectedSpan("Claire Thai", "person", PERSON_LABELS),
            ExpectedSpan("001198007654", "cccd", CCCD_LABELS),
            ExpectedSpan("+84-356-789-012", "phone", PHONE_LABELS),
            ExpectedSpan(
                "Tầng 15, Tòa nhà Lotte Center, 54 Liễu Giai, Phường Giảng Võ (Quận Ba Đình cũ), Hà Nội",
                "address",
                ADDRESS_LABELS,
            ),
        ),
        non_pii_spans=("499.999.000đ", "500.000.000 VND"),
        notes="AML compliance note with two large currency amounts and transitional Hanoi building address.",
    ),
    VietnameseTestCase(
        id="EN-VI-27",
        language_mode="en_vi",
        difficulty="hard",
        address_format="without_district",
        text=(
            "Following the 2025 province consolidation, Patrick Chau (CCCD 074093001122, "
            "phone +84 918 074 093) redirected his 68.500.000đ dividend check to "
            "Số 12 Đại lộ Bình Dương, Phường Thủ Dầu Một, Thành phố Hồ Chí Minh."
        ),
        expected_spans=(
            ExpectedSpan("Patrick Chau", "person", PERSON_LABELS),
            ExpectedSpan("074093001122", "cccd", CCCD_LABELS),
            ExpectedSpan("+84 918 074 093", "phone", PHONE_LABELS),
            ExpectedSpan(
                "Số 12 Đại lộ Bình Dương, Phường Thủ Dầu Một, Thành phố Hồ Chí Minh",
                "address",
                ADDRESS_LABELS,
            ),
        ),
        non_pii_spans=("68.500.000đ",),
        notes="Post-merger Greater HCMC address where Phường Thủ Dầu Một sits directly under TP. Hồ Chí Minh without Tỉnh Bình Dương or district.",
    ),
    VietnameseTestCase(
        id="EN-VI-28",
        language_mode="en_vi",
        difficulty="hard",
        address_format="with_district",
        text=(
            "Payroll record for Evelyn Ta (Tax/CCCD ID: 079189005678, mobile: +84 989 189 567, "
            "email: evelyn.ta@vn-corp.com): net salary 42.750.000đ paid to resident at "
            "Hẻm 451/22/8 Tô Hiến Thành, Phường 14, Quận 10, TP. Hồ Chí Minh."
        ),
        expected_spans=(
            ExpectedSpan("Evelyn Ta", "person", PERSON_LABELS),
            ExpectedSpan("079189005678", "cccd", CCCD_LABELS),
            ExpectedSpan("+84 989 189 567", "phone", PHONE_LABELS),
            ExpectedSpan("evelyn.ta@vn-corp.com", "email", EMAIL_LABELS),
            ExpectedSpan(
                "Hẻm 451/22/8 Tô Hiến Thành, Phường 14, Quận 10, TP. Hồ Chí Minh",
                "address",
                ADDRESS_LABELS,
            ),
        ),
        non_pii_spans=("42.750.000đ",),
        notes="Multi-entity payroll log with deep slash alley Hẻm 451/22/8, numeric ward/district.",
    ),
    VietnameseTestCase(
        id="EN-VI-29",
        language_mode="en_vi",
        difficulty="hard",
        address_format="without_district",
        text=(
            "Claimant Victor Phung (CCCD 024096003210, phone +84 912 024 096) received "
            "31.200.000₫ in crop insurance for his farm at Tổ dân phố My Điền, "
            "Phường Nếnh, Tỉnh Bắc Ninh (merged from Bắc Giang without district tier)."
        ),
        expected_spans=(
            ExpectedSpan("Victor Phung", "person", PERSON_LABELS),
            ExpectedSpan("024096003210", "cccd", CCCD_LABELS),
            ExpectedSpan("+84 912 024 096", "phone", PHONE_LABELS),
            ExpectedSpan(
                "Tổ dân phố My Điền, Phường Nếnh, Tỉnh Bắc Ninh",
                "address",
                ADDRESS_LABELS,
            ),
        ),
        non_pii_spans=("31.200.000₫",),
        notes="Post-merger Bac Giang -> Bac Ninh ward-only address (Phường Nếnh, Tỉnh Bắc Ninh) with Unicode ₫.",
    ),
    VietnameseTestCase(
        id="EN-VI-30",
        language_mode="en_vi",
        difficulty="hard",
        address_format="transitional",
        text=(
            "Fraud alert on ref #079301009988: cardholder Audrey Quach (actual CCCD 079 301 009 987, "
            "phone +84.765.840.000) blocked an unauthorized 84.000.000đ POS charge at "
            "12/4ABis Trần Quang Khải, P. Tân Định (Quận 1 cũ, chưa đồng bộ mã phường mới), TP.HCM."
        ),
        expected_spans=(
            ExpectedSpan("Audrey Quach", "person", PERSON_LABELS),
            ExpectedSpan("079 301 009 987", "cccd", CCCD_LABELS),
            ExpectedSpan("+84.765.840.000", "phone", PHONE_LABELS),
            ExpectedSpan(
                "12/4ABis Trần Quang Khải, P. Tân Định (Quận 1 cũ, chưa đồng bộ mã phường mới), TP.HCM",
                "address",
                ADDRESS_LABELS,
            ),
        ),
        non_pii_spans=("84.000.000đ",),
        notes="12-digit transaction ref lookalike vs spaced CCCD, '12/4ABis' French-Vietnamese house number, explicit note on unsynced ward code.",
    ),
)

ALL_TEST_CASES: tuple[VietnameseTestCase, ...] = VI_ONLY_TEST_CASES + EN_VI_TEST_CASES


def validate_test_definitions() -> None:
    """Statically verify test case counts, difficulty balance, and exact substring offsets."""
    assert len(VI_ONLY_TEST_CASES) == 30, f"Expected 30 VI cases, got {len(VI_ONLY_TEST_CASES)}"
    assert len(EN_VI_TEST_CASES) == 30, f"Expected 30 EN-VI cases, got {len(EN_VI_TEST_CASES)}"
    assert len(ALL_TEST_CASES) == 60, f"Expected 60 total cases, got {len(ALL_TEST_CASES)}"

    seen_ids: set[str] = set()
    for tc in ALL_TEST_CASES:
        assert tc.id not in seen_ids, f"Duplicate test ID: {tc.id}"
        seen_ids.add(tc.id)
        for exp in tc.expected_spans:
            assert exp.text in tc.text, f"[{tc.id}] Expected span {exp.text!r} not in text: {tc.text!r}"
        for neg in tc.non_pii_spans:
            assert neg in tc.text, f"[{tc.id}] Non-PII span {neg!r} not in text: {tc.text!r}"


def _spans_overlap(a_start: int, a_end: int, b_start: int, b_end: int) -> bool:
    return max(a_start, b_start) < min(a_end, b_end)


def evaluate_case(
    tc: VietnameseTestCase,
    predicted_spans: list[PredictedSpan],
) -> dict[str, object]:
    """Evaluate predicted spans against expected PII entities and non-PII currency strings."""
    matched_expected: list[tuple[ExpectedSpan, PredictedSpan | None, bool]] = []
    for exp in tc.expected_spans:
        exp_start = tc.text.index(exp.text)
        exp_end = exp_start + len(exp.text)
        overlapping = [
            p for p in predicted_spans if _spans_overlap(exp_start, exp_end, p.start, p.end)
        ]
        best = overlapping[0] if overlapping else None
        label_ok = bool(best and best.label in exp.accepted_labels)
        matched_expected.append((exp, best, label_ok))

    false_positive_currencies: list[tuple[str, PredictedSpan]] = []
    for neg in tc.non_pii_spans:
        neg_start = tc.text.index(neg)
        neg_end = neg_start + len(neg)
        for p in predicted_spans:
            if _spans_overlap(neg_start, neg_end, p.start, p.end):
                false_positive_currencies.append((neg, p))

    # Apply type-based partial redaction using predicted spans
    redacted_text = tc.text
    for s in sorted(predicted_spans, key=lambda s: -s.start):
        rep = partial_redact_span(tc.text[s.start : s.end], s.label)
        redacted_text = redacted_text[: s.start] + rep + redacted_text[s.end :]

    unredacted_leaks = [exp.text for exp in tc.expected_spans if exp.text in redacted_text]
    corrupted_currencies = [neg for neg in tc.non_pii_spans if neg not in redacted_text]

    return {
        "id": tc.id,
        "matched_expected": matched_expected,
        "false_positive_currencies": false_positive_currencies,
        "redacted_text": redacted_text,
        "unredacted_leaks": unredacted_leaks,
        "corrupted_currencies": corrupted_currencies,
        "passed": (
            all(ok for _, _, ok in matched_expected)
            and not false_positive_currencies
            and not unredacted_leaks
            and not corrupted_currencies
        ),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Run 60 Vietnamese PII-Tracer evaluation cases.")
    parser.add_argument("--endpoint", default="http://oracle-vps-arm-1:8980")
    parser.add_argument("--model", default="pii-tracer")
    parser.add_argument("--threshold", type=float, default=None)
    parser.add_argument("--no-postprocess", action="store_true", help="Disable span post-processing")
    parser.add_argument("--show-redacted", action="store_true", help="Print partially redacted text for all cases")
    parser.add_argument("--validate-only", action="store_true", help="Only validate dataset structure")
    args = parser.parse_args()

    validate_test_definitions()
    if args.validate_only:
        print(f"Validated {len(ALL_TEST_CASES)} test cases successfully.")
        return

    client = PiiTracerClient(endpoint=args.endpoint, model=args.model)
    passed_count = 0
    cccd_exact_count = 0
    total_cccd = 0
    sample_ids = {
        "VI-01", "VI-11", "VI-21", "VI-22", "VI-23", "VI-25", "VI-28",
        "EN-VI-01", "EN-VI-06", "EN-VI-07", "EN-VI-16", "EN-VI-23", "EN-VI-24", "EN-VI-28",
    }

    for tc in ALL_TEST_CASES:
        spans, sensitivity = client.predict(
            tc.text,
            threshold=args.threshold,
            postprocess=not args.no_postprocess,
        )
        res = evaluate_case(tc, spans)
        status = "PASS" if res["passed"] else "FAIL"
        if res["passed"]:
            passed_count += 1

        for exp, pred, _ in res["matched_expected"]:  # type: ignore[union-attr]
            if exp.category == "cccd":
                total_cccd += 1
                if pred and pred.label == "cccd":
                    cccd_exact_count += 1

        print(f"[{status}] {tc.id} ({tc.language_mode}, {tc.difficulty}, {tc.address_format}) sens={sensitivity:.3f}")
        if args.show_redacted or tc.id in sample_ids or not res["passed"]:
            print(f"  REDACTED: {res['redacted_text']}")
        for exp, pred, ok in res["matched_expected"]:  # type: ignore[union-attr]
            if not ok:
                pred_str = f"{pred.label}:{tc.text[pred.start:pred.end]!r}" if pred else "NONE"
                print(f"  MISS [{exp.category}] expected={exp.text!r} got={pred_str}")
        for neg, fp in res["false_positive_currencies"]:  # type: ignore[union-attr]
            print(f"  FP_CURRENCY {neg!r} tagged as {fp.label}:{tc.text[fp.start:fp.end]!r}")
        for leak in res["unredacted_leaks"]:  # type: ignore[union-attr]
            print(f"  LEAK {leak!r}")
        for corr in res["corrupted_currencies"]:  # type: ignore[union-attr]
            print(f"  CORRUPTED_CURRENCY {corr!r}")

    print(
        f"\nSummary: {passed_count}/{len(ALL_TEST_CASES)} cases passed full strict + partial-redaction check "
        f"(CCCD explicitly labeled 'cccd': {cccd_exact_count}/{total_cccd})."
    )


if __name__ == "__main__":
    main()
