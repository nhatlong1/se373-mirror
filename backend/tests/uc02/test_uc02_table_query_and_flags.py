"""TDD tests for UC-02 feature flags, Round-1 pre-seed, query_table integration, and scalable list_documents."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
from langchain_core.messages import AIMessage

from agents.orchestrator.trace_steps import step_summary
from agents.orchestrator.uc02 import FaqAnswerer
from agents.uc02_faq.agent import (
    MAX_LIST_DOCUMENTS_CALLS,
    MAX_TABLE_QUERIES,
    MAX_TOOL_STEPS,
    DocumentCatalogEntry,
    FaqAgent,
)
from agents.uc02_faq.prompt import USER_TEMPLATE
from core.config import UC02_TOOL_NAMES, ConfigError, load_agent_config
from services.knowledge.document_store import DocumentStore
from services.knowledge.schemas import (
    ChunkMetadata,
    ChunkReadResult,
    DocType,
    KnowledgeQueryResult,
    QueryStatus,
    RetrievedChunk,
)
from services.knowledge.table_query import TableQueryService, build_tables_payload_from_csv

if TYPE_CHECKING:
    from tests.conftest import FakeS3Client

WS = "moc-mien-florist"
CSV_PATH = (
    Path(__file__).resolve().parents[2]
    / "brain"
    / "synthetic-business-documents"
    / "moc-mien-florist"
    / "knowledge"
    / "25-bang-gia-san-pham.csv"
)


def _make_store(fake_s3: FakeS3Client) -> DocumentStore:
    store = DocumentStore(
        endpoint_url="http://fake-s3:8333",
        access_key="fake-key",
        secret_key="fake-secret",  # pragma: allowlist secret
        region_name="us-east-1",
    )
    store._s3 = fake_s3  # type: ignore[assignment]
    return store


def _seed_csv(store: DocumentStore, ws: str, doc_id: str, csv_text: str, title: str = "Bảng giá") -> None:
    tables_payload = build_tables_payload_from_csv(csv_text.lstrip("\ufeff"), sheet_name=title)
    store.store_document(
        workspace_id=ws,
        doc_id=doc_id,
        version=1,
        filename=Path(doc_id).name,
        content_bytes=csv_text.encode("utf-8"),
        actor="tester",
        doc_type=DocType.CSV,
        title=title,
        tables_payload=tables_payload,
    )
    store.record_indexed(ws, doc_id, 1, chunk_count=1, actor="tester")


def _make_hit(
    doc_id: str, idx: int, text: str, title: str = "Doc", doc_type: DocType = DocType.MARKDOWN
) -> RetrievedChunk:
    return RetrievedChunk(
        similarity=0.9,
        fused_rank=0,
        chunk_metadata=ChunkMetadata(
            doc_id=doc_id,
            content_sha256="sha-" + doc_id,
            version=1,
            title=title,
            doc_type=doc_type,
            location=title,
            heading_path=[title],
            chunk_index=idx,
            chunk_count=1,
            embedding_model="test",
            indexed_at="2026-10-19T00:00:00Z",
            page_content=text,
        ),
    )


class _StubRetriever:
    def __init__(self, hits: list[RetrievedChunk] | None = None) -> None:
        self.hits = list(hits or [])
        self.queries: list[str] = []

    def query(self, workspace_id: str, query_text: str, **kwargs: Any) -> KnowledgeQueryResult:
        self.queries.append(query_text)
        return KnowledgeQueryResult(
            workspace_id=workspace_id,
            status=QueryStatus.RETRIEVED if self.hits else QueryStatus.INSUFFICIENT_KNOWLEDGE,
            relevance_threshold=0.05,
            chunks=list(self.hits),
        )

    def read_chunks(self, workspace_id: str, doc_id: str, start_chunk: int = 0, limit: int = 10) -> ChunkReadResult:
        return ChunkReadResult(
            workspace_id=workspace_id,
            doc_id=doc_id,
            start_chunk=start_chunk,
            limit=limit,
            total_chunks=0,
            chunks=[],
        )


class _ScriptedLLM:
    def __init__(
        self,
        tool_responses: list[AIMessage] | None = None,
        drafts: list[dict[str, Any]] | None = None,
    ) -> None:
        self._tool_responses = list(tool_responses or [])
        self._drafts = list(drafts or [])
        self.bound_tool_names: list[str] | None = None
        self.tool_invocations: list[list[Any]] = []
        self.draft_invocations: list[list[Any]] = []

    def bind_tools(self, tools: list[Any]) -> _ScriptedLLM:
        self.bound_tool_names = [t.name for t in tools]
        return self

    def with_structured_output(self, schema: Any) -> Any:
        parent = self

        class _Structured:
            def invoke(self, messages: Any) -> Any:
                parent.draft_invocations.append(list(messages))
                raw = parent._drafts.pop(0)
                return schema.model_validate(raw)

        return _Structured()

    def invoke(self, messages: Any) -> AIMessage:
        self.tool_invocations.append(list(messages))
        if self._tool_responses:
            return self._tool_responses.pop(0)
        return AIMessage(content="", tool_calls=[])


# ---------------------------------------------------------------------------
# 1. Global & per-workspace feature flags (core/config.py)
# ---------------------------------------------------------------------------


def test_uc02_feature_flags_defaults_and_precedence(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    ws_dir = tmp_path / WS
    ws_dir.mkdir()
    monkeypatch.setenv("WORKSPACE_CONFIG_DIR", str(tmp_path))
    for var in (
        "UC02_AGENTIC_TOOLS_ENABLED",
        "UC02_DISABLED_TOOLS",
        "UC02_TOOL_SEARCH_KB_ENABLED",
        "UC02_TOOL_LIST_DOCUMENTS_ENABLED",
        "UC02_TOOL_READ_CHUNKS_ENABLED",
        "UC02_TOOL_QUERY_TABLE_ENABLED",
    ):
        monkeypatch.delenv(var, raising=False)

    # Defaults: all 4 tools enabled
    cfg = load_agent_config(WS)
    assert cfg.uc02_agentic_tools_enabled is True
    assert cfg.uc02_disabled_tools == frozenset()
    assert cfg.enabled_uc02_tools == UC02_TOOL_NAMES

    # Workspace disables master switch
    (ws_dir / "agent.yaml").write_text("uc02_agentic_tools_enabled: false\n", encoding="utf-8")
    cfg = load_agent_config(WS)
    assert cfg.uc02_agentic_tools_enabled is False
    assert cfg.enabled_uc02_tools == ()

    # Global disable ALWAYS overrides workspace enable (master switch)
    (ws_dir / "agent.yaml").write_text(
        "uc02_agentic_tools_enabled: true\nuc02_tool_query_table_enabled: true\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("UC02_AGENTIC_TOOLS_ENABLED", "false")
    cfg = load_agent_config(WS)
    assert cfg.uc02_agentic_tools_enabled is False
    assert cfg.enabled_uc02_tools == ()

    # Global per-tool disable overrides workspace per-tool enable
    monkeypatch.setenv("UC02_AGENTIC_TOOLS_ENABLED", "true")
    monkeypatch.setenv("UC02_TOOL_QUERY_TABLE_ENABLED", "false")
    monkeypatch.setenv("UC02_DISABLED_TOOLS", "read_chunks")
    (ws_dir / "agent.yaml").write_text(
        "uc02_tool_query_table_enabled: true\nuc02_disabled_tools: [list_documents]\n",
        encoding="utf-8",
    )
    cfg = load_agent_config(WS)
    assert cfg.uc02_disabled_tools == frozenset({"query_table", "read_chunks", "list_documents"})
    assert cfg.enabled_uc02_tools == ("search_kb",)

    # Invalid tool name rejected
    monkeypatch.setenv("UC02_DISABLED_TOOLS", "not_a_real_tool")
    with pytest.raises(ConfigError):
        load_agent_config(WS)


# ---------------------------------------------------------------------------
# 2. Feature flags in FaqAgent.answer
# ---------------------------------------------------------------------------


def test_faq_agent_master_switch_disabled_routes_preseed_to_draft(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    (tmp_path / WS).mkdir()
    monkeypatch.setenv("WORKSPACE_CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("UC02_AGENTIC_TOOLS_ENABLED", "false")

    hit = _make_hit("02-gio-mo-cua.md", 0, "Mở cửa từ 7:00 đến 21:00 mỗi ngày.", title="Giờ mở cửa")
    retriever = _StubRetriever([hit])
    llm = _ScriptedLLM(
        drafts=[
            {
                "answerable": True,
                "answer": "Dạ bên em mở cửa từ 7:00 đến 21:00 mỗi ngày ạ.",
                "citations": [{"source": 1, "quote": "Mở cửa từ 7:00 đến 21:00 mỗi ngày."}],
            }
        ]
    )
    agent = FaqAgent(WS, None, llm, retriever=retriever, business_name="Mộc Miên", relevance_threshold=0.05)

    # Even with short question (<4 words) and non-empty history, disabled tools ALWAYS pre-seed
    out = agent.answer("Mấy giờ?", history=["Xin chào"])
    assert out["no_info"] is False
    assert llm.bound_tool_names is None  # Zero tool-loop setup or calls
    assert llm.tool_invocations == []
    assert len(retriever.queries) == 1
    assert len(out["citations"]) == 1


def test_faq_agent_individual_tool_disabled_omitted_from_bind_prompt_and_rejected(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    (tmp_path / WS).mkdir()
    monkeypatch.setenv("WORKSPACE_CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("UC02_DISABLED_TOOLS", "query_table")

    hit = _make_hit("02-gio-mo-cua.md", 0, "Mở cửa từ 7:00 đến 21:00 mỗi ngày.", title="Giờ mở cửa")
    retriever = _StubRetriever([hit])
    llm = _ScriptedLLM(
        tool_responses=[
            AIMessage(
                content="",
                tool_calls=[{"name": "query_table", "args": {"doc_id": "25-bang-gia.csv"}, "id": "qt1"}],
            ),
            AIMessage(content="", tool_calls=[]),
        ],
        drafts=[
            {
                "answerable": True,
                "answer": "Dạ bên em mở cửa từ 7:00 đến 21:00 mỗi ngày ạ.",
                "citations": [{"source": 1, "quote": "Mở cửa từ 7:00 đến 21:00 mỗi ngày."}],
            }
        ],
    )
    agent = FaqAgent(WS, None, llm, retriever=retriever, business_name="Mộc Miên", relevance_threshold=0.05)
    out = agent.answer("Cho em hỏi mấy giờ mở cửa ạ?", history=[])

    assert llm.bound_tool_names is not None
    assert "query_table" not in llm.bound_tool_names
    system_prompt = str(llm.tool_invocations[0][0].content)
    assert "query_table" not in system_prompt
    # Hallucinated call to disabled tool was rejected cleanly
    tool_msg = str(llm.tool_invocations[1][-1].content)
    assert "disabled" in tool_msg.lower()
    assert out["table_queries"] == []


# ---------------------------------------------------------------------------
# 3. Conditional Round-1 pre-seed, prompt <history>, caps, duplicate rejection, scalable list_documents
# ---------------------------------------------------------------------------


def test_prompt_history_adjacent_to_question():
    assert USER_TEMPLATE.index("<sources>") < USER_TEMPLATE.index("<history>") < USER_TEMPLATE.index("<question>")


def test_conditional_round1_preseed_rules(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    (tmp_path / WS).mkdir()
    monkeypatch.setenv("WORKSPACE_CONFIG_DIR", str(tmp_path))
    monkeypatch.delenv("UC02_AGENTIC_TOOLS_ENABLED", raising=False)
    monkeypatch.delenv("UC02_DISABLED_TOOLS", raising=False)

    hit = _make_hit("02-gio-mo-cua.md", 0, "Mở cửa từ 7:00 đến 21:00 mỗi ngày.", title="Giờ mở cửa")

    # 1. Empty history + >=4 words -> pre-seed runs, model stops immediately with 0 tool calls
    ret1 = _StubRetriever([hit])
    llm1 = _ScriptedLLM(
        tool_responses=[AIMessage(content="", tool_calls=[])],
        drafts=[
            {
                "answerable": True,
                "answer": "Dạ mở cửa từ 7:00 đến 21:00 mỗi ngày ạ.",
                "citations": [{"source": 1, "quote": "Mở cửa từ 7:00 đến 21:00 mỗi ngày."}],
            }
        ],
    )
    agent1 = FaqAgent(WS, None, llm1, retriever=ret1, business_name="Mộc Miên", relevance_threshold=0.05)
    out1 = agent1.answer("Shop mở cửa mấy giờ vậy?", history=[])
    assert ret1.queries == ["Shop mở cửa mấy giờ vậy?"]
    assert "Mở cửa từ 7:00 đến 21:00 mỗi ngày." in str(llm1.tool_invocations[0][1].content)
    assert out1["no_info"] is False
    assert out1["preseeded"] is True
    uc02_step = step_summary(
        "uc02", {}, {"details": {"rag": out1, "citations": out1["citations"]}, "draft": out1["reply"]}
    )
    assert uc02_step["output"]["preseeded"] is True

    # 2. Non-empty history -> NO pre-seed
    ret2 = _StubRetriever([hit])
    llm2 = _ScriptedLLM(tool_responses=[AIMessage(content="", tool_calls=[])])
    agent2 = FaqAgent(WS, None, llm2, retriever=ret2, business_name="Mộc Miên", relevance_threshold=0.05)
    out2 = agent2.answer("Shop mở cửa mấy giờ vậy?", history=["Khách hỏi về hoa"])
    assert ret2.queries == []
    assert out2["preseeded"] is False

    # 3. < 4 words -> NO pre-seed
    ret3 = _StubRetriever([hit])
    llm3 = _ScriptedLLM(tool_responses=[AIMessage(content="", tool_calls=[])])
    agent3 = FaqAgent(WS, None, llm3, retriever=ret3, business_name="Mộc Miên", relevance_threshold=0.05)
    out3 = agent3.answer("Giờ mở cửa?", history=[])
    assert ret3.queries == []
    assert out3["preseeded"] is False


def test_max_tool_steps_6_and_table_query_quota_and_duplicates(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, fake_s3: FakeS3Client
):
    (tmp_path / WS).mkdir()
    monkeypatch.setenv("WORKSPACE_CONFIG_DIR", str(tmp_path))
    monkeypatch.delenv("UC02_AGENTIC_TOOLS_ENABLED", raising=False)
    monkeypatch.delenv("UC02_DISABLED_TOOLS", raising=False)

    assert MAX_TOOL_STEPS == 6
    assert MAX_TABLE_QUERIES == 5
    assert MAX_LIST_DOCUMENTS_CALLS == 3

    store = _make_store(fake_s3)
    _seed_csv(
        store,
        WS,
        "menu.csv",
        "sku,ten,gia\nA1,Hoa A,10000\nA2,Hoa B,20000\nA3,Hoa C,30000\n",
        title="Bảng giá",
    )
    table_svc = TableQueryService(store)
    ret = _StubRetriever([])

    # Test: schema error does NOT charge quota; duplicate call rejected as budget_skipped
    llm = _ScriptedLLM(
        tool_responses=[
            # Step 1: unknown column -> schema error, quota stays 5/5
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "query_table",
                        "args": {"doc_id": "menu.csv", "filters": [{"column": "price", "op": "lt", "value": 50000}]},
                        "id": "qt_bad",
                    }
                ],
            ),
            # Step 2: valid query -> quota becomes 4/5
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "query_table",
                        "args": {"doc_id": "menu.csv", "filters": [{"column": "gia", "op": "lt", "value": 25000}]},
                        "id": "qt_ok",
                    }
                ],
            ),
            # Step 3: exact duplicate -> budget_skipped=True, stops loop immediately, quota stays 4/5
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "query_table",
                        "args": {"doc_id": "menu.csv", "filters": [{"column": "gia", "op": "lt", "value": 25000}]},
                        "id": "qt_dup",
                    }
                ],
            ),
        ],
        drafts=[
            {
                "answerable": True,
                "answer": "Dạ có 2 sản phẩm phù hợp là Hoa A (10000đ) và Hoa B (20000đ) ạ.",
                "citations": [
                    {
                        "source": 1,
                        "quote": "Bảng: menu.csv | Tổng số dòng: 3 | Số dòng khớp: 2 | Hiển thị: 1..2/2",
                    }
                ],
            }
        ],
    )
    agent = FaqAgent(
        WS,
        None,
        llm,
        retriever=ret,
        document_store=store,
        table_query_service=table_svc,
        business_name="Mộc Miên",
        relevance_threshold=0.05,
    )
    out = agent.answer("Hoa rẻ?", history=[])
    assert out["no_info"] is False
    # Step 1 error mentioned exact headers and 5/5 remaining
    err_obs = str(llm.tool_invocations[1][-1].content)
    assert "sku" in err_obs and "gia" in err_obs
    assert "table_queries_remaining=5/5" in err_obs
    # Step 2 succeeded with 4/5 remaining
    ok_obs = str(llm.tool_invocations[2][-1].content)
    assert "table_queries_remaining=4/5" in ok_obs
    # Only 1 table_query recorded (schema error and duplicate not charged)
    assert len(out["table_queries"]) == 1
    assert out["table_queries"][0]["matched_rows"] == 2


def test_step_cap_and_table_query_quota_exhaustion(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, fake_s3: FakeS3Client
):
    (tmp_path / WS).mkdir()
    monkeypatch.setenv("WORKSPACE_CONFIG_DIR", str(tmp_path))
    monkeypatch.delenv("UC02_AGENTIC_TOOLS_ENABLED", raising=False)
    monkeypatch.delenv("UC02_DISABLED_TOOLS", raising=False)

    store = _make_store(fake_s3)
    _seed_csv(
        store,
        WS,
        "menu.csv",
        "sku,ten,gia\nA1,Hoa A,10000\nA2,Hoa B,20000\nA3,Hoa C,30000\n",
        title="Bảng giá",
    )
    table_svc = TableQueryService(store)

    # 1. Table-query quota exhaustion: 6 distinct queries -> 5 execute, 6th hits remaining=0/5 and stops
    six_table_calls = [
        AIMessage(
            content="",
            tool_calls=[
                {
                    "name": "query_table",
                    "args": {
                        "doc_id": "menu.csv",
                        "filters": [{"column": "gia", "op": "lte", "value": (i + 1) * 10000}],
                    },
                    "id": f"qt_{i}",
                }
            ],
        )
        for i in range(6)
    ]
    llm_quota = _ScriptedLLM(tool_responses=six_table_calls)
    agent_quota = FaqAgent(
        WS, None, llm_quota, retriever=_StubRetriever([]), document_store=store, table_query_service=table_svc
    )
    out_quota = agent_quota.answer("Xem giá?", history=[])
    assert len(out_quota["table_queries"]) == MAX_TABLE_QUERIES
    assert len(llm_quota.tool_invocations) == 6
    assert "table_queries_remaining=0/5" in str(llm_quota.tool_invocations[5][-1].content)

    # 2. Hard MAX_TOOL_STEPS = 6 cap: 5 distinct table queries + 1 list_documents + 1 extra queued call never reached
    step_calls = [
        AIMessage(
            content="",
            tool_calls=[
                {
                    "name": "query_table",
                    "args": {
                        "doc_id": "menu.csv",
                        "filters": [{"column": "gia", "op": "lte", "value": (i + 1) * 10000}],
                    },
                    "id": f"st_{i}",
                }
            ],
        )
        for i in range(5)
    ] + [
        AIMessage(
            content="", tool_calls=[{"name": "list_documents", "args": {"offset": 0, "limit": 10}, "id": "st_5"}]
        ),
        AIMessage(
            content="",
            tool_calls=[{"name": "list_documents", "args": {"offset": 1, "limit": 10}, "id": "st_6_unreached"}],
        ),
    ]
    llm_steps = _ScriptedLLM(tool_responses=step_calls)
    agent_steps = FaqAgent(
        WS,
        None,
        llm_steps,
        retriever=_StubRetriever([]),
        document_store=store,
        table_query_service=table_svc,
        catalog_provider=lambda _ws: [
            DocumentCatalogEntry(doc_id="menu.csv", title="Bảng giá", doc_type="csv", chunk_count=1)
        ],
    )
    out_steps = agent_steps.answer("Xem giá?", history=[])
    assert len(llm_steps.tool_invocations) == MAX_TOOL_STEPS
    assert len(out_steps["table_queries"]) == 5
    assert out_steps["list_documents_calls"] == 1


def test_scalable_list_documents_filtering_pagination_and_duplicate_rejection(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    (tmp_path / WS).mkdir()
    monkeypatch.setenv("WORKSPACE_CONFIG_DIR", str(tmp_path))
    monkeypatch.delenv("UC02_AGENTIC_TOOLS_ENABLED", raising=False)
    monkeypatch.delenv("UC02_DISABLED_TOOLS", raising=False)

    catalog = [
        DocumentCatalogEntry(doc_id="01-chinh-sach.md", title="Chính sách đổi trả", doc_type="markdown", chunk_count=2),
        DocumentCatalogEntry(doc_id="25-bang-gia.csv", title="Bảng giá hoa tươi", doc_type="csv", chunk_count=1),
        DocumentCatalogEntry(doc_id="26-phu-kien.csv", title="Bảng giá phụ kiện", doc_type="csv", chunk_count=1),
    ]
    llm = _ScriptedLLM(
        tool_responses=[
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "list_documents",
                        "args": {"query": "bang gia", "doc_type": "csv", "offset": 0, "limit": 1},
                        "id": "l1",
                    }
                ],
            ),
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "list_documents",
                        "args": {"query": "bang gia", "doc_type": "csv", "offset": 1, "limit": 1},
                        "id": "l2",
                    }
                ],
            ),
            # Exact duplicate of l2 -> skipped without charging 3rd call
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "list_documents",
                        "args": {"query": "bang gia", "doc_type": "csv", "offset": 1, "limit": 1},
                        "id": "l3",
                    }
                ],
            ),
        ]
    )
    agent = FaqAgent(
        WS,
        None,
        llm,
        retriever=_StubRetriever([]),
        catalog_provider=lambda _ws: catalog,
        business_name="Mộc Miên",
        relevance_threshold=0.05,
    )
    out = agent.answer("Xem bảng giá?", history=[])
    assert out["list_documents_calls"] == 2
    obs1 = str(llm.tool_invocations[1][-1].content)
    assert "showing=1..1 of 2 (total_active=3)" in obs1
    assert "list_calls_remaining=2/3" in obs1
    assert "25-bang-gia.csv" in obs1 and "26-phu-kien.csv" not in obs1
    obs2 = str(llm.tool_invocations[2][-1].content)
    assert "showing=2..2 of 2 (total_active=3)" in obs2
    assert "list_calls_remaining=1/3" in obs2
    assert "26-phu-kien.csv" in obs2


# ---------------------------------------------------------------------------
# 4. Smoke verification: MM-COUNT and MM-UNDER-70K on real Moc Mien CSV
# ---------------------------------------------------------------------------


def _load_or_build_moc_mien_csv() -> str:
    if CSV_PATH.is_file():
        return CSV_PATH.read_text(encoding="utf-8-sig")
    rows = [
        "sku,ten_san_pham,danh_muc,gia_vnd",
        "HL10,Đồng tiền,Hoa lẻ theo cành,10000",
        "HL09,Lay ơn,Hoa lẻ theo cành,12000",
        "HL06,Cát tường,Hoa lẻ theo cành,15000",
        "PK01,Thiệp viết tay,Phụ kiện & quà tặng,15000",
        "HL01,Hồng đỏ Đà Lạt,Hoa lẻ theo cành,18000",
        "HL07,Cúc mẫu đơn,Hoa lẻ theo cành,20000",
        "HL03,Hướng dương,Hoa lẻ theo cành,30000",
        "HL08,Lily,Hoa lẻ theo cành,45000",
        "HL02,Hồng Ecuador,Hoa lẻ theo cành,55000",
        "PK02,Hoa Cài Áo Chú Rể,Phụ kiện & quà tặng,60000",
        "HL04,Tulip Hà Lan,Hoa lẻ theo cành,65000",
        "HL05,Cẩm tú cầu,Hoa lẻ theo cành,70000",
        "HL11,Mẫu đơn nhập khẩu,Hoa lẻ theo cành,95000",
    ]
    for i in range(1, 12):
        rows.append(f"BH{i:02d},Bó hoa mẫu {i},Bó hoa,{350000 + i * 50000}")
    for i in range(3, 7):
        rows.append(f"PK{i:02d},Phụ kiện {i},Phụ kiện & quà tặng,{80000 + i * 10000}")
    for i in range(1, 23):
        rows.append(f"GH{i:02d},Giỏ hoa {i},Giỏ hoa & kệ hoa,{400000 + i * 50000}")
    assert len(rows) - 1 == 50
    return "\n".join(rows) + "\n"


def test_smoke_mm_count_and_mm_under_70k_with_citations_and_trace_meta(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, fake_s3: FakeS3Client
):
    (tmp_path / WS).mkdir()
    monkeypatch.setenv("WORKSPACE_CONFIG_DIR", str(tmp_path))
    monkeypatch.delenv("UC02_AGENTIC_TOOLS_ENABLED", raising=False)
    monkeypatch.delenv("UC02_DISABLED_TOOLS", raising=False)
    monkeypatch.setattr("agents.orchestrator.uc02._resolve_citation_settings", lambda _ws: ({}, {}))

    csv_text = _load_or_build_moc_mien_csv()
    store = _make_store(fake_s3)
    _seed_csv(store, WS, "25-bang-gia-san-pham.csv", csv_text, title="Bảng giá sản phẩm")
    table_svc = TableQueryService(store)

    # MM-COUNT: exact total rows = 50, grouped by danh_muc
    llm_count = _ScriptedLLM(
        tool_responses=[
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "query_table",
                        "args": {"doc_id": "25-bang-gia-san-pham.csv", "group_by": "danh_muc", "limit": 5},
                        "id": "mm_count",
                    }
                ],
            ),
            AIMessage(content="", tool_calls=[]),
        ],
        drafts=[
            {
                "answerable": True,
                "answer": (
                    "Dạ hiện tại bảng giá của shop có tổng cộng 50 sản phẩm "
                    "(trong đó 11 Bó hoa, 11 Hoa lẻ theo cành, 6 Phụ kiện & quà tặng) ạ."
                ),
                "citations": [
                    {
                        "source": 1,
                        "quote": (
                            "Bảng: 25-bang-gia-san-pham.csv | Tổng số dòng: 50 | Số dòng khớp: 50 | Hiển thị: 1..5/50"
                        ),
                    }
                ],
            }
        ],
    )
    ans_count = FaqAnswerer(
        factory=lambda ws, ns, _llm: FaqAgent(
            ws,
            ns,
            llm_count,
            retriever=_StubRetriever([]),
            document_store=store,
            table_query_service=table_svc,
            business_name="Mộc Miên Florist",
            relevance_threshold=0.05,
        )
    ).answer("Shop bán bao nhiêu sản phẩm hoa vậy?", WS, [])

    assert ans_count.meta["no_info"] is False
    assert len(ans_count.citations) == 1
    assert len(ans_count.meta["table_queries"]) == 1
    assert ans_count.meta["table_queries"][0]["total_rows"] == 50
    uc02_step = step_summary(
        "uc02", {}, {"details": {"rag": ans_count.meta, "citations": ans_count.citations}, "draft": ans_count.reply}
    )
    assert uc02_step["output"]["table_queries"] == 1

    # MM-UNDER-70K: strict < 70,000 VND (excludes HL05 Cẩm tú cầu at 70,000 VND)
    llm_under = _ScriptedLLM(
        tool_responses=[
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "query_table",
                        "args": {
                            "doc_id": "25-bang-gia-san-pham.csv",
                            "filters": [{"column": "gia_vnd", "op": "lt", "value": "70k"}],
                            "columns": ["sku", "ten_san_pham", "danh_muc", "gia_vnd"],
                            "sort_by": "gia_vnd",
                            "sort_dir": "asc",
                            "limit": 20,
                        },
                        "id": "mm_under",
                    }
                ],
            ),
            AIMessage(content="", tool_calls=[]),
        ],
        drafts=[
            {
                "answerable": True,
                "answer": (
                    "Dạ hiện có 11 sản phẩm giá dưới 70k, gồm: Đồng tiền (10000đ), Lay ơn (12000đ), "
                    "Cát tường (15000đ), Thiệp viết tay (15000đ), Hồng đỏ Đà Lạt (18000đ), Cúc mẫu đơn (20000đ), "
                    "Hướng dương (30000đ), Lily (45000đ), Hồng Ecuador (55000đ), Hoa Cài Áo Chú Rể (60000đ), "
                    "và Tulip Hà Lan (65000đ) ạ."
                ),
                "citations": [
                    {
                        "source": 1,
                        "quote": (
                            "Bảng: 25-bang-gia-san-pham.csv | Tổng số dòng: 50 | Số dòng khớp: 11 | Hiển thị: 1..11/11"
                        ),
                    }
                ],
            }
        ],
    )
    ans_under = FaqAnswerer(
        factory=lambda ws, ns, _llm: FaqAgent(
            ws,
            ns,
            llm_under,
            retriever=_StubRetriever([]),
            document_store=store,
            table_query_service=table_svc,
            business_name="Mộc Miên Florist",
            relevance_threshold=0.05,
        )
    ).answer("Có những sản phẩm hoa nào giá dưới 70k?", WS, [])

    assert ans_under.meta["no_info"] is False
    assert len(ans_under.citations) == 1
    assert ans_under.meta["table_queries"][0]["matched_rows"] == 11
    # Verify 70,000 VND item (HL05 Cẩm tú cầu) is strictly excluded from evidence and reply
    evidence_text = "\n".join(e["text"] for e in ans_under.meta["evidence"])
    assert "HL05" not in evidence_text
    assert "Cẩm tú cầu" not in evidence_text
    assert "Hồng đỏ Đà Lạt" in evidence_text
    assert "Hướng dương" in evidence_text
    assert "Cát tường" in evidence_text
    assert "Đồng tiền" in evidence_text
    assert "Tulip Hà Lan" in evidence_text


# ---------------------------------------------------------------------------
# 5. Experimental 1-call submit_answer tool exit (ticket 08)
# ---------------------------------------------------------------------------


def test_single_call_submit_answer_verified_exit_repair_and_abstention(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    (tmp_path / WS).mkdir()
    monkeypatch.setenv("WORKSPACE_CONFIG_DIR", str(tmp_path))
    monkeypatch.delenv("UC02_AGENTIC_TOOLS_ENABLED", raising=False)
    monkeypatch.delenv("UC02_DISABLED_TOOLS", raising=False)

    # Default off: submit_answer is not bound
    monkeypatch.delenv("UC02_SINGLE_CALL_SUBMIT_ENABLED", raising=False)
    assert load_agent_config(WS).uc02_single_call_submit_enabled is False

    # Precedence: workspace true + env unset -> True
    ws_yaml = tmp_path / WS / "agent.yaml"
    ws_yaml.write_text("uc02_single_call_submit_enabled: true\n", encoding="utf-8")
    assert load_agent_config(WS).uc02_single_call_submit_enabled is True

    # Precedence: workspace false + env true -> False
    ws_yaml.write_text("uc02_single_call_submit_enabled: false\n", encoding="utf-8")
    monkeypatch.setenv("UC02_SINGLE_CALL_SUBMIT_ENABLED", "true")
    assert load_agent_config(WS).uc02_single_call_submit_enabled is False

    # Precedence: workspace true + env false -> False (global disable always wins)
    ws_yaml.write_text("uc02_single_call_submit_enabled: true\n", encoding="utf-8")
    monkeypatch.setenv("UC02_SINGLE_CALL_SUBMIT_ENABLED", "false")
    assert load_agent_config(WS).uc02_single_call_submit_enabled is False

    # Clean workspace override and enable 1-call submit_answer via env
    ws_yaml.unlink()
    monkeypatch.setenv("UC02_SINGLE_CALL_SUBMIT_ENABLED", "true")
    assert load_agent_config(WS).uc02_single_call_submit_enabled is True

    preseed_hit = _make_hit(
        "02-gio-mo-cua.md",
        0,
        "Mở cửa từ 7:00 đến 21:00 mỗi ngày tại 123 Nguyễn Trãi.",
        title="Giờ mở cửa",
    )

    # 1. Valid 1-call submit_answer exits in 1 LLM call with 0 _draft calls
    llm_ok = _ScriptedLLM(
        tool_responses=[
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "submit_answer",
                        "args": {
                            "answerable": True,
                            "answer": "Dạ tiệm mở cửa từ 7:00 đến 21:00 mỗi ngày ạ.",
                            "citations": [
                                {"source": 1, "quote": "Mở cửa từ 7:00 đến 21:00 mỗi ngày tại 123 Nguyễn Trãi."}
                            ],
                        },
                        "id": "sub_1",
                    }
                ],
            )
        ],
        drafts=[],
    )
    agent_ok = FaqAgent(WS, None, llm_ok, retriever=_StubRetriever([preseed_hit]), business_name="Mộc Miên")
    out_ok = agent_ok.answer("Tiệm mở cửa từ mấy giờ đến mấy giờ?", history=[])
    assert out_ok["no_info"] is False
    assert out_ok["single_call_submit_used"] is True
    assert out_ok["attempts"] == 1
    assert llm_ok.bound_tool_names is not None
    assert "submit_answer" in llm_ok.bound_tool_names
    assert len(llm_ok.tool_invocations) == 1
    assert len(llm_ok.draft_invocations) == 0
    assert len(out_ok["citations"]) == 1

    # 2. Unsupported number in submit_answer is rejected by CitationVerifier and repaired on step 2
    llm_repair = _ScriptedLLM(
        tool_responses=[
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "submit_answer",
                        "args": {
                            "answerable": True,
                            "answer": "Dạ tiệm mở cửa đến 22:00 ạ.",
                            "citations": [
                                {"source": 1, "quote": "Mở cửa từ 7:00 đến 21:00 mỗi ngày tại 123 Nguyễn Trãi."}
                            ],
                        },
                        "id": "sub_bad",
                    }
                ],
            ),
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "submit_answer",
                        "args": {
                            "answerable": True,
                            "answer": "Dạ tiệm mở cửa đến 21:00 ạ.",
                            "citations": [
                                {"source": 1, "quote": "Mở cửa từ 7:00 đến 21:00 mỗi ngày tại 123 Nguyễn Trãi."}
                            ],
                        },
                        "id": "sub_good",
                    }
                ],
            ),
        ],
        drafts=[],
    )
    agent_repair = FaqAgent(WS, None, llm_repair, retriever=_StubRetriever([preseed_hit]), business_name="Mộc Miên")
    out_repair = agent_repair.answer("Tiệm mở cửa đến mấy giờ mỗi ngày?", history=[])
    assert out_repair["no_info"] is False
    assert out_repair["attempts"] == 2
    assert "21:00" in out_repair["reply"]
    assert "CitationVerifier" in str(llm_repair.tool_invocations[1][-1].content)
    assert len(llm_repair.draft_invocations) == 0

    # 3. Unanswerable submit_answer returns NO_INFO_REPLY with zero citations
    llm_abstain = _ScriptedLLM(
        tool_responses=[
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "submit_answer",
                        "args": {"answerable": False, "answer": "", "citations": []},
                        "id": "sub_ood",
                    }
                ],
            )
        ],
        drafts=[],
    )
    agent_abstain = FaqAgent(WS, None, llm_abstain, retriever=_StubRetriever([preseed_hit]), business_name="Mộc Miên")
    out_abstain = agent_abstain.answer("Shop có bán hoa sen trắng quan âm không?", history=[])
    assert out_abstain["no_info"] is True
    assert out_abstain["reason"] == "llm_unanswerable"
    assert out_abstain["citations"] == []
    assert len(llm_abstain.draft_invocations) == 0


def test_agentic_faq_propagates_runnable_config_and_trace_callback(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    """RunnableConfig and HelpdeskTraceCallbackHandler propagate across pre-seed, read_chunks, tool loop, and draft."""
    from langchain_core.runnables import RunnableConfig

    from observability.middleware import get_trace_handler
    from observability.tracer import HelpdeskTraceCallbackHandler
    from services.knowledge.retriever import KnowledgeRetriever
    from services.knowledge.schemas import ChunkReadResult, KnowledgeQueryResult, QueryStatus

    (tmp_path / WS).mkdir()
    monkeypatch.setenv("WORKSPACE_CONFIG_DIR", str(tmp_path))
    monkeypatch.delenv("UC02_AGENTIC_TOOLS_ENABLED", raising=False)
    monkeypatch.delenv("UC02_DISABLED_TOOLS", raising=False)
    monkeypatch.delenv("UC02_SINGLE_CALL_SUBMIT_ENABLED", raising=False)

    hit = _make_hit("policy.md", 0, "Mở cửa từ 7:00 đến 21:00 mỗi ngày.")
    read_hit = _make_hit("policy.md", 1, "Chi nhánh Quận 1 mở cửa cuối tuần.")

    seen_query_callbacks: list[Any] = []
    seen_read_callbacks: list[Any] = []
    seen_bound_configs: list[Any] = []
    seen_draft_configs: list[Any] = []

    class _TracingRetriever:
        def query(self, workspace_id: str, query_text: str, *, trace_callback: Any = None, **_kwargs: Any):
            seen_query_callbacks.append(trace_callback)
            return KnowledgeQueryResult(
                workspace_id=workspace_id,
                status=QueryStatus.RETRIEVED,
                relevance_threshold=0.05,
                chunks=[hit],
            )

        def read_chunks(
            self,
            workspace_id: str,
            doc_id: str,
            *,
            start_chunk: int = 0,
            limit: int = 5,
            trace_callback: Any = None,
        ):
            seen_read_callbacks.append(trace_callback)
            return ChunkReadResult(
                workspace_id=workspace_id,
                doc_id=doc_id,
                total_chunks=2,
                start_chunk=start_chunk,
                limit=limit,
                chunks=[read_hit],
            )

    class _TracingBound:
        def __init__(self, responses: list[AIMessage]) -> None:
            self._responses = list(responses)

        def invoke(self, _messages: Any, *, config: Any = None) -> AIMessage:
            seen_bound_configs.append(config)
            return self._responses.pop(0)

    class _TracingStructured:
        def invoke(self, _messages: Any, *, config: Any = None) -> dict[str, Any]:
            seen_draft_configs.append(config)
            return {
                "answerable": True,
                "answer": "Dạ tiệm mở cửa từ 7:00 đến 21:00 mỗi ngày ạ.",
                "citations": [{"source": 1, "quote": "Mở cửa từ 7:00 đến 21:00 mỗi ngày."}],
            }

    class _TracingLLM:
        def bind_tools(self, _tools: Any) -> _TracingBound:
            return _TracingBound(
                [
                    AIMessage(
                        content="",
                        tool_calls=[
                            {
                                "name": "read_chunks",
                                "args": {"doc_id": "policy.md", "start_chunk": 1, "limit": 1},
                                "id": "r1",
                            }
                        ],
                    ),
                    AIMessage(content="", tool_calls=[]),
                ]
            )

        def with_structured_output(self, _schema: Any) -> _TracingStructured:
            return _TracingStructured()

    handler = HelpdeskTraceCallbackHandler(
        workspace_id=WS,
        conversation_id="conv-trace-uc02",
        run_id="run-trace-uc02",
    )
    config: RunnableConfig = {"callbacks": [handler]}
    agent = FaqAgent(WS, None, _TracingLLM(), retriever=_TracingRetriever(), business_name="Mộc Miên")
    out = agent.answer("Tiệm mở cửa từ mấy giờ?", history=[], config=config)

    assert out["no_info"] is False
    assert len(seen_query_callbacks) == 1
    assert get_trace_handler(seen_query_callbacks[0]) is handler
    assert len(seen_read_callbacks) == 1
    assert get_trace_handler(seen_read_callbacks[0]) is handler
    assert len(seen_bound_configs) == 2 and all(c is not None for c in seen_bound_configs)
    assert len(seen_draft_configs) == 1 and seen_draft_configs[0] is not None

    # Also verify KnowledgeRetriever.read_chunks emits retrieval telemetry via trace_callback
    from unittest.mock import MagicMock

    mock_vs = MagicMock()
    mock_vs.scroll_document_chunks.return_value = [MagicMock(id="p0", payload=hit.chunk_metadata.model_dump())]
    trace_events: list[dict[str, Any]] = []
    real_retriever = KnowledgeRetriever(vector_store=mock_vs, embedder=MagicMock())
    res = real_retriever.read_chunks(WS, "policy.md", start_chunk=0, limit=1, trace_callback=trace_events.append)
    assert len(res.chunks) == 1
    assert len(trace_events) == 1
    assert trace_events[0]["documents_count"] == 1
    assert trace_events[0]["status"] == "success"
