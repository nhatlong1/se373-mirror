"""Deterministic, read-only tabular query engine over active CSV and XLSX workspace documents."""

from __future__ import annotations

import csv
import io
import re
import threading
import time
from collections import Counter, OrderedDict
from typing import Any, Literal

import openpyxl
from pydantic import Field

from core.base_schema import BaseSchema
from services.knowledge.document_store import (
    DocumentStore,
    normalize_doc_id,
    validate_workspace_id,
)
from services.knowledge.normalizer import _normalize_csv_text
from services.knowledge.schemas import DocType, DocumentState
from utils.text import fold

MAX_TABLE_BYTES = 10 * 1024 * 1024
MAX_TABLE_ROWS = 50_000
MAX_TABLE_OUTPUT_CHARS = 6000
MAX_TABLE_LIMIT = 50
MAX_GROUP_BY_BUCKETS = 30
MAX_CELL_CHARS = 200
MAX_CACHED_TABLES = 64
MAX_CACHE_BYTES = 32 * 1024 * 1024
TABLE_CACHE_TTL_SECONDS = 300.0

_THOUSANDS_DOT = re.compile(r"^[+-]?\d{1,3}(?:\.\d{3})+$")
_THOUSANDS_COMMA = re.compile(r"^[+-]?\d{1,3}(?:,\d{3})+$")
_VN_NUM_RE = re.compile(
    r"^\s*([+-]?\d+(?:[.,]\d+)*)\s*(tỷ|ty|triệu|trieu|tr|nghìn|nghin|ngàn|ngan|k)?\s*(?:vnđ|vnd|đồng|dong|đ|₫)?\s*$",
    re.IGNORECASE,
)
_UNIT_MULTIPLIERS: dict[str, float] = {
    "k": 1_000.0,
    "nghìn": 1_000.0,
    "nghin": 1_000.0,
    "ngàn": 1_000.0,
    "ngan": 1_000.0,
    "tr": 1_000_000.0,
    "triệu": 1_000_000.0,
    "trieu": 1_000_000.0,
    "tỷ": 1_000_000_000.0,
    "ty": 1_000_000_000.0,
}


class TableQuerySchemaError(ValueError):
    """Raised on unknown column or sheet names so callers avoid charging query quota."""


class TableFilter(BaseSchema):
    """Single column filter applied deterministically to table rows."""

    column: str = Field(min_length=1)
    op: Literal["eq", "neq", "lt", "lte", "gt", "gte", "contains", "not_contains"]
    value: str | int | float


class QueryTableInput(BaseSchema):
    """Constrained, read-only tabular query parameters."""

    doc_id: str = Field(min_length=1)
    filters: list[TableFilter] = Field(default_factory=list)
    group_by: str | None = None
    sort_by: str | None = None
    sort_dir: Literal["asc", "desc"] = "asc"
    columns: list[str] | None = None
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=20, ge=1, le=MAX_TABLE_LIMIT)
    sheet_name: str | None = None


class TableQueryResult(BaseSchema):
    """Deterministic result of querying one active CSV or XLSX document."""

    workspace_id: str
    doc_id: str
    content_sha256: str
    headers: list[str]
    total_rows: int = Field(ge=0)
    matched_rows: int = Field(ge=0)
    offset: int = Field(ge=0)
    shown_rows: int = Field(ge=0)
    group_counts: dict[str, int] | None = None
    rows: list[dict[str, str]]
    sheet_name: str | None = None
    title: str = ""
    version: int = Field(default=1, ge=1)
    doc_type: DocType = DocType.CSV


def parse_vn_number(value: str | int | float) -> float | None:
    """Parse Vietnamese formatted numbers such as '70.000đ', '70k', '1,5tr', or '1.250.000'."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if not isinstance(value, str):
        return None
    m = _VN_NUM_RE.match(value.strip())
    if not m:
        return None
    num_part, unit = m.group(1), (m.group(2) or "").lower()
    if "." in num_part and "," in num_part:
        # Assume the last separator is decimal if followed by 1-2 digits, else thousands.
        if num_part.rfind(",") > num_part.rfind("."):
            cleaned = num_part.replace(".", "").replace(",", ".")
        else:
            cleaned = num_part.replace(",", "")
    elif _THOUSANDS_DOT.match(num_part):
        cleaned = num_part.replace(".", "")
    elif _THOUSANDS_COMMA.match(num_part):
        cleaned = num_part.replace(",", "")
    else:
        cleaned = num_part.replace(",", ".")
    try:
        parsed = float(cleaned)
    except ValueError:
        return None
    return parsed * _UNIT_MULTIPLIERS.get(unit, 1.0)


def _csv_text_to_sheet(csv_text: str, sheet_name: str) -> dict[str, Any] | None:
    if not csv_text or not csv_text.strip():
        return None
    rows = [r for r in csv.reader(io.StringIO(csv_text)) if any(cell.strip() for cell in r)]
    if not rows:
        return None
    headers = [cell.strip() for cell in rows[0]]
    width = len(headers)
    data_rows: list[list[str]] = []
    for row in rows[1:]:
        padded = [str(c).strip() for c in row[:width]]
        if len(padded) < width:
            padded.extend([""] * (width - len(padded)))
        data_rows.append(padded)
    return {"name": sheet_name, "headers": headers, "rows": data_rows}


def build_tables_payload_from_csv(csv_text: str, sheet_name: str) -> dict[str, Any]:
    """Serialize normalized CSV text into the immutable ingest-time tables.json schema."""
    sheet = _csv_text_to_sheet(csv_text, sheet_name)
    return {"schema_version": 1, "sheets": [sheet] if sheet is not None else []}


def build_tables_payload_from_xlsx_sheets(sheets: list[tuple[str, str]]) -> dict[str, Any]:
    """Serialize normalized (sheet_name, csv_text) pairs into tables.json schema."""
    parsed_sheets: list[dict[str, Any]] = []
    for sheet_name, csv_text in sheets:
        sheet = _csv_text_to_sheet(csv_text, sheet_name)
        if sheet is not None:
            parsed_sheets.append(sheet)
    return {"schema_version": 1, "sheets": parsed_sheets}


def _parse_legacy_content(doc_type: DocType, raw_bytes: bytes, doc_id: str) -> dict[str, Any]:
    """Fallback parser for legacy CSV/XLSX versions ingested before tables.json existed."""
    if doc_type == DocType.CSV:
        text = raw_bytes.decode("utf-8-sig", errors="replace")
        return build_tables_payload_from_csv(_normalize_csv_text(text), doc_id)
    wb = openpyxl.load_workbook(io.BytesIO(raw_bytes), read_only=True, data_only=True)
    try:
        sheets: list[dict[str, Any]] = []
        for sheet_name in wb.sheetnames:
            ws = wb[sheet_name]
            raw_rows: list[list[str]] = []
            for row in ws.iter_rows(values_only=True):
                if any(cell is not None for cell in row):
                    raw_rows.append(["" if cell is None else str(cell).strip() for cell in row])
            if not raw_rows:
                continue
            headers = raw_rows[0]
            width = len(headers)
            data_rows = [
                (r[:width] + [""] * max(0, width - len(r))) for r in raw_rows[1:]
            ]
            sheets.append({"name": sheet_name, "headers": headers, "rows": data_rows})
        return {"schema_version": 1, "sheets": sheets}
    finally:
        wb.close()


def _sanitize_cell(value: str) -> str:
    from agents.uc02_faq.sanitize import sanitize_context

    clean, _ = sanitize_context(value)
    clean = " ".join(clean.split())
    if len(clean) > MAX_CELL_CHARS:
        return clean[: MAX_CELL_CHARS - 1] + "…"
    return clean


def _matches_filter(cell: str, flt: TableFilter) -> bool:
    op = flt.op
    if op in ("lt", "lte", "gt", "gte"):
        left = parse_vn_number(cell)
        right = parse_vn_number(flt.value)
        if left is None or right is None:
            return False
        if op == "lt":
            return left < right
        if op == "lte":
            return left <= right
        if op == "gt":
            return left > right
        return left >= right

    if op in ("eq", "neq"):
        left = parse_vn_number(cell)
        right = parse_vn_number(flt.value)
        if left is not None and right is not None:
            equal = left == right
        else:
            equal = fold(cell).strip() == fold(str(flt.value)).strip()
        return equal if op == "eq" else not equal

    needle = fold(str(flt.value)).strip()
    haystack = fold(cell)
    contains = needle in haystack
    return contains if op == "contains" else not contains


def _format_header_and_groups(result: TableQueryResult, group_by: str | None) -> list[str]:
    start = result.offset + 1 if result.shown_rows > 0 else 0
    end = result.offset + result.shown_rows if result.shown_rows > 0 else 0
    lines = [
        f"Bảng: {result.doc_id} | Tổng số dòng: {result.total_rows} | "
        f"Số dòng khớp: {result.matched_rows} | Hiển thị: {start}..{end}/{result.matched_rows}"
    ]
    if group_by and result.group_counts:
        summary = ", ".join(f"{k}: {v}" for k, v in result.group_counts.items())
        lines.append(f"Thống kê theo {group_by}: {summary}")
    return lines


def format_table_result(
    result: TableQueryResult,
    *,
    group_by: str | None = None,
    max_chars: int = MAX_TABLE_OUTPUT_CHARS,
) -> str:
    """Format a deterministic, citation-verifiable text block bounded by MAX_TABLE_OUTPUT_CHARS."""
    prefix_lines = _format_header_and_groups(result, group_by)
    if not result.rows:
        text = "\n".join(prefix_lines)
        return text[:max_chars]

    cols = list(result.rows[0].keys())
    col_header = " | ".join(cols)
    out_lines = [*prefix_lines, col_header]
    used = sum(len(line) + 1 for line in out_lines)
    for row in result.rows:
        row_line = " | ".join(row.get(c, "") for c in cols)
        if used + len(row_line) + 1 > max_chars:
            break
        out_lines.append(row_line)
        used += len(row_line) + 1
    return "\n".join(out_lines)[:max_chars]


class _CachedTable:
    __slots__ = ("expires_at", "payload", "size_bytes")

    def __init__(self, payload: dict[str, Any], size_bytes: int, expires_at: float) -> None:
        self.payload = payload
        self.size_bytes = size_bytes
        self.expires_at = expires_at


class TableQueryService:
    """Read-only deterministic query service for active CSV/XLSX documents."""

    def __init__(
        self,
        document_store: DocumentStore,
        *,
        max_cached_tables: int = MAX_CACHED_TABLES,
        max_cache_bytes: int = MAX_CACHE_BYTES,
        cache_ttl_seconds: float = TABLE_CACHE_TTL_SECONDS,
    ) -> None:
        self._store = document_store
        self._max_cached_tables = max(1, max_cached_tables)
        self._max_cache_bytes = max(1, max_cache_bytes)
        self._cache_ttl_seconds = max(0.0, cache_ttl_seconds)
        self._cache: OrderedDict[tuple[str, str, str], _CachedTable] = OrderedDict()
        self._cache_bytes = 0
        self._lock = threading.Lock()

    def _cache_get(self, key: tuple[str, str, str]) -> dict[str, Any] | None:
        now = time.monotonic()
        with self._lock:
            entry = self._cache.get(key)
            if entry is None:
                return None
            if now >= entry.expires_at:
                self._cache.pop(key, None)
                self._cache_bytes = max(0, self._cache_bytes - entry.size_bytes)
                return None
            self._cache.move_to_end(key)
            return entry.payload

    def _cache_put(self, key: tuple[str, str, str], payload: dict[str, Any], size_bytes: int) -> None:
        if size_bytes > self._max_cache_bytes:
            return
        now = time.monotonic()
        with self._lock:
            old = self._cache.pop(key, None)
            if old is not None:
                self._cache_bytes = max(0, self._cache_bytes - old.size_bytes)
            while self._cache and (
                len(self._cache) >= self._max_cached_tables
                or self._cache_bytes + size_bytes > self._max_cache_bytes
            ):
                _, evicted = self._cache.popitem(last=False)
                self._cache_bytes = max(0, self._cache_bytes - evicted.size_bytes)
            self._cache[key] = _CachedTable(payload, size_bytes, now + self._cache_ttl_seconds)
            self._cache_bytes += size_bytes

    def _estimate_payload_bytes(self, payload: dict[str, Any]) -> int:
        total = 64
        for sheet in payload.get("sheets", []):
            total += len(str(sheet.get("name", "")))
            total += sum(len(str(h)) for h in sheet.get("headers", []))
            for row in sheet.get("rows", []):
                total += sum(len(str(c)) for c in row) + 8
        return total

    def _load_tables(
        self,
        workspace_id: str,
        doc_id: str,
        version: int,
        doc_type: DocType,
        content_sha256: str,
    ) -> dict[str, Any]:
        cache_key = (workspace_id, doc_id, content_sha256)
        cached = self._cache_get(cache_key)
        if cached is not None:
            return cached

        payload = self._store.read_version_tables(workspace_id, doc_id, version)
        if payload is None:
            raw_bytes = self._store.read_version_content(workspace_id, doc_id, version)
            if len(raw_bytes) > MAX_TABLE_BYTES:
                raise ValueError(
                    f"Table '{doc_id}' exceeds maximum allowed size ({MAX_TABLE_BYTES} bytes)."
                )
            payload = _parse_legacy_content(doc_type, raw_bytes, doc_id)

        est_bytes = self._estimate_payload_bytes(payload)
        self._cache_put(cache_key, payload, est_bytes)
        return payload

    def query(self, workspace_id: str, params: QueryTableInput) -> TableQueryResult:
        """Execute a constrained tabular query against an active CSV or XLSX document."""
        valid_ws = validate_workspace_id(workspace_id)
        norm_doc_id = normalize_doc_id(params.doc_id)
        doc_key = self._store.get_doc_key(norm_doc_id)

        manifest = self._store.get_manifest(valid_ws, doc_key)
        if manifest is None:
            raise ValueError(f"Document '{norm_doc_id}' not found in workspace '{valid_ws}'.")
        if manifest.state != DocumentState.ACTIVE:
            raise ValueError(
                f"Document '{norm_doc_id}' is not active (state={manifest.state.value})."
            )
        if manifest.doc_type not in (DocType.CSV, DocType.XLSX):
            raise ValueError(
                f"Document '{norm_doc_id}' is not a tabular file (doc_type={manifest.doc_type.value}). "
                "query_table supports only CSV and XLSX files."
            )

        version = manifest.active_version
        meta = self._store.get_version_metadata(valid_ws, doc_key, version)
        if meta is not None and meta.size_bytes > MAX_TABLE_BYTES:
            raise ValueError(
                f"Table '{norm_doc_id}' size ({meta.size_bytes} bytes) exceeds limit ({MAX_TABLE_BYTES} bytes)."
            )

        payload = self._load_tables(
            valid_ws, norm_doc_id, version, manifest.doc_type, manifest.active_sha256
        )
        sheets = payload.get("sheets") or []
        if not sheets:
            raise ValueError(f"Table '{norm_doc_id}' contains no readable sheets or rows.")

        selected_sheet: dict[str, Any] | None = None
        if params.sheet_name:
            target = params.sheet_name.strip()
            for sheet in sheets:
                if str(sheet.get("name", "")) == target:
                    selected_sheet = sheet
                    break
            if selected_sheet is None:
                available = [str(s.get("name", "")) for s in sheets]
                raise TableQuerySchemaError(
                    f"Unknown sheet_name '{params.sheet_name}' in '{norm_doc_id}'. "
                    f"Available sheets: {available}"
                )
        else:
            selected_sheet = sheets[0]

        headers = [str(h) for h in (selected_sheet.get("headers") or [])]
        raw_rows: list[list[str]] = selected_sheet.get("rows") or []
        if len(raw_rows) > MAX_TABLE_ROWS:
            raise ValueError(
                f"Table '{norm_doc_id}' has {len(raw_rows)} rows, exceeding limit ({MAX_TABLE_ROWS} rows)."
            )

        header_index = {h: idx for idx, h in enumerate(headers)}

        def _require_col(col: str) -> int:
            if col not in header_index:
                raise TableQuerySchemaError(
                    f"Unknown column '{col}' in '{norm_doc_id}'. Available columns: {headers}"
                )
            return header_index[col]

        filter_specs = [(_require_col(f.column), f) for f in params.filters]
        group_idx = _require_col(params.group_by) if params.group_by is not None else None
        sort_idx = _require_col(params.sort_by) if params.sort_by is not None else None
        out_cols = (
            [headers[_require_col(c)] for c in params.columns]
            if params.columns is not None and len(params.columns) > 0
            else list(headers)
        )
        out_indices = [(c, header_index[c]) for c in out_cols]

        matched = [
            row
            for row in raw_rows
            if all(_matches_filter(row[idx] if idx < len(row) else "", flt) for idx, flt in filter_specs)
        ]

        if sort_idx is not None:
            reverse = params.sort_dir == "desc"

            def _sort_key(row: list[str]) -> tuple[int, int, float, str]:
                val = row[sort_idx] if sort_idx < len(row) else ""
                if not val.strip():
                    return (1, 0, 0.0, "")
                num = parse_vn_number(val)
                if num is not None:
                    return (0, 0, -num if reverse else num, "")
                return (0, 1, 0.0, fold(val))

            if reverse:
                # Keep empty values last while reversing non-empty strings/numbers.
                non_empty = [r for r in matched if (r[sort_idx] if sort_idx < len(r) else "").strip()]
                empty = [r for r in matched if not (r[sort_idx] if sort_idx < len(r) else "").strip()]
                non_empty.sort(
                    key=lambda r: (
                        (0, parse_vn_number(r[sort_idx]), "")
                        if parse_vn_number(r[sort_idx]) is not None
                        else (1, 0.0, fold(r[sort_idx]))
                    ),
                    reverse=True,
                )
                matched = non_empty + empty
            else:
                matched.sort(key=_sort_key)

        group_counts: dict[str, int] | None = None
        if group_idx is not None:
            counter: Counter[str] = Counter()
            for row in matched:
                val = _sanitize_cell(row[group_idx] if group_idx < len(row) else "") or "(trống)"
                counter[val] += 1
            top_groups = sorted(counter.items(), key=lambda kv: (-kv[1], kv[0]))[:MAX_GROUP_BY_BUCKETS]
            group_counts = dict(top_groups)

        sliced = matched[params.offset : params.offset + params.limit]
        projected_rows = [
            {col: _sanitize_cell(row[idx] if idx < len(row) else "") for col, idx in out_indices}
            for row in sliced
        ]

        # Enforce MAX_TABLE_OUTPUT_CHARS consistently on shown_rows and returned rows.
        title = meta.title if meta is not None else norm_doc_id
        candidate = TableQueryResult(
            workspace_id=valid_ws,
            doc_id=norm_doc_id,
            content_sha256=manifest.active_sha256,
            headers=headers,
            total_rows=len(raw_rows),
            matched_rows=len(matched),
            offset=params.offset,
            shown_rows=len(projected_rows),
            group_counts=group_counts,
            rows=projected_rows,
            sheet_name=str(selected_sheet.get("name", "")) or None,
            title=title,
            version=version,
            doc_type=manifest.doc_type,
        )
        prefix_lines = _format_header_and_groups(candidate, params.group_by)
        col_header = " | ".join(out_cols)
        budget = MAX_TABLE_OUTPUT_CHARS - (sum(len(line) + 1 for line in prefix_lines) + len(col_header) + 1)
        kept_rows: list[dict[str, str]] = []
        used = 0
        for row in projected_rows:
            row_len = len(" | ".join(row.get(c, "") for c in out_cols)) + 1
            if used + row_len > budget:
                break
            kept_rows.append(row)
            used += row_len

        return candidate.model_copy(update={"rows": kept_rows, "shown_rows": len(kept_rows)})
