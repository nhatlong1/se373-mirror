"""Document format normalisation service.

Converts supported document formats (Markdown, HTML, PDF, CSV, XLSX) into
uniform text representations for downstream chunking.
"""

import csv
import io
import logging
from pathlib import Path
from typing import TYPE_CHECKING

import openpyxl
import pymupdf4llm
from markitdown import MarkItDown

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from openpyxl.workbook import Workbook
    from openpyxl.worksheet._read_only import ReadOnlyWorksheet
    from openpyxl.worksheet._write_only import WriteOnlyWorksheet
    from openpyxl.worksheet.worksheet import Worksheet as StandardWorksheet

    Worksheet = StandardWorksheet | ReadOnlyWorksheet | WriteOnlyWorksheet
    MutableWorksheet = StandardWorksheet | WriteOnlyWorksheet
    ReadableWorksheet = StandardWorksheet | ReadOnlyWorksheet


def _normalize_csv_text(raw_content: str) -> str:
    """Clean leading blank rows and normalize delimiters ([, ; \\t |]) to standard comma CSV.

    Args:
        raw_content: Raw CSV text read from the source file.

    Returns:
        Normalized comma-separated CSV text.
    """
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
    except Exception as exc:  # noqa: BLE001
        logger.debug("CSV delimiter sniffing failed (%s); defaulting to comma", type(exc).__name__)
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
        """Initialize the normalizer with a MarkItDown converter."""
        self._converter = MarkItDown()

    def normalize_markdown(self, file_path: Path) -> str:
        """Read Markdown file contents as string.

        Args:
            file_path: Path to the Markdown file.

        Returns:
            Raw Markdown document text decoded as UTF-8.
        """
        return file_path.read_text(encoding="utf-8-sig")

    def normalize_html(self, file_path: Path) -> str:
        """Convert HTML file to Markdown.

        Args:
            file_path: Path to the HTML file.

        Returns:
            Markdown representation of the HTML document.
        """
        return self._converter.convert(str(file_path)).text_content

    def normalize_pdf(self, file_path: Path) -> str:
        """Convert PDF file to Markdown preserving headings and tables using PyMuPDF4LLM.

        Args:
            file_path: Path to the PDF file.

        Returns:
            Markdown representation of the PDF document.

        Raises:
            FileNotFoundError: If the PDF file does not exist.
        """
        if not file_path.exists():
            raise FileNotFoundError(f"PDF file not found: {file_path}")
        return pymupdf4llm.to_markdown(str(file_path), use_ocr=False)

    def normalize_csv(self, file_path: Path) -> str:
        """Read CSV file, sniff delimiter, skip leading blank lines, and return normalized comma-separated CSV.

        Args:
            file_path: Path to the CSV file.

        Returns:
            Normalized comma-separated CSV text.
        """
        raw_content = file_path.read_text(encoding="utf-8-sig")
        return _normalize_csv_text(raw_content)

    def normalize_xlsx(self, file_path: Path) -> list[tuple[str, str]]:
        """Extract multi-sheet XLSX file into CSV text per sheet.

        Args:
            file_path: Path to the XLSX workbook.

        Returns:
            List of (sheet name, CSV text) pairs for every non-empty sheet.
        """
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
                        writer.writerow(["" if cell is None else str(cell) for cell in row])
                        has_data = True
                if has_data:
                    sheets_data.append((sheet_name, buffer.getvalue().strip()))
        finally:
            wb.close()

        return sheets_data
