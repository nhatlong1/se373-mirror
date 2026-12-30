"""Unit tests for Knowledge Service citation formatting and verification (`services.knowledge.citation`)."""

from __future__ import annotations

from services.knowledge.citation import (
    CitationVerifier,
    CitedAnswerDraft,
    DraftCitation,
    display_section,
    format_citations,
    format_sources,
    match_quote,
    repair_quote,
    strip_cite_marks,
    unsupported_numbers,
)
from services.knowledge.schemas import ChunkMetadata, DocType, RetrievedChunk


def _hit(
    doc_id: str,
    title: str,
    location: str,
    text: str,
    chunk_index: int = 0,
    doc_type: DocType = DocType.MARKDOWN,
) -> RetrievedChunk:
    return RetrievedChunk(
        similarity=0.85,
        fused_rank=0,
        chunk_metadata=ChunkMetadata(
            doc_id=doc_id,
            content_sha256="a" * 64,
            version=1,
            title=title,
            doc_type=doc_type,
            location=location,
            heading_path=[location],
            chunk_index=chunk_index,
            chunk_count=1,
            embedding_model="test-model",
            indexed_at="2026-11-11T00:00:00Z",
            page_content=text,
        ),
    )


def test_quote_matching_repair_and_unsupported_numbers():
    src = "Huỷ trước 30 ngày: hoàn 100% cọc.\nHuỷ trước 15–29 ngày: hoàn 50% cọc."
    q = match_quote("Huỷ trước 30 ngày:   hoàn 100% cọc.", src)
    assert q and q in src and "100%" in q
    assert match_quote("hoàn toàn miễn phí", src) is None
    repaired = repair_quote("huỷ trước 15 ngày hoàn 50%", "Dạ hoàn 50% cọc ạ", src)
    assert repaired is not None and repaired.startswith("Huỷ trước 15–29")
    assert unsupported_numbers("Dạ hoàn 50% ạ", [src]) == []
    assert unsupported_numbers("Dạ hoàn 70% ạ", [src]) == ["70"]
    assert unsupported_numbers("Còn 20 ngày thì hoàn 50%", [src], "Còn 20 ngày nữa") == []


def test_display_section_and_format_citations():
    assert display_section("Giới thiệu Mộc Miên Florist", "Giới thiệu Mộc Miên Florist > Chi nhánh") == "Chi nhánh"
    assert display_section("Bảng giá", "Bảng giá") == ""
    assert display_section("Bảng giá", "Phụ phí") == "Phụ phí"
    line = format_citations(
        [
            {
                "title": "Giới thiệu Mộc Miên Florist",
                "section": "Giới thiệu Mộc Miên Florist > Chi nhánh",
            }
        ]
    )
    assert line == "\n\nNguồn:\n[1] Giới thiệu Mộc Miên Florist · Chi nhánh"


def test_format_citations_dedupes():
    c = {"doc_id": "a.md", "title": "Chính sách", "section": "Đổi trả"}
    assert format_citations([c, dict(c)]) == "\n\nNguồn:\n[1] Chính sách · Đổi trả"


def test_format_sources_and_strip_cite_marks():
    sources = [
        (1, "Bảng giá", "Bảng giá", "BH01,Bó Nắng Sớm,350000"),
        (2, "Chính sách", "Đổi trả", "Đổi trả trong 24h."),
    ]
    formatted = format_sources(sources)
    assert "[1] Bảng giá\nBH01,Bó Nắng Sớm,350000" in formatted
    assert "[2] Chính sách — Đổi trả\nĐổi trả trong 24h." in formatted
    assert strip_cite_marks("Dạ giá 350.000đ ạ [1, 2].") == "Dạ giá 350.000đ ạ."


def test_citation_verifier_verify_draft():
    verifier = CitationVerifier()
    src = "BH01,Bó Nắng Sớm,350000"
    hit = _hit("25-bang-gia-san-pham.csv", "Bảng giá sản phẩm", "Bảng giá sản phẩm", src)
    by_num = {1: (hit, src)}

    valid_draft = CitedAnswerDraft(
        answerable=True,
        answer="Dạ bó Nắng Sớm giá 350000đ ạ [1].",
        citations=[DraftCitation(source=1, quote="BH01,Bó Nắng Sớm,350000")],
    )
    res = verifier.verify_draft(valid_draft, by_num, question="Bó Nắng Sớm giá bao nhiêu?")
    assert res.is_valid is True
    assert "[1]" not in res.answer
    assert res.citations == [
        {
            "doc_id": "25-bang-gia-san-pham.csv",
            "title": "Bảng giá sản phẩm",
            "section": "Bảng giá sản phẩm",
            "chunk_index": 0,
            "quote": "BH01,Bó Nắng Sớm,350000",
        }
    ]

    invalid_draft = CitedAnswerDraft(
        answerable=True,
        answer="Dạ bó Nắng Sớm giá 300000đ ạ.",
        citations=[DraftCitation(source=1, quote="BH01,Bó Nắng Sớm,350000")],
    )
    bad_res = verifier.verify_draft(invalid_draft, by_num, question="Bó Nắng Sớm giá bao nhiêu?")
    assert bad_res.is_valid is False
    assert any("300000" in err for err in bad_res.errors)


def test_csv_commas_are_field_separators_for_numeric_grounding():
    src = "plan_id,plan_name,duration_days,price_vnd\nDAY01,Vé Ngày,1,150000,150000,no"
    hit = _hit(
        "membership_plans.csv",
        "membership_plans.csv",
        "membership_plans.csv",
        src,
        doc_type=DocType.CSV,
    )
    draft = CitedAnswerDraft(
        answerable=True,
        answer="Dạ, vé ngày DAY01 có giá 150.000đ ạ.",
        citations=[DraftCitation(source=1, quote="DAY01,Vé Ngày,1,150000,150000,no")],
    )
    res = CitationVerifier().verify_draft(draft, {1: (hit, src)}, question="Giá vé ngày?")
    assert res.is_valid is True, res.errors


def test_verify_draft_rejects_mixed_valid_and_nonexistent_source():
    src = "BH01,Bó Nắng Sớm,350000"
    hit = _hit("25-bang-gia-san-pham.csv", "Bảng giá sản phẩm", "Bảng giá sản phẩm", src)
    draft = CitedAnswerDraft(
        answerable=True,
        answer="Dạ bó Nắng Sớm giá 350000đ ạ.",
        citations=[
            DraftCitation(source=1, quote="BH01,Bó Nắng Sớm,350000"),
            DraftCitation(source=99, quote="nguồn không tồn tại"),
        ],
    )
    res = CitationVerifier().verify_draft(draft, {1: (hit, src)}, question="Bó Nắng Sớm giá bao nhiêu?")
    assert res.is_valid is False
    assert any("[99]" in err for err in res.errors)


def test_verify_draft_rejects_mixed_valid_and_non_verbatim_quote():
    src_policy = "Huỷ trước 30 ngày: hoàn 100% cọc."
    src_other = "Cửa hàng mở cửa vào sáng thứ hai."
    hit_policy = _hit("policy.md", "Chính sách huỷ", "Hoàn cọc", src_policy)
    hit_other = _hit("hours.md", "Giờ mở cửa", "Giờ mở cửa", src_other)
    draft = CitedAnswerDraft(
        answerable=True,
        answer="Dạ huỷ trước 30 ngày hoàn 100% cọc ạ.",
        citations=[
            DraftCitation(source=1, quote="Huỷ trước 30 ngày: hoàn 100% cọc."),
            DraftCitation(source=2, quote="hoàn tiền không giới hạn"),
        ],
    )
    res = CitationVerifier().verify_draft(
        draft,
        {1: (hit_policy, src_policy), 2: (hit_other, src_other)},
        question="Chính sách huỷ?",
    )
    assert res.is_valid is False
    assert any("nguyên văn" in err for err in res.errors)


def test_citation_verification_logs_rejections_and_unsupported_numbers(caplog):
    """check_citations and verify_draft log structured warnings for rejections without raw customer text."""
    import logging

    src = "BH01,Bó Nắng Sớm,350000"
    src_other = "Cửa hàng mở cửa vào sáng thứ hai."
    hit = _hit("25-bang-gia-san-pham.csv", "Bảng giá sản phẩm", "Bảng giá sản phẩm", src)
    hit_other = _hit("hours.md", "Giờ mở cửa", "Giờ mở cửa", src_other)
    by_num = {1: (hit, src), 2: (hit_other, src_other)}

    draft = CitedAnswerDraft(
        answerable=True,
        answer="Dạ bó Nắng Sớm giá 999999đ ạ.",
        citations=[
            DraftCitation(source=1, quote="BH01,Bó Nắng Sớm,350000"),
            DraftCitation(source=42, quote="secret customer quote text"),
            DraftCitation(source=2, quote="fabricated non-verbatim quote"),
        ],
    )

    with caplog.at_level(logging.WARNING, logger="services.knowledge.citation"):
        caplog.clear()
        res = CitationVerifier().verify_draft(draft, by_num, question="Giá bao nhiêu?")

    assert res.is_valid is False
    reasons = [getattr(r, "reason", None) for r in caplog.records if r.name == "services.knowledge.citation"]
    assert "missing_source" in reasons
    assert "unverified_quote" in reasons
    assert "unsupported_numbers" in reasons
    for rec in caplog.records:
        msg = rec.getMessage()
        assert "secret customer quote text" not in msg
        assert "fabricated non-verbatim quote" not in msg
        assert "999999" not in msg
