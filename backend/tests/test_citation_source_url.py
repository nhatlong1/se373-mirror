"""Tests for business-configured document source URLs and structured chat citations."""

from __future__ import annotations

import pytest

from agents.orchestrator.review_store import Review, ReviewStore, new_review_id
from api.v1.endpoints.chat import _to_chat_citations
from services.knowledge.citation import dedupe_citations, format_citations
from services.knowledge.schemas import normalize_source_url


def test_normalize_source_url_accepts_http_and_https() -> None:
    assert normalize_source_url(" https://shop.example.com/policy ") == "https://shop.example.com/policy"
    assert normalize_source_url("http://example.vn/faq?a=1") == "http://example.vn/faq?a=1"
    assert normalize_source_url("") is None
    assert normalize_source_url("   ") is None
    assert normalize_source_url(None) is None


@pytest.mark.parametrize(
    "bad_url",
    [
        "javascript:alert(1)",
        "data:text/html,<h1>hi</h1>",
        "ftp://example.com/file.pdf",
        "example.com/no-scheme",
        "https://",
    ],
)
def test_normalize_source_url_rejects_unsafe_or_invalid_urls(bad_url: str) -> None:
    with pytest.raises(ValueError):
        normalize_source_url(bad_url)


def test_dedupe_and_format_citations_enriches_source_urls() -> None:
    raw = [
        {
            "doc_id": "policy/returns.md",
            "title": "Chính sách đổi trả",
            "section": "Chính sách đổi trả > Hoàn tiền",
            "quote": "Đổi trả trong 7 ngày.",
        },
        {
            "doc_id": "internal/faq.md",
            "title": "FAQ nội bộ",
            "section": "FAQ nội bộ",
            "quote": "Áp dụng toàn quốc.",
        },
    ]
    urls = {"policy/returns.md": "https://shop.example.com/doi-tra"}

    enriched = dedupe_citations(raw, urls)
    assert len(enriched) == 2
    assert enriched[0]["index"] == 1
    assert enriched[0]["section"] == "Hoàn tiền"
    assert enriched[0]["source_url"] == "https://shop.example.com/doi-tra"
    assert enriched[1]["index"] == 2
    assert enriched[1]["source_url"] is None

    footer = format_citations(enriched)
    assert "[1] Chính sách đổi trả · Hoàn tiền (https://shop.example.com/doi-tra)" in footer
    assert "[2] FAQ nội bộ" in footer
    assert "None" not in footer


def test_review_store_persists_structured_citations() -> None:
    store = ReviewStore(":memory:")
    cites = [
        {
            "index": 1,
            "doc_id": "policy/returns.md",
            "title": "Chính sách đổi trả",
            "section": "Hoàn tiền",
            "quote": "Đổi trả trong 7 ngày.",
            "source_url": "https://shop.example.com/doi-tra",
        }
    ]
    rid = new_review_id()
    store.create(
        Review(
            review_id=rid,
            workspace_id="moc-mien-florist",
            session_id="sess-1",
            run_id="run-1",
            customer_message="Đổi trả sao shop?",
            draft_reply="Đổi trả trong 7 ngày ạ.",
            reason="refund_request",
            citations=cites,
        )
    )
    loaded = store.get(rid)
    assert loaded is not None
    assert loaded.citations == cites

    chat_cites = _to_chat_citations(loaded.citations)
    assert len(chat_cites) == 1
    assert chat_cites[0].source_url == "https://shop.example.com/doi-tra"
