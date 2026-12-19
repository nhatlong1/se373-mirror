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
    assert chat_cites[0].show_quote is True


def test_show_quote_four_matrix_cases_strip_quote_from_payload() -> None:
    """Issue #87: verify all 4 combinations of (source_url, show_quote) at dedupe + API layer."""
    raw = [
        {
            "doc_id": "public-with-quote.md",
            "title": "Chính sách công khai A",
            "section": "Điều kiện",
            "quote": "Nguyên văn công khai A.",
        },
        {
            "doc_id": "public-no-quote.md",
            "title": "Chính sách công khai B",
            "section": "Biểu phí",
            "quote": "Nội dung không được lộ ở API B.",
        },
        {
            "doc_id": "internal-with-quote.md",
            "title": "Sổ tay nội bộ C",
            "section": "Quy trình",
            "quote": "Nguyên văn nội bộ C.",
        },
        {
            "doc_id": "internal-no-quote.md",
            "title": "Sổ tay nội bộ D",
            "section": "Nội bộ",
            "quote": "Bí mật tuyệt đối không được gửi ra ngoài D.",
        },
    ]
    source_urls = {
        "public-with-quote.md": "https://shop.example.com/a",
        "public-no-quote.md": "https://shop.example.com/b",
    }
    show_quote_map = {
        "public-with-quote.md": True,
        "public-no-quote.md": False,
        "internal-with-quote.md": True,
        "internal-no-quote.md": False,
    }

    enriched = dedupe_citations(raw, source_urls, show_quote_map)
    assert len(enriched) == 4

    # Case 1: source_url=yes, show_quote=True
    assert enriched[0]["source_url"] == "https://shop.example.com/a"
    assert enriched[0]["show_quote"] is True
    assert enriched[0]["quote"] == "Nguyên văn công khai A."

    # Case 2: source_url=yes, show_quote=False -> quote stripped
    assert enriched[1]["source_url"] == "https://shop.example.com/b"
    assert enriched[1]["show_quote"] is False
    assert enriched[1]["quote"] == ""

    # Case 3: source_url=no, show_quote=True
    assert enriched[2]["source_url"] is None
    assert enriched[2]["show_quote"] is True
    assert enriched[2]["quote"] == "Nguyên văn nội bộ C."

    # Case 4: source_url=no, show_quote=False -> quote stripped
    assert enriched[3]["source_url"] is None
    assert enriched[3]["show_quote"] is False
    assert enriched[3]["quote"] == ""

    # Defense-in-depth at _to_chat_citations even if an upstream caller passes a non-empty quote with show_quote=False
    forced_raw = [
        *enriched,
        {
            "index": 5,
            "doc_id": "defense-in-depth.md",
            "title": "Tài liệu bảo mật E",
            "section": "Mục E",
            "quote": "Không được lọt ra payload",
            "source_url": None,
            "show_quote": False,
        },
    ]
    chat_cites = _to_chat_citations(forced_raw)
    assert chat_cites[0].quote == "Nguyên văn công khai A."
    assert chat_cites[1].quote == ""
    assert chat_cites[1].show_quote is False
    assert chat_cites[2].quote == "Nguyên văn nội bộ C."
    assert chat_cites[3].quote == ""
    assert chat_cites[3].show_quote is False
    assert chat_cites[4].quote == ""
    assert chat_cites[4].show_quote is False


def test_update_document_metadata_partial_patch_preserves_other_fields(fake_s3) -> None:
    """Issue #87: PATCH show_quote preserves source_url and PATCH source_url preserves show_quote."""
    from services.knowledge.document_store import DocumentStore

    store = DocumentStore(
        endpoint_url="http://fake-s3:8333",
        access_key="fake-key",
        secret_key="fake-secret",  # pragma: allowlist secret
        region_name="us-east-1",
    )
    store._s3 = fake_s3  # type: ignore[assignment]

    store.store_document(
        workspace_id="moc-mien-florist",
        doc_id="policy/test.md",
        version=1,
        filename="test.md",
        content_bytes=b"# Test\nNoi dung test.",
        actor="owner_mocmien",
        source_url="https://shop.example.com/policy",
        show_quote=False,
    )

    urls, quotes = store.get_citation_settings_map("moc-mien-florist")
    assert urls == {"policy/test.md": "https://shop.example.com/policy"}
    assert quotes == {"policy/test.md": False}

    # Partial update: toggle show_quote -> True without wiping source_url
    m1 = store.update_document_metadata(
        "moc-mien-florist",
        "policy/test.md",
        show_quote=True,
        actor="owner_mocmien",
    )
    assert m1.source_url == "https://shop.example.com/policy"
    assert m1.show_quote is True

    # Partial update: clear source_url -> None without wiping show_quote=False
    store.update_document_metadata(
        "moc-mien-florist",
        "policy/test.md",
        show_quote=False,
        actor="owner_mocmien",
    )
    m2 = store.update_document_metadata(
        "moc-mien-florist",
        "policy/test.md",
        source_url=None,
        actor="owner_mocmien",
    )
    assert m2.source_url is None
    assert m2.show_quote is False

    urls2, quotes2 = store.get_citation_settings_map("moc-mien-florist")
    assert urls2 == {}
    assert quotes2 == {"policy/test.md": False}


def test_kb_metadata_and_ingest_endpoints_forward_show_quote() -> None:
    """Issue #87: HTTP PATCH /metadata and POST /ingest properly forward show_quote without clobbering source_url."""
    import io
    from unittest.mock import AsyncMock, MagicMock

    from fastapi.testclient import TestClient

    from api.deps import get_knowledge_service, require_portal_owner
    from main import app
    from schemas.auth import User, UserRole
    from services.knowledge.schemas import (
        DocType,
        DocumentManifest,
        DocumentState,
        OperationHandle,
        OperationKind,
        OperationStatus,
    )

    manifest = DocumentManifest(
        workspace_id="moc-mien-florist",
        doc_id="policy/internal.md",
        doc_key="a" * 64,
        doc_type=DocType.MARKDOWN,
        state=DocumentState.ACTIVE,
        latest_version=1,
        latest_sha256="b" * 64,
        active_version=1,
        active_sha256="b" * 64,
        created_at="2026-12-19T00:00:00Z",
        updated_at="2026-12-19T00:00:00Z",
        source_url="https://shop.example.com/internal",
        show_quote=False,
    )
    svc = MagicMock()
    svc.update_document_metadata = AsyncMock(return_value=manifest)
    svc.ingest_file = AsyncMock(
        return_value=OperationHandle(
            op_id="op_show_quote",
            kind=OperationKind.INGEST,
            workspace_id="moc-mien-florist",
            doc_id="policy/internal.md",
            status=OperationStatus.QUEUED,
            submitted_at="2026-12-19T00:00:00Z",
        )
    )
    owner = User(
        user_id="usr_owner",
        username="owner_mocmien",
        email="owner@mocmien.vn",
        role=UserRole.OWNER,
        full_name="Owner",
        created_at="2026-12-19T00:00:00Z",
    )
    app.dependency_overrides[get_knowledge_service] = lambda: svc
    app.dependency_overrides[require_portal_owner] = lambda: owner
    try:
        client = TestClient(app)

        res = client.patch(
            "/api/v1/kb/documents/policy/internal.md/metadata",
            headers={"X-Workspace-ID": "moc-mien-florist"},
            json={"show_quote": False},
        )
        assert res.status_code == 200
        assert res.json()["show_quote"] is False
        svc.update_document_metadata.assert_awaited_once_with(
            "moc-mien-florist",
            "policy/internal.md",
            source_url=None,
            update_source_url=False,
            show_quote=False,
            actor="owner_mocmien",
        )

        res2 = client.post(
            "/api/v1/kb/documents/ingest",
            headers={"X-Workspace-ID": "moc-mien-florist"},
            files={"file": ("internal.md", io.BytesIO(b"# Internal doc\nBody."), "text/markdown")},
            data={"show_quote": "false"},
        )
        assert res2.status_code == 202
        call_kwargs = svc.ingest_file.await_args.kwargs
        assert call_kwargs["show_quote"] is False
    finally:
        app.dependency_overrides.clear()
