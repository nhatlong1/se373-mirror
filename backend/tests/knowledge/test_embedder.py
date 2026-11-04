"""Tests for KnowledgeEmbedder and sparse text preparation."""

import unicodedata
from unittest.mock import MagicMock, patch

from services.knowledge.embedder import KnowledgeEmbedder, prepare_sparse_text
from services.knowledge.schemas import SparseVector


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


class RecordingSparseModel:
    """Recording fake sparse embedding model to verify input arguments."""

    def __init__(self) -> None:
        self.embedded_texts: list[list[str]] = []
        self.query_texts: list[str] = []

    def embed(self, texts: list[str]) -> list[MagicMock]:
        self.embedded_texts.append(list(texts))
        return [
            MagicMock(indices=[101], values=[1.0])
            for _ in texts
        ]

    def query_embed(self, query: str) -> list[MagicMock]:
        self.query_texts.append(query)
        return [MagicMock(indices=[202], values=[1.0])]


def test_default_encoder_constructed_with_disable_stemmer():
    with patch("fastembed.SparseTextEmbedding") as mock_sparse_cls:
        KnowledgeEmbedder(
            endpoint_url="http://fake-embed:8000/v1",
            model_name="fake-model",
            api_key="fake-key",
        )
        mock_sparse_cls.assert_called_once_with("Qdrant/bm25", disable_stemmer=True)


def test_embed_sparse_texts_passes_prepared_text():
    recording_model = RecordingSparseModel()
    embedder = KnowledgeEmbedder(
        endpoint_url="http://fake-embed:8000/v1",
        model_name="fake-model",
        api_key="fake-key",
        sparse_model=recording_model,
    )

    embedder.embed_sparse_texts(["(SP-001).", "đổi trả"])

    assert len(recording_model.embedded_texts) == 1
    assert recording_model.embedded_texts[0] == [
        prepare_sparse_text("(SP-001)."),
        prepare_sparse_text("đổi trả"),
    ]


def test_embed_sparse_query_passes_prepared_text_and_returns_sparse_vector():
    recording_model = RecordingSparseModel()
    embedder = KnowledgeEmbedder(
        endpoint_url="http://fake-embed:8000/v1",
        model_name="fake-model",
        api_key="fake-key",
        sparse_model=recording_model,
    )

    vec = embedder.embed_sparse_query("SP-001")

    assert len(recording_model.query_texts) == 1
    assert recording_model.query_texts[0] == prepare_sparse_text("SP-001")
    assert isinstance(vec, SparseVector)
    assert vec.indices == [202]
    assert vec.values == [1.0]


def test_sparse_encoding_doc_and_query_share_sp001_token_id():
    embedder = KnowledgeEmbedder(
        endpoint_url="http://fake-embed:8000/v1",
        model_name="fake-model",
        api_key="fake-key",
    )
    doc_vec = embedder.embed_sparse_texts(["SP-001"])[0]
    query_vec = embedder.embed_sparse_query("SP001")

    shared = set(doc_vec.indices).intersection(set(query_vec.indices))
    assert len(shared) > 0

