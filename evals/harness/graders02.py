"""UC-02 graders (pure Python, tested): Recall@5, valid citations, numeric faithfulness, the 'no information yet' template."""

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


def citations_valid(citations: list[dict[str, Any]], workspace_docs: set[str], doc_text: dict[str, str] | None = None) -> bool:
    for c in citations:
        if c.get("doc_id") not in workspace_docs:
            return False
        quote = (c.get("quote") or "").strip()
        if not quote:
            return False
        if doc_text is not None and quote not in doc_text.get(c["doc_id"], ""):
            return False
    return True


def _norm(n: str) -> str:
    return n.replace(".", "").replace(",", "")


def faithful_numbers(reply: str, retrieved: list[dict[str, Any]], question: str = "") -> tuple[bool, list[str]]:
    """Every figure in the reply must appear in the retrieved passages (or in the customer's question)."""
    allowed = {_norm(n) for r in retrieved for n in NUM.findall(r.get("text", ""))} | {_norm(n) for n in NUM.findall(question)}
    bad = [n for n in NUM.findall(reply) if _norm(n) not in allowed]
    return not bad, bad


def is_no_info_answer(reply: str) -> bool:
    return bool(NO_INFO.search(reply)) and bool(OFFER_HELP.search(reply))


def accept_ok(option: dict[str, Any], reply: str) -> list[str]:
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
    return problems
