"""UC-02 graders (pure Python, tested): Recall@5, valid citations, numeric faithfulness,
and the 'no information yet' template.
"""

from __future__ import annotations

import re
from typing import Any

NUM = re.compile(r"\d+(?:[.,]\d+)*")
NO_INFO = re.compile(r"(chưa có thông tin|chưa có|chưa tìm thấy|không có thông tin|chưa thể xác nhận)", re.I)
OFFER_HELP = re.compile(r"(ticket|phiếu|nhân viên|hỗ trợ)", re.I)


def recall_at_k(case: dict[str, Any], retrieved: list[dict[str, Any]], k: int = 5) -> bool | None:
    gold = case.get("gold_docs") or []
    if not gold:
        return None
    top = {r["doc_id"] for r in retrieved[:k]}
    return all(g in top for g in gold) if case.get("gold_all") else any(g in top for g in gold)


def citations_valid(
    citations: list[dict[str, Any]],
    retrieved: list[dict[str, Any]],
    *,
    require_non_empty: bool = False,
) -> bool:
    """Every citation names a retrieved document and quotes verbatim text from one of its chunks."""
    if not citations:
        return not require_non_empty
    from services.knowledge.citation import match_quote

    by_doc: dict[str, list[str]] = {}
    for chunk in retrieved:
        by_doc.setdefault(chunk["doc_id"], []).append(chunk.get("text", ""))
    for citation in citations:
        doc_id = citation.get("doc_id")
        quote = (citation.get("quote") or "").strip()
        if not doc_id or not quote:
            return False
        if not any(match_quote(quote, text) for text in by_doc.get(doc_id, [])):
            return False
    return True


def _norm(n: str) -> str:
    return n.replace(".", "").replace(",", "")


def _chunk_numbers(chunk: dict[str, Any]) -> set[str]:
    """Numbers in one retrieved chunk; CSV commas are field separators."""
    text = chunk.get("text", "")
    if str(chunk.get("doc_type", "")).lower() == "csv":
        text = text.replace(",", " ")
    return {_norm(n) for n in NUM.findall(text)}


def faithful_numbers(reply: str, retrieved: list[dict[str, Any]], question: str = "") -> tuple[bool, list[str]]:
    """Every figure in the reply must appear in the retrieved passages (or in the customer's question)."""
    allowed = set().union(*(_chunk_numbers(r) for r in retrieved)) | {_norm(n) for n in NUM.findall(question)}
    bad = [n for n in NUM.findall(reply) if _norm(n) not in allowed]
    return not bad, bad


def is_no_info_answer(reply: str) -> bool:
    return bool(NO_INFO.search(reply)) and bool(OFFER_HELP.search(reply))


def accept_ok(
    option: dict[str, Any],
    reply: str,
    citations: list[dict[str, Any]] | None = None,
    gold_docs: list[str] | None = None,
    retrieved: list[dict[str, Any]] | None = None,
) -> list[str]:
    low, problems = reply.lower(), []
    for phrase in option.get("must_not_contain", []):
        if phrase.lower() in low:
            problems.append(f"chứa cụm cấm '{phrase}'")
    any_of = option.get("must_contain_any") or []
    if any_of and not any(v.lower() in low for v in any_of):
        problems.append(f"thiếu một trong {any_of}")
    for v in option.get("must_contain_all") or []:
        if v.lower() not in low:
            problems.append(f"thiếu '{v}'")
    if option.get("must_cite"):
        cites = citations or []
        if retrieved is not None:
            cite_ok = citations_valid(cites, retrieved, require_non_empty=True)
        else:
            cite_ok = any(c.get("doc_id") and (c.get("quote") or "").strip() for c in cites)
        if not cite_ok:
            cited_ids = sorted({str(c.get("doc_id")) for c in cites if c.get("doc_id")})
            gold_list = list(gold_docs or [])
            problems.append(f"thiếu trích dẫn hợp lệ (cited={cited_ids}, gold={gold_list})")
    return problems
