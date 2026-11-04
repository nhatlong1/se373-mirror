"""Tests for KnowledgeEmbedder and sparse text preparation."""

import unicodedata

from services.knowledge.embedder import prepare_sparse_text


def test_prepare_sparse_text_nfc_and_lowercasing():
    # Decomposed NFD string
    nfd_text = unicodedata.normalize("NFD", "HỒNG ĐỎ")
    prepared = prepare_sparse_text(nfd_text)
    # Must be NFC normalized and lowercased
    assert unicodedata.is_normalized("NFC", prepared)
    assert "hồng" in prepared
    assert "đỏ" in prepared
    assert "hong" in prepared
    assert "do" in prepared


def test_prepare_sparse_text_outer_punctuation_stripped_before_span_expansion():
    # "(SP-001)." should extract span "sp-001" and append compacted "sp001"
    prepared = prepare_sparse_text("(SP-001).")
    assert "sp001" in prepared
    # Outer punctuation remains in base text or tokens
    assert "(sp-001)." in prepared or "sp-001" in prepared


def test_prepare_sparse_text_underscore_split_like_dash_and_subtokens_kept():
    # "SP_001" yields sub-tokens "sp" and "001" and compacted "sp001"
    prepared = prepare_sparse_text("SP_001")
    tokens = prepared.split()
    assert "sp" in tokens
    assert "001" in tokens
    assert "sp001" in tokens


def test_prepare_sparse_text_accent_folded_form_appended():
    # "đổi trả" gives "đổi", "doi", "trả", "tra"; "đ" folds to "d"
    prepared = prepare_sparse_text("đổi trả")
    tokens = prepared.split()
    assert "đổi" in tokens
    assert "doi" in tokens
    assert "trả" in tokens
    assert "tra" in tokens


def test_prepare_sparse_text_compacted_form_for_internal_separators():
    # Identifier tokens with internal "-", "/", ".", "_"
    prepared_dash = prepare_sparse_text("SP-001")
    assert "sp001" in prepared_dash.split()

    prepared_slash = prepare_sparse_text("DOC/2026")
    assert "doc2026" in prepared_slash.split()

    prepared_dot = prepare_sparse_text("v1.0")
    assert "v10" in prepared_dot.split()


def test_prepare_sparse_text_combined_accent_folded_and_compacted():
    # "QĐ-01" gives "qd01"
    prepared_qd = prepare_sparse_text("QĐ-01")
    tokens_qd = prepared_qd.split()
    assert "qd01" in tokens_qd

    # "đổi-trả" gives "doitra"
    prepared_dt = prepare_sparse_text("đổi-trả")
    tokens_dt = prepared_dt.split()
    assert "doitra" in tokens_dt


def test_prepare_sparse_text_without_diacritics_or_separators_unchanged():
    assert prepare_sparse_text("hello world") == "hello world"
    assert prepare_sparse_text("simple text 123") == "simple text 123"


def test_prepare_sparse_text_empty_and_whitespace():
    assert prepare_sparse_text("") == ""
    assert prepare_sparse_text("   ") == "   "
