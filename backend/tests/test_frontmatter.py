"""Unit tests for YAML frontmatter extraction and cleaning."""

import mistletoe
from mistletoe.block_token import Heading, SetextHeading, ThematicBreak

from services.knowledge.frontmatter import extract_and_strip_frontmatter


class TestFrontmatterExtraction:
    """Tests verifying regex-based frontmatter extraction and AST cleanliness."""

    def test_extract_and_strip_standard_yaml_frontmatter(self) -> None:
        """Verify extraction of standard YAML frontmatter fields and clean body."""
        raw_md = (
            "---\n"
            "doc_id: MM-KB-01\n"
            "title: Giới thiệu Mộc Miên Florist\n"
            "category: gioi_thieu\n"
            "updated: 2026-10-01\n"
            "version: 1.2.0\n"
            "---\n\n"
            "# Giới thiệu Mộc Miên Florist\n\n"
            "Mộc Miên Florist là thương hiệu hoa tươi cao cấp."
        )

        cleaned_md, meta = extract_and_strip_frontmatter(raw_md)

        assert meta.get("doc_id") == "MM-KB-01"
        assert meta.get("title") == "Giới thiệu Mộc Miên Florist"
        assert meta.get("category") == "gioi_thieu"
        assert meta.get("updated") == "2026-10-01"
        assert meta.get("version") == "1.2.0"

        assert cleaned_md.startswith("# Giới thiệu Mộc Miên Florist")
        assert "doc_id: MM-KB-01" not in cleaned_md

    def test_stripped_markdown_avoids_mistletoe_setext_heading(self) -> None:
        """Verify stripping frontmatter prevents Mistletoe from creating SetextHeading Level 2."""
        raw_md = (
            "---\n"
            "doc_id: MM-KB-01\n"
            "title: Giới thiệu\n"
            "---\n\n"
            "# Tiêu đề chính\n\n"
            "Đoạn văn."
        )

        # Raw markdown parsed by mistletoe creates ThematicBreak and SetextHeading
        raw_doc = mistletoe.Document(raw_md)
        assert any(isinstance(child, (ThematicBreak, SetextHeading)) for child in (raw_doc.children or []))

        # Cleaned markdown parsed by mistletoe contains only Heading (level 1) and Paragraph
        cleaned_md, _ = extract_and_strip_frontmatter(raw_md)
        clean_doc = mistletoe.Document(cleaned_md)
        assert not any(isinstance(child, (ThematicBreak, SetextHeading)) for child in (clean_doc.children or []))
        headings = [child for child in (clean_doc.children or []) if isinstance(child, Heading)]
        assert len(headings) == 1
        assert headings[0].level == 1

    def test_extract_without_frontmatter_preserves_text(self) -> None:
        """Verify text without YAML frontmatter returns unchanged body and empty meta dict."""
        raw_md = (
            "# Chính sách đổi trả\n\n"
            "Áp dụng trong vòng 24 giờ kể từ khi nhận hoa."
        )

        cleaned_md, meta = extract_and_strip_frontmatter(raw_md)
        assert cleaned_md == raw_md
        assert meta == {}

    def test_non_yaml_quote_metadata_preserved_intact(self) -> None:
        """Verify top-of-file quote metadata (> Cập nhật: ...) is preserved as a Quote block."""
        raw_md = (
            "> Cập nhật: 19/10/2026 | Phiên bản: 1.2 | Áp dụng: Toàn hệ thống\n\n"
            "# Nội quy phòng tập\n\n"
            "Hội viên phải mang khăn tập."
        )

        cleaned_md, meta = extract_and_strip_frontmatter(raw_md)
        assert cleaned_md == raw_md
        assert meta == {}

        doc = mistletoe.Document(cleaned_md)
        from mistletoe.block_token import Quote
        assert any(isinstance(child, Quote) for child in (doc.children or []))

    def test_extract_yaml_frontmatter_nested_quotes_and_comments(self) -> None:
        """Verify YAML frontmatter preserves nested quotes, handles comments, and numeric fields."""
        raw_md = (
            "---\n"
            "doc_id: 101\n"
            "title: \"Chính sách 'Đặc biệt'\"\n"
            "version: '2.0.0'\n"
            "category: policy # important category\n"
            "---\n\n"
            "# Nội dung"
        )
        cleaned_md, meta = extract_and_strip_frontmatter(raw_md)
        assert meta["doc_id"] == "101"
        assert meta["title"] == "Chính sách 'Đặc biệt'"
        assert meta["version"] == "2.0.0"
        assert meta["category"] == "policy"
        assert cleaned_md.startswith("# Nội dung")
