"""Unit tests for TableQueryService, VectorStore, DocumentStore, and check_and_sync_business_api telemetry."""

from __future__ import annotations

import logging
from contextlib import contextmanager
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import httpx
import pytest
from botocore.exceptions import ClientError
from qdrant_client.http.exceptions import UnexpectedResponse

from services import portal_settings
from services.knowledge import document_store as ds_mod
from services.knowledge import table_query as tq_mod
from services.knowledge import vector_store as vs_mod
from services.knowledge.document_store import DocumentStore
from services.knowledge.embedder import TARGET_VECTOR_DIMENSION
from services.knowledge.schemas import DocType, SparseVector
from services.knowledge.table_query import (
    QueryTableInput,
    TableFilter,
    TableQuerySchemaError,
    TableQueryService,
    build_tables_payload_from_csv,
)
from services.knowledge.vector_store import VectorStore
from tools.api_client import ApiResponse


class _SpanRecorder:
    """In-memory spy capturing fail-open langfuse_observation and update_langfuse_observation calls."""

    def __init__(self) -> None:
        self.spans: list[dict[str, Any]] = []

    @contextmanager
    def observe(self, name: str, *, as_type: str = "span", metadata: dict[str, Any] | None = None, **kwargs: Any):
        record: dict[str, Any] = {
            "name": name,
            "as_type": as_type,
            "metadata": dict(metadata) if metadata else {},
            "updates": [],
        }
        self.spans.append(record)
        yield record

    def update(self, observation: Any, **kwargs: Any) -> None:
        if isinstance(observation, dict):
            observation["updates"].append(dict(kwargs))


def _make_doc_store(fake_s3: Any) -> DocumentStore:
    store = DocumentStore(
        endpoint_url="http://fake-s3:8333",
        access_key="fake-key",
        secret_key="fake-secret",  # pragma: allowlist secret
        region_name="us-east-1",
    )
    store._s3 = fake_s3  # type: ignore[assignment]
    return store


# --------------------------------------------------------------------------- TableQueryService telemetry


def test_table_query_emits_logs_and_spans_for_cache_miss_hit_eviction_legacy_and_errors(
    fake_s3: Any,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = _make_doc_store(fake_s3)
    ws = "ws-table-tel"
    csv_text = "name,price\nRose,150000\nLily,200000\n"
    tables_payload = build_tables_payload_from_csv(csv_text, "prices.csv")

    store.store_document(
        workspace_id=ws,
        doc_id="prices.csv",
        version=1,
        filename="prices.csv",
        content_bytes=csv_text.encode("utf-8"),
        actor="tester",
        doc_type=DocType.CSV,
        tables_payload=tables_payload,
    )
    store.record_indexed(ws, "prices.csv", 1, 1, "tester")

    # Legacy CSV without tables.json
    legacy_csv = "sku,stock\nA1,10\nB2,25\n"
    store.store_document(
        workspace_id=ws,
        doc_id="legacy.csv",
        version=1,
        filename="legacy.csv",
        content_bytes=legacy_csv.encode("utf-8"),
        actor="tester",
        doc_type=DocType.CSV,
        tables_payload=None,
    )
    store.record_indexed(ws, "legacy.csv", 1, 1, "tester")

    recorder = _SpanRecorder()
    monkeypatch.setattr(tq_mod, "langfuse_observation", recorder.observe)
    monkeypatch.setattr(tq_mod, "update_langfuse_observation", recorder.update)

    # max_cached_tables=1 so loading legacy.csv triggers an eviction of prices.csv
    svc = TableQueryService(store, max_cached_tables=1)

    with caplog.at_level(logging.DEBUG, logger="services.knowledge.table_query"):
        # 1. Cache miss
        caplog.clear()
        res_miss = svc.query(
            ws,
            QueryTableInput(
                doc_id="prices.csv",
                filters=[TableFilter(column="name", op="eq", value="Rose")],
            ),
        )
        assert res_miss.matched_rows == 1
        assert any("Table cache miss" in r.getMessage() for r in caplog.records)
        completed = [r for r in caplog.records if "Table query completed" in r.getMessage()]
        assert len(completed) == 1
        assert getattr(completed[0], "cache_hit", None) is False
        assert getattr(completed[0], "legacy_fallback", None) is False
        assert getattr(completed[0], "total_rows", None) == 2
        assert getattr(completed[0], "matched_rows", None) == 1
        assert getattr(completed[0], "shown_rows", None) == 1
        # Raw filter/cell values must not leak into logs or span payloads
        assert all("Rose" not in r.getMessage() for r in caplog.records)

        # 2. Cache hit
        caplog.clear()
        res_hit = svc.query(ws, QueryTableInput(doc_id="prices.csv"))
        assert res_hit.total_rows == 2
        assert any("Table cache hit" in r.getMessage() for r in caplog.records)
        completed_hit = [r for r in caplog.records if "Table query completed" in r.getMessage()]
        assert len(completed_hit) == 1
        assert getattr(completed_hit[0], "cache_hit", None) is True

        # 3. Legacy fallback + cache eviction
        caplog.clear()
        res_legacy = svc.query(ws, QueryTableInput(doc_id="legacy.csv"))
        assert res_legacy.total_rows == 2
        assert any("Table query legacy fallback parse" in r.getMessage() for r in caplog.records)
        assert any("Table cache evicted" in r.getMessage() for r in caplog.records)
        completed_legacy = [r for r in caplog.records if "Table query completed" in r.getMessage()]
        assert len(completed_legacy) == 1
        assert getattr(completed_legacy[0], "legacy_fallback", None) is True

        # 4. Schema error
        caplog.clear()
        with pytest.raises(TableQuerySchemaError):
            svc.query(
                ws,
                QueryTableInput(
                    doc_id="legacy.csv",
                    filters=[TableFilter(column="missing_col", op="eq", value="x")],
                ),
            )
        schema_warns = [r for r in caplog.records if r.levelno == logging.WARNING and "schema error" in r.getMessage()]
        assert len(schema_warns) == 1

        # 5. Validation error (missing doc)
        caplog.clear()
        with pytest.raises(ValueError, match="not found"):
            svc.query(ws, QueryTableInput(doc_id="does-not-exist.csv"))
        val_warns = [r for r in caplog.records if r.levelno == logging.WARNING and "validation error" in r.getMessage()]
        assert len(val_warns) == 1

    assert len(recorder.spans) == 5
    assert all(span["name"] == "kb.table_query" for span in recorder.spans)
    assert recorder.spans[0]["updates"][-1]["output"]["cache_hit"] is False
    assert recorder.spans[1]["updates"][-1]["output"]["cache_hit"] is True
    assert recorder.spans[2]["updates"][-1]["output"]["legacy_fallback"] is True
    assert recorder.spans[3]["updates"][-1]["level"] == "WARNING"
    assert recorder.spans[4]["updates"][-1]["level"] == "WARNING"


# --------------------------------------------------------------------------- VectorStore telemetry


def test_vector_store_logs_latency_slow_queries_and_non_404_errors_while_preserving_404(
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mock_client = MagicMock()
    mock_client.query_points.return_value = SimpleNamespace(points=[])
    vs = VectorStore(client=mock_client)

    recorder = _SpanRecorder()
    monkeypatch.setattr(vs_mod, "langfuse_observation", recorder.observe)
    monkeypatch.setattr(vs_mod, "update_langfuse_observation", recorder.update)

    dense_vec = [0.1] * TARGET_VECTOR_DIMENSION
    sparse_vec = SparseVector(indices=[1, 2], values=[0.5, 0.5])

    with caplog.at_level(logging.DEBUG, logger="services.knowledge.vector_store"):
        # 1. Normal dense query -> DEBUG latency log + Langfuse span
        caplog.clear()
        assert vs.dense_query("ws-qdrant", dense_vec, limit=5) == []
        debug_done = [r for r in caplog.records if "Qdrant operation completed" in r.getMessage()]
        assert len(debug_done) == 1
        assert getattr(debug_done[0], "operation", None) == "_dense_query"
        assert getattr(debug_done[0], "duration_ms", None) is not None

        # 2. HTTP 404 UnexpectedResponse -> returns [] with NO error log
        caplog.clear()
        mock_client.query_points.side_effect = UnexpectedResponse(
            status_code=404,
            reason_phrase="Not Found",
            content=b"Collection not found",
            headers=httpx.Headers(),
        )
        assert vs.sparse_query("ws-qdrant", sparse_vec, limit=5) == []
        assert not any(r.levelno >= logging.ERROR for r in caplog.records)

        # 3. Non-404 UnexpectedResponse (500) -> logs ERROR and updates span before re-raising
        caplog.clear()
        mock_client.query_points.side_effect = UnexpectedResponse(
            status_code=500,
            reason_phrase="Internal Server Error",
            content=b"boom",
            headers=httpx.Headers(),
        )
        with pytest.raises(UnexpectedResponse):
            vs.hybrid_query("ws-qdrant", dense_vec, sparse_vec, prefetch_limit=5)
        err_logs = [r for r in caplog.records if r.levelno == logging.ERROR and "unexpected response" in r.getMessage()]
        assert len(err_logs) == 1
        assert getattr(err_logs[0], "status_code", None) == 500
        assert recorder.spans[-1]["updates"][-1]["level"] == "ERROR"

        # 4. Slow query warning
        caplog.clear()
        mock_client.query_points.side_effect = None
        mock_client.query_points.return_value = SimpleNamespace(points=[])
        monkeypatch.setattr(vs_mod, "SLOW_QDRANT_QUERY_MS", 0.0)
        assert vs.dense_query("ws-qdrant", dense_vec, limit=5) == []
        assert any(r.levelno == logging.WARNING and "Slow Qdrant operation" in r.getMessage() for r in caplog.records)

    span_names = [s["name"] for s in recorder.spans]
    assert "qdrant._dense_query" in span_names
    assert "qdrant._sparse_query" in span_names
    assert "qdrant._hybrid_query" in span_names


def test_retry_transport_call_records_error_level_on_unexpected_exceptions_and_leaves_404_unflagged(
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    recorder = _SpanRecorder()
    monkeypatch.setattr(vs_mod, "langfuse_observation", recorder.observe)
    monkeypatch.setattr(vs_mod, "update_langfuse_observation", recorder.update)
    monkeypatch.setattr(vs_mod, "RETRY_DELAY_SECONDS", 0.0)

    with caplog.at_level(logging.DEBUG, logger="services.knowledge.vector_store"):
        # 1. httpx.ConnectError -> logs ERROR with exc_info and marks span ERROR before re-raising
        caplog.clear()
        with pytest.raises(httpx.ConnectError, match="connection refused"):
            vs_mod._retry_transport_call(
                "query_points",
                MagicMock(side_effect=httpx.ConnectError("connection refused")),
                target_label="ws_col",
            )
        connect_logs = [
            r for r in caplog.records if r.levelno == logging.ERROR and "Qdrant operation error" in r.getMessage()
        ]
        assert len(connect_logs) == 1
        assert connect_logs[0].exc_info is not None
        assert getattr(connect_logs[0], "error_type", None) == "ConnectError"
        connect_span = recorder.spans[-1]
        assert connect_span["name"] == "qdrant.query_points"
        assert len(connect_span["updates"]) == 1
        assert connect_span["updates"][0]["level"] == "ERROR"
        assert "ConnectError" in connect_span["updates"][0]["status_message"]

        # 2. RuntimeError -> logs ERROR with exc_info and marks span ERROR before re-raising
        caplog.clear()
        with pytest.raises(RuntimeError, match="unexpected qdrant crash"):
            vs_mod._retry_transport_call(
                "upsert",
                MagicMock(side_effect=RuntimeError("unexpected qdrant crash")),
                target_label="ws_col",
            )
        rt_logs = [
            r for r in caplog.records if r.levelno == logging.ERROR and "Qdrant operation error" in r.getMessage()
        ]
        assert len(rt_logs) == 1
        assert rt_logs[0].exc_info is not None
        assert getattr(rt_logs[0], "error_type", None) == "RuntimeError"
        rt_span = recorder.spans[-1]
        assert rt_span["name"] == "qdrant.upsert"
        assert len(rt_span["updates"]) == 1
        assert rt_span["updates"][0]["level"] == "ERROR"
        assert "RuntimeError" in rt_span["updates"][0]["status_message"]

        # 3. HTTP 404 UnexpectedResponse -> stays unflagged (no ERROR log, no ERROR span update)
        caplog.clear()
        not_found = UnexpectedResponse(
            status_code=404,
            reason_phrase="Not Found",
            content=b"Collection not found",
            headers=httpx.Headers(),
        )
        with pytest.raises(UnexpectedResponse):
            vs_mod._retry_transport_call(
                "get_collection",
                MagicMock(side_effect=not_found),
                target_label="ws_col",
            )
        assert not any(r.levelno >= logging.ERROR for r in caplog.records)
        assert recorder.spans[-1]["updates"] == []

        # 4. Retry-exhausted TimeoutException -> logged and marked ERROR exactly once (no double-handling)
        caplog.clear()
        with pytest.raises(httpx.ReadTimeout):
            vs_mod._retry_transport_call(
                "scroll",
                MagicMock(side_effect=httpx.ReadTimeout("timed out")),
                target_label="ws_col",
            )
        timeout_logs = [r for r in caplog.records if r.levelno == logging.ERROR]
        assert len(timeout_logs) == 1
        assert "retry exhausted" in timeout_logs[0].getMessage()
        timeout_span = recorder.spans[-1]
        assert len(timeout_span["updates"]) == 1
        assert timeout_span["updates"][0]["level"] == "ERROR"
        assert "ReadTimeout" in timeout_span["updates"][0]["status_message"]


# --------------------------------------------------------------------------- DocumentStore telemetry


def test_document_store_records_s3_latency_errors_and_spans_across_get_put_delete(
    fake_s3: Any,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = _make_doc_store(fake_s3)
    ws = "ws-s3-tel"

    recorder = _SpanRecorder()
    monkeypatch.setattr(ds_mod, "langfuse_observation", recorder.observe)
    monkeypatch.setattr(ds_mod, "update_langfuse_observation", recorder.update)

    with caplog.at_level(logging.DEBUG, logger="services.knowledge.document_store"):
        caplog.clear()
        store.store_document(ws, "guide.md", 1, "guide.md", b"# Guide", "tester", doc_type=DocType.MARKDOWN)
        doc_key = store.get_doc_key("guide.md")
        manifest = store.get_manifest(ws, doc_key)
        assert manifest is not None
        store.record_indexed(ws, "guide.md", 1, 1, "tester")
        store.retract(ws, "guide.md", "tester", reason="test")
        store.delete_document(ws, "guide.md", "tester", reason="cleanup")

        # Missing object (404) -> returns None without ERROR log
        missing_key = store.get_doc_key("missing.md")
        assert store.get_manifest(ws, missing_key) is None
        assert not any(r.levelno >= logging.ERROR for r in caplog.records)

    span_names = [s["name"] for s in recorder.spans]
    assert "s3.put_object" in span_names
    assert "s3.get_object" in span_names
    assert "s3.delete_object" in span_names
    for span in recorder.spans:
        assert span["updates"], f"Expected span update for {span['name']}"
        assert "duration_ms" in span["updates"][-1]["metadata"]

    # Non-404 ClientError (403 AccessDenied) -> logs ERROR and marks span ERROR before re-raising
    failing_s3 = MagicMock()
    failing_s3.get_object.side_effect = ClientError(
        {"Error": {"Code": "AccessDenied", "Message": "Forbidden"}, "ResponseMetadata": {"HTTPStatusCode": 403}},
        "GetObject",
    )
    store._s3 = failing_s3
    with caplog.at_level(logging.ERROR, logger="services.knowledge.document_store"):
        caplog.clear()
        with pytest.raises(ClientError):
            store.get_manifest(ws, doc_key)
        err_logs = [r for r in caplog.records if r.levelno == logging.ERROR and "S3 operation failed" in r.getMessage()]
        assert len(err_logs) == 1
        assert getattr(err_logs[0], "error_code", None) == "AccessDenied"
        assert getattr(err_logs[0], "http_status", None) == 403
        assert recorder.spans[-1]["name"] == "s3.get_object"
        assert recorder.spans[-1]["updates"][-1]["level"] == "ERROR"


# --------------------------------------------------------------------------- check_and_sync_business_api telemetry


def test_check_and_sync_business_api_logs_all_branches_without_leaking_secrets(
    tmp_path: Any,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws = "ws-sync-tel"
    ws_dir = tmp_path / "workspaces" / ws
    ws_dir.mkdir(parents=True)
    monkeypatch.setenv("WORKSPACE_CONFIG_DIR", str(tmp_path / "workspaces"))

    secret_token = "super-secret-bearer-token-xyz"  # pragma: allowlist secret
    secret_query = "api_key=leaked-query-secret-999"  # pragma: allowlist secret

    fake_cfg = SimpleNamespace(tool_timeout_seconds=5.0, business_api_token=secret_token)
    monkeypatch.setattr(portal_settings, "load_agent_config", lambda _ws: fake_cfg)
    monkeypatch.setattr(portal_settings, "invalidate_workspace", lambda _ws: None)

    def _assert_no_secrets(records: list[logging.LogRecord]) -> None:
        for rec in records:
            msg = rec.getMessage()
            assert secret_token not in msg
            assert secret_query not in msg
            assert "leaked-query-secret-999" not in msg
            for val in rec.__dict__.values():
                text = str(val)
                assert secret_token not in text
                assert "leaked-query-secret-999" not in text

    with caplog.at_level(logging.INFO, logger="services.portal_settings"):
        # 1. URL not configured
        caplog.clear()
        monkeypatch.setattr(portal_settings, "resolve_workspace_url", lambda _ws: "")
        res_empty = portal_settings.check_and_sync_business_api(ws)
        assert not res_empty.ok
        assert any(getattr(r, "outcome", None) == "url_not_configured" for r in caplog.records)
        _assert_no_secrets(caplog.records)

        # 2. SSRF block (UnsafeUrlError) with query string that must never be logged
        caplog.clear()
        monkeypatch.setattr(
            portal_settings,
            "resolve_workspace_url",
            lambda _ws: f"http://169.254.169.254/latest/meta-data?{secret_query}",
        )
        res_ssrf = portal_settings.check_and_sync_business_api(ws)
        assert not res_ssrf.ok
        ssrf_logs = [r for r in caplog.records if getattr(r, "outcome", None) == "ssrf_blocked"]
        assert len(ssrf_logs) == 1
        assert ssrf_logs[0].levelno == logging.WARNING
        _assert_no_secrets(caplog.records)

        # Prepare a valid public URL with a query string to verify non-leakage on HTTP calls
        public_url = f"https://api.example.com/v1?{secret_query}"
        monkeypatch.setattr(portal_settings, "resolve_workspace_url", lambda _ws: public_url)

        # 3. /meta HTTP unreachable
        caplog.clear()
        fake_client = MagicMock()
        fake_client.get.return_value = ApiResponse(ok=False, status_code=503, error_code="HTTP_503", data=None)
        with patch.object(portal_settings, "_business_api_client", return_value=fake_client):
            res_unreach = portal_settings.check_and_sync_business_api(ws)
        assert not res_unreach.ok
        unreach_logs = [r for r in caplog.records if getattr(r, "outcome", None) == "unreachable"]
        assert len(unreach_logs) == 1
        assert unreach_logs[0].levelno == logging.WARNING
        assert getattr(unreach_logs[0], "status_code", None) == 503
        _assert_no_secrets(caplog.records)

        # 4. BusinessMeta validation error
        caplog.clear()
        fake_client.get.return_value = ApiResponse(ok=True, status_code=200, data={"invalid": "payload"})
        with patch.object(portal_settings, "_business_api_client", return_value=fake_client):
            res_invalid = portal_settings.check_and_sync_business_api(ws)
        assert not res_invalid.ok
        val_logs = [r for r in caplog.records if getattr(r, "outcome", None) == "validation_error"]
        assert len(val_logs) == 1
        assert val_logs[0].levelno == logging.WARNING
        assert getattr(val_logs[0], "error_count", 0) >= 1
        _assert_no_secrets(caplog.records)

        # 5. Cross-tenant workspace_id mismatch
        caplog.clear()
        fake_client.get.return_value = ApiResponse(
            ok=True,
            status_code=200,
            data={
                "contract_version": "1.0",
                "workspace_id": "other-tenant-ws",
                "name": "Other Shop",
                "industry": "Retail",
            },
        )
        with patch.object(portal_settings, "_business_api_client", return_value=fake_client):
            res_mismatch = portal_settings.check_and_sync_business_api(ws)
        assert not res_mismatch.ok
        mismatch_logs = [r for r in caplog.records if getattr(r, "outcome", None) == "workspace_mismatch"]
        assert len(mismatch_logs) == 1
        assert mismatch_logs[0].levelno == logging.WARNING
        assert getattr(mismatch_logs[0], "returned_workspace_id", None) == "other-tenant-ws"
        _assert_no_secrets(caplog.records)

        # 6. Successful sync
        caplog.clear()
        fake_client.get.return_value = ApiResponse(
            ok=True,
            status_code=200,
            data={
                "contract_version": "1.0",
                "workspace_id": ws,
                "name": "Sync Shop",
                "industry": "Retail",
            },
        )
        with patch.object(portal_settings, "_business_api_client", return_value=fake_client):
            res_ok = portal_settings.check_and_sync_business_api(ws)
        assert res_ok.ok
        ok_logs = [r for r in caplog.records if getattr(r, "outcome", None) == "synced"]
        assert len(ok_logs) == 1
        assert ok_logs[0].levelno == logging.INFO
        _assert_no_secrets(caplog.records)
