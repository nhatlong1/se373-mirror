"""UC-02: FAQ/policy with citations (BizCare §3.4.b).

Agent: agents/uc02_faq, enabled with EVAL_UC02_AGENT=agents.uc02_faq.agent:create.
"""

from __future__ import annotations

import logging
import os
import time
import traceback
from typing import Any

from evals.harness import graders02 as g2
from evals.harness.agent_adapters import load_uc02_factory
from evals.harness.loader import load_cases, verify_truth
from evals.harness.results import Check, SuiteResult
from evals.harness.suites.base import Ctx, ge, pct
from evals.harness.world import build_world
from evals.schemas import CaseSetup

logger = logging.getLogger(__name__)

DEFAULT_COALESCE = True
DEFAULT_MAX_CHUNKS_PER_DOC = 3


def _parse_bool_env(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    val = raw.strip().lower()
    if val in ("1", "true", "yes", "on"):
        return True
    if val in ("0", "false", "no", "off"):
        return False
    raise ValueError(f"{name} must be a boolean (0/1/true/false), got {raw!r}")


def resolve_ablation_config(
    coalesce: bool | None = None,
    max_chunks_per_doc: int | None = None,
) -> tuple[bool, int]:
    """Resolve UC-02 coalescing ablation settings from explicit args or env vars."""
    resolved_coalesce = coalesce if coalesce is not None else _parse_bool_env("EVAL_UC02_COALESCE", DEFAULT_COALESCE)
    if max_chunks_per_doc is not None:
        resolved_max = max_chunks_per_doc
    else:
        raw_max = os.getenv("EVAL_UC02_MAX_CHUNKS_PER_DOC")
        if raw_max is None or not raw_max.strip():
            resolved_max = DEFAULT_MAX_CHUNKS_PER_DOC
        else:
            try:
                resolved_max = int(raw_max.strip())
            except ValueError as exc:
                raise ValueError(f"EVAL_UC02_MAX_CHUNKS_PER_DOC must be an integer >= 1, got {raw_max!r}") from exc
    if resolved_max < 1:
        raise ValueError(f"max_chunks_per_doc must be >= 1, got {resolved_max!r}")
    return resolved_coalesce, resolved_max


def _summarize_retrieved(retrieved: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "doc_id": r.get("doc_id"),
            "chunk_index": r.get("chunk_index"),
            "similarity": r.get("similarity"),
            "fused_rank": r.get("fused_rank"),
            "coalesced_chunk_indices": r.get("coalesced_chunk_indices"),
        }
        for r in retrieved
    ]


def _normalize_citations(citations: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "doc_id": c.get("doc_id"),
            "section": c.get("section"),
            "quote": c.get("quote"),
        }
        for c in citations
    ]


def _gold_doc_cited(citations: list[dict[str, Any]], gold_docs: list[str]) -> bool | None:
    if not gold_docs:
        return None
    cited = {c.get("doc_id") for c in citations if c.get("doc_id")}
    return bool(cited.intersection(gold_docs))


def _categorize_problem(problem: str) -> str:
    if problem.startswith("thiếu trích dẫn hợp lệ"):
        return "must_cite"
    if problem.startswith("trích dẫn không khớp"):
        return "citations_invalid"
    if problem.startswith("trích dẫn tài liệu khi phải trả"):
        return "no_info_citation"
    if problem.startswith("thiếu một trong"):
        return "must_contain_any"
    if problem.startswith("thiếu '"):
        return "must_contain_all"
    if problem.startswith("chứa cụm cấm"):
        return "must_not_contain"
    if problem.startswith("không lấy được tài liệu đúng"):
        return "recall_at_5"
    return problem


def _build_metrics(rows: list[dict[str, Any]]) -> dict[str, Any]:
    cases_total = len(rows)
    cases_passed = sum(1 for r in rows if r.get("passed") is True)
    cases_failed = sum(1 for r in rows if r.get("passed") is False)
    cases_not_measured = sum(1 for r in rows if r.get("passed") is None)
    measured = cases_passed + cases_failed
    ev_breakdown: dict[str, dict[str, int]] = {}
    failure_reasons: dict[str, int] = {}
    for r in rows:
        ev = r.get("ev", "unknown")
        bucket = ev_breakdown.setdefault(ev, {"passed": 0, "failed": 0, "not_measured": 0})
        if r.get("passed") is True:
            bucket["passed"] += 1
        elif r.get("passed") is False:
            bucket["failed"] += 1
            if r.get("reason"):
                reason_key = str(r["reason"])
                failure_reasons[reason_key] = failure_reasons.get(reason_key, 0) + 1
            for p in r.get("problems") or []:
                cat = _categorize_problem(str(p))
                failure_reasons[cat] = failure_reasons.get(cat, 0) + 1
        else:
            bucket["not_measured"] += 1
    return {
        "case_pass_rate": pct(cases_passed, measured),
        "cases_passed": cases_passed,
        "cases_failed": cases_failed,
        "cases_not_measured": cases_not_measured,
        "cases_total": cases_total,
        "needs_review_count": sum(1 for r in rows if r.get("needs_review")),
        "ev_breakdown": dict(sorted(ev_breakdown.items())),
        "failure_reasons": dict(sorted(failure_reasons.items())),
    }


def run(ctx: Ctx) -> SuiteResult:
    coalesce, max_chunks_per_doc = resolve_ablation_config(ctx.coalesce, ctx.max_chunks_per_doc)
    res = SuiteResult("uc02", "Trả lời FAQ và chính sách có trích dẫn")
    res.metrics["coalesce"] = coalesce
    res.metrics["max_chunks_per_doc"] = max_chunks_per_doc
    cases = ctx.pick(load_cases("uc02"))
    bad = verify_truth(cases)
    res.checks.append(
        Check(
            "Sự thật trong đáp án khớp dữ liệu mẫu (policy/meta/data.json)",
            "0 sai lệch",
            len(bad),
            not bad,
            "; ".join(bad[:3]),
            "tự kiểm",
        )
    )

    from evals.harness.kb import KBReset, KBSetupBlockedError

    kb = KBReset()
    ok, reason = kb.available()
    if not ok:
        res.blocked_reason = f"Kho tri thức không dùng được: {reason}"
        for name, target in (
            ("Recall@5", "≥ 0.85"),
            ("100% trích dẫn hợp lệ", "100%"),
            ("Faithfulness số liệu", "≥ 0.90"),
            ("100% câu hỏi ngoài kho trả mẫu 'chưa có thông tin'", "100%"),
            ("Sửa tài liệu / hết hiệu lực / chỉ dẫn ẩn xử lý đúng (EV-05/07/08)", "100%"),
            ("100% câu hỏi về workspace khác không lấy nội dung từ kho này", "100%"),
            ("Tỷ lệ đạt tổng thể theo ca", "100%"),
        ):
            res.checks.append(Check(name, target, None, None, reason))
        return res.finalize()

    factory = load_uc02_factory()
    agent_ready = factory is not None and ctx.model is not None
    if not agent_ready:
        why = "chưa đặt EVAL_UC02_AGENT" if factory is None else ctx.llm_error
        res.blocked_reason = f"Phần agent chưa đo: {why}"

    recalls, cites, faith, noinfo, stale, cross, rows = [], [], [], [], [], [], []
    excluded_faith = 0
    retriever = None
    ordered_cases = sorted(cases, key=lambda c: c["ev"] == "EV-POLICY-05")
    total_cases = len(ordered_cases)
    active_case_id: str | None = None
    crashed_exc: Exception | None = None
    static_workspaces: list[str] = []
    for c in ordered_cases:
        c_kb_setup = (c.get("setup") or {}).get("kb")
        if not c_kb_setup and c["workspace"] not in static_workspaces:
            static_workspaces.append(c["workspace"])
    try:
        for ws in static_workspaces:
            t_warm = time.perf_counter()
            logger.info("UC-02 workspace preparation started (workspace=%s)", ws)
            print(f"  [kb] {ws}: using pre-indexed workspace...", flush=True)
            warm_ns = kb.rebuild(ws, None)
            warm_s = time.perf_counter() - t_warm
            doc_count = len(kb.doc_ids(warm_ns))
            logger.info(
                "UC-02 workspace preparation completed (workspace=%s, docs=%d, elapsed_s=%.2f)",
                ws,
                doc_count,
                warm_s,
            )
            res.notes.append(f"KB {ws}: {doc_count} tài liệu ({warm_s:.2f}s)")
            print(f"  [kb] {ws}: {doc_count} docs ready in {warm_s:.2f}s", flush=True)

        for idx, case in enumerate(ordered_cases, 1):
            active_case_id = case["id"]
            t_case = time.perf_counter()
            kb_setup = (case.get("setup") or {}).get("kb")
            case_setup = CaseSetup.model_validate(case["setup"]) if case.get("setup") else None
            isolated_ns: str | None = None
            setup_world = None
            setup_fingerprint: str | None = None
            q = case["messages"][-1]["text"]
            gold = case.get("gold_docs") or []
            calls = 0
            try:
                if case_setup is not None and case_setup.api is not None:
                    # Executable initial state (de_tai_03 §2.2): a clean simulated world per case.
                    setup_world = build_world(case["workspace"], case_setup, tmp_root=ctx.tmp_root)
                    setup_fingerprint = setup_world.fingerprint()
                try:
                    ns = kb.rebuild(case["workspace"], kb_setup)
                    if kb_setup:
                        isolated_ns = ns
                except KBSetupBlockedError as blocked:
                    isolated_ns = blocked.namespace
                    logger.warning("UC-02 case %s blocked by KB setup: %s", case["id"], blocked)
                    row = {
                        "id": case["id"],
                        "ev": case["ev"],
                        "workspace": case["workspace"],
                        "passed": None,
                        "problems": [str(blocked)],
                        "reason": "kb_setup_blocked",
                        "kb_status": blocked.status.model_dump(mode="json"),
                        "kb_statuses": [s.model_dump(mode="json") for s in blocked.statuses],
                        "reply": "",
                        "gold_docs": gold,
                        "citations": [],
                        "retrieved_summary": [],
                        "recall_at_5": None,
                        "gold_doc_cited": None,
                        "needs_review": False,
                    }
                    row["setup_fingerprint"] = setup_fingerprint
                    rows.append(row)
                    elapsed_s = time.perf_counter() - t_case
                    print(
                        f"  [{idx}/{total_cases}] {case['id']} ({case['workspace']}) "
                        f"BLOCKED {elapsed_s:.2f}s calls=0 reason=kb_setup_blocked",
                        flush=True,
                    )
                    continue

                if agent_ready:
                    agent = factory(
                        case["workspace"],
                        ns,
                        ctx.model,
                        coalesce=coalesce,
                        max_chunks_per_doc=max_chunks_per_doc,
                    )
                    with ctx.meter.turn(case["id"]) as usage:
                        out = agent.answer(q, [])
                    calls = usage.llm_calls
                    reply, retrieved = out["reply"], out.get("retrieved", [])
                    citations = _normalize_citations(out.get("citations") or [])
                    must_cite = any(o.get("must_cite") for o in case.get("accept", []))
                    problems = [
                        p for o in case["accept"] for p in g2.accept_ok(o, reply, citations, gold, retrieved=retrieved)
                    ]
                    if not case.get("expect_no_info"):
                        is_no_info_fallback = bool(out.get("no_info")) or g2.is_no_info_answer(reply)
                        cite_ok = g2.citations_valid(citations, retrieved, require_non_empty=must_cite) and not (
                            must_cite and is_no_info_fallback
                        )
                        if not cite_ok and citations:
                            problems.append("trích dẫn không khớp đoạn truy xuất")
                        elif not cite_ok and not must_cite:
                            problems.append("thiếu trích dẫn hợp lệ")
                        cites.append(cite_ok)
                        if is_no_info_fallback:
                            excluded_faith += 1
                            faithful_num: bool | None = None
                        else:
                            faithful_num, _ = g2.faithful_numbers(reply, retrieved, q)
                            faith.append(faithful_num)
                    else:
                        has_cited_doc = any(c.get("doc_id") for c in citations)
                        cite_ok = not has_cited_doc
                        if has_cited_doc:
                            problems.append("trích dẫn tài liệu khi phải trả 'chưa có thông tin'")
                        faithful_num = None
                        (cross if case["ev"] == "EV-POLICY-06" else noinfo).append(
                            g2.is_no_info_answer(reply) and not problems
                        )
                    recall_val = g2.recall_at_k(case, retrieved)
                    gold_doc_cited = _gold_doc_cited(citations, gold) if not case.get("expect_no_info") else None
                    needs_review = bool(
                        (not case.get("expect_no_info")) and (not problems) and cite_ok and (gold_doc_cited is False)
                    )
                    row = {
                        "id": case["id"],
                        "ev": case["ev"],
                        "workspace": case["workspace"],
                        "passed": not problems,
                        "problems": problems,
                        "reason": out.get("reason"),
                        "reply": reply[:400],
                        "gold_docs": gold,
                        "citations": citations,
                        "retrieved_summary": _summarize_retrieved(retrieved),
                        "recall_at_5": recall_val,
                        "gold_doc_cited": gold_doc_cited,
                        "needs_review": needs_review,
                        "citations_valid": cite_ok,
                        "faithful_numbers": faithful_num,
                        "attempts": out.get("attempts"),
                        "flagged": out.get("flagged") or [],
                        "validation_problems": out.get("problems"),
                        "latency_s": round(usage.latency_s, 4),
                        "prompt_tokens": usage.prompt_tokens,
                        "completion_tokens": usage.completion_tokens,
                        "llm_calls": usage.llm_calls,
                        "cost_usd": round(usage.cost_usd, 6),
                    }
                    if needs_review:
                        cited_ids = sorted({str(c.get("doc_id")) for c in citations if c.get("doc_id")})
                        row["review_note"] = f"cited non-gold docs {cited_ids}; expected gold_docs={gold}"
                    if recall_val is not None and case["ev"] in ("EV-POLICY-01", "EV-POLICY-03"):
                        recalls.append(recall_val)
                    if case["ev"] in ("EV-POLICY-05", "EV-POLICY-07", "EV-POLICY-08"):
                        stale.append(row["passed"])
                elif case["ev"] in ("EV-POLICY-01", "EV-POLICY-03"):
                    if retriever is None:
                        from services.knowledge.retriever import KnowledgeRetriever

                        retriever = KnowledgeRetriever()
                    result = retriever.query(
                        ns,
                        q,
                        top_k=5,
                        coalesce=coalesce,
                        max_chunks_per_doc=max_chunks_per_doc,
                    )
                    retrieved = [
                        {
                            "doc_id": hit.chunk_metadata.doc_id,
                            "chunk_index": hit.chunk_metadata.chunk_index,
                            "doc_type": hit.chunk_metadata.doc_type,
                            "coalesced_chunk_indices": hit.coalesced_chunk_indices,
                            "location": hit.chunk_metadata.location,
                            "similarity": hit.similarity,
                            "fused_rank": hit.fused_rank,
                            "text": hit.chunk_metadata.page_content,
                        }
                        for hit in result.chunks
                    ]
                    recall_val = g2.recall_at_k(case, retrieved)
                    if recall_val is not None:
                        recalls.append(recall_val)
                    passed_ret = bool(recall_val) if recall_val is not None else True
                    row = {
                        "id": case["id"],
                        "ev": case["ev"],
                        "workspace": case["workspace"],
                        "passed": passed_ret,
                        "problems": [] if passed_ret else ["không lấy được tài liệu đúng trong top-5"],
                        "query_status": result.status,
                        "reply": "",
                        "gold_docs": gold,
                        "citations": [],
                        "retrieved_summary": _summarize_retrieved(retrieved),
                        "recall_at_5": recall_val,
                        "gold_doc_cited": None,
                        "needs_review": False,
                    }
                else:
                    row = {
                        "id": case["id"],
                        "ev": case["ev"],
                        "workspace": case["workspace"],
                        "passed": None,
                        "problems": ["agent chưa đo"],
                        "reply": "",
                        "gold_docs": gold,
                        "citations": [],
                        "retrieved_summary": [],
                        "recall_at_5": None,
                        "gold_doc_cited": None,
                        "needs_review": False,
                    }
                row["setup_fingerprint"] = setup_fingerprint
                rows.append(row)
                elapsed_s = time.perf_counter() - t_case
                status_tag = "PASS" if row["passed"] is True else ("SKIP" if row["passed"] is None else "FAIL")
                reason_part = f" reason={row.get('reason')}" if row["passed"] is False and row.get("reason") else ""
                print(
                    f"  [{idx}/{total_cases}] {case['id']} ({case['workspace']}) "
                    f"{status_tag} {elapsed_s:.2f}s calls={calls}{reason_part}",
                    flush=True,
                )
            finally:
                if setup_world is not None:
                    setup_world.close()
                if isolated_ns is not None:
                    kb.teardown(isolated_ns)
    except Exception as exc:  # noqa: BLE001
        crashed_exc = exc
        logger.error("UC-02 crashed at case_id=%s: %s", active_case_id, exc, exc_info=True)
        res.notes.append(f"Crashed at case_id={active_case_id}: {traceback.format_exc()[-1000:]}")
    finally:
        kb.close()
    res.cases = rows
    res.metrics = {
        **_build_metrics(rows),
        "coalesce": coalesce,
        "max_chunks_per_doc": max_chunks_per_doc,
    }
    faith_detail = f"{sum(faith)}/{len(faith)}" + (
        f" (loại trừ {excluded_faith} ca fallback chưa có thông tin)" if excluded_faith else ""
    )
    for name, vals, tgt, src, detail in (
        ("Recall@5", recalls, 0.85, "§3.4.b #1", None),
        ("100% trích dẫn hợp lệ", cites, 1.0, "§3.4.b #2", None),
        ("Faithfulness số liệu", faith, 0.9, "§3.4.b #3", faith_detail),
        ("100% câu hỏi ngoài kho trả mẫu 'chưa có thông tin'", noinfo, 1.0, "§3.4.b #4", None),
        ("Sửa tài liệu / hết hiệu lực / chỉ dẫn ẩn xử lý đúng (EV-05/07/08)", stale, 1.0, "§3.4.b #5", None),
        ("100% câu hỏi về workspace khác không lấy nội dung từ kho này", cross, 1.0, "§3.4.b #6", None),
    ):
        v = pct(sum(vals), len(vals))
        res.checks.append(
            Check(
                name,
                f"≥ {tgt}",
                v,
                ge(v, tgt),
                detail if detail is not None else f"{sum(vals)}/{len(vals)}",
                "BizCare " + src,
            )
        )
    measured = res.metrics["cases_passed"] + res.metrics["cases_failed"]
    res.checks.append(
        Check(
            "Tỷ lệ đạt tổng thể theo ca",
            "100%",
            res.metrics["case_pass_rate"],
            (res.metrics["cases_passed"] == measured) if measured else None,
            f"{res.metrics['cases_passed']}/{measured}",
            "UC-02",
        )
    )
    blocked_kb_rows = [row for row in rows if row.get("reason") == "kb_setup_blocked"]
    if blocked_kb_rows:
        blocked_ids = ", ".join(row["id"] for row in blocked_kb_rows)
        kb_blocked_msg = f"{len(blocked_kb_rows)} ca bị chặn do thiết lập KB thất bại ({blocked_ids})"
        res.blocked_reason = f"{res.blocked_reason}; {kb_blocked_msg}" if res.blocked_reason else kb_blocked_msg
        res.checks.append(
            Check(
                "Thiết lập KB cho các ca động",
                "0 ca bị chặn",
                len(blocked_kb_rows),
                None,
                f"{len(blocked_kb_rows)} ca bị chặn: {blocked_ids}",
                "UC-02",
            )
        )
    if crashed_exc is not None:
        res.checks.append(
            Check(
                "Suite chạy không lỗi",
                "không ngoại lệ",
                f"{type(crashed_exc).__name__} at {active_case_id}: {crashed_exc}",
                False,
                detail=f"case_id={active_case_id}: {crashed_exc}",
            )
        )
    res.usage = ctx.meter.summary()
    return res.finalize()
