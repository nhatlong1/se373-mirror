"""Document format normalisation service.

Converts supported document formats (Markdown, HTML, PDF, CSV, XLSX) into
uniform text representations for downstream chunking.
"""

import csv
import io
from pathlib import Path
from typing import TYPE_CHECKING

import openpyxl

# pymupdf4llm (thư viện C mupdf) và markitdown được import khi cần: một máy không nạp được thư viện PDF
# (ví dụ Windows Application Control chặn _mupdf.pyd) vẫn nạp được Markdown / CSV và chạy được pipeline.

if TYPE_CHECKING:
    from openpyxl.workbook import Workbook
    from openpyxl.worksheet._read_only import ReadOnlyWorksheet
    from openpyxl.worksheet._write_only import WriteOnlyWorksheet
    from openpyxl.worksheet.worksheet import Worksheet as StandardWorksheet

    Worksheet = StandardWorksheet | ReadOnlyWorksheet | WriteOnlyWorksheet
    MutableWorksheet = StandardWorksheet | WriteOnlyWorksheet
    ReadableWorksheet = StandardWorksheet | ReadOnlyWorksheet


def _normalize_csv_text(raw_content: str) -> str:
    """Clean leading blank rows and normalize delimiters ([, ; \\t |]) to standard comma CSV."""
    lines = raw_content.splitlines()
    start_idx = 0
    while start_idx < len(lines) and not lines[start_idx].strip():
        start_idx += 1

    if start_idx >= len(lines):
        return ""

    clean_content = "\n".join(lines[start_idx:])
    sample = "\n".join(lines[start_idx : start_idx + 10])

    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
        delimiter = dialect.delimiter
    except Exception:  # noqa: BLE001
        delimiter = ","

    reader = csv.reader(io.StringIO(clean_content), delimiter=delimiter)
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    for row in reader:
        if any(cell.strip() for cell in row):
            writer.writerow(["" if cell is None else str(cell).strip() for cell in row])

    return buffer.getvalue().strip()


class DocumentNormalizer:
    """Normalizes documents from file paths into Markdown or tabular CSV strings."""

    def __init__(self) -> None:
        self._markitdown = None

    @property
    def _converter(self):
        if self._markitdown is None:
            from markitdown import MarkItDown

            self._markitdown = MarkItDown()
        return self._markitdown

    def normalize_markdown(self, file_path: Path) -> str:
        """Read Markdown file contents as string."""
        return file_path.read_text(encoding="utf-8-sig")

    def normalize_html(self, file_path: Path) -> str:
        """Convert HTML file to Markdown."""
        return self._converter.convert(str(file_path)).text_content

    def normalize_pdf(self, file_path: Path) -> str:
        """Convert PDF file to Markdown preserving headings and tables using PyMuPDF4LLM."""
        if not file_path.exists():
            raise FileNotFoundError(f"PDF file not found: {file_path}")
        import pymupdf4llm

        return pymupdf4llm.to_markdown(str(file_path))

    def normalize_csv(self, file_path: Path) -> str:
        """Read CSV file, sniff delimiter, skip leading blank lines, and return normalized comma-separated CSV."""
        raw_content = file_path.read_text(encoding="utf-8-sig")
        return _normalize_csv_text(raw_content)

    def normalize_xlsx(self, file_path: Path) -> list[tuple[str, str]]:
        """Extract multi-sheet XLSX file into CSV text per sheet."""
        sheets_data: list[tuple[str, str]] = []
        wb: Workbook = openpyxl.load_workbook(file_path, data_only=True)
        try:
            for sheet_name in wb.sheetnames:
                sheet: ReadableWorksheet = wb[sheet_name]
                buffer = io.StringIO()
                writer = csv.writer(buffer, lineterminator="\n")
                has_data = False
                for row in sheet.iter_rows(values_only=True):
                    if any(cell is not None for cell in row):
                        writer.writerow(
                            ["" if cell is None else str(cell) for cell in row]
                        )
                        has_data = True
                if has_data:
                    sheets_data.append((sheet_name, buffer.getvalue().strip()))
        finally:
            wb.close()

        return sheets_data
