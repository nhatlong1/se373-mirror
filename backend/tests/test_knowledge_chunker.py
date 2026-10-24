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


def test_markdown_chunking_with_yaml_frontmatter(sample_doc_meta):
    """Verify that YAML frontmatter is stripped and does not contaminate chunk text or headers."""
    chunker = StructureAwareChunker(max_chunk_chars=500)
    markdown_text = """---
doc_id: MM-01
title: Chính Sách Hoa Tươi
category: policy
---

# Chính Sách Hoa Tươi
Nội dung chính của chính sách.
"""
    chunks = chunker.chunk_markdown(sample_doc_meta, markdown_text)
    assert len(chunks) == 1
    chunk = chunks[0]
    assert "---" not in chunk.text
    assert "doc_id: MM-01" not in chunk.text
    assert "Nội dung chính" in chunk.text
    # Document metadata should be enriched from frontmatter if available
    assert chunk.metadata.doc_id == "MM-01"


def test_markdown_chunking_preserves_atomic_tables(sample_doc_meta):
    """Verify that Markdown tables are preserved intact as atomic blocks without mid-table bisection."""
    chunker = StructureAwareChunker(max_chunk_chars=150)
    markdown_text = """# Bảng Vi Phạm

Đoạn văn mở đầu giới thiệu về quy định vi phạm trong phòng tập.

| Mức độ | Hành vi vi phạm | Hình thức xử lý |
|---|---|---|
| Mức 1 | Không mang khăn | Nhắc nhở |
| Mức 2 | Quát tháo gây rối | Cảnh cáo bằng văn bản |
| Mức 3 | Phá hoại máy móc | Khóa thẻ vĩnh viễn |
"""
    chunks = chunker.chunk_markdown(sample_doc_meta, markdown_text)
    # The table must be contained wholly within a chunk, with all rows together
    table_chunks = [c for c in chunks if "| Mức độ |" in c.text]
    assert len(table_chunks) == 1
    table_text = table_chunks[0].text
    assert "| Mức 1 |" in table_text
    assert "| Mức 2 |" in table_text
    assert "| Mức 3 |" in table_text


def test_markdown_chunking_preserves_atomic_code_block(sample_doc_meta):
    """Verify that fenced code blocks are preserved intact as atomic units."""
    chunker = StructureAwareChunker(max_chunk_chars=120)
    markdown_text = """# Cấu Hình API

```python
import os
def get_env():
    return os.getenv("API_KEY")
```
"""
    chunks = chunker.chunk_markdown(sample_doc_meta, markdown_text)
    assert len(chunks) == 1
    assert "```python" in chunks[0].text
    assert 'return os.getenv("API_KEY")' in chunks[0].text


def test_markdown_chunking_oversized_table_emitted_intact(sample_doc_meta):
    """Verify that a single table exceeding max_chunk_chars is emitted intact rather than sliced."""
    chunker = StructureAwareChunker(max_chunk_chars=80)
    markdown_text = """# Bảng Dài

| Cột 1 | Cột 2 | Cột 3 | Cột 4 |
|---|---|---|---|
| Dữ liệu cực kỳ dài dòng vượt quá giới hạn 80 ký tự | Giá trị A | Giá trị B | Giá trị C |
| Hàng thứ hai cũng rất dài và chứa nhiều thông tin chi tiết | Giá trị D | Giá trị E | Giá trị F |
"""
    chunks = chunker.chunk_markdown(sample_doc_meta, markdown_text)
    assert len(chunks) == 1
    assert "Dữ liệu cực kỳ dài dòng" in chunks[0].text
    assert "Hàng thứ hai cũng rất dài" in chunks[0].text


def test_markdown_chunking_preserves_paragraph_starting_with_hash_digit(sample_doc_meta):
    """Verify that paragraphs starting with # but without space (e.g. #1) are not treated as headings."""
    chunker = StructureAwareChunker(max_chunk_chars=500)
    markdown_text = """# Section 1

Normal text in section 1.

# Section 2

#1 priority is customer satisfaction.

# Section 3

Support hotline is 1900-1234.
"""
    chunks = chunker.chunk_markdown(sample_doc_meta, markdown_text)
    assert len(chunks) == 3
    section_names = [c.metadata.section for c in chunks]
    assert any("Section 2" in s for s in section_names)
    sec2_chunk = next(c for c in chunks if "Section 2" in c.metadata.section)
    assert "#1 priority is customer satisfaction." in sec2_chunk.text


def test_markdown_chunking_supports_setext_heading(sample_doc_meta):
    """Verify that Setext headings (= and -) are recognized as structural section delimiters."""
    chunker = StructureAwareChunker(max_chunk_chars=500)
    markdown_text = """Document Title
==============

Introductory text under title.

Subheading Section
------------------

Content under subheading section.
"""
    chunks = chunker.chunk_markdown(sample_doc_meta, markdown_text)
    assert len(chunks) == 2
    sections = [c.metadata.section for c in chunks]
    assert any("Document Title" in s for s in sections)
    assert any("Document Title > Subheading Section" in s for s in sections)

