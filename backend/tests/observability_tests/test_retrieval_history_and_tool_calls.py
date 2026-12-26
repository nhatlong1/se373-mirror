"""Unit tests for HelpdeskTraceCallbackHandler retrieval round history and extended record_tool_call."""

from __future__ import annotations

import uuid
from pathlib import Path

from langchain_core.documents import Document

from observability.tracer import HelpdeskTraceCallbackHandler


def test_record_retrieval_and_retriever_error_preserve_all_rounds_and_latest_compat(tmp_path: Path):
    handler = HelpdeskTraceCallbackHandler(
        workspace_id="moc-mien-florist",
        conversation_id="conv-multi-round",
        base_dir=str(tmp_path),
        async_save=False,
    )

    handler.record_retrieval(
        query="giá hoa hồng 0901234567",
        documents=[
            {
                "doc_id": "doc-1",
                "title": "Bảng giá",
                "section": "Hoa hồng",
                "chunk_text": "Hoa hồng 70.000đ liên hệ 0901234567",
                "score": 0.91,
            }
        ],
        latency_ms=12.345,
    )

    run_err = uuid.uuid4()
    handler.on_retriever_start(serialized=None, query="chính sách đổi trả khach@example.com", run_id=run_err)
    handler.on_retriever_error(RuntimeError("Qdrant timeout for 0901234567"), run_id=run_err)

    handler.record_retrieval(
        query="read_chunks:doc-2[0:2]",
        documents=[
            Document(
                page_content="Giao hàng trong 2 giờ",
                metadata={"doc_id": "doc-2", "title": "Giao hàng", "section": "Nội thành", "score": 1.0},
            )
        ],
        latency_ms=8.5,
    )

    assert len(handler.rag_retrievals) == 3
    assert handler.rag_retrievals[0]["documents_count"] == 1
    assert "0901234567" not in handler.rag_retrievals[0]["query"]
    assert "0901234567" not in handler.rag_retrievals[0]["documents"][0]["chunk_text"]

    assert handler.rag_retrievals[1]["status"] == "error"
    assert handler.rag_retrievals[1]["documents_count"] == 0
    assert "khach@example.com" not in handler.rag_retrievals[1]["query"]
    assert "0901234567" not in handler.rag_retrievals[1]["error"]

    assert handler.rag_retrievals[2]["query"] == "read_chunks:doc-2[0:2]"
    assert handler.rag_retrievals[2]["documents"][0]["doc_id"] == "doc-2"

    # Backward compatibility: rag_retrieval and trace_record["retrieval"] point to latest round
    assert handler.rag_retrieval == handler.rag_retrievals[-1]

    trace_record = handler._finalize_and_save(status="success")
    assert trace_record["retrieval"] == handler.rag_retrievals[-1]
    assert trace_record["retrievals"] == handler.rag_retrievals
    assert len(trace_record["retrievals"]) == 3


def test_record_tool_call_supports_status_error_metadata_and_pii_sanitization(tmp_path: Path):
    handler = HelpdeskTraceCallbackHandler(
        workspace_id="moc-mien-florist",
        conversation_id="conv-tool-calls",
        base_dir=str(tmp_path),
        async_save=False,
    )

    # Backward-compatible 4-arg call (used by uc03 confirmation gate)
    handler.record_tool_call("create_booking", {"phone": "0901234567"}, {"ok": True}, 15.2)
    assert len(handler.tool_calls) == 1
    legacy_entry = handler.tool_calls[0]
    assert legacy_entry["tool_name"] == "create_booking"
    assert legacy_entry["status"] == "success"
    assert "0901234567" not in str(legacy_entry["arguments"])
    assert "error" not in legacy_entry
    assert "metadata" not in legacy_entry

    # Extended call with status, sanitized error, and masked metadata
    handler.record_tool_call(
        "query_table",
        {"doc_id": "25-bang-gia.csv", "note": "khach@example.com"},
        "Table schema error for 0901234567",
        22.456,
        status="error",
        error=ValueError("Unknown column for 0901234567 and khach@example.com"),
        metadata={
            "unproductive": True,
            "budget_skipped": False,
            "contact": "0901234567",
        },
    )

    assert len(handler.tool_calls) == 2
    ext_entry = handler.tool_calls[1]
    assert ext_entry["tool_name"] == "query_table"
    assert ext_entry["status"] == "error"
    assert ext_entry["latency_ms"] == 22.46
    assert "0901234567" not in ext_entry["error"]
    assert "khach@example.com" not in ext_entry["error"]
    assert "khach@example.com" not in str(ext_entry["arguments"])
    assert "0901234567" not in str(ext_entry["output"])
    assert ext_entry["metadata"]["unproductive"] is True
    assert ext_entry["metadata"]["budget_skipped"] is False
    assert "0901234567" not in str(ext_entry["metadata"])
