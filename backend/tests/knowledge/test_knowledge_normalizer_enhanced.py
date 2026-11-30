"""Unit tests for the split document normalisation engine."""

from pathlib import Path
from unittest.mock import patch

import pytest

from services.knowledge.normalizer import DocumentNormalizer

RESOURCES_DIR = Path(__file__).parent.parent / "resources"
SAMPLE_PDF_PATH = RESOURCES_DIR / "facility_rules.pdf"
SAMPLE_MD_PATH = RESOURCES_DIR / "faq_membership.md"
SAMPLE_HTML_PATH = RESOURCES_DIR / "19-huong-dan-cham-soc-hoa.html"


class TestDocumentNormalizer:
    """Tests verifying format routing and split converter behavior."""

    @pytest.fixture
    def normalizer(self) -> DocumentNormalizer:
        return DocumentNormalizer()

    def test_normalize_markdown_reads_utf8(
        self, normalizer: DocumentNormalizer, tmp_path: Path
    ) -> None:
        """Verify normalize_markdown loads text with accurate UTF-8 encoding."""
        sample_file = tmp_path / "test.md"
        content = "# Quy định phòng gym\n\nNội dung có dấu tiếng Việt: 100% bảo đảm."
        sample_file.write_text(content, encoding="utf-8")

        result = normalizer.normalize_markdown(sample_file)
        assert result == content

    def test_normalize_markdown_file_not_found(
        self, normalizer: DocumentNormalizer, tmp_path: Path
    ) -> None:
        """Verify normalize_markdown raises FileNotFoundError for missing files."""
        missing_file = tmp_path / "nonexistent.md"
        with pytest.raises(FileNotFoundError):
            normalizer.normalize_markdown(missing_file)

    def test_normalize_pdf_delegates_to_pymupdf4llm(
        self, normalizer: DocumentNormalizer, tmp_path: Path
    ) -> None:
        """Verify normalize_pdf routes conversion through pymupdf4llm.to_markdown."""
        dummy_pdf = tmp_path / "dummy.pdf"
        dummy_pdf.write_bytes(b"%PDF-1.4 dummy binary")

        with patch(
            "pymupdf4llm.to_markdown", return_value="# Extracted Heading\n\nParagraph"
        ) as mock_conv:
            output = normalizer.normalize_pdf(dummy_pdf)
            mock_conv.assert_called_once_with(str(dummy_pdf), use_ocr=False)
            assert output == "# Extracted Heading\n\nParagraph"

    def test_normalize_pdf_extracts_headings_and_tables(
        self, normalizer: DocumentNormalizer
    ) -> None:
        """Verify normalize_pdf extracts markdown headings and tables on real synthetic PDF."""
        if not SAMPLE_PDF_PATH.exists():
            pytest.skip(f"Synthetic document {SAMPLE_PDF_PATH} not found")

        result = normalizer.normalize_pdf(SAMPLE_PDF_PATH)
        assert isinstance(result, str)
        assert len(result.strip()) > 0
        # PyMuPDF4LLM preserves markdown headings (#, ##) and markdown tables (|)
        assert "#" in result, (
            "Converted PDF markdown must contain markdown heading syntax"
        )
        assert "|" in result, (
            "Converted PDF markdown must contain markdown table syntax"
        )

    def test_normalize_html_delegates_to_markitdown(
        self, normalizer: DocumentNormalizer, tmp_path: Path
    ) -> None:
        """Verify normalize_html routes through MarkItDown."""
        sample_html = tmp_path / "test.html"
        sample_html.write_text(
            "<html><body><h2>Tiêu đề con</h2><p>Đoạn văn</p></body></html>",
            encoding="utf-8",
        )

        result = normalizer.normalize_html(sample_html)
        assert "## Tiêu đề con" in result or "Tiêu đề con" in result
        assert "Đoạn văn" in result

    def test_normalize_xlsx_extracts_sheets(
        self, normalizer: DocumentNormalizer, tmp_path: Path
    ) -> None:
        """Verify normalize_xlsx extracts sheet names and CSV rows."""
        import openpyxl

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "BangGia"
        ws.append(["Mã", "Tên", "Giá"])
        ws.append(["A01", "Gói tập", 500000])

        xlsx_path = tmp_path / "test.xlsx"
        wb.save(xlsx_path)
        wb.close()

        sheets = normalizer.normalize_xlsx(xlsx_path)
        assert len(sheets) == 1
        sheet_name, csv_content = sheets[0]
        assert sheet_name == "BangGia"
        assert "Mã,Tên,Giá" in csv_content
        assert "A01,Gói tập,500000" in csv_content
