"""Unit tests for document normalisation engine."""

from pathlib import Path

import openpyxl

from services.knowledge.normalizer import DocumentNormalizer


def test_markdown_normalization(tmp_path: Path):
    """Verify Markdown file is read as text."""
    test_file = tmp_path / "test.md"
    test_file.write_text(
        "# Gioi Thieu\n\nNoi dung gioi thieu tieng Viet.", encoding="utf-8"
    )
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


def test_csv_delimiter_sniffing_semicolon(tmp_path: Path):
    """Verify CSV with semicolon delimiter is detected and normalized to standard CSV (F24)."""
    test_file = tmp_path / "semi.csv"
    test_file.write_text(
        "ma_sp;ten_sp;gia\nSP01;Hoa Hong;50000\nSP02;Hoa Lan;80000\n", encoding="utf-8"
    )
    normalizer = DocumentNormalizer()
    normalized = normalizer.normalize_csv(test_file)
    lines = normalized.strip().splitlines()
    assert lines[0] == "ma_sp,ten_sp,gia"
    assert lines[1] == "SP01,Hoa Hong,50000"


def test_csv_delimiter_sniffing_tab_and_pipe(tmp_path: Path):
    """Verify TSV and pipe-delimited files are properly detected and normalized."""
    tab_file = tmp_path / "tab.tsv"
    tab_file.write_text("c1\tc2\tc3\nv1\tv2\tv3\n", encoding="utf-8")
    pipe_file = tmp_path / "pipe.csv"
    pipe_file.write_text("c1|c2|c3\nv1|v2|v3\n", encoding="utf-8")

    normalizer = DocumentNormalizer()
    assert normalizer.normalize_csv(tab_file).strip().splitlines()[0] == "c1,c2,c3"
    assert normalizer.normalize_csv(pipe_file).strip().splitlines()[0] == "c1,c2,c3"


def test_csv_leading_empty_lines_skipped(tmp_path: Path):
    """Verify leading blank lines are skipped so the header row is not empty (F24)."""
    test_file = tmp_path / "leading_blanks.csv"
    test_file.write_text("\n   \n\r\nma_sp,gia\nSP01,1000\n", encoding="utf-8")
    normalizer = DocumentNormalizer()
    normalized = normalizer.normalize_csv(test_file)
    lines = normalized.strip().splitlines()
    assert lines[0] == "ma_sp,gia"
    assert lines[1] == "SP01,1000"


def test_xlsx_formula_preserves_row_with_empty_cells(tmp_path: Path):
    """Verify XLSX rows with uncalculated formulas (None in data_only) preserve rows (F13)."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Formulas"
    ws.append(["Item", "Qty", "Price", "Total"])
    # Row with formula: in openpyxl without Excel recalculation, data_only=True may evaluate total as None
    ws.append(["Flower", 2, 50, "=B2*C2"])
    test_file = tmp_path / "formula.xlsx"
    wb.save(test_file)
    wb.close()

    normalizer = DocumentNormalizer()
    sheets = normalizer.normalize_xlsx(test_file)
    assert len(sheets) == 1
    _sheet_name, content = sheets[0]
    lines = content.strip().splitlines()
    assert len(lines) == 2
    assert lines[0] == "Item,Qty,Price,Total"
    assert lines[1].startswith("Flower,2,50,")
