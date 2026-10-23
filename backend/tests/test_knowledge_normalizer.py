"""Unit tests for document normalisation engine."""

from pathlib import Path

import openpyxl
import pytest

from services.knowledge.normalizer import DocumentNormalizer


def test_markdown_normalization(tmp_path: Path):
    """Verify Markdown file is read as text."""
    test_file = tmp_path / "test.md"
    test_file.write_text("# Gioi Thieu\n\nNoi dung gioi thieu tieng Viet.", encoding="utf-8")
    normalizer = DocumentNormalizer()
    text = normalizer.normalize_markdown(test_file)
    assert text == "# Gioi Thieu\n\nNoi dung gioi thieu tieng Viet."


def test_html_normalization(tmp_path: Path):
    """Verify HTML file conversion to Markdown."""
    test_file = tmp_path / "test.html"
    test_file.write_text(
        """
        <html>
          <head><title>Test Care Guide</title></head>
          <body>
            <h1>Huong Dan Cham Soc Hoa</h1>
            <p>Cat cheo goc 1-2 cm duoi voi nuoc.</p>
          </body>
        </html>
        """,
        encoding="utf-8",
    )
    normalizer = DocumentNormalizer()
    md = normalizer.normalize_html(test_file)
    assert "Huong Dan Cham Soc Hoa" in md
    assert "Cat cheo goc" in md


def test_xlsx_normalization(tmp_path: Path):
    """Verify multi-sheet XLSX file is converted to CSV text per sheet."""
    wb = openpyxl.Workbook()
    ws1 = wb.active
    ws1.title = "Goi_Dinh_Ky"
    ws1.append(["Goi", "Gia"])
    ws1.append(["Tuan", 260000])

    ws2 = wb.create_sheet("Goi_Su_Kien")
    ws2.append(["SuKien", "Gia"])
    ws2.append(["Cuoi", 8900000])

    test_file = tmp_path / "test.xlsx"
    wb.save(test_file)

    normalizer = DocumentNormalizer()
    sheets = normalizer.normalize_xlsx(test_file)
    assert len(sheets) == 2
    assert sheets[0][0] == "Goi_Dinh_Ky"
    assert "Goi,Gia" in sheets[0][1]
    assert "Tuan,260000" in sheets[0][1]

    assert sheets[1][0] == "Goi_Su_Kien"
    assert "SuKien,Gia" in sheets[1][1]
    assert "Cuoi,8900000" in sheets[1][1]
