"""Unit tests for structure-aware chunking engine."""

import pytest

from services.knowledge.chunker import StructureAwareChunker
from services.knowledge.schemas import DocType, DocumentMetadata


@pytest.fixture
def sample_doc_meta() -> DocumentMetadata:
    return DocumentMetadata(
        doc_id="DOC-01",
        workspace_id="test-ws",
        title="Chính Sách Đổi Trả",
        uri="test/policy.md",
        doc_type=DocType.MARKDOWN,
    )


def test_markdown_chunking_hierarchy_breadcrumbs(sample_doc_meta):
    """Verify that heading paths are preserved in the chunk metadata 'section' field."""
    chunker = StructureAwareChunker(max_chunk_chars=500)
    markdown_text = """# Chính Sách Đổi Trả

Quy định chung về đổi trả sản phẩm hoa tươi.

## 1. Thời Hạn Đổi Trả

Hoa tươi báo trong 24 giờ. Phụ kiện báo trong 7 ngày.

### 1.1 Hoa Tươi Lỗi

Giao lại trong 3 giờ hoặc hoàn tiền phần lỗi.

## 2. Điều Kiện Từ Chối

Không áp dụng khi hoa bảo quản sai hoặc do ý thích cá nhân.
"""
    chunks = chunker.chunk_markdown(sample_doc_meta, markdown_text)
    assert len(chunks) >= 3

    sections = [c.metadata.section for c in chunks]
    assert any("Chính Sách Đổi Trả > 1. Thời Hạn Đổi Trả" in s for s in sections)
    assert any("1. Thời Hạn Đổi Trả > 1.1 Hoa Tươi Lỗi" in s for s in sections)
    assert any("Chính Sách Đổi Trả > 2. Điều Kiện Từ Chối" in s for s in sections)


def test_tabular_csv_chunking_embeds_header_row():
    """Verify that every tabular CSV chunk strictly embeds the header row."""
    doc_meta = DocumentMetadata(
        doc_id="PRICE-01",
        workspace_id="test-ws",
        title="Bảng Giá Sản Phẩm",
        uri="test/pricing.csv",
        doc_type=DocType.CSV,
    )
    chunker = StructureAwareChunker(table_batch_rows=2)
    csv_text = """sku,ten_san_pham,gia_vnd
BH01,Bo Thuong Thuong,420000
BH02,Bo Hong Phan,550000
BH03,Bo Baby Trang,320000
BH04,Bo Cam Tu Cau,480000
"""
    chunks = chunker.chunk_tabular_csv(doc_meta, csv_text)
    assert len(chunks) == 2

    # Every chunk must have the header row
    for chunk in chunks:
        lines = chunk.text.strip().splitlines()
        assert lines[0] == "sku,ten_san_pham,gia_vnd"
        assert len(lines) == 3  # Header + 2 data rows
        assert chunk.metadata.section == "Bảng Giá Sản Phẩm"


def test_markdown_chunking_skips_empty_adjacent_headings(sample_doc_meta):
    """Verify that adjacent headings without body content do not produce empty chunks."""
    chunker = StructureAwareChunker(max_chunk_chars=500)
    markdown_text = """# Main Document Title
## Section 1 Subheading
Actual content of section 1.
## Section 2 Subheading
Actual content of section 2.
"""
    chunks = chunker.chunk_markdown(sample_doc_meta, markdown_text)
    assert len(chunks) == 2
    # Ensure no chunk contains solely "# Main Document Title"
    for chunk in chunks:
        assert chunk.text.strip() != "# Main Document Title"
        assert "Actual content" in chunk.text
