"""Deterministic, read-only tabular query engine over active CSV and XLSX workspace documents."""

from __future__ import annotations

import csv
import io
import logging
import re
import threading
import time
import weakref
from collections import Counter, OrderedDict
from typing import Any, Literal

import openpyxl
from pydantic import Field

from core.base_schema import BaseSchema
from observability.langfuse_client import langfuse_observation, update_langfuse_observation
from services.knowledge.document_store import (
    normalize_doc_id,
    validate_workspace_id,
)
from services.knowledge.index_cache import register_index_invalidation_hook
from services.knowledge.normalizer import _normalize_csv_text
from services.knowledge.schemas import DocType, DocumentState
from utils.text import fold

logger = logging.getLogger(__name__)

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
            data_rows = [(r[:width] + [""] * max(0, width - len(r))) for r in raw_rows[1:]]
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


def _fit_rows_to_budget(
    result: TableQueryResult,
    *,
    group_by: str | None = None,
    max_chars: int = MAX_TABLE_OUTPUT_CHARS,
) -> tuple[list[str], list[dict[str, str]]]:
    """Return (rendered_lines, kept_rows) bounded by max_chars so shown_rows and formatted text never drift."""
    prefix_lines = _format_header_and_groups(result, group_by)
    if not result.rows:
        return prefix_lines, []

    cols = list(result.rows[0].keys())
    out_lines = [*prefix_lines, " | ".join(cols)]
    used = sum(len(line) + 1 for line in out_lines)
    kept_rows: list[dict[str, str]] = []
    for row in result.rows:
        row_line = " | ".join(row.get(c, "") for c in cols)
        if used + len(row_line) + 1 > max_chars:
            break
        out_lines.append(row_line)
        kept_rows.append(row)
        used += len(row_line) + 1
    return out_lines, kept_rows


def format_table_result(
    result: TableQueryResult,
    *,
    group_by: str | None = None,
    max_chars: int = MAX_TABLE_OUTPUT_CHARS,
) -> str:
    """Format a deterministic, citation-verifiable text block bounded by MAX_TABLE_OUTPUT_CHARS."""
    out_lines, _ = _fit_rows_to_budget(result, group_by=group_by, max_chars=max_chars)
    return "\n".join(out_lines)[:max_chars]


class _CachedTable:
    __slots__ = (
        "content_sha256",
        "doc_type",
        "expires_at",
        "payload",
        "size_bytes",
        "title",
        "version",
    )

    def __init__(
        self,
        payload: dict[str, Any],
        size_bytes: int,
        expires_at: float,
        *,
        content_sha256: str,
        version: int,
        doc_type: DocType,
        title: str,
    ) -> None:
        self.payload = payload
        self.size_bytes = size_bytes
        self.expires_at = expires_at
        self.content_sha256 = content_sha256
        self.version = version
        self.doc_type = doc_type
        self.title = title


class TableQueryService:
    """Read-only deterministic query service for active CSV/XLSX documents."""

    def __init__(
        self,
        document_store: Any,
        *,
        max_cached_tables: int = MAX_CACHED_TABLES,
        max_cache_bytes: int = MAX_CACHE_BYTES,
        cache_ttl_seconds: float = TABLE_CACHE_TTL_SECONDS,
    ) -> None:
        self._store = document_store
        self._max_cached_tables = max(1, max_cached_tables)
        self._max_cache_bytes = max(1, max_cache_bytes)
        self._cache_ttl_seconds = max(0.0, cache_ttl_seconds)
        self._cache: OrderedDict[tuple[str, str], _CachedTable] = OrderedDict()
        self._cache_bytes = 0
        self._lock = threading.Lock()
        with _LIVE_TABLE_QUERY_SERVICES_LOCK:
            _LIVE_TABLE_QUERY_SERVICES.add(self)

    def invalidate_workspace(self, workspace_id: str) -> int:
        """Evict all cached table entries belonging to ``workspace_id``."""
        removed = 0
        with self._lock:
            keys_to_remove = [key for key in self._cache if key[0] == workspace_id]
            for key in keys_to_remove:
                entry = self._cache.pop(key, None)
                if entry is not None:
                    self._cache_bytes = max(0, self._cache_bytes - entry.size_bytes)
                    removed += 1
            cache_entries = len(self._cache)
            cache_bytes = self._cache_bytes
        if removed > 0:
            logger.debug(
                "Table cache invalidated %d entries (ws=%s, cache_entries=%d, cache_bytes=%d)",
                removed,
                workspace_id,
                cache_entries,
                cache_bytes,
                extra={
                    "workspace_id": workspace_id,
                    "evicted_count": removed,
                    "cache_invalidated": True,
                    "cache_entries": cache_entries,
                    "cache_bytes": cache_bytes,
                },
            )
        return removed

    def _cache_get(self, key: tuple[str, str]) -> _CachedTable | None:
        now = time.monotonic()
        with self._lock:
            entry = self._cache.get(key)
            if entry is None:
                return None
            if now >= entry.expires_at:
                self._cache.pop(key, None)
                self._cache_bytes = max(0, self._cache_bytes - entry.size_bytes)
                logger.debug(
                    "Table cache entry expired (ws=%s, doc_id=%s, cache_entries=%d, cache_bytes=%d)",
                    key[0],
                    key[1],
                    len(self._cache),
                    self._cache_bytes,
                    extra={
                        "workspace_id": key[0],
                        "doc_id": key[1],
                        "cache_expired": True,
                        "cache_entries": len(self._cache),
                        "cache_bytes": self._cache_bytes,
                    },
                )
                return None
            self._cache.move_to_end(key)
            return entry

    def _cache_put(
        self,
        key: tuple[str, str],
        payload: dict[str, Any],
        size_bytes: int,
        *,
        content_sha256: str,
        version: int,
        doc_type: DocType,
        title: str,
    ) -> None:
        if size_bytes > self._max_cache_bytes:
            logger.debug(
                "Table cache skipped oversized payload (ws=%s, doc_id=%s, size_bytes=%d, max_cache_bytes=%d)",
                key[0],
                key[1],
                size_bytes,
                self._max_cache_bytes,
                extra={
                    "workspace_id": key[0],
                    "doc_id": key[1],
                    "size_bytes": size_bytes,
                    "max_cache_bytes": self._max_cache_bytes,
                    "cache_skipped": True,
                },
            )
            return
        now = time.monotonic()
        evicted_count = 0
        with self._lock:
            old = self._cache.pop(key, None)
            if old is not None:
                self._cache_bytes = max(0, self._cache_bytes - old.size_bytes)
            while self._cache and (
                len(self._cache) >= self._max_cached_tables or self._cache_bytes + size_bytes > self._max_cache_bytes
            ):
                _, evicted = self._cache.popitem(last=False)
                self._cache_bytes = max(0, self._cache_bytes - evicted.size_bytes)
                evicted_count += 1
            self._cache[key] = _CachedTable(
                payload,
                size_bytes,
                now + self._cache_ttl_seconds,
                content_sha256=content_sha256,
                version=version,
                doc_type=doc_type,
                title=title,
            )
            self._cache_bytes += size_bytes
            cache_entries = len(self._cache)
            cache_bytes = self._cache_bytes
        if evicted_count > 0:
            logger.debug(
                "Table cache evicted %d entries (ws=%s, doc_id=%s, cache_entries=%d, cache_bytes=%d)",
                evicted_count,
                key[0],
                key[1],
                cache_entries,
                cache_bytes,
                extra={
                    "workspace_id": key[0],
                    "doc_id": key[1],
                    "evicted_count": evicted_count,
                    "cache_entries": cache_entries,
                    "cache_bytes": cache_bytes,
                },
            )

    def _estimate_payload_bytes(self, payload: dict[str, Any]) -> int:
        total = 64
        for sheet in payload.get("sheets", []):
            total += len(str(sheet.get("name", "")))
            total += sum(len(str(h)) for h in sheet.get("headers", []))
            for row in sheet.get("rows", []):
                total += sum(len(str(c)) for c in row) + 8
        return total

    def _load_tables_with_meta(
        self,
        workspace_id: str,
        doc_id: str,
        version: int,
        doc_type: DocType,
        content_sha256: str,
        *,
        title: str | None = None,
    ) -> tuple[dict[str, Any], bool, bool]:
        cache_key = (workspace_id, doc_id)
        logger.debug(
            "Table cache miss (ws=%s, doc_id=%s, version=%d)",
            workspace_id,
            doc_id,
            version,
            extra={
                "workspace_id": workspace_id,
                "doc_id": doc_id,
                "version": version,
                "cache_hit": False,
            },
        )
        legacy_fallback = False
        payload = self._store.read_version_tables(workspace_id, doc_id, version)
        if payload is None:
            legacy_fallback = True
            parse_start = time.perf_counter()
            raw_bytes = self._store.read_version_content(workspace_id, doc_id, version)
            if len(raw_bytes) > MAX_TABLE_BYTES:
                raise ValueError(f"Table '{doc_id}' exceeds maximum allowed size ({MAX_TABLE_BYTES} bytes).")
            payload = _parse_legacy_content(doc_type, raw_bytes, doc_id)
            parse_ms = round((time.perf_counter() - parse_start) * 1000.0, 2)
            logger.info(
                "Table query legacy fallback parse "
                "(ws=%s, doc_id=%s, version=%d, doc_type=%s, raw_bytes=%d, duration_ms=%.2f)",
                workspace_id,
                doc_id,
                version,
                doc_type.value,
                len(raw_bytes),
                parse_ms,
                extra={
                    "workspace_id": workspace_id,
                    "doc_id": doc_id,
                    "version": version,
                    "doc_type": doc_type.value,
                    "raw_bytes": len(raw_bytes),
                    "legacy_fallback": True,
                    "duration_ms": parse_ms,
                },
            )

        est_bytes = self._estimate_payload_bytes(payload)
        self._cache_put(
            cache_key,
            payload,
            est_bytes,
            content_sha256=content_sha256,
            version=version,
            doc_type=doc_type,
            title=title if title is not None else doc_id,
        )
        return payload, False, legacy_fallback

    def _load_tables(
        self,
        workspace_id: str,
        doc_id: str,
        version: int,
        doc_type: DocType,
        content_sha256: str,
        *,
        title: str | None = None,
    ) -> dict[str, Any]:
        payload, _, _ = self._load_tables_with_meta(
            workspace_id,
            doc_id,
            version,
            doc_type,
            content_sha256,
            title=title,
        )
        return payload

    def query(self, workspace_id: str, params: QueryTableInput) -> TableQueryResult:
        """Execute a constrained tabular query against an active CSV or XLSX document."""
        start_time = time.perf_counter()
        span_meta: dict[str, Any] = {
            "workspace_id": workspace_id,
            "doc_id": params.doc_id,
            "sheet_name": params.sheet_name,
            "filter_count": len(params.filters),
            "has_group_by": params.group_by is not None,
            "has_sort_by": params.sort_by is not None,
            "offset": params.offset,
            "limit": params.limit,
        }
        with langfuse_observation("kb.table_query", as_type="span", metadata=span_meta) as lf_obs:
            try:
                valid_ws = validate_workspace_id(workspace_id)
                norm_doc_id = normalize_doc_id(params.doc_id)
                span_meta["workspace_id"] = valid_ws
                span_meta["doc_id"] = norm_doc_id

                cached = self._cache_get((valid_ws, norm_doc_id))
                if cached is not None:
                    logger.debug(
                        "Table cache hit (ws=%s, doc_id=%s, version=%d)",
                        valid_ws,
                        norm_doc_id,
                        cached.version,
                        extra={
                            "workspace_id": valid_ws,
                            "doc_id": norm_doc_id,
                            "version": cached.version,
                            "cache_hit": True,
                        },
                    )
                    payload = cached.payload
                    content_sha256 = cached.content_sha256
                    version = cached.version
                    doc_type = cached.doc_type
                    title = cached.title
                    cache_hit = True
                    legacy_fallback = False
                else:
                    doc_key = self._store.get_doc_key(norm_doc_id)

                    manifest = self._store.get_manifest(valid_ws, doc_key)
                    if manifest is None:
                        raise ValueError(f"Document '{norm_doc_id}' not found in workspace '{valid_ws}'.")
                    if manifest.state != DocumentState.ACTIVE:
                        raise ValueError(f"Document '{norm_doc_id}' is not active (state={manifest.state.value}).")
                    if manifest.doc_type not in (DocType.CSV, DocType.XLSX):
                        raise ValueError(
                            f"Document '{norm_doc_id}' is not a tabular file (doc_type={manifest.doc_type.value}). "
                            "query_table supports only CSV and XLSX files."
                        )

                    version = manifest.active_version
                    meta = self._store.get_version_metadata(valid_ws, doc_key, version)
                    if meta is not None and meta.size_bytes > MAX_TABLE_BYTES:
                        raise ValueError(
                            f"Table '{norm_doc_id}' size ({meta.size_bytes} bytes) "
                            f"exceeds limit ({MAX_TABLE_BYTES} bytes)."
                        )

                    content_sha256 = manifest.active_sha256
                    doc_type = manifest.doc_type
                    title = meta.title if meta is not None else norm_doc_id
                    payload, cache_hit, legacy_fallback = self._load_tables_with_meta(
                        valid_ws,
                        norm_doc_id,
                        version,
                        doc_type,
                        content_sha256,
                        title=title,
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
                    numeric_rows: list[tuple[float, list[str]]] = []
                    text_rows: list[tuple[str, list[str]]] = []
                    empty_rows: list[list[str]] = []
                    for row in matched:
                        val = row[sort_idx] if sort_idx < len(row) else ""
                        if not val.strip():
                            empty_rows.append(row)
                            continue
                        num = parse_vn_number(val)
                        if num is not None:
                            numeric_rows.append((num, row))
                        else:
                            text_rows.append((fold(val), row))
                    numeric_rows.sort(key=lambda pair: pair[0], reverse=reverse)
                    text_rows.sort(key=lambda pair: pair[0], reverse=reverse)
                    matched = [r for _, r in numeric_rows] + [r for _, r in text_rows] + empty_rows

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
                candidate = TableQueryResult(
                    workspace_id=valid_ws,
                    doc_id=norm_doc_id,
                    content_sha256=content_sha256,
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
                    doc_type=doc_type,
                )
                _, kept_rows = _fit_rows_to_budget(candidate, group_by=params.group_by)
                result = candidate.model_copy(update={"rows": kept_rows, "shown_rows": len(kept_rows)})
            except TableQuerySchemaError as exc:
                duration_ms = round((time.perf_counter() - start_time) * 1000.0, 2)
                logger.warning(
                    "Table query schema error (ws=%s, doc_id=%s, duration_ms=%.2f): %s",
                    span_meta["workspace_id"],
                    span_meta["doc_id"],
                    duration_ms,
                    exc,
                    extra={
                        "workspace_id": span_meta["workspace_id"],
                        "doc_id": span_meta["doc_id"],
                        "duration_ms": duration_ms,
                        "error_type": "TableQuerySchemaError",
                    },
                )
                update_langfuse_observation(
                    lf_obs,
                    level="WARNING",
                    status_message=str(exc),
                    metadata={**span_meta, "duration_ms": duration_ms, "error_type": "TableQuerySchemaError"},
                )
                raise
            except ValueError as exc:
                duration_ms = round((time.perf_counter() - start_time) * 1000.0, 2)
                logger.warning(
                    "Table query validation error (ws=%s, doc_id=%s, duration_ms=%.2f): %s",
                    span_meta["workspace_id"],
                    span_meta["doc_id"],
                    duration_ms,
                    exc,
                    extra={
                        "workspace_id": span_meta["workspace_id"],
                        "doc_id": span_meta["doc_id"],
                        "duration_ms": duration_ms,
                        "error_type": type(exc).__name__,
                    },
                )
                update_langfuse_observation(
                    lf_obs,
                    level="WARNING",
                    status_message=str(exc),
                    metadata={**span_meta, "duration_ms": duration_ms, "error_type": type(exc).__name__},
                )
                raise

            duration_ms = round((time.perf_counter() - start_time) * 1000.0, 2)
            logger.info(
                "Table query completed (ws=%s, doc_id=%s, cache_hit=%s, legacy_fallback=%s, "
                "total_rows=%d, matched_rows=%d, shown_rows=%d, duration_ms=%.2f)",
                result.workspace_id,
                result.doc_id,
                cache_hit,
                legacy_fallback,
                result.total_rows,
                result.matched_rows,
                result.shown_rows,
                duration_ms,
                extra={
                    "workspace_id": result.workspace_id,
                    "doc_id": result.doc_id,
                    "version": result.version,
                    "sheet_name": result.sheet_name,
                    "cache_hit": cache_hit,
                    "legacy_fallback": legacy_fallback,
                    "total_rows": result.total_rows,
                    "matched_rows": result.matched_rows,
                    "shown_rows": result.shown_rows,
                    "duration_ms": duration_ms,
                },
            )
            update_langfuse_observation(
                lf_obs,
                output={
                    "total_rows": result.total_rows,
                    "matched_rows": result.matched_rows,
                    "shown_rows": result.shown_rows,
                    "cache_hit": cache_hit,
                    "legacy_fallback": legacy_fallback,
                },
                metadata={
                    **span_meta,
                    "version": result.version,
                    "sheet_name": result.sheet_name,
                    "cache_hit": cache_hit,
                    "legacy_fallback": legacy_fallback,
                    "duration_ms": duration_ms,
                },
            )
            return result


_LIVE_TABLE_QUERY_SERVICES_LOCK = threading.Lock()
_LIVE_TABLE_QUERY_SERVICES: weakref.WeakSet[TableQueryService] = weakref.WeakSet()


def _invalidate_table_caches_for_workspace(workspace_id: str, store: Any | None = None) -> None:
    """Evict cached tables for a workspace across all live TableQueryService instances."""
    with _LIVE_TABLE_QUERY_SERVICES_LOCK:
        services = list(_LIVE_TABLE_QUERY_SERVICES)
    for svc in services:
        svc.invalidate_workspace(workspace_id)


register_index_invalidation_hook(_invalidate_table_caches_for_workspace)
