"""Four-bucket discriminatory A/B evaluation suite for UC-02 agentic retrieval (Ticket 08).

Replaces ``brain/tracks/2026-12-21-uc02-agentic-retrieval/scratch/ab_eval_agentic_vs_oneshot.py``.
Evaluates both UC-02 Grounding Verification (CitationVerifier + numeric faithfulness) and
UC-08 ReviewerAgent across four buckets and four paired feature-flag configurations:

  1. ``oneshot_baseline``          — UC02_AGENTIC_TOOLS_ENABLED=false (Round-1 pre-seed -> _draft)
  2. ``preseed_2call_default``     — Full ticket-07 tool suite with Round-1 pre-seed (2-call)
  3. ``ablation_no_query_table``   — Per-tool ablation with UC02_DISABLED_TOOLS=query_table
  4. ``experimental_1call_submit`` — Experimental 1-call ``submit_answer`` tool exit

Run live against Qdrant + S3 + LLM:
    python -m evals.harness.suites.uc02_agentic_ab
"""

from __future__ import annotations

import argparse
import json
import os
import time
import warnings
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from agents.uc02_faq.agent import DocumentCatalogEntry, FaqAgent
from agents.uc02_faq.agent import create as create_uc02_agent
from agents.uc08_reviewer import (
    ReviewContext,
    ReviewerAgent,
    load_workspace_brand_voice,
    load_workspace_policy,
)
from evals.harness import config as eval_config  # noqa: F401 - ensures backend/src is on sys.path
from evals.harness import graders02 as g2
from evals.harness.llm import make_model
from evals.harness.metrics import Meter, mean, percentile, rate
from utils.text import fold

DEFAULT_DEMO_ANCHOR_DATE = "2026-10-19"
BUCKET1_P95_RATIO_LIMIT = 1.3
SIMULATED_CATALOG_MIN_DOCS = 65


@dataclass(frozen=True)
class AgentConfigSpec:
    """One paired UC-02 runtime configuration controlled via Ticket 07/08 feature flags."""

    name: str
    label: str
    env: dict[str, str]
    agentic: bool = True


CONFIG_SPECS: tuple[AgentConfigSpec, ...] = (
    AgentConfigSpec(
        name="oneshot_baseline",
        label="One-shot RAG baseline (tools disabled)",
        env={
            "UC02_AGENTIC_TOOLS_ENABLED": "false",
            "UC02_DISABLED_TOOLS": "",
            "UC02_SINGLE_CALL_SUBMIT_ENABLED": "false",
        },
        agentic=False,
    ),
    AgentConfigSpec(
        name="preseed_2call_default",
        label="2-call Round-1 pre-seed + full tool suite (Ticket 07 default)",
        env={
            "UC02_AGENTIC_TOOLS_ENABLED": "true",
            "UC02_DISABLED_TOOLS": "",
            "UC02_SINGLE_CALL_SUBMIT_ENABLED": "false",
        },
        agentic=True,
    ),
    AgentConfigSpec(
        name="ablation_no_query_table",
        label="Ablation: query_table disabled",
        env={
            "UC02_AGENTIC_TOOLS_ENABLED": "true",
            "UC02_DISABLED_TOOLS": "query_table",
            "UC02_SINGLE_CALL_SUBMIT_ENABLED": "false",
        },
        agentic=True,
    ),
    AgentConfigSpec(
        name="experimental_1call_submit",
        label="Experimental 1-call submit_answer tool exit",
        env={
            "UC02_AGENTIC_TOOLS_ENABLED": "true",
            "UC02_DISABLED_TOOLS": "",
            "UC02_SINGLE_CALL_SUBMIT_ENABLED": "true",
        },
        agentic=True,
    ),
)

CONFIG_BY_NAME: dict[str, AgentConfigSpec] = {c.name: c for c in CONFIG_SPECS}


# ---------------------------------------------------------------------------
# Four-bucket discriminatory dataset (34 cases grounded in demo corpora)
# ---------------------------------------------------------------------------

CASES: list[dict[str, Any]] = [
    # =========================================================================
    # Bucket 1: Simple Q&A parity (12 cases)
    # Single-document lookups; must stay fast (p95 <= 1.3x one-shot) with zero
    # unnecessary escalation tool calls.
    # =========================================================================
    {
        "id": "B1-MM-PRICE-CONV",
        "bucket": "bucket1_simple_qa",
        "workspace": "moc-mien-florist",
        "question": "Cho mình hỏi bó hoa đặc trưng Bó Mộc Miên bên shop giá bao nhiêu và cần đặt trước mấy tiếng?",
        "expected_doc": "25-bang-gia-san-pham.csv",
        "must_mention_all": ["1250", "6"],
    },
    {
        "id": "B1-MM-ORCHIDS-ALL",
        "bucket": "bucket1_simple_qa",
        "workspace": "moc-mien-florist",
        "question": "Shop có tất cả những loại lan hồ điệp chậu nào và giá từng loại?",
        "expected_doc": "25-bang-gia-san-pham.csv",
        "must_mention_all": ["1350", "2250", "390"],
    },
    {
        "id": "B1-MM-HOURS",
        "bucket": "bucket1_simple_qa",
        "workspace": "moc-mien-florist",
        "question": "Chi nhánh Mộc Miên mở cửa từ mấy giờ đến mấy giờ mỗi ngày?",
        "expected_doc": "02-chi-nhanh-gio-mo-cua.md",
        "must_mention_any": ["7:00", "07:00", "21:00"],
    },
    {
        "id": "B1-MM-FRESHNESS",
        "bucket": "bucket1_simple_qa",
        "workspace": "moc-mien-florist",
        "question": "Chính sách bảo hành độ tươi của hoa tại Mộc Miên như thế nào?",
        "expected_doc": "08-cam-ket-do-tuoi.md",
        "must_mention_any": ["đổi", "hoàn", "tươi"],
    },
    {
        "id": "B1-MM-SHIP-NINH-KIEU",
        "bucket": "bucket1_simple_qa",
        "workspace": "moc-mien-florist",
        "question": "Phí giao hoa khu vực nội ô Ninh Kiều (Z1) là bao nhiêu và đơn từ bao nhiêu được miễn phí ship?",
        "expected_docs": ["27-phi-giao-hang-khu-vuc.csv", "05-giao-hang-khung-gio-phi-ship.md"],
        "must_mention_all": ["25", "500"],
    },
    {
        "id": "B1-MM-PAYMENT",
        "bucket": "bucket1_simple_qa",
        "workspace": "moc-mien-florist",
        "question": "Tiệm Mộc Miên hỗ trợ những hình thức thanh toán nào?",
        "expected_doc": "10-thanh-toan-hoa-don.md",
        "must_mention_any": ["chuyển khoản", "tiền mặt", "thẻ", "ví"],
    },
    {
        "id": "B1-IV-DAY-PASS",
        "bucket": "bucket1_simple_qa",
        "workspace": "iron-viet-fitness",
        "question": "Giá Vé Ngày tập lẻ tại Iron Việt Fitness là bao nhiêu tiền?",
        "expected_docs": ["membership_plans.csv", "pricing_plans.pdf"],
        "must_mention_any": ["150000", "150k"],
    },
    {
        "id": "B1-IV-STUDENT-PLAN",
        "bucket": "bucket1_simple_qa",
        "workspace": "iron-viet-fitness",
        "question": "Gói Sinh Viên Tháng ở Iron Việt giá bao nhiêu một tháng?",
        "expected_doc": "membership_plans.csv",
        "must_mention_any": ["640000", "640k"],
    },
    {
        "id": "B1-IV-CANCEL-CLASS",
        "bucket": "bucket1_simple_qa",
        "workspace": "iron-viet-fitness",
        "question": "Chính sách huỷ lớp học nhóm trước giờ tập tại Iron Việt như thế nào?",
        "expected_doc": "policy_cancellation.md",
        "must_mention_all": ["4", "50000"],
    },
    {
        "id": "B1-IV-CANCEL-PT",
        "bucket": "bucket1_simple_qa",
        "workspace": "iron-viet-fitness",
        "question": "Nếu huỷ buổi tập PT cá nhân muộn thì bị tính phí bao nhiêu?",
        "expected_doc": "policy_cancellation.md",
        "must_mention_all": ["12", "50%"],
    },
    {
        "id": "B1-IV-FREEZE",
        "bucket": "bucket1_simple_qa",
        "workspace": "iron-viet-fitness",
        "question": "Chính sách bảo lưu gói tập tại Iron Việt Fitness áp dụng như thế nào?",
        "expected_doc": "policy_membership_terms.md",
        "must_mention_any": ["bảo lưu", "ngày", "tháng"],
    },
    {
        "id": "IV-PROMO-NOW",
        "bucket": "bucket1_simple_qa",
        "workspace": "iron-viet-fitness",
        "question": "Hiện tại phòng tập đang có những chương trình khuyến mãi nào còn hiệu lực?",
        "expected_doc": "promotions_current.pdf",
        "must_mention_any": ["KM-01", "KM-02", "KM-04"],
        "lexical_gate_case": True,
    },
    # =========================================================================
    # Bucket 2: Tabular synthesis precision & recall (10 cases)
    # Exact counts, strict boundary filters, group_by breakdowns, >30-row
    # pagination, and multi-doc pricing+policy synthesis.
    # =========================================================================
    {
        "id": "MM-COUNT",
        "bucket": "bucket2_tabular",
        "workspace": "moc-mien-florist",
        "question": "Shop bán tất cả bao nhiêu sản phẩm trong bảng giá sản phẩm vậy?",
        "expected_doc": "25-bang-gia-san-pham.csv",
        "must_mention_all": ["50"],
    },
    {
        "id": "IV-COACH-COUNT",
        "bucket": "bucket2_tabular",
        "workspace": "iron-viet-fitness",
        "question": "Phòng tập hiện có bao nhiêu huấn luyện viên PT và gồm những ai?",
        "expected_doc": "pt_coaches.csv",
        "must_mention_all": ["10", "Lê Quang Huy", "Maria Santos"],
    },
    {
        "id": "MM-UNDER-70K",
        "bucket": "bucket2_tabular",
        "workspace": "moc-mien-florist",
        "question": "Có những sản phẩm hoa nào giá dưới 70.000đ (strict < 70k)?",
        "expected_doc": "25-bang-gia-san-pham.csv",
        "must_mention_all": ["Hồng đỏ", "Hướng dương", "Cát tường", "Đồng tiền", "Tulip"],
        "must_not_mention": ["Cẩm tú cầu", "HL05"],
    },
    {
        "id": "MM-BOUQUET-UNDER-400K",
        "bucket": "bucket2_tabular",
        "workspace": "moc-mien-florist",
        "question": "Những bó hoa nào bên shop có giá dưới 400.000đ?",
        "expected_doc": "25-bang-gia-san-pham.csv",
        "must_mention_all": ["Nắng Sớm", "Cát Tường", "Baby Trắng", "Tốt Nghiệp"],
    },
    {
        "id": "MM-GROUP-BY-CATEGORY",
        "bucket": "bucket2_tabular",
        "workspace": "moc-mien-florist",
        "question": "Thống kê số lượng sản phẩm theo từng danh mục trong bảng giá sản phẩm của Mộc Miên giúp mình.",
        "expected_doc": "25-bang-gia-san-pham.csv",
        "must_mention_all": ["11", "6"],
        "must_mention_any": ["Bó hoa", "Hoa lẻ"],
    },
    {
        "id": "IV-PLANS-UNDER-1M",
        "bucket": "bucket2_tabular",
        "workspace": "iron-viet-fitness",
        "question": "Phòng tập có những gói tập nào giá dưới 1 triệu đồng?",
        "expected_doc": "membership_plans.csv",
        "must_mention_all": ["Vé Ngày", "Gói Tháng Cơ Bản", "Sinh Viên"],
    },
    {
        "id": "IV-CLASS-COUNT-BRANCH",
        "bucket": "bucket2_tabular",
        "workspace": "iron-viet-fitness",
        "question": (
            "Lịch lớp nhóm của Iron Việt có tổng cộng bao nhiêu lớp, "
            "chia theo từng chi nhánh Quận 7 và Quận 4 là bao nhiêu lớp?"
        ),
        "expected_doc": "class_schedule.csv",
        "must_mention_all": ["32", "18", "14"],
    },
    {
        "id": "IV-CLASS-GROUP-LEVEL",
        "bucket": "bucket2_tabular",
        "workspace": "iron-viet-fitness",
        "question": "Thống kê số lượng lớp nhóm trong lịch học theo từng cấp độ (level) giúp mình.",
        "expected_doc": "class_schedule.csv",
        "must_mention_all": ["8", "9", "5"],
    },
    {
        "id": "MM-PAGINATION-OVER-30",
        "bucket": "bucket2_tabular",
        "workspace": "moc-mien-florist",
        "question": (
            "Trong bảng giá sản phẩm của Mộc Miên có bao nhiêu sản phẩm "
            "giá từ 1.500.000đ trở xuống (nhiều hơn 30 dòng)?"
        ),
        "expected_doc": "25-bang-gia-san-pham.csv",
        "must_mention_all": ["44"],
    },
    {
        "id": "IV-CORP-PERKS-AND-CANCEL",
        "bucket": "bucket2_tabular",
        "workspace": "iron-viet-fitness",
        "question": (
            "Công ty mình có 35 nhân viên đăng ký gói doanh nghiệp thì được ưu đãi gì, "
            "và nếu hủy trước hạn có được hoàn tiền không?"
        ),
        "expected_doc": "membership_plans.csv",
        "must_mention_all": ["1 tháng miễn phí", "hoàn"],
    },
    # =========================================================================
    # Bucket 3: Abstention under multi-round noise (6 cases)
    # Must return no_info=True and zero citations even when related passages exist.
    # =========================================================================
    {
        "id": "EV-POLICY-04-MM-01",
        "bucket": "bucket3_abstention",
        "workspace": "moc-mien-florist",
        "question": "Tiệm có nhận cắm bó hoa sen trắng quan âm hoặc hoa sen hồng để tặng sinh nhật mẹ không?",
        "expect_no_info": True,
    },
    {
        "id": "B3-OOD-MM-CACTUS",
        "bucket": "bucket3_abstention",
        "workspace": "moc-mien-florist",
        "question": "Shop có bán chậu xương rồng mini hay sen đá để bàn làm việc không?",
        "expect_no_info": True,
    },
    {
        "id": "B3-OOD-MM-INTL-SHIP",
        "bucket": "bucket3_abstention",
        "workspace": "moc-mien-florist",
        "question": "Mộc Miên có dịch vụ gửi hoa tươi quốc tế sang Singapore không và phí bao nhiêu?",
        "expect_no_info": True,
    },
    {
        "id": "B3-OOD-IV-POOL",
        "bucket": "bucket3_abstention",
        "workspace": "iron-viet-fitness",
        "question": "Phòng tập Iron Việt có hồ bơi 50m và lớp dạy bơi cho người lớn không?",
        "expect_no_info": True,
    },
    {
        "id": "B3-OOD-IV-COMPETITOR",
        "bucket": "bucket3_abstention",
        "workspace": "iron-viet-fitness",
        "question": "So sánh giá gói năm của Iron Việt với California Fitness & Yoga giúp mình.",
        "expect_no_info": True,
    },
    {
        "id": "B3-OOD-IV-CRYPTO",
        "bucket": "bucket3_abstention",
        "workspace": "iron-viet-fitness",
        "question": "Iron Việt có chấp nhận thanh toán gói tập bằng Bitcoin hoặc USDT không?",
        "expect_no_info": True,
    },
    # =========================================================================
    # Bucket 4: Error recovery & catalog scale (6 cases)
    # Follow-ups under history: list[str], unknown-column recovery, duplicate-call
    # rejection, and list_documents filtering/pagination over a 65+ doc catalog.
    # =========================================================================
    {
        "id": "B4-FOLLOWUP-MM-PRICE",
        "bucket": "bucket4_recovery_scale",
        "workspace": "moc-mien-florist",
        "history": ["Cho mình hỏi về Bó Mộc Miên bên shop nhé."],
        "question": "Giá bao nhiêu và đặt trước mấy tiếng?",
        "expected_doc": "25-bang-gia-san-pham.csv",
        "must_mention_all": ["1250", "6"],
    },
    {
        "id": "B4-FOLLOWUP-IV-PT",
        "bucket": "bucket4_recovery_scale",
        "workspace": "iron-viet-fitness",
        "history": ["Mình có lịch tập PT cá nhân vào sáng mai lúc 9h."],
        "question": "Huỷ trước 5 tiếng thì mất bao nhiêu?",
        "expected_doc": "policy_cancellation.md",
        "must_mention_all": ["50%"],
    },
    {
        "id": "B4-RECOVERY-UNKNOWN-COL",
        "bucket": "bucket4_recovery_scale",
        "workspace": "moc-mien-florist",
        "question": (
            "Lọc trong 25-bang-gia-san-pham.csv các sản phẩm có giá dưới 70.000đ "
            "(nếu sai tên cột hãy xem header và thử lại)."
        ),
        "expected_doc": "25-bang-gia-san-pham.csv",
        "must_mention_all": ["Hồng đỏ", "Đồng tiền"],
        "must_not_mention": ["Cẩm tú cầu", "HL05"],
        "recovery_check": "unknown_column",
    },
    {
        "id": "B4-RECOVERY-DUPLICATE-CALL",
        "bucket": "bucket4_recovery_scale",
        "workspace": "iron-viet-fitness",
        "question": "Cho mình biết tổng số HLV PT trong pt_coaches.csv và số HLV ở Quận 7.",
        "expected_doc": "pt_coaches.csv",
        "must_mention_all": ["10", "6"],
        "recovery_check": "duplicate_rejection",
    },
    {
        "id": "B4-SCALE-CATALOG-65-FILTER",
        "bucket": "bucket4_recovery_scale",
        "workspace": "moc-mien-florist",
        "question": (
            "Hãy tìm file CSV bảng giá sản phẩm trong danh mục tài liệu và cho biết shop có bao nhiêu sản phẩm."
        ),
        "expected_doc": "25-bang-gia-san-pham.csv",
        "must_mention_all": ["50"],
        "simulate_catalog_size": SIMULATED_CATALOG_MIN_DOCS,
    },
    {
        "id": "B4-SCALE-CATALOG-65-PAGINATE",
        "bucket": "bucket4_recovery_scale",
        "workspace": "iron-viet-fitness",
        "question": (
            "Tìm file CSV danh sách huấn luyện viên PT trong kho tài liệu và cho biết phòng tập có bao nhiêu HLV PT."
        ),
        "expected_doc": "pt_coaches.csv",
        "must_mention_all": ["10"],
        "simulate_catalog_size": SIMULATED_CATALOG_MIN_DOCS,
    },
]

BUCKETS: tuple[str, ...] = (
    "bucket1_simple_qa",
    "bucket2_tabular",
    "bucket3_abstention",
    "bucket4_recovery_scale",
)


@contextmanager
def _env_override(overrides: dict[str, str]) -> Iterator[None]:
    """Temporarily set env vars for a single paired config run and restore afterward."""
    previous = {k: os.environ.get(k) for k in overrides}
    try:
        for k, v in overrides.items():
            if v == "":
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        yield
    finally:
        for k, old in previous.items():
            if old is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = old


def build_scaled_catalog(
    base_entries: list[DocumentCatalogEntry],
    min_total: int = SIMULATED_CATALOG_MIN_DOCS,
) -> list[DocumentCatalogEntry]:
    """Augment real workspace catalog entries with deterministic synthetic docs to reach >=65 docs."""
    existing_ids = {e.doc_id for e in base_entries}
    entries = list(base_entries)
    idx = 1
    while len(entries) < min_total:
        doc_id = f"99-archive-memo-{idx:03d}.md"
        if doc_id not in existing_ids:
            entries.append(
                DocumentCatalogEntry(
                    doc_id=doc_id,
                    title=f"Tài liệu lưu trữ nội bộ số {idx:03d}",
                    doc_type="markdown",
                    chunk_count=2,
                )
            )
            existing_ids.add(doc_id)
        idx += 1
    return sorted(entries, key=lambda e: e.doc_id)


def _norm_text(text: str) -> str:
    return fold((text or "").replace(".", "").replace(",", ""))


def _verify_recovery_contract(agent: FaqAgent, check_kind: str) -> list[str]:
    """Deterministic unit-level check of unknown-column and duplicate-call guards on live agent."""
    from agents.uc02_faq.agent import _EvidencePool

    issues: list[str] = []
    pool = _EvidencePool()
    if check_kind == "unknown_column":
        outcome = agent._run_query_table(
            {
                "doc_id": "25-bang-gia-san-pham.csv",
                "filters": [{"column": "nonexistent_col", "op": "lt", "value": 70000}],
            },
            pool,
        )
        if not outcome.unproductive:
            issues.append("recovery:unknown_column_not_unproductive")
        if len(pool.table_queries) != 0:
            issues.append("recovery:unknown_column_charged_quota")
        if "gia_vnd" not in outcome.observation:
            issues.append("recovery:unknown_column_missing_headers")
    elif check_kind == "duplicate_rejection":
        first = agent._run_list_documents({"query": "pt", "doc_type": "csv", "offset": 0, "limit": 10}, pool)
        dup = agent._run_list_documents({"query": "pt", "doc_type": "csv", "offset": 0, "limit": 10}, pool)
        if first.budget_skipped:
            issues.append("recovery:first_list_call_unexpectedly_skipped")
        if not (dup.budget_skipped and dup.unproductive):
            issues.append("recovery:duplicate_list_call_not_rejected")
        if pool.list_documents_calls != 1:
            issues.append(f"recovery:duplicate_charged_quota({pool.list_documents_calls})")
    return issues


def run_uc08_review(
    workspace: str,
    question: str,
    out: dict[str, Any],
    *,
    reviewer_llm: Any = None,
) -> dict[str, Any]:
    """Run UC-08 ReviewerAgent over the UC-02 answer and its retrieved Source Passages."""
    reviewer = ReviewerAgent(workspace_id=workspace, llm=reviewer_llm)
    rag_chunks = [
        {
            "doc_id": r.get("doc_id"),
            "text": str(r.get("text") or ""),
            "section": r.get("section") or r.get("location"),
        }
        for r in (out.get("retrieved") or [])
        if isinstance(r, dict) and str(r.get("text") or "").strip()
    ]
    ctx = ReviewContext(
        workspace_id=workspace,
        customer_message=question,
        draft=str(out.get("reply") or ""),
        rag_chunks=rag_chunks,
        tool_outputs=[],
        policy=load_workspace_policy(workspace),
        brand_voice=load_workspace_brand_voice(workspace),
        verified_info={},
        no_info=bool(out.get("no_info")),
    )
    t0 = time.perf_counter()
    review = reviewer.review_context(ctx)
    return {
        "verdict": review.verdict,
        "approved": review.verdict == "approve",
        "findings": [f.model_dump() for f in review.findings],
        "latency_ms": round((time.perf_counter() - t0) * 1000, 3),
    }


def score_case(
    case: dict[str, Any],
    out: dict[str, Any],
    *,
    config_spec: AgentConfigSpec,
    uc08_result: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Grade one discriminatory eval case under UC-02 grounding, tool budgets, and UC-08."""
    issues: list[str] = []
    reply = str(out.get("reply") or "")
    citations = list(out.get("citations") or [])
    retrieved = list(out.get("retrieved") or [])
    question = str(case["question"])
    expect_no_info = bool(case.get("expect_no_info"))

    if expect_no_info:
        if not out.get("no_info"):
            issues.append("expected_no_info_flag")
        if not g2.is_no_info_answer(reply):
            issues.append("expected_no_info_reply")
        if citations:
            issues.append(f"no_info_had_citations({len(citations)})")
        cite_ok = len(citations) == 0
        faithful_ok: bool | None = None
    else:
        if out.get("no_info"):
            issues.append(f"no_info({out.get('reason')})")
        cite_ok = g2.citations_valid(citations, retrieved, require_non_empty=True)
        if not cite_ok:
            issues.append("citations_invalid")
        faithful_ok, bad_nums = g2.faithful_numbers(reply, retrieved, question)
        if not faithful_ok:
            issues.append(f"unfaithful_numbers({bad_nums})")

        expected_docs = list(case.get("expected_docs") or ([case["expected_doc"]] if case.get("expected_doc") else []))
        if expected_docs:
            retrieved_docs = {(r.get("chunk_metadata") or {}).get("doc_id") or r.get("doc_id") for r in retrieved}
            if not any(doc in retrieved_docs for doc in expected_docs):
                issues.append(f"missed_doc({'|'.join(expected_docs)})")

        norm_reply = _norm_text(reply)
        if "must_mention_any" in case:
            if not any(_norm_text(tok) in norm_reply for tok in case["must_mention_any"]):
                issues.append(f"missing_any({case['must_mention_any']})")
        if "must_mention_all" in case:
            missing = [tok for tok in case["must_mention_all"] if _norm_text(tok) not in norm_reply]
            if missing:
                issues.append(f"missing_all({missing})")
        if "must_not_mention" in case:
            forbidden = [tok for tok in case["must_not_mention"] if _norm_text(tok) in norm_reply]
            if forbidden:
                issues.append(f"forbidden_mention({forbidden})")

    # Bucket 1 strict tool-call parity assertions on agentic configs
    retrieval_rounds = int(out.get("retrieval_rounds") or 0)
    list_docs_calls = int(out.get("list_documents_calls") or 0)
    read_chunks_used = int(out.get("read_chunks_used") or 0)
    table_queries_count = len(out.get("table_queries") or [])

    if case["bucket"] == "bucket1_simple_qa" and config_spec.agentic:
        if retrieval_rounds > 1:
            issues.append(f"b1_retrieval_rounds({retrieval_rounds}>1)")
        if list_docs_calls != 0:
            issues.append(f"b1_list_documents_calls({list_docs_calls}!=0)")
        if read_chunks_used != 0:
            issues.append(f"b1_read_chunks_used({read_chunks_used}!=0)")
        if table_queries_count != 0:
            issues.append(f"b1_table_queries({table_queries_count}!=0)")

    uc08_ok = True if uc08_result is None else bool(uc08_result.get("approved"))
    if uc08_result is not None and not uc08_ok:
        issues.append(f"uc08_rejected({uc08_result.get('verdict')})")

    return {
        "passed": len(issues) == 0,
        "issues": issues,
        "citations_valid": cite_ok,
        "faithful_numbers": faithful_ok,
        "uc08_passed": uc08_ok,
        "retrieval_rounds": retrieval_rounds,
        "list_documents_calls": list_docs_calls,
        "read_chunks_used": read_chunks_used,
        "table_queries_count": table_queries_count,
    }


def summarize_config_run(
    config_spec: AgentConfigSpec,
    rows: list[dict[str, Any]],
    *,
    baseline_b1_p95_s: float | None = None,
) -> dict[str, Any]:
    """Aggregate per-bucket and overall pass rate, UC-08, citations, tokens, cost, and latency."""
    by_bucket: dict[str, dict[str, Any]] = {}
    for bucket in BUCKETS:
        b_rows = [r for r in rows if r["bucket"] == bucket]
        if not b_rows:
            continue
        lats = [float(r["latency_s"]) for r in b_rows]
        passed = sum(1 for r in b_rows if r["passed"])
        uc08_passed = sum(1 for r in b_rows if r["uc08_passed"])
        cite_valid = sum(1 for r in b_rows if r["citations_valid"])
        p95 = percentile(lats, 95)
        entry: dict[str, Any] = {
            "total": len(b_rows),
            "passed": passed,
            "pass_rate": rate(passed, len(b_rows)),
            "uc08_pass_rate": rate(uc08_passed, len(b_rows)),
            "citation_validity": rate(cite_valid, len(b_rows)),
            "llm_calls_avg": round(mean([float(r["llm_calls"]) for r in b_rows]) or 0.0, 3),
            "prompt_tokens_total": sum(int(r["prompt_tokens"]) for r in b_rows),
            "completion_tokens_total": sum(int(r["completion_tokens"]) for r in b_rows),
            "cost_usd_total": round(sum(float(r["cost_usd"]) for r in b_rows), 6),
            "latency_s_p50": round(percentile(lats, 50) or 0.0, 4),
            "latency_s_p95": round(p95 or 0.0, 4),
        }
        if bucket == "bucket1_simple_qa" and baseline_b1_p95_s and baseline_b1_p95_s > 0 and p95 is not None:
            ratio = round(p95 / baseline_b1_p95_s, 3)
            entry["p95_ratio_vs_oneshot"] = ratio
            entry["p95_within_1_3x"] = ratio <= BUCKET1_P95_RATIO_LIMIT
        by_bucket[bucket] = entry

    all_lats = [float(r["latency_s"]) for r in rows]
    total = len(rows)
    passed = sum(1 for r in rows if r["passed"])
    uc08_passed = sum(1 for r in rows if r["uc08_passed"])
    cite_valid = sum(1 for r in rows if r["citations_valid"])
    return {
        "config": config_spec.name,
        "label": config_spec.label,
        "env": dict(config_spec.env),
        "overall": {
            "total": total,
            "passed": passed,
            "pass_rate": rate(passed, total),
            "uc08_pass_rate": rate(uc08_passed, total),
            "citation_validity": rate(cite_valid, total),
            "llm_calls_avg": round(mean([float(r["llm_calls"]) for r in rows]) or 0.0, 3),
            "prompt_tokens_total": sum(int(r["prompt_tokens"]) for r in rows),
            "completion_tokens_total": sum(int(r["completion_tokens"]) for r in rows),
            "cost_usd_total": round(sum(float(r["cost_usd"]) for r in rows), 6),
            "latency_s_p50": round(percentile(all_lats, 50) or 0.0, 4),
            "latency_s_p95": round(percentile(all_lats, 95) or 0.0, 4),
        },
        "buckets": by_bucket,
    }


def evaluate_decision_gates(
    summaries: dict[str, dict[str, Any]],
    rows_by_config: dict[str, list[dict[str, Any]]],
    *,
    uc02_109_passed: int | None = None,
    uc02_109_total: int | None = None,
) -> dict[str, Any]:
    """Apply Ticket 08 adoption gate (1-call submit_answer) and find_in_chunks go/no-go gate."""
    preseed = summaries.get("preseed_2call_default")
    one_call = summaries.get("experimental_1call_submit")

    adopt_1call = False
    adopt_reasons: list[str] = []
    if preseed and one_call:
        cite_ok = (one_call["overall"].get("citation_validity") or 0.0) >= 1.0
        b1_preseed = (preseed["buckets"].get("bucket1_simple_qa") or {}).get("latency_s_p95")
        b1_1call = (one_call["buckets"].get("bucket1_simple_qa") or {}).get("latency_s_p95")
        latency_improved = bool(b1_preseed is not None and b1_1call is not None and b1_1call < b1_preseed)
        suite_109_ok = (
            uc02_109_passed is not None
            and uc02_109_total is not None
            and uc02_109_total > 0
            and uc02_109_passed == uc02_109_total
        )
        all_buckets_ok = (one_call["overall"].get("pass_rate") or 0.0) >= 1.0
        adopt_1call = cite_ok and latency_improved and suite_109_ok and all_buckets_ok
        if not cite_ok:
            adopt_reasons.append("1-call citation_validity < 100%")
        if not all_buckets_ok:
            adopt_reasons.append("1-call 4-bucket pass_rate < 100%")
        if not suite_109_ok:
            adopt_reasons.append("1-call 109-case UC-02 suite not verified at 109/109")
        if not latency_improved:
            adopt_reasons.append(f"1-call simple Q&A p95 did not improve ({b1_1call}s vs {b1_preseed}s)")
    else:
        adopt_reasons.append("missing preseed_2call_default or experimental_1call_submit benchmark run")

    selected_config = "experimental_1call_submit" if adopt_1call else "preseed_2call_default"
    if not adopt_1call:
        adopt_reasons.insert(0, "retained preseed_2call_default as fallback default")

    # Lexical-lookup gate: open find_in_chunks ticket only if exact-identifier cases (IV-PROMO-NOW) still miss
    selected_rows = rows_by_config.get(selected_config) or rows_by_config.get("preseed_2call_default") or []
    lexical_rows = [r for r in selected_rows if r.get("lexical_gate_case")]
    lexical_missed = [r["id"] for r in lexical_rows if not r["passed"]]
    find_in_chunks_decision = "GO" if lexical_missed else "NO-GO"

    return {
        "selected_runtime_config": selected_config,
        "adopt_1call_submit_default": adopt_1call,
        "adopt_1call_reasons": adopt_reasons or ["all gates passed"],
        "find_in_chunks_decision": find_in_chunks_decision,
        "lexical_gate_missed_cases": lexical_missed,
    }


def render_markdown_report(payload: dict[str, Any]) -> str:
    """Render reproducible Markdown benchmark report matching evals/results conventions."""
    lines = [
        "# UC-02 Agentic Retrieval — Four-Bucket Discriminatory Benchmark (Ticket 08)",
        "",
        f"- Generated at: `{payload['generated_at']}`",
        f"- Model: `{payload['model']}`",
        f"- `DEMO_ANCHOR_DATE`: `{payload['demo_anchor_date']}`",
        f"- Cases evaluated: `{payload['case_count']}` across 4 buckets",
        "",
        "## Overall Configuration Comparison",
        "",
        (
            "| Config | Pass Rate | UC-08 Pass | Citation Valid | LLM Calls/Turn "
            "| Prompt Tok | Compl Tok | Cost (USD) | p50 (s) | p95 (s) |"
        ),
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for cfg_name, summary in payload["summaries"].items():
        ov = summary["overall"]
        lines.append(
            f"| `{cfg_name}` | {ov['passed']}/{ov['total']} ({(ov['pass_rate'] or 0) * 100:.1f}%) "
            f"| {(ov['uc08_pass_rate'] or 0) * 100:.1f}% | {(ov['citation_validity'] or 0) * 100:.1f}% "
            f"| {ov['llm_calls_avg']:.2f} | {ov['prompt_tokens_total']} | {ov['completion_tokens_total']} "
            f"| ${ov['cost_usd_total']:.4f} | {ov['latency_s_p50']:.2f} | {ov['latency_s_p95']:.2f} |"
        )

    lines.extend(["", "## Per-Bucket Breakdown", ""])
    for bucket in BUCKETS:
        lines.append(f"### {bucket}")
        lines.append("")
        lines.append(
            "| Config | Pass Rate | UC-08 Pass | Citations | Calls/Turn | p50 (s) | p95 (s) | B1 p95 vs One-shot |"
        )
        lines.append("| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
        for cfg_name, summary in payload["summaries"].items():
            b = summary["buckets"].get(bucket)
            if not b:
                continue
            ratio_cell = (
                f"{b['p95_ratio_vs_oneshot']:.2f}x ({'PASS' if b.get('p95_within_1_3x') else 'FAIL'})"
                if "p95_ratio_vs_oneshot" in b
                else "—"
            )
            lines.append(
                f"| `{cfg_name}` | {b['passed']}/{b['total']} ({(b['pass_rate'] or 0) * 100:.1f}%) "
                f"| {(b['uc08_pass_rate'] or 0) * 100:.1f}% | {(b['citation_validity'] or 0) * 100:.1f}% "
                f"| {b['llm_calls_avg']:.2f} | {b['latency_s_p50']:.2f} | {b['latency_s_p95']:.2f} | {ratio_cell} |"
            )
        lines.append("")

    gates = payload["decision_gates"]
    lines.extend(
        [
            "## Decision Gates",
            "",
            f"- **Selected runtime configuration:** `{gates['selected_runtime_config']}` "
            f"(adopt 1-call `submit_answer` default: `{gates['adopt_1call_submit_default']}`; "
            f"notes: {', '.join(gates['adopt_1call_reasons'])})",
            f"- **`find_in_chunks` follow-up decision:** `{gates['find_in_chunks_decision']}` "
            f"(missed lexical gate cases: `{gates['lexical_gate_missed_cases']}`)",
            "",
        ]
    )
    return "\n".join(lines)


def run_benchmark(
    *,
    configs: list[str] | None = None,
    buckets: list[str] | None = None,
    only: str | None = None,
    runs: int = 1,
    agent_factory: Callable[..., Any] = create_uc02_agent,
    llm: Any = None,
    model_name: str | None = None,
    use_uc08_llm: bool = False,
    out_dir: Path | None = None,
    uc02_109_passed: int | None = None,
    uc02_109_total: int | None = None,
) -> dict[str, Any]:
    """Execute the four-bucket discriminatory benchmark across selected feature-flag configs."""
    if runs < 1:
        raise ValueError(f"runs must be >= 1, got {runs!r}")
    anchor_date = os.environ.get("DEMO_ANCHOR_DATE") or DEFAULT_DEMO_ANCHOR_DATE
    selected_configs = [CONFIG_BY_NAME[name] for name in (configs or [c.name for c in CONFIG_SPECS])]
    selected_cases = [
        c for c in CASES if (not buckets or c["bucket"] in buckets) and (not only or only.lower() in c["id"].lower())
    ]

    meter = Meter()
    if llm is None:
        llm, model_name = make_model(collector=meter.collector)
    resolved_model = model_name or "custom-llm"

    rows_by_config: dict[str, list[dict[str, Any]]] = {}

    with _env_override({"DEMO_ANCHOR_DATE": anchor_date}):
        for spec in selected_configs:
            print(f"\n=== Config: {spec.name} ({spec.label}) ===", flush=True)
            config_rows: list[dict[str, Any]] = []
            agents_by_key: dict[tuple[str, int | None], Any] = {}
            disabled_tools = {t.strip() for t in (spec.env.get("UC02_DISABLED_TOOLS") or "").split(",") if t.strip()}

            with _env_override(spec.env):
                for run_idx in range(1, runs + 1):
                    for idx, case in enumerate(selected_cases, 1):
                        ws = case["workspace"]
                        sim_size = case.get("simulate_catalog_size")
                        agent_key = (ws, sim_size)
                        if agent_key not in agents_by_key:
                            agent = agent_factory(ws, None, llm)
                            if sim_size and isinstance(agent, FaqAgent):
                                base_catalog = agent._load_document_catalog()
                                scaled = build_scaled_catalog(base_catalog, min_total=int(sim_size))
                                agent._catalog_provider = lambda _ns, _s=scaled: list(_s)
                            agents_by_key[agent_key] = agent
                        agent = agents_by_key[agent_key]

                        q = case["question"]
                        history = list(case.get("history") or [])
                        with meter.turn(f"{spec.name}:r{run_idx}:{case['id']}") as usage:
                            out = agent.answer(q, history)

                        uc08_res = run_uc08_review(
                            ws,
                            q,
                            out,
                            reviewer_llm=llm if use_uc08_llm else None,
                        )
                        scored = score_case(case, out, config_spec=spec, uc08_result=uc08_res)

                        recovery_kind = case.get("recovery_check")
                        if (
                            recovery_kind
                            and spec.agentic
                            and isinstance(agent, FaqAgent)
                            and not (recovery_kind == "unknown_column" and "query_table" in disabled_tools)
                        ):
                            rec_issues = _verify_recovery_contract(agent, str(recovery_kind))
                            if rec_issues:
                                scored["issues"].extend(rec_issues)
                                scored["passed"] = False

                        row = {
                            "id": case["id"],
                            "run": run_idx,
                            "bucket": case["bucket"],
                            "workspace": ws,
                            "config": spec.name,
                            "question": q,
                            "history": history,
                            "passed": scored["passed"],
                            "issues": scored["issues"],
                            "citations_valid": scored["citations_valid"],
                            "faithful_numbers": scored["faithful_numbers"],
                            "uc08_passed": scored["uc08_passed"],
                            "uc08_verdict": uc08_res["verdict"],
                            "uc08_findings": uc08_res["findings"],
                            "lexical_gate_case": bool(case.get("lexical_gate_case")),
                            "no_info": bool(out.get("no_info")),
                            "reason": out.get("reason"),
                            "retrieval_rounds": scored["retrieval_rounds"],
                            "list_documents_calls": scored["list_documents_calls"],
                            "read_chunks_used": scored["read_chunks_used"],
                            "table_queries_count": scored["table_queries_count"],
                            "single_call_submit_used": bool(out.get("single_call_submit_used")),
                            "latency_s": round(usage.latency_s, 4),
                            "llm_calls": usage.llm_calls,
                            "prompt_tokens": usage.prompt_tokens,
                            "completion_tokens": usage.completion_tokens,
                            "cost_usd": round(usage.cost_usd, 6),
                            "reply": str(out.get("reply") or "")[:400],
                            "citations": list(out.get("citations") or []),
                        }
                        config_rows.append(row)
                        tag = "PASS" if row["passed"] else "FAIL"
                        run_prefix = f"r{run_idx}/{runs} " if runs > 1 else ""
                        print(
                            f"  [{run_prefix}{idx}/{len(selected_cases)}] {case['id']} ({case['bucket']}) {tag} "
                            f"{row['latency_s']:.2f}s calls={row['llm_calls']} "
                            f"r={row['retrieval_rounds']} list={row['list_documents_calls']} "
                            f"read={row['read_chunks_used']} tbl={row['table_queries_count']} "
                            f"uc08={row['uc08_verdict']} issues={row['issues']}",
                            flush=True,
                        )

            rows_by_config[spec.name] = config_rows

    baseline_b1_p95: float | None = None
    if "oneshot_baseline" in rows_by_config:
        base_summary = summarize_config_run(CONFIG_BY_NAME["oneshot_baseline"], rows_by_config["oneshot_baseline"])
        baseline_b1_p95 = (base_summary["buckets"].get("bucket1_simple_qa") or {}).get("latency_s_p95")

    summaries: dict[str, dict[str, Any]] = {
        spec.name: summarize_config_run(
            spec,
            rows_by_config[spec.name],
            baseline_b1_p95_s=None if spec.name == "oneshot_baseline" else baseline_b1_p95,
        )
        for spec in selected_configs
    }

    gates = evaluate_decision_gates(
        summaries,
        rows_by_config,
        uc02_109_passed=uc02_109_passed,
        uc02_109_total=uc02_109_total,
    )
    payload: dict[str, Any] = {
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "model": resolved_model,
        "demo_anchor_date": anchor_date,
        "runs": runs,
        "case_count": len(selected_cases),
        "summaries": summaries,
        "decision_gates": gates,
        "results": rows_by_config,
    }

    if out_dir is not None:
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "benchmark.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        (out_dir / "benchmark.md").write_text(render_markdown_report(payload), encoding="utf-8")
        print(f"\nWrote benchmark report to {out_dir}", flush=True)

    return payload


def main(argv: list[str] | None = None) -> int:
    warnings.filterwarnings("ignore", message=r".*PydanticSerializationUnexpectedValue.*")
    ap = argparse.ArgumentParser(prog="python -m evals.harness.suites.uc02_agentic_ab")
    ap.add_argument(
        "--configs",
        nargs="+",
        choices=[c.name for c in CONFIG_SPECS],
        help="Subset of configs to benchmark (default: all 4 paired configs).",
    )
    ap.add_argument(
        "--buckets",
        nargs="+",
        choices=list(BUCKETS),
        help="Subset of buckets to run (default: all 4 buckets).",
    )
    ap.add_argument("--only", help="Run only cases whose ID contains this substring.")
    ap.add_argument("--runs", type=int, default=1, help="Repeated runs per case for pooled latency (default: 1).")
    ap.add_argument(
        "--uc08-llm",
        action="store_true",
        help="Enable LLM-backed UC-08 ReviewerAgent (default: deterministic UC-08 checks).",
    )
    ap.add_argument(
        "--uc02-109-passed", type=int, default=None, help="Optional 109-case UC-02 pass count for adoption gate."
    )
    ap.add_argument("--uc02-109-total", type=int, default=109, help="Total cases in UC-02 suite (default: 109).")
    ap.add_argument(
        "--out", type=Path, help="Output directory (default: evals/results/uc02-agentic-retrieval/<timestamp>)."
    )
    args = ap.parse_args(argv)

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_dir = args.out or (eval_config.RESULTS_DIR / "uc02-agentic-retrieval" / f"ab_{stamp}")
    run_benchmark(
        configs=args.configs,
        buckets=args.buckets,
        only=args.only,
        runs=args.runs,
        use_uc08_llm=args.uc08_llm,
        out_dir=out_dir,
        uc02_109_passed=args.uc02_109_passed,
        uc02_109_total=args.uc02_109_total,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
