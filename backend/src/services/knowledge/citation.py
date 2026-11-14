"""Knowledge Service citation formatting and deterministic verification machinery.

Owns source block formatting, section breadcrumb display, citation footer rendering,
verbatim quote matching/repair, and numerical grounding verification for RAG consumers.
"""

from __future__ import annotations

import re
from typing import Any

from services.knowledge.schemas import (
    CitationVerificationResult,
    CitedAnswerDraft,
    DraftCitation,
    FaqDraft,
    RetrievedChunk,
)
from utils.text import NUM, nfc, norm_num, numbers, squash, words

CITE_MARK = re.compile(r"\s*\[(\d+(?:\s*,\s*\d+)*)\]")


def strip_cite_marks(text: str) -> str:
    """Remove [1], [1, 2] markers the LLM slipped into the answer."""
    return CITE_MARK.sub("", text).strip()


def match_quote(quote: str, source_text: str) -> str | None:
    """Return the verbatim source passage if the quote matches (ignoring whitespace differences)."""
    q = squash(quote).strip(" .\"'“”")
    if len(q) < 3:
        return None
    src = nfc(source_text)
    if q in src:
        return q
    if q in squash(src):
        for line in src.splitlines():
            if q in squash(line):
                return line.strip()
        return q
    return None


def candidate_lines(source_text: str) -> list[str]:
    out = []
    for raw in nfc(source_text).splitlines():
        line = raw.strip().strip("|").strip()
        if len(line) >= 6 and not set(line) <= set("-|: "):
            out.append(raw.strip())
    return out


def repair_quote(quote: str, answer: str, source_text: str) -> str | None:
    """Pick the source line sharing the most words / figures with the quote + answer."""
    want = set(words(quote)) | set(words(answer))
    want_nums = numbers(quote) | numbers(answer)
    best, best_score = None, 0.0
    for line in candidate_lines(source_text):
        toks = set(words(line))
        if not toks:
            continue
        num_hit = len(numbers(line) & want_nums)
        overlap = len(toks & want) / len(toks)
        score = overlap + num_hit
        if score > best_score:
            best, best_score = line, score
    if best is None:
        return None
    if best_score < 0.5 and not (numbers(best) & want_nums):
        return None
    return best


def unsupported_numbers(
    answer: str, supporting_texts: list[str], question: str = ""
) -> list[str]:
    """Return figures in `answer` that do not appear in `supporting_texts` or `question`."""
    allowed = numbers(question)
    for t in supporting_texts:
        allowed |= numbers(t)
    return sorted({n for n in NUM.findall(nfc(answer)) if norm_num(n) not in allowed})


def display_section(title: str, section: str) -> str:
    """Strip repeated document title prefix from a chunk section breadcrumb."""
    if title and section.startswith(title):
        section = section[len(title) :].lstrip(" >›·-")
    return "" if section == title else section


def format_sources(sources: list[tuple[int, str, str, str]]) -> str:
    """Format sanitized retrieved chunks for the LLM prompt."""
    blocks = []
    for i, title, section, text in sources:
        head = f"[{i}] {title}" + (
            f" — {section}" if section and section != title else ""
        )
        blocks.append(f"{head}\n{text}")
    return "\n\n".join(blocks)


def format_citations(citations: list[dict[str, Any]]) -> str:
    """Format deduplicated source citations appended to the customer reply."""
    lines: list[str] = []
    for c in citations:
        name = c.get("title") or c.get("doc_id")
        section = display_section(name or "", c.get("section") or "")
        where = " · ".join(x for x in (name, section) if x)
        if where and where not in lines:
            lines.append(where)
    return (
        ("\n\nNguồn:\n" + "\n".join(f"[{i}] {w}" for i, w in enumerate(lines, 1)))
        if lines
        else ""
    )


def check_citations(
    draft: CitedAnswerDraft,
    answer: str,
    by_num: dict[int, tuple[RetrievedChunk, str]],
) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    """Validate draft citations against retrieved chunks and return (citations, cited_texts, errors)."""
    cites: list[dict[str, Any]] = []
    texts: list[str] = []
    errors: list[str] = []
    seen: set[tuple[str, str]] = set()
    for c in draft.citations:
        if c.source not in by_num:
            errors.append(f"nguồn [{c.source}] không tồn tại")
            continue
        hit, clean = by_num[c.source]
        meta = hit.chunk_metadata
        quote = match_quote(c.quote, clean) or repair_quote(c.quote, answer, clean)
        if quote is None:
            errors.append(f"trích dẫn nguồn [{c.source}] không phải nguyên văn")
            continue
        key = (meta.doc_id, quote)
        if key in seen:
            continue
        seen.add(key)
        texts.append(clean)
        cites.append(
            {
                "doc_id": meta.doc_id,
                "title": meta.title,
                "section": meta.location,
                "chunk_index": meta.chunk_index,
                "quote": quote,
            }
        )
    if not cites and not errors:
        errors.append("không có trích dẫn nào")
    return cites, texts, errors


def verify_draft(
    draft: CitedAnswerDraft,
    by_num: dict[int, tuple[RetrievedChunk, str]],
    question: str = "",
) -> CitationVerificationResult:
    """Verify a structured answer draft against retrieved chunks and numerical grounding rules."""
    answer = strip_cite_marks(draft.answer)
    cites, cited_texts, errors = check_citations(draft, answer, by_num)
    bad_numbers = unsupported_numbers(answer, cited_texts, question)
    if bad_numbers:
        errors.append(
            f"con số không có trong nguồn được trích: {', '.join(bad_numbers)}"
        )
    return CitationVerificationResult(
        is_valid=bool(cites and not bad_numbers),
        answer=answer,
        citations=cites,
        cited_texts=cited_texts,
        errors=errors,
    )


class CitationVerifier:
    """Knowledge Service interface for source formatting and citation verification."""

    @staticmethod
    def display_section(title: str, section: str) -> str:
        return display_section(title, section)

    @staticmethod
    def format_sources(sources: list[tuple[int, str, str, str]]) -> str:
        return format_sources(sources)

    @staticmethod
    def format_citations(citations: list[dict[str, Any]]) -> str:
        return format_citations(citations)

    @staticmethod
    def strip_cite_marks(text: str) -> str:
        return strip_cite_marks(text)

    @staticmethod
    def check_citations(
        draft: CitedAnswerDraft,
        answer: str,
        by_num: dict[int, tuple[RetrievedChunk, str]],
    ) -> tuple[list[dict[str, Any]], list[str], list[str]]:
        return check_citations(draft, answer, by_num)

    @staticmethod
    def verify_draft(
        draft: CitedAnswerDraft,
        by_num: dict[int, tuple[RetrievedChunk, str]],
        question: str = "",
    ) -> CitationVerificationResult:
        return verify_draft(draft, by_num, question=question)


CitationValidator = CitationVerifier

__all__ = [
    "CITE_MARK",
    "CitationValidator",
    "CitationVerificationResult",
    "CitationVerifier",
    "CitedAnswerDraft",
    "DraftCitation",
    "FaqDraft",
    "candidate_lines",
    "check_citations",
    "display_section",
    "format_citations",
    "format_sources",
    "match_quote",
    "repair_quote",
    "strip_cite_marks",
    "unsupported_numbers",
    "verify_draft",
]
