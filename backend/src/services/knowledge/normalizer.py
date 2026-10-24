"""Document format normalisation service.

Converts supported document formats (Markdown, HTML, PDF, XLSX) into
uniform text representations for downstream chunking.
"""

import csv
import io
from pathlib import Path

import openpyxl
import pymupdf4llm
from markitdown import MarkItDown


class DocumentNormalizer:
    """Normalizes documents from file paths into Markdown or tabular CSV strings."""

    def __init__(self) -> None:
        self._converter = MarkItDown()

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
        return pymupdf4llm.to_markdown(str(file_path))

    def normalize_xlsx(self, file_path: Path) -> list[tuple[str, str]]:
        """Extract multi-sheet XLSX file into CSV text per sheet."""
        sheets_data: list[tuple[str, str]] = []
        wb = openpyxl.load_workbook(file_path, data_only=True)
        try:
            for sheet_name in wb.sheetnames:
                sheet = wb[sheet_name]
                buffer = io.StringIO()
                writer = csv.writer(buffer, lineterminator="\n")
                has_data = False
                for row in sheet.iter_rows(values_only=True):
                    if any(cell is not None for cell in row):
                        writer.writerow(["" if cell is None else str(cell) for cell in row])
                        has_data = True
                if has_data:
                    sheets_data.append((sheet_name, buffer.getvalue().strip()))
        finally:
            wb.close()

        return sheets_data
