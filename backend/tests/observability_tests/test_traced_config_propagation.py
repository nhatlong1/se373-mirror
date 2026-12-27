"""Comprehensive tests for traced RunnableConfig & callback propagation across all LLM/LangGraph/embedding sites."""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import MagicMock, patch

import pytest
from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from pydantic import ValidationError
from qdrant_client import models

from agents.orchestrator.graph import BizCareOrchestrator
from agents.orchestrator.uc02 import FaqAnswerer
from agents.uc01_intent_extraction.classifier import IntentClassifier
from agents.uc01_intent_extraction.schemas import (
    Intent,
    LLMIntentOutput,
    Sentiment,
)
from agents.uc01_intent_extraction.tenant import TenantProfile
from agents.uc01_intent_extraction.workflow import UC01Workflow
from agents.uc02_faq.agent import FaqAgent
from agents.uc03_agent.agent import UC03Agent
from agents.uc08_reviewer.agent import ReviewerAgent, default_reviser, run_review_loop
from agents.uc08_reviewer.prompt import extract_brand_voice_rules, extract_policy_rules
from memory.compaction import compact_conversation
from observability.middleware import (
    create_traced_config,
    extract_callbacks,
    get_trace_handler,
    propagate_config,
)
from observability.storage import get_workspace_traces
from observability.trace_writer import flush_trace_writer
from observability.tracer import HelpdeskTraceCallbackHandler
from schemas.reply_review import (
    ExtractedBrandVoiceRules,
    ExtractedPolicyRules,
    ReplyReview,
    ReviewContext,
    ReviewFinding,
)
from services.knowledge.embedder import KnowledgeEmbedder
from services.knowledge.retriever import KnowledgeRetriever
from services.knowledge.schemas import (
    ChunkMetadata,
    CitedAnswerDraft,
    DocType,
    DraftCitation,
    KnowledgeQueryResult,
    QueryStatus,
    RetrievedChunk,
)
from tools.confirmation import ConfirmationGate, PendingActionStore, TurnContext
from tools.result import tool_result


class _RecordingCallbackHandler(BaseCallbackHandler):
    """Minimal LangChain callback handler to assert external tracer propagation."""

    def __init__(self, name: str = "external-tracer") -> None:
        super().__init__()
        self.name = name
        self.chain_starts: list[dict[str, Any]] = []
        self.llm_starts: list[dict[str, Any]] = []

    def on_chain_start(self, serialized, inputs, **kwargs):
        self.chain_starts.append({"serialized": serialized, "kwargs": kwargs})

    def on_llm_start(self, serialized, prompts, **kwargs):
        self.llm_starts.append({"serialized": serialized, "kwargs": kwargs})


class _SpyStructuredRunnable:
    """Captures `config` passed to `.invoke(...)` and returns a canned value."""

    def __init__(self, result: Any, *, raise_exc: Exception | None = None) -> None:
        self.result = result
        self.raise_exc = raise_exc
        self.configs: list[Any] = []

    def invoke(self, prompt: Any, config: Any = None, **kwargs: Any) -> Any:
        self.configs.append(config)
        if self.raise_exc is not None:
            raise self.raise_exc
        return self.result


class _SpyLLM:
    """Fake ChatModel that records `config` on both `.invoke` and `.with_structured_output().invoke`."""

    def __init__(
        self,
        *,
        invoke_responses: list[Any] | None = None,
        structured_result: Any = None,
        structured_exc: Exception | None = None,
        bound_responses: list[Any] | None = None,
    ) -> None:
        self._invoke_responses = list(invoke_responses or [AIMessage(content="Dạ, em đã hỗ trợ xong ạ.")])
        self._bound_responses = list(bound_responses or self._invoke_responses)
        self.invoke_configs: list[Any] = []
        self.bound_configs: list[Any] = []
        self.structured_spy = _SpyStructuredRunnable(structured_result, raise_exc=structured_exc)

    def invoke(self, messages: Any, config: Any = None, **kwargs: Any) -> Any:
        self.invoke_configs.append(config)
        if len(self._invoke_responses) > 1:
            return self._invoke_responses.pop(0)
        return self._invoke_responses[0]

    def with_structured_output(self, schema: Any, **kwargs: Any) -> _SpyStructuredRunnable:
        return self.structured_spy

    def bind_tools(self, tools: Any, **kwargs: Any) -> Any:
        parent = self

        class _Bound:
            def invoke(self, messages: Any, config: Any = None, **ikwargs: Any) -> Any:
                parent.bound_configs.append(config)
                if len(parent._bound_responses) > 1:
                    return parent._bound_responses.pop(0)
                return parent._bound_responses[0]

        return _Bound()


def _make_sample_profile() -> TenantProfile:
    return TenantProfile(
        workspace_id="moc-mien-florist",
        name="Mộc Miên Florist",
        industry="florist",
    )


def _make_sample_intent(intent_name: Intent = Intent.FAQ) -> LLMIntentOutput:
    return LLMIntentOutput(
        intents=[intent_name],
        primary_intent=intent_name,
        sentiment=Sentiment.NEUTRAL,
        confidence=0.95,
        rationale="test",
    )


# ---------------------------------------------------------------------------
# 1. Middleware helpers & offline safety
# ---------------------------------------------------------------------------


def test_create_traced_config_handles_non_uuid_run_id_and_thread_id():
    extra = _RecordingCallbackHandler("extra")
    cfg = create_traced_config(
        workspace_id="moc-mien-florist",
        conversation_id="sess-1",
        run_id="run-abcdef123456",
        thread_id="orch:moc-mien-florist:sess-1",
        extra_callbacks=[extra],
    )
    assert isinstance(cfg["run_id"], uuid.UUID)
    assert cfg["configurable"]["thread_id"] == "orch:moc-mien-florist:sess-1"
    assert cfg["metadata"]["run_id"] == "run-abcdef123456"

    handler = get_trace_handler(cfg)
    assert isinstance(handler, HelpdeskTraceCallbackHandler)
    assert handler.run_id == "run-abcdef123456"
    assert extra in extract_callbacks(cfg)

    # Deterministic UUIDv5 for identical non-UUID strings
    cfg2 = create_traced_config(
        workspace_id="moc-mien-florist",
        conversation_id="sess-1",
        run_id="run-abcdef123456",
    )
    assert cfg2["run_id"] == cfg["run_id"]

    # propagate_config strips run_id and configurable while preserving callbacks, tags, metadata
    child = propagate_config(cfg)
    assert child is not None
    assert "run_id" not in child
    assert "configurable" not in child
    assert get_trace_handler(child) is handler
    assert extra in extract_callbacks(child)
    assert child["metadata"]["run_id"] == "run-abcdef123456"


def test_create_traced_config_offline_safe_when_external_tracer_fails_or_missing(monkeypatch):
    monkeypatch.delenv("LANGFUSE_ENABLED", raising=False)
    monkeypatch.delenv("LANGFUSE_PUBLIC_KEY", raising=False)
    monkeypatch.delenv("LANGFUSE_SECRET_KEY", raising=False)

    with patch("observability.middleware.create_langfuse_handler", side_effect=RuntimeError("offline")):
        cfg = create_traced_config(
            workspace_id="moc-mien-florist",
            conversation_id="sess-offline",
            run_id="run-offline-1",
        )

    assert get_trace_handler(cfg) is not None
    assert cfg["metadata"]["workspace_id"] == "moc-mien-florist"


def test_create_traced_config_attaches_mocked_external_tracer():
    external = _RecordingCallbackHandler("langfuse-mock")
    with patch("observability.middleware.create_langfuse_handler", return_value=external):
        cfg = create_traced_config(
            workspace_id="moc-mien-florist",
            conversation_id="sess-ext",
            run_id="run-ext-1",
        )

    cbs = extract_callbacks(cfg)
    assert external in cbs
    assert get_trace_handler(cfg) is not None


# ---------------------------------------------------------------------------
# 2. UC-01 IntentClassifier & UC01Workflow propagation + standalone safety
# ---------------------------------------------------------------------------


def test_uc01_classifier_and_workflow_propagate_config_and_work_standalone():
    intent_result = _make_sample_intent(Intent.FAQ)
    spy_llm = _SpyLLM(structured_result=intent_result)
    clf = IntentClassifier(client=spy_llm)
    profile = _make_sample_profile()

    # Standalone (no config)
    out_standalone = clf.classify("Shop mở cửa mấy giờ?", profile)
    assert out_standalone.primary_intent == Intent.FAQ
    assert spy_llm.structured_spy.configs[-1] is None

    # With traced config
    ext = _RecordingCallbackHandler("ext-uc01")
    cfg = create_traced_config(
        workspace_id="moc-mien-florist",
        conversation_id="sess-uc01",
        run_id="run-uc01",
        extra_callbacks=[ext],
    )
    out_traced = clf.classify("Shop mở cửa mấy giờ?", profile, config=cfg)
    assert out_traced.primary_intent == Intent.FAQ
    assert ext in extract_callbacks(spy_llm.structured_spy.configs[-1])

    # UC01Workflow.classify & UC01Workflow.invoke with traced config
    wf = UC01Workflow(
        classifier=clf,
        profile_loader=lambda _ws: profile,
    )
    wf.classify("moc-mien-florist", "Shop mở cửa mấy giờ?", config=cfg)
    assert ext in extract_callbacks(spy_llm.structured_spy.configs[-1])
    assert len(ext.chain_starts) > 0

    # Standalone UC01Workflow.classify (no config)
    wf_out = wf.classify("moc-mien-florist", "Shop mở cửa mấy giờ?")
    assert wf_out["result"]["primary_intent"] == Intent.FAQ.value


# ---------------------------------------------------------------------------
# 3. UC-02 FaqAgent, FaqAnswerer, KnowledgeRetriever, KnowledgeEmbedder
# ---------------------------------------------------------------------------


def _make_retrieved_chunk(text: str = "Shop mở cửa từ 08:00 đến 21:00 mỗi ngày.") -> RetrievedChunk:
    return RetrievedChunk(
        similarity=0.92,
        fused_rank=0,
        chunk_metadata=ChunkMetadata(
            doc_id="faq.md",
            content_sha256="a" * 64,
            version=1,
            title="FAQ Shop",
            doc_type=next(iter(DocType)),
            location="Giờ mở cửa",
            heading_path=["Giờ mở cửa"],
            chunk_index=0,
            chunk_count=1,
            embedding_model="test-embed",
            indexed_at="2026-01-01T00:00:00Z",
            page_content=text,
        ),
    )


def test_uc02_faq_agent_propagates_config_to_llm_fallback_and_retriever():
    chunk = _make_retrieved_chunk()
    recorded_trace_callbacks: list[Any] = []

    class _SpyRetriever:
        def query(self, workspace_id: str, query_text: str, trace_callback: Any = None, **kwargs: Any):
            recorded_trace_callbacks.append(trace_callback)
            return KnowledgeQueryResult(
                workspace_id=workspace_id,
                status=QueryStatus.RETRIEVED,
                relevance_threshold=0.5,
                chunks=[chunk],
            )

    draft = CitedAnswerDraft(
        answerable=True,
        answer="Dạ, shop mở cửa từ 08:00 đến 21:00 mỗi ngày ạ.",
        citations=[DraftCitation(source=1, quote="Shop mở cửa từ 08:00 đến 21:00 mỗi ngày.")],
    )
    spy_llm = _SpyLLM(structured_result=draft)
    agent = FaqAgent(workspace_id="moc-mien-florist", retriever=cast(Any, _SpyRetriever()), llm=spy_llm)

    ext = _RecordingCallbackHandler("ext-uc02")
    cfg = create_traced_config(
        workspace_id="moc-mien-florist",
        conversation_id="sess-uc02",
        run_id="run-uc02",
        extra_callbacks=[ext],
    )
    handler = get_trace_handler(cfg)

    res = agent.answer("Shop mở cửa mấy giờ?", config=cfg)
    assert res["no_info"] is False
    assert get_trace_handler(recorded_trace_callbacks[-1]) is handler
    assert ext in extract_callbacks(recorded_trace_callbacks[-1])
    assert ext in extract_callbacks(spy_llm.structured_spy.configs[-1])

    # Fallback raw _llm.invoke path when structured output raises ValidationError
    fallback_json = json.dumps(
        {
            "answerable": True,
            "answer": "Dạ, shop mở cửa từ 08:00 đến 21:00 mỗi ngày ạ.",
            "citations": [{"source": 1, "quote": "Shop mở cửa từ 08:00 đến 21:00 mỗi ngày."}],
        }
    )
    try:
        CitedAnswerDraft.model_validate({})
    except ValidationError as val_err:
        validation_exc = val_err
    spy_llm_fallback = _SpyLLM(
        structured_exc=validation_exc,
        invoke_responses=[AIMessage(content=fallback_json)],
    )
    agent_fb = FaqAgent(workspace_id="moc-mien-florist", retriever=cast(Any, _SpyRetriever()), llm=spy_llm_fallback)
    res_fb = agent_fb.answer("Shop mở cửa mấy giờ?", config=cfg)
    assert res_fb["no_info"] is False
    assert ext in extract_callbacks(spy_llm_fallback.invoke_configs[-1])

    # Standalone FaqAnswerer (no config) + with config
    answerer = FaqAnswerer(factory=lambda ws, ns, llm: agent)
    ans_standalone = answerer.answer("moc-mien-florist", "Shop mở cửa mấy giờ?", [])
    assert ans_standalone.reply
    ans_traced = answerer.answer("moc-mien-florist", "Shop mở cửa mấy giờ?", [], config=cfg)
    assert ans_traced.reply
    assert ext in extract_callbacks(spy_llm.structured_spy.configs[-1])


def test_knowledge_embedder_and_retriever_emit_masked_telemetry_and_work_standalone():
    fake_client = MagicMock()
    fake_client.embeddings.create.side_effect = lambda *, model, input: SimpleNamespace(
        data=[
            SimpleNamespace(index=idx, embedding=([0.1] * 768 if idx == 0 else [0.2] * 768))
            for idx, _ in enumerate(input)
        ],
        usage=SimpleNamespace(prompt_tokens=len(input) * 10, total_tokens=len(input) * 10),
    )
    embedder = KnowledgeEmbedder(
        endpoint_url="http://127.0.0.1:9999/v1",
        model_name="test-embed",
        api_key="mock-key",  # pragma: allowlist secret
        sparse_model=MagicMock(),
    )
    embedder._client = fake_client

    # Standalone (no trace_callback)
    assert len(embedder.embed_texts(["hello", "world"])) == 2
    assert len(embedder.embed_query("test query")) == 768

    # With HelpdeskTraceCallbackHandler via RunnableConfig
    cfg = create_traced_config(
        workspace_id="moc-mien-florist",
        conversation_id="sess-embed",
        run_id="run-embed-1",
    )
    handler = get_trace_handler(cfg)
    assert handler is not None

    embedder.embed_texts(["text 1", "text 2"], trace_callback=cfg)
    embedder.embed_query("Số điện thoại của tôi là 0901234567", trace_callback=handler)
    assert len(handler.embedding_calls) == 2
    assert handler.embedding_calls[0]["operation"] == "embed_texts"
    assert handler.embedding_calls[0]["batch_size"] == 2
    assert handler.embedding_calls[0]["status"] == "success"
    assert handler.embedding_calls[1]["operation"] == "embed_query"
    assert handler.embedding_calls[1]["status"] == "success"

    # Callable hook + error masking
    hook_events: list[dict[str, Any]] = []
    failing_client = MagicMock()
    failing_client.embeddings.create.side_effect = RuntimeError(
        "Failed for phone 0901234567 key sk-1234567890abcdefghij"  # pragma: allowlist secret
    )
    failing_embedder = KnowledgeEmbedder(
        endpoint_url="http://127.0.0.1:9999/v1",
        model_name="test-embed",
        api_key="mock-key",  # pragma: allowlist secret
        sparse_model=MagicMock(),
        max_retries=0,
    )
    failing_embedder._client = failing_client
    with pytest.raises(RuntimeError):
        failing_embedder.embed_query("query", trace_callback=hook_events.append)
    assert len(hook_events) == 1
    assert hook_events[0]["status"] == "error"
    assert "0901234567" not in hook_events[0]["error"]
    assert "sk-1234567890abcdefghij" not in hook_events[0]["error"]  # pragma: allowlist secret

    # KnowledgeRetriever.query forwards trace_callback to embedder and records masked retrieval
    vec = [1.0] + [0.0] * 767
    fake_client.embeddings.create.side_effect = None
    fake_client.embeddings.create.return_value = SimpleNamespace(
        data=[SimpleNamespace(index=0, embedding=vec)],
        usage=SimpleNamespace(prompt_tokens=15, total_tokens=15),
    )
    chunk_meta = _make_retrieved_chunk("Liên hệ 0901234567 hoặc CCCD 079200012345 để xác nhận.").chunk_metadata
    scored_point = models.ScoredPoint(
        id="pt-1",
        version=1,
        score=0.99,
        payload=chunk_meta.model_dump(mode="json"),
        vector={"dense": vec},
    )
    fake_store = MagicMock()
    fake_store.dense_query.return_value = [scored_point]

    retriever = KnowledgeRetriever(vector_store=fake_store, embedder=embedder)
    cfg_ret = create_traced_config(
        workspace_id="moc-mien-florist",
        conversation_id="sess-ret",
        run_id="run-ret-1",
    )
    ret_handler = get_trace_handler(cfg_ret)
    assert ret_handler is not None

    qres = retriever.query(
        workspace_id="moc-mien-florist",
        query_text="Kiểm tra đơn cho SĐT 0901234567",
        method="dense",
        relevance_threshold=0.5,
        trace_callback=cfg_ret,
    )
    assert qres.status == QueryStatus.RETRIEVED
    assert len(ret_handler.embedding_calls) == 1
    assert ret_handler.rag_retrieval is not None
    assert ret_handler.rag_retrieval["documents_count"] == 1
    serialized_rag = json.dumps(ret_handler.rag_retrieval, ensure_ascii=False)
    assert "0901234567" not in serialized_rag
    assert "079200012345" not in serialized_rag

    # Error path in KnowledgeRetriever.query
    fake_store.dense_query.side_effect = RuntimeError("Qdrant down for 0901234567")
    with pytest.raises(RuntimeError):
        retriever.query(
            workspace_id="moc-mien-florist",
            query_text="Test error 0901234567",
            method="dense",
            relevance_threshold=0.5,
            trace_callback=ret_handler,
        )
    assert ret_handler.rag_retrieval["status"] == "error"
    assert "0901234567" not in ret_handler.rag_retrieval["error"]


# ---------------------------------------------------------------------------
# 4. Memory compaction, UC-08 Reviewer & ConfirmationGate
# ---------------------------------------------------------------------------


def test_memory_compaction_propagates_config_and_works_standalone():
    valid_summary = (
        "### BẢN TÓM TẮT NGỮ CẢNH HỘI THOẠI\n"
        "1. **Nhu cầu hiện tại của khách**: Khách muốn đặt hoa mẫu BH01\n"
        "2. **Thông tin đã xác minh**: order_code ORD-99\n"
        "3. **Việc đã làm**: Tư vấn mẫu BH01\n"
        "4. **Việc đang chờ**: Không có\n"
        "5. **Việc đang làm**: Chuẩn bị đơn hoa\n"
        "6. **Bước tiếp theo**: Xác nhận địa chỉ giao hàng"
    )
    spy_llm = _SpyLLM(invoke_responses=[AIMessage(content=valid_summary)])
    msgs: list[BaseMessage] = [
        HumanMessage(content="Xin chào shop"),
        AIMessage(content="Dạ chào anh/chị ạ"),
        HumanMessage(content="Mình muốn đặt hoa"),
        AIMessage(content="Dạ anh/chị chọn mẫu nào ạ"),
        HumanMessage(content="Mẫu BH01 nhé"),
        AIMessage(content="Dạ vâng ạ"),
    ]

    # Standalone
    res1 = compact_conversation(msgs, {"order_code": "ORD-99"}, llm=cast(Any, spy_llm), keep_recent=2)
    assert res1.compacted is True
    assert spy_llm.invoke_configs[-1] is None

    # With traced config
    ext = _RecordingCallbackHandler("ext-compact")
    cfg = create_traced_config(
        workspace_id="moc-mien-florist",
        conversation_id="sess-compact",
        run_id="run-compact",
        extra_callbacks=[ext],
    )
    res2 = compact_conversation(msgs, {"order_code": "ORD-99"}, llm=cast(Any, spy_llm), keep_recent=2, config=cfg)
    assert res2.compacted is True
    assert ext in extract_callbacks(spy_llm.invoke_configs[-1])


def test_uc08_reviewer_prompt_extractors_and_reviser_propagate_config():
    ext = _RecordingCallbackHandler("ext-uc08")
    cfg = create_traced_config(
        workspace_id="moc-mien-florist",
        conversation_id="sess-uc08",
        run_id="run-uc08",
        extra_callbacks=[ext],
    )

    # 1. extract_policy_rules & extract_brand_voice_rules
    policy_llm = _SpyLLM(structured_result=ExtractedPolicyRules())
    voice_llm = _SpyLLM(structured_result=ExtractedBrandVoiceRules(forbidden_phrases=["không rảnh"]))

    pol = extract_policy_rules(
        "ws-custom-policy-test",
        {"raw_text": "Không hứa miễn phí toàn quốc"},
        llm=policy_llm,
        session_id="s-pol-1",
        config=cfg,
    )
    assert isinstance(pol, ExtractedPolicyRules)
    assert ext in extract_callbacks(policy_llm.structured_spy.configs[-1])

    voice = extract_brand_voice_rules(
        "ws-custom-voice-test",
        "# Brand Voice\n- Luôn xưng em và lịch sự\n- Không nói không rảnh",
        llm=voice_llm,
        session_id="s-voice-1",
        config=cfg,
    )
    assert "không rảnh" in voice.forbidden_phrases
    assert ext in extract_callbacks(voice_llm.structured_spy.configs[-1])

    # 2. ReviewerAgent._run_llm_review & default_reviser via run_review_loop
    rev_finding = ReviewFinding(
        rule="brand_voice",
        severity="high",
        span="Ok",
        message="Quá ngắn",
        suggestion="Viết lịch sự hơn",
    )
    review_llm = _SpyLLM(structured_result=ReplyReview(verdict="revise", findings=[rev_finding]))
    reviser_llm = _SpyLLM(invoke_responses=[AIMessage(content="Dạ, em rất vui được hỗ trợ anh/chị hôm nay ạ!")])

    reviewer = ReviewerAgent(workspace_id="moc-mien-florist", llm=cast(Any, review_llm))
    ctx = ReviewContext(
        workspace_id="moc-mien-florist",
        customer_message="Chào shop",
        draft="Ok",
        extracted_policy=ExtractedPolicyRules(),
        extracted_brand_voice=ExtractedBrandVoiceRules(min_chars=5),
    )
    # Run reviewer directly with config
    review_out = reviewer.review(
        "Ok",
        workspace_id="moc-mien-florist",
        customer_message="Chào shop",
        config=cfg,
    )
    assert review_out.verdict == "revise"
    assert ext in extract_callbacks(review_llm.structured_spy.configs[-1])

    # Run default_reviser with config
    reviser_fn = default_reviser(ctx, llm=cast(Any, reviser_llm), config=cfg)
    revised = reviser_fn(ctx.draft, review_out, 1)
    assert "hỗ trợ" in revised
    assert ext in extract_callbacks(reviser_llm.invoke_configs[-1])

    # Run run_review_loop with config
    review_llm_pass = _SpyLLM(structured_result=ReplyReview(verdict="approve", findings=[]))
    reviewer_pass = ReviewerAgent(workspace_id="moc-mien-florist", llm=cast(Any, review_llm_pass))
    ctx_pass = ReviewContext(
        workspace_id="moc-mien-florist",
        customer_message="Chào shop",
        draft="Dạ, em chào anh/chị, shop rất vui được hỗ trợ ạ!",
        extracted_policy=ExtractedPolicyRules(),
        extracted_brand_voice=ExtractedBrandVoiceRules(min_chars=5),
    )
    loop_out = run_review_loop(reviewer_pass, ctx_pass, config=cfg)
    assert loop_out.final_verdict == "approve"
    assert ext in extract_callbacks(review_llm_pass.structured_spy.configs[-1])


def test_confirmation_gate_propagates_callbacks_to_propose_resume_and_recover(tmp_path: Path):
    executed: list[tuple[str, dict[str, Any]]] = []

    def _executor(ctx: TurnContext, tool_name: str, args: dict[str, Any]):
        executed.append((tool_name, args))
        return tool_result("done", data={"order_id": "ORD-1"}, message="Đã tạo đơn ORD-1")

    store = PendingActionStore(tmp_path / "pending_actions.db")
    gate = ConfirmationGate(store)
    gate.bind_executor(_executor)
    ext = _RecordingCallbackHandler("ext-gate")

    ctx1 = TurnContext(
        workspace_id="moc-mien-florist",
        conversation_id="s-gate-1",
        turn_id=1,
        run_id="run-gate-1",
        customer_message="Đặt 1 bó BH01",
    )
    # propose with callbacks
    pw = gate.propose(ctx1, "create_order", {"sku": "BH01", "qty": 1}, "Đặt 1 bó BH01", {}, callbacks=[ext])
    assert pw.action.tool_name == "create_order"
    assert len(ext.chain_starts) > 0

    starts_after_propose = len(ext.chain_starts)
    ctx2 = TurnContext(
        workspace_id="moc-mien-florist",
        conversation_id="s-gate-1",
        turn_id=2,
        run_id="run-gate-2",
        customer_message="Đồng ý nhé",
    )
    # answer -> _resume with callbacks
    outcome = gate.answer(ctx2, callbacks=[ext])
    assert outcome is not None
    assert outcome.verdict == "confirm"
    assert len(executed) == 1
    assert len(ext.chain_starts) > starts_after_propose

    # Standalone (no callbacks) still works
    ctx3 = TurnContext(
        workspace_id="moc-mien-florist",
        conversation_id="s-gate-2",
        turn_id=3,
        run_id="run-gate-3",
        customer_message="Đặt 1 bó BH01",
    )
    gate.propose(ctx3, "create_order", {"sku": "BH01", "qty": 1}, "Đặt 1 bó BH01", {})
    ctx4 = TurnContext(
        workspace_id="moc-mien-florist",
        conversation_id="s-gate-2",
        turn_id=4,
        run_id="run-gate-4",
        customer_message="Không, thôi đừng đặt nữa",
    )
    outcome2 = gate.answer(ctx4)
    assert outcome2 is not None
    assert outcome2.verdict == "reject"


# ---------------------------------------------------------------------------
# 5. UC-03 Agent & BizCareOrchestrator end-to-end propagation + no duplicate traces
# ---------------------------------------------------------------------------


def test_uc03_agent_reuses_parent_tracer_without_duplicate_trace_writes(tmp_path: Path):
    ext = _RecordingCallbackHandler("ext-uc03")
    cfg = create_traced_config(
        workspace_id="moc-mien-florist",
        conversation_id="sess-uc03",
        run_id="run-shared-uc03",
        extra_callbacks=[ext],
    )
    parent_handler = get_trace_handler(cfg)
    assert parent_handler is not None

    # Fake LLM that triggers one read tool call and then produces final answer
    tool_call_msg = AIMessage(
        content="",
        tool_calls=[{"id": "call_1", "name": "lookup_status", "args": {"code": "ORD-1"}}],
    )
    final_msg = AIMessage(content="Dạ, đơn ORD-1 đang giao ạ.")
    spy_llm = _SpyLLM(bound_responses=[tool_call_msg, final_msg], invoke_responses=[final_msg])

    store = PendingActionStore(tmp_path / "uc03_pending.db")
    gate = ConfirmationGate(store)

    from tools.workspace import load_workspace

    class _FakeToolService:
        def __init__(self) -> None:
            self.workspace = load_workspace("moc-mien-florist")
            self.gate = gate
            self.catalog = SimpleNamespace(
                list_tools=lambda: [
                    SimpleNamespace(
                        name="lookup_status",
                        description="Tra cứu đơn",
                        is_write=False,
                        parameters={"type": "object", "properties": {"code": {"type": "string"}}},
                    )
                ]
            )

        def answer_pending(self, ctx: Any, *, callbacks: Any = None):
            return None

        def run(self, ctx: Any, tool_name: str, args: dict[str, Any], *, callbacks: Any = None):
            return tool_result("done", "Đơn đang giao", data={"code": args.get("code"), "status": "shipping"})

    svc = _FakeToolService()

    def _fake_build_tools(service, ctx, *, callbacks=None):
        tool_spy = MagicMock()
        tool_spy.name = "lookup_status"

        def _invoke(args, config=None):
            tool_spy.last_config = config
            return json.dumps({"status": "done", "data": {"code": "ORD-1", "status": "shipping"}})

        tool_spy.invoke.side_effect = _invoke
        return [tool_spy]

    with patch("agents.uc03_agent.agent.build_tools", side_effect=_fake_build_tools):
        agent = UC03Agent("moc-mien-florist", llm=cast(Any, spy_llm), service=cast(Any, svc))
        result = agent.run(
            "Kiểm tra đơn ORD-1 giúp mình",
            session_id="sess-uc03",
            run_id="run-shared-uc03",
            config=cfg,
        )

    assert "ORD-1" in result["reply"]
    # bound_llm received propagated callbacks
    assert len(spy_llm.bound_configs) >= 2
    assert ext in extract_callbacks(spy_llm.bound_configs[0])
    # UC03Agent did NOT finalize/write a duplicate trace since it did not own the parent tracer
    flush_trace_writer()
    traces = get_workspace_traces("moc-mien-florist", "moc-mien-florist")
    assert all(t.get("run_id") != "run-shared-uc03" for t in traces)


def test_orchestrator_handle_and_decide_propagate_traced_config_and_write_single_trace():
    ext = _RecordingCallbackHandler("ext-orch")
    intent_result = _make_sample_intent(Intent.FAQ)
    uc01_llm = _SpyLLM(structured_result=intent_result)
    clf = IntentClassifier(client=uc01_llm)
    profile = _make_sample_profile()
    wf = UC01Workflow(classifier=clf, profile_loader=lambda _ws: profile)

    captured_faq_configs: list[Any] = []

    class _SpyFaqKB:
        def __init__(self, ws, ns, llm):
            pass

        def answer(self, question: str, history: Any = None, *, config: Any = None) -> dict[str, Any]:
            captured_faq_configs.append(config)
            handler = get_trace_handler(config)
            if handler is not None:
                handler.record_embedding(
                    operation="embed_query",
                    batch_size=1,
                    latency_ms=4.2,
                    status="success",
                    model_name="test-embed",
                )
            return {
                "reply": "Dạ, shop mở cửa từ 08:00 đến 21:00 mỗi ngày ạ.",
                "citations": [{"doc_id": "faq.md", "section": "Giờ mở cửa", "quote": "08:00 đến 21:00"}],
                "retrieved": [{"doc_id": "faq.md", "section": "Giờ mở cửa", "score": 0.95}],
                "evidence": ["Shop mở cửa từ 08:00 đến 21:00 mỗi ngày."],
                "no_info": False,
            }

    orch = BizCareOrchestrator(
        "moc-mien-florist",
        uc01=wf,
        faq=FaqAnswerer(factory=_SpyFaqKB),
        enable_reviewer=False,
    )

    with patch("observability.middleware.create_langfuse_handler", return_value=ext):
        turn = orch.handle("Shop mở cửa mấy giờ? SĐT của mình là 0901234567", "sess-orch-1")

    # Both UC-01 and UC-02 received the external tracer callback
    assert len(uc01_llm.structured_spy.configs) >= 1
    assert ext in extract_callbacks(uc01_llm.structured_spy.configs[0])
    assert len(captured_faq_configs) == 1
    assert ext in extract_callbacks(captured_faq_configs[0])

    # HelpdeskTraceCallbackHandler wrote one trace record for turn.run_id (plus orchestrator workflow summary)
    flush_trace_writer()
    all_run_traces = [
        t for t in get_workspace_traces("moc-mien-florist", "moc-mien-florist") if t.get("run_id") == turn.run_id
    ]
    callback_traces = [t for t in all_run_traces if t.get("node") != "workflow"]
    assert len(callback_traces) == 1
    saved = callback_traces[0]
    assert len(saved.get("embedding_calls", [])) == 1
    assert saved["embedding_calls"][0]["operation"] == "embed_query"
    assert "0901234567" not in json.dumps(all_run_traces, ensure_ascii=False)


# ---------------------------------------------------------------------------
# 6. Ambient Langfuse trace context, ConfirmationGate config, & root turn spans
# ---------------------------------------------------------------------------


def test_extract_trace_context_from_callback_checks_last_trace_id_trace_context_and_metadata():
    from observability.langfuse_client import _extract_trace_context_from_callback

    cb_last = SimpleNamespace(last_trace_id="11111111111111111111111111111111")
    assert _extract_trace_context_from_callback(cb_last) == {"trace_id": "11111111111111111111111111111111"}

    cb_ctx = SimpleNamespace(last_trace_id=None, trace_context={"trace_id": "22222222222222222222222222222222"})
    assert _extract_trace_context_from_callback([cb_ctx]) == {"trace_id": "22222222222222222222222222222222"}

    cfg_meta = {
        "callbacks": [SimpleNamespace()],
        "metadata": {"langfuse_trace_id": "33333333333333333333333333333333"},
    }
    assert _extract_trace_context_from_callback(cfg_meta) == {"trace_id": "33333333333333333333333333333333"}

    assert _extract_trace_context_from_callback({"callbacks": [], "metadata": {}}) is None


def test_langfuse_observation_falls_back_to_ambient_langfuse_trace_id_var(monkeypatch):
    from contextlib import contextmanager

    from core.logging import langfuse_trace_id_var
    from observability.langfuse_client import langfuse_observation

    started: list[dict[str, Any]] = []

    class _FakeClient:
        def get_current_trace_id(self):
            return None

        @contextmanager
        def start_as_current_observation(self, **kwargs):
            started.append(kwargs)
            yield SimpleNamespace(update=lambda **kw: None)

    monkeypatch.setattr("observability.langfuse_client.get_langfuse_client", lambda: _FakeClient())

    tok = langfuse_trace_id_var.set("aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa")
    try:
        with langfuse_observation("test.ambient", as_type="span"):
            pass
    finally:
        langfuse_trace_id_var.reset(tok)

    assert len(started) == 1
    assert started[0]["trace_context"] == {"trace_id": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"}


def test_confirmation_gate_config_preserves_metadata_tags_and_callbacks_while_overriding_thread_id(tmp_path: Path):
    from memory.thread import build_write_gate_thread_id

    store = PendingActionStore(tmp_path / "gate_cfg.db")
    gate = ConfirmationGate(store)
    ext = _RecordingCallbackHandler("ext-gate-cfg")
    parent_cfg = create_traced_config(
        workspace_id="moc-mien-florist",
        conversation_id="conv-gate-42",
        run_id="run-gate-42",
        extra_callbacks=[ext],
    )
    ctx = TurnContext(
        workspace_id="moc-mien-florist",
        conversation_id="conv-gate-42",
        turn_id=1,
        run_id="run-gate-42",
        customer_message="Đặt 1 bó hoa",
    )

    gate_cfg = gate._config(ctx, config=parent_cfg)
    expected_thread_id = build_write_gate_thread_id("moc-mien-florist", "conv-gate-42")
    assert gate_cfg["configurable"] == {"thread_id": expected_thread_id}
    assert gate_cfg["tags"] == ["ws:moc-mien-florist", "conv:conv-gate-42"]
    assert gate_cfg["metadata"]["workspace_id"] == "moc-mien-florist"
    assert gate_cfg["metadata"]["conversation_id"] == "conv-gate-42"
    assert gate_cfg["metadata"]["run_id"] == "run-gate-42"
    assert gate_cfg["metadata"]["langfuse_session_id"] == "conv-gate-42"
    assert gate_cfg["metadata"]["langfuse_tags"] == ["ws:moc-mien-florist", "conv:conv-gate-42"]
    assert ext in extract_callbacks(gate_cfg)
    assert "run_id" not in gate_cfg

    # Backward-compatible callbacks-only call still works
    legacy_cfg = gate._config(ctx, callbacks=[ext])
    assert legacy_cfg == {"configurable": {"thread_id": expected_thread_id}, "callbacks": [ext]}

    # End-to-end propose + answer preserve metadata on the LangGraph subgraph invoke
    observed_metadata: list[dict[str, Any]] = []

    class _MetadataCaptureCallback(BaseCallbackHandler):
        def on_chain_start(
            self,
            serialized: dict[str, Any] | None,
            inputs: dict[str, Any],
            *,
            run_id: Any = None,
            parent_run_id: Any = None,
            tags: list[str] | None = None,
            metadata: dict[str, Any] | None = None,
            **kwargs: Any,
        ) -> Any:
            if metadata:
                observed_metadata.append(dict(metadata))

    cap_cb = _MetadataCaptureCallback()
    cfg_with_cap = create_traced_config(
        workspace_id="moc-mien-florist",
        conversation_id="conv-gate-42",
        run_id="run-gate-42",
        extra_callbacks=[cap_cb],
    )
    gate.bind_executor(lambda _ctx, _tool, _args: tool_result("done", "OK", data={"ok": True}))
    gate.propose(ctx, "create_order", {"sku": "BH01", "qty": 1}, "Đặt 1 bó", {}, config=cfg_with_cap)
    assert any(
        m.get("workspace_id") == "moc-mien-florist"
        and m.get("langfuse_session_id") == "conv-gate-42"
        and m.get("langfuse_tags") == ["ws:moc-mien-florist", "conv:conv-gate-42"]
        for m in observed_metadata
    )

    observed_metadata.clear()
    ctx2 = TurnContext(
        workspace_id="moc-mien-florist",
        conversation_id="conv-gate-42",
        turn_id=2,
        run_id="run-gate-43",
        customer_message="Đồng ý",
    )
    outcome = gate.answer(ctx2, config=cfg_with_cap)
    assert outcome is not None and outcome.verdict == "confirm"
    assert any(
        m.get("workspace_id") == "moc-mien-florist" and m.get("langfuse_session_id") == "conv-gate-42"
        for m in observed_metadata
    )


def test_orchestrator_handle_and_decide_open_root_span_attach_business_api_and_reset_context(monkeypatch):
    from contextlib import contextmanager

    import httpx

    from core.logging import langfuse_trace_id_var, trace_id_var, workspace_id_var
    from observability.middleware import run_id_to_langfuse_trace_id
    from tools.api_client import BusinessApiClient

    active_trace_stack: list[str] = []
    started_spans: list[dict[str, Any]] = []

    class _FakeObs:
        def __init__(self) -> None:
            self.updates: list[dict[str, Any]] = []
            self.trace_updates: list[dict[str, Any]] = []

        def update(self, **kwargs: Any) -> None:
            self.updates.append(kwargs)

        def update_trace(self, **kwargs: Any) -> None:
            self.trace_updates.append(kwargs)

    class _FakeLangfuseClient:
        def get_current_trace_id(self) -> str | None:
            return active_trace_stack[-1] if active_trace_stack else None

        @contextmanager
        def start_as_current_observation(self, **kwargs: Any):
            trace_ctx = kwargs.get("trace_context") or {}
            trace_id = trace_ctx.get("trace_id") or (active_trace_stack[-1] if active_trace_stack else "orphan-trace")
            started_spans.append({**kwargs, "_resolved_trace_id": trace_id})
            active_trace_stack.append(trace_id)
            try:
                yield _FakeObs()
            finally:
                active_trace_stack.pop()

    monkeypatch.setattr("observability.langfuse_client.get_langfuse_client", lambda config=None: _FakeLangfuseClient())

    intent_result = _make_sample_intent(Intent.FAQ)
    uc01_llm = _SpyLLM(structured_result=intent_result)
    clf = IntentClassifier(client=uc01_llm)
    profile = _make_sample_profile()
    wf = UC01Workflow(classifier=clf, profile_loader=lambda _ws: profile)

    observed_context_during_turn: dict[str, Any] = {}

    class _FaqCallingBusinessApi:
        def __init__(self, ws, ns, llm):
            pass

        def answer(self, question: str, history: Any = None, *, config: Any = None) -> dict[str, Any]:
            observed_context_during_turn["langfuse_trace_id"] = langfuse_trace_id_var.get()
            observed_context_during_turn["trace_id"] = trace_id_var.get()
            observed_context_during_turn["workspace_id"] = workspace_id_var.get()
            http = httpx.Client(
                base_url="https://shop.example.com",
                transport=httpx.MockTransport(lambda req: httpx.Response(200, json={"ok": True})),
            )
            client = BusinessApiClient("https://shop.example.com", http_client=http, sleep=lambda _: None)
            try:
                assert client.get("/hours").ok is True
            finally:
                client.close()
            return {
                "reply": "Dạ, shop mở cửa từ 08:00 đến 21:00 mỗi ngày ạ.",
                "citations": [{"doc_id": "faq.md", "section": "Giờ mở cửa", "quote": "08:00 đến 21:00"}],
                "retrieved": [{"doc_id": "faq.md", "section": "Giờ mở cửa", "score": 0.95}],
                "evidence": ["Shop mở cửa từ 08:00 đến 21:00 mỗi ngày."],
                "no_info": False,
            }

    orch = BizCareOrchestrator(
        "moc-mien-florist",
        uc01=wf,
        faq=FaqAnswerer(factory=_FaqCallingBusinessApi),
        enable_reviewer=False,
    )

    assert langfuse_trace_id_var.get() is None
    turn = orch.handle("Shop mở cửa mấy giờ?", "sess-root-span", run_id="run-root-span-1")
    expected_lf_trace_id = run_id_to_langfuse_trace_id("run-root-span-1")

    # ContextVars were bound during turn and reset cleanly afterwards
    assert observed_context_during_turn == {
        "langfuse_trace_id": expected_lf_trace_id,
        "trace_id": "run-root-span-1",
        "workspace_id": "moc-mien-florist",
    }
    assert langfuse_trace_id_var.get() is None
    assert trace_id_var.get() is None
    assert workspace_id_var.get() is None

    # Root turn span and child BusinessApiClient span share the exact same trace_id
    assert turn.run_id == "run-root-span-1"
    turn_spans = [s for s in started_spans if s["name"] == "bizcare.turn"]
    api_spans = [s for s in started_spans if s["name"] == "business_api.GET"]
    assert len(turn_spans) == 1
    assert len(api_spans) == 1
    assert turn_spans[0]["trace_context"] == {"trace_id": expected_lf_trace_id}
    assert api_spans[0]["_resolved_trace_id"] == expected_lf_trace_id
    assert api_spans[0]["metadata"]["workspace_id"] == "moc-mien-florist"
    assert api_spans[0]["metadata"]["host"] == "shop.example.com"

    # Fail-open when Langfuse raises on start_as_current_observation
    class _BrokenLangfuseClient:
        def get_current_trace_id(self) -> None:
            return None

        def start_as_current_observation(self, **kwargs: Any):
            raise RuntimeError("langfuse down")

    monkeypatch.setattr(
        "observability.langfuse_client.get_langfuse_client", lambda config=None: _BrokenLangfuseClient()
    )
    turn2 = orch.handle("Shop mở cửa mấy giờ?", "sess-root-span-2", run_id="run-root-span-2")
    assert "08:00" in turn2.reply
    assert langfuse_trace_id_var.get() is None

    # Fail-open when Langfuse is disabled
    monkeypatch.setattr("observability.langfuse_client.get_langfuse_client", lambda config=None: None)
    turn3 = orch.handle("Shop mở cửa mấy giờ?", "sess-root-span-3", run_id="run-root-span-3")
    assert "08:00" in turn3.reply
    assert langfuse_trace_id_var.get() is None


def test_orchestrator_decide_opens_root_span_and_resets_langfuse_trace_id_var(monkeypatch):
    from contextlib import contextmanager

    from core.logging import langfuse_trace_id_var
    from observability.middleware import run_id_to_langfuse_trace_id

    started_spans: list[dict[str, Any]] = []
    span_observations: list[Any] = []

    class _FakeObs:
        def __init__(self, name: str) -> None:
            self.name = name
            self.updates: list[dict[str, Any]] = []
            self.trace_updates: list[dict[str, Any]] = []

        def update(self, **kwargs: Any) -> None:
            self.updates.append(kwargs)

        def update_trace(self, **kwargs: Any) -> None:
            self.trace_updates.append(kwargs)

    class _FakeLangfuseClient:
        def get_current_trace_id(self) -> None:
            return None

        @contextmanager
        def start_as_current_observation(self, **kwargs: Any):
            started_spans.append(kwargs)
            obs = _FakeObs(str(kwargs.get("name") or ""))
            span_observations.append(obs)
            yield obs

    monkeypatch.setattr("observability.langfuse_client.get_langfuse_client", lambda config=None: _FakeLangfuseClient())

    # Trigger human review via a negative-sentiment complaint turn (stub UC-03, no network LLM call)
    from agents.uc01_intent_extraction.schemas import Sentiment

    intent_result = _make_sample_intent(Intent.COMPLAINT).model_copy(update={"sentiment": Sentiment.NEGATIVE})
    uc01_llm = _SpyLLM(structured_result=intent_result)
    clf = IntentClassifier(client=uc01_llm)
    profile = _make_sample_profile()
    wf = UC01Workflow(classifier=clf, profile_loader=lambda _ws: profile)

    class _StubUC03:
        def run(self, message: str, **kwargs: Any) -> dict[str, Any]:
            return {
                "reply": "Dạ shop sẽ hoàn 500.000đ cho đơn MM99999 ngay ạ.",
                "tool_calls_count": 1,
                "tool_outputs": [],
                "ungrounded_facts": ["500.000đ"],
            }

    orch = BizCareOrchestrator(
        "moc-mien-florist",
        uc01=wf,
        uc03_factory=lambda _ws: cast(Any, _StubUC03()),
        enable_reviewer=False,
    )
    turn = orch.handle("Dịch vụ quá tệ, tôi rất bức xúc!", "sess-decide-span", run_id="run-decide-span-1")
    assert turn.review_status == "pending"
    assert turn.review_id is not None
    assert langfuse_trace_id_var.get() is None

    # Original bizcare.turn finalized trace output/status before closing
    turn_obs = next(o for o in span_observations if o.name == "bizcare.turn")
    assert any(u.get("name") == "bizcare.turn" and "input" in u for u in turn_obs.trace_updates)
    final_turn_trace = turn_obs.trace_updates[-1]
    assert final_turn_trace["output"]["status"] == "flagged"
    assert final_turn_trace["output"]["review_status"] == "pending"
    assert final_turn_trace["output"]["reply"]
    assert turn_obs.updates[-1]["level"] == "WARNING"

    started_spans.clear()
    span_observations.clear()
    settled = orch.decide(turn.review_id, "approve")
    assert settled.status == "approved"
    assert langfuse_trace_id_var.get() is None

    expected_lf_trace_id = run_id_to_langfuse_trace_id("run-decide-span-1")
    resume_spans = [s for s in started_spans if s["name"] == "bizcare.review_resume"]
    assert len(resume_spans) == 1
    assert resume_spans[0]["trace_context"] == {"trace_id": expected_lf_trace_id}
    assert resume_spans[0]["metadata"]["review_id"] == turn.review_id
    assert resume_spans[0]["metadata"]["decision"] == "approve"

    # bizcare.review_resume must NOT overwrite the parent bizcare.turn trace name, input, or metadata
    resume_obs = next(o for o in span_observations if o.name == "bizcare.review_resume")
    assert resume_obs.trace_updates == []
    assert len(resume_obs.updates) >= 1
    assert resume_obs.updates[-1]["output"]["decision"] == "approve"
    assert resume_obs.updates[-1]["output"]["review_id"] == turn.review_id
    assert resume_obs.updates[-1]["output"]["status"] == "success"
    assert isinstance(resume_obs.updates[-1]["output"]["latency_ms"], int)


def test_orchestrator_handle_finalizes_langfuse_trace_output_and_level_for_all_outcomes(monkeypatch):
    from contextlib import contextmanager

    import pytest

    from agents.uc01_intent_extraction.schemas import Sentiment
    from observability.status import TraceStatus

    observations: list[Any] = []

    class _FakeObs:
        def __init__(self, name: str) -> None:
            self.name = name
            self.closed = False
            self.updates: list[tuple[bool, dict[str, Any]]] = []
            self.trace_updates: list[tuple[bool, dict[str, Any]]] = []

        def update(self, **kwargs: Any) -> None:
            self.updates.append((self.closed, kwargs))

        def update_trace(self, **kwargs: Any) -> None:
            self.trace_updates.append((self.closed, kwargs))

    class _FakeLangfuseClient:
        def get_current_trace_id(self) -> None:
            return None

        @contextmanager
        def start_as_current_observation(self, **kwargs: Any):
            obs = _FakeObs(str(kwargs.get("name") or ""))
            observations.append(obs)
            try:
                yield obs
            finally:
                obs.closed = True

    monkeypatch.setattr("observability.langfuse_client.get_langfuse_client", lambda config=None: _FakeLangfuseClient())

    profile = _make_sample_profile()

    # 1. Error turn via UC-02 agent crash -> status="error", level="ERROR", non-empty masked output
    class _CrashingFaq:
        def __init__(self, ws, ns, llm):
            pass

        def answer(self, question: str, history: Any = None, *, config: Any = None) -> dict[str, Any]:
            raise RuntimeError("kb failure for 0901234567")

    wf_faq = UC01Workflow(
        classifier=IntentClassifier(client=_SpyLLM(structured_result=_make_sample_intent(Intent.FAQ))),
        profile_loader=lambda _ws: profile,
    )
    orch_err = BizCareOrchestrator(
        "moc-mien-florist",
        uc01=wf_faq,
        faq=FaqAnswerer(factory=_CrashingFaq),
        enable_reviewer=False,
    )
    orch_err.handle("Shop mở cửa mấy giờ?", "sess-lf-err", run_id="run-lf-err")
    err_obs = next(o for o in observations if o.name == "bizcare.turn")
    assert all(not closed for closed, _ in err_obs.updates)
    assert all(not closed for closed, _ in err_obs.trace_updates)
    assert err_obs.updates[-1][1]["level"] == "ERROR"
    assert err_obs.trace_updates[-1][1]["output"]["status"] == TraceStatus.ERROR.value
    assert "agent_error" in (err_obs.trace_updates[-1][1]["output"]["error"] or "")
    assert err_obs.trace_updates[-1][1]["output"]["reply"]

    # 2. Pending review turn (clean complaint) -> status="pending_review", review_status="pending"
    observations.clear()
    complaint_intent = _make_sample_intent(Intent.COMPLAINT)
    complaint_intent = complaint_intent.model_copy(
        update={
            "sentiment": Sentiment.ANGRY,
            "entities": complaint_intent.entities.model_copy(update={"phone": "0393826437"}),
        }
    )
    wf_pending = UC01Workflow(
        classifier=IntentClassifier(client=_SpyLLM(structured_result=complaint_intent)),
        profile_loader=lambda _ws: profile,
    )

    class _CleanComplaintUC03:
        def run(self, message: str, **kwargs: Any) -> dict[str, Any]:
            return {"reply": "Dạ shop đã tiếp nhận phản hồi của anh/chị ạ.", "tool_calls_count": 0, "tool_outputs": []}

    orch_pending = BizCareOrchestrator(
        "moc-mien-florist",
        uc01=wf_pending,
        uc03_factory=lambda _ws: cast(Any, _CleanComplaintUC03()),
        enable_reviewer=False,
    )
    monkeypatch.setattr(orch_pending, "_review_triggers", lambda: None)
    pending_turn = orch_pending.handle(
        "Tôi không hài lòng với dịch vụ, sđt 0393826437!", "sess-lf-pending", run_id="run-lf-pending"
    )
    assert pending_turn.review_status == "pending"
    pending_obs = next(o for o in observations if o.name == "bizcare.turn")
    assert all(not closed for closed, _ in pending_obs.trace_updates)
    assert pending_obs.trace_updates[-1][1]["output"]["status"] == TraceStatus.PENDING_REVIEW.value
    assert pending_obs.trace_updates[-1][1]["output"]["review_status"] == "pending"
    assert pending_obs.trace_updates[-1][1]["output"]["reply"]

    # 3. Degraded turn via WorkspaceUnavailable -> status="degraded", level="WARNING", non-empty masked output
    observations.clear()
    from tools.workspace import WorkspaceUnavailable

    degraded_intent = _make_sample_intent(Intent.COMPLAINT)
    degraded_intent = degraded_intent.model_copy(
        update={"entities": degraded_intent.entities.model_copy(update={"phone": "0393826437"})}
    )
    wf_degraded = UC01Workflow(
        classifier=IntentClassifier(client=_SpyLLM(structured_result=degraded_intent)),
        profile_loader=lambda _ws: profile,
    )

    class _UnavailableUC03:
        def run(self, message: str, **kwargs: Any) -> dict[str, Any]:
            raise WorkspaceUnavailable("shop API down for 0901234567")

    orch_degraded = BizCareOrchestrator(
        "moc-mien-florist",
        uc01=wf_degraded,
        uc03_factory=lambda _ws: cast(Any, _UnavailableUC03()),
        enable_reviewer=False,
    )
    monkeypatch.setattr(orch_degraded, "_review_triggers", lambda: frozenset())
    orch_degraded.handle("Tôi cần hỗ trợ đơn hàng, sđt 0393826437", "sess-lf-degraded", run_id="run-lf-degraded")
    degraded_obs = next(o for o in observations if o.name == "bizcare.turn")
    assert all(not closed for closed, _ in degraded_obs.updates)
    assert all(not closed for closed, _ in degraded_obs.trace_updates)
    assert degraded_obs.updates[-1][1]["level"] == "WARNING"
    assert degraded_obs.trace_updates[-1][1]["output"]["status"] == TraceStatus.DEGRADED.value
    assert degraded_obs.trace_updates[-1][1]["output"]["reply"]
    assert "0901234567" not in str(degraded_obs.trace_updates[-1][1]["output"])

    # 4. Invoke exception -> status="error", level="ERROR", masked error written before bizcare.turn closes
    observations.clear()

    def _boom(*args: Any, **kwargs: Any):
        raise RuntimeError("boom for 0901234567")

    orch_degraded.graph.invoke = _boom  # type: ignore[method-assign]
    with pytest.raises(RuntimeError, match="boom"):
        orch_degraded.handle("Test crash", "sess-lf-boom", run_id="run-lf-boom")
    boom_obs = next(o for o in observations if o.name == "bizcare.turn")
    assert all(not closed for closed, _ in boom_obs.updates)
    assert all(not closed for closed, _ in boom_obs.trace_updates)
    assert boom_obs.updates[-1][1]["level"] == "ERROR"
    assert boom_obs.trace_updates[-1][1]["output"]["status"] == TraceStatus.ERROR.value
    assert "0901234567" not in str(boom_obs.trace_updates[-1][1]["output"]["error"])


def test_standalone_uc03_agent_binds_and_resets_langfuse_trace_id_var(tmp_path: Path):
    from core.logging import langfuse_trace_id_var, trace_id_var, workspace_id_var
    from observability.middleware import run_id_to_langfuse_trace_id
    from tools.workspace import load_workspace

    observed_vars: dict[str, Any] = {}
    final_msg = AIMessage(content="Dạ, em hỗ trợ anh/chị ngay ạ.")
    spy_llm = _SpyLLM(bound_responses=[final_msg], invoke_responses=[final_msg])
    store = PendingActionStore(tmp_path / "uc03_standalone_pending.db")
    gate = ConfirmationGate(store)

    class _SpyService:
        def __init__(self) -> None:
            self.workspace = load_workspace("moc-mien-florist")
            self.gate = gate

        def answer_pending(self, ctx: Any, *, callbacks: Any = None, config: Any = None):
            observed_vars["langfuse_trace_id"] = langfuse_trace_id_var.get()
            observed_vars["trace_id"] = trace_id_var.get()
            observed_vars["workspace_id"] = workspace_id_var.get()
            observed_vars["config"] = config
            return None

    svc = _SpyService()
    with patch("agents.uc03_agent.agent.build_tools", return_value=[]):
        agent = UC03Agent("moc-mien-florist", llm=cast(Any, spy_llm), service=cast(Any, svc))
        assert langfuse_trace_id_var.get() is None
        res = agent.run("Xin chào shop", session_id="sess-standalone-ctx", run_id="run-standalone-ctx")

    assert res["run_id"] == "run-standalone-ctx"
    assert observed_vars["langfuse_trace_id"] == run_id_to_langfuse_trace_id("run-standalone-ctx")
    assert observed_vars["trace_id"] == "run-standalone-ctx"
    assert observed_vars["workspace_id"] == "moc-mien-florist"
    assert isinstance(observed_vars["config"], dict)
    assert langfuse_trace_id_var.get() is None
    assert trace_id_var.get() is None
    assert workspace_id_var.get() is None
