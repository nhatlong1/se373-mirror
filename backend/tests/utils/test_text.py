"""Tests for utils/text.py: NFC/whitespace normalisation, folding, tokenising,
number extraction, normalising phone numbers/codes, and masking phone numbers.
"""

import unicodedata

import pytest

from utils.text import (
    contains_phrase,
    fold,
    mask_args,
    mask_phone,
    mask_phones,
    nfc,
    norm_num,
    normalize_code,
    normalize_phone,
    numbers,
    squash,
    words,
)


def test_nfc_and_squash_normalise_unicode_and_whitespace():
    decomposed = unicodedata.normalize("NFD", "Hồng   Đỏ\n\tĐà  Lạt")
    assert nfc(decomposed) == "Hồng   Đỏ\n\tĐà  Lạt"
    assert nfc("") == ""
    assert squash(decomposed) == "Hồng Đỏ Đà Lạt"


def test_norm_num_and_numbers_extract_figures():
    assert norm_num("350.000") == "350000"
    assert norm_num("1,5") == "15"
    assert numbers("Giá 350.000đ, giảm 10% từ 15/10") == {"350000", "10", "15"}


def test_fold_removes_vietnamese_accents_and_case():
    assert fold("Hồng Đỏ Đà Lạt") == "hong do da lat"
    assert fold("Đồng Tiền") == "dong tien"
    assert fold("whey Protein") == "whey protein"
    assert fold("đổi trả") == "doi tra"
    assert fold("QĐ-01") == "qd-01"
    assert fold("Chính sách đổi trả") == "chinh sach doi tra"


def test_fold_comprehensive_vietnamese_diacritics():
    assert fold("Ăn quả nhớ kẻ trồng cây") == "an qua nho ke trong cay"
    assert fold("Ước mơ tuổi trẻ") == "uoc mo tuoi tre"
    assert fold("Kỳ nghỉ hè ở Phú Quốc") == "ky nghi he o phu quoc"
    assert fold("Nguyễn Trãi, Ba Đình, Hà Nội") == "nguyen trai, ba dinh, ha noi"
    assert fold("Đ đ Ơ ơ Ư ư Ă ă Â â Ê ê Ô ô") == "d d o o u u a a a a e e o o"
    assert fold("") == ""


def test_words_keeps_accents_and_drops_punctuation():
    assert words("Ok, huỷ đi!") == ["ok", "huỷ", "đi"]


def test_contains_phrase_matches_in_order():
    tokens = words("đổi size 41 sang 42 và hỏi phí ship ra Huế")
    assert contains_phrase(tokens, "phí ship")
    assert not contains_phrase(tokens, "ship phí")


def test_normalize_phone_handles_spaces_and_84():
    assert normalize_phone("0912 345 678") == "0912345678"
    assert normalize_phone("+84912345678") == "0912345678"
    with pytest.raises(ValueError):
        normalize_phone("0912")


def test_normalize_code():
    assert normalize_code(" tv 2003 ") == "TV2003"
    assert normalize_code("ms0001") == "MS0001"


def test_mask_phone_matches_contract_format():
    assert mask_phone("0905678123") == "0905 xxx 123"


def test_mask_phones_masks_embedded_numbers():
    text = "SĐT của tôi là 0905 678 123, nhắn giúp nhé"
    assert "0905 xxx 123" in mask_phones(text)
    assert "678" not in mask_phones(text).split("xxx")[1]


def test_mask_args_masks_nested_customer_phone():
    args = {
        "customer": {"phone": "0912345678", "full_name": "An"},
        "note": "gọi 0912 345 678",
    }
    out = mask_args(args)
    assert out["customer"]["phone"] == "0912 xxx 678"
    assert out["customer"]["full_name"] == "An"
    assert "0912 xxx 678" in out["note"]
