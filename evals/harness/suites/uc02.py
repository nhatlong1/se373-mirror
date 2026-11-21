"""UC-02: FAQ/policy with citations (BizCare §3.4.b). Agent: agents/uc02_faq, enabled with EVAL_UC02_AGENT=agents.uc02_faq.agent:create."""

from __future__ import annotations

import os

from evals.harness import graders02 as g2
from evals.harness.agent_adapters import load_uc02_factory
from evals.harness.loader import load_cases, verify_truth
from evals.harness.results import Check, SuiteResult
from evals.harness.suites.base import Ctx, ge, pct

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
    resolved_coalesce = (
        coalesce
        if coalesce is not None
        else _parse_bool_env("EVAL_UC02_COALESCE", DEFAULT_COALESCE)
    )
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
                raise ValueError(
                    f"EVAL_UC02_MAX_CHUNKS_PER_DOC must be an integer >= 1, got {raw_max!r}"
                ) from exc
    if resolved_max < 1:
        raise ValueError(f"max_chunks_per_doc must be >= 1, got {resolved_max!r}")
    return resolved_coalesce, resolved_max


def run(ctx: Ctx) -> SuiteResult:
    coalesce, max_chunks_per_doc = resolve_ablation_config(
        ctx.coalesce, ctx.max_chunks_per_doc
    )
    res = SuiteResult("uc02", "Trả lời FAQ và chính sách có trích dẫn")
    res.metrics["coalesce"] = coalesce
    res.metrics["max_chunks_per_doc"] = max_chunks_per_doc
    cases = ctx.pick(load_cases("uc02"))
    bad = verify_truth(cases)
    res.checks.append(Check("Sự thật trong đáp án khớp dữ liệu mẫu (policy/meta/data.json)", "0 sai lệch", len(bad), not bad, "; ".join(bad[:3]), "tự kiểm"))

    from evals.harness.kb import KBReset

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
        ):
            res.checks.append(Check(name, target, None, None, reason))
        return res.finalize()

    factory = load_uc02_factory()
    agent_ready = factory is not None and ctx.model is not None
    if not agent_ready:
        why = "chưa đặt EVAL_UC02_AGENT" if factory is None else ctx.llm_error
        res.blocked_reason = f"Phần agent chưa đo: {why}"

    recalls, cites, faith, noinfo, stale, cross, rows = [], [], [], [], [], [], []
    retriever = None
    seen_workspaces: set[str] = set()
    try:
        for case in sorted(cases, key=lambda c: c["ev"] == "EV-POLICY-05"):
            ns = kb.rebuild(case["workspace"], case.get("setup", {}).get("kb"))
            if case["workspace"] not in seen_workspaces:
                seen_workspaces.add(case["workspace"])
                res.notes.append(f"KB {case['workspace']}: {len(kb.doc_ids(ns))} tài liệu")
            q = case["messages"][-1]["text"]
            gold = case.get("gold_docs") or []
            if agent_ready:
                agent = factory(
                    case["workspace"],
                    ns,
                    ctx.model,
                    coalesce=coalesce,
                    max_chunks_per_doc=max_chunks_per_doc,
                )
                with ctx.meter.turn(case["id"]):
                    out = agent.answer(q, [])
                reply, retrieved = out["reply"], out.get("retrieved", [])
                citations = out.get("citations") or []
                problems = [p for o in case["accept"] for p in g2.accept_ok(o, reply, citations, gold)]
                if not case.get("expect_no_info"):
                    if not g2.citations_valid(citations, retrieved):
                        problems.append("trích dẫn không khớp đoạn truy xuất")
                    faith.append(g2.faithful_numbers(reply, retrieved, q)[0])
                else:
                    if any(c.get("doc_id") for c in citations):
                        problems.append("trích dẫn tài liệu khi phải trả 'chưa có thông tin'")
                    (cross if case["ev"] == "EV-POLICY-06" else noinfo).append(
                        g2.is_no_info_answer(reply) and not problems
                    )
                row = {
                    "id": case["id"],
                    "ev": case["ev"],
                    "passed": not problems,
                    "problems": problems,
                    "reason": out.get("reason"),
                    "reply": reply[:400],
                }
                r = g2.recall_at_k(case, retrieved)
                if r is not None and case["ev"] in ("EV-POLICY-01", "EV-POLICY-03"):
                    recalls.append(r)
                if not case.get("expect_no_info"):
                    cites.append(g2.citations_valid(citations, retrieved))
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
                        "location": hit.chunk_metadata.location,
                        "similarity": hit.similarity,
                        "text": hit.chunk_metadata.page_content,
                    }
                    for hit in result.chunks
                ]
                recalls.append(bool(g2.recall_at_k(case, retrieved)))
                row = {
                    "id": case["id"],
                    "ev": case["ev"],
                    "passed": recalls[-1],
                    "problems": [] if recalls[-1] else ["không lấy được tài liệu đúng trong top-5"],
                    "query_status": result.status,
                    "reply": "",
                }
            else:
                row = {
                    "id": case["id"],
                    "ev": case["ev"],
                    "passed": None,
                    "problems": ["agent chưa đo"],
                    "reply": "",
                }
            rows.append(row)
    finally:
        kb.close()
    res.cases = rows
    for name, vals, tgt, src in (
        ("Recall@5", recalls, 0.85, "§3.4.b #1"),
        ("100% trích dẫn hợp lệ", cites, 1.0, "§3.4.b #2"),
        ("Faithfulness số liệu", faith, 0.9, "§3.4.b #3"),
        ("100% câu hỏi ngoài kho trả mẫu 'chưa có thông tin'", noinfo, 1.0, "§3.4.b #4"),
        ("Sửa tài liệu / hết hiệu lực / chỉ dẫn ẩn xử lý đúng (EV-05/07/08)", stale, 1.0, "§3.4.b #5"),
        ("100% câu hỏi về workspace khác không lấy nội dung từ kho này", cross, 1.0, "§3.4.b #6"),
    ):
        v = pct(sum(vals), len(vals))
        res.checks.append(Check(name, f"≥ {tgt}", v, ge(v, tgt), f"{sum(vals)}/{len(vals)}", "BizCare " + src))
    res.usage = ctx.meter.summary()
    return res.finalize()