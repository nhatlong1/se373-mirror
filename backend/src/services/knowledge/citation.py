"""Knowledge Service citation formatting and deterministic verification machinery.

Owns source block formatting, section breadcrumb display, citation footer rendering,
verbatim quote matching/repair, and numerical grounding verification for RAG consumers.
"""

from __future__ import annotations

import logging
import re
from datetime import date
from typing import Any

from services.knowledge.schemas import (
    CitationVerificationResult,
    CitedAnswerDraft,
    DocType,
    DraftCitation,
    FaqDraft,
    RetrievedChunk,
)
from utils.text import NUM, nfc, norm_num, numbers, squash, words

logger = logging.getLogger(__name__)

CITE_MARK = re.compile(r"\s*\[(\d+(?:\s*,\s*\d+)*)\]")
_DATE = re.compile(
    r"(?<![\d/.-])(?:"
    r"(?P<iy>\d{4})-(?P<im>\d\d)-(?P<id>\d\d)"
    r"|(?P<d>\d{1,2})/(?P<m>\d{1,2})(?:/(?P<y>\d{4}|\d\d))?"
    r"|(?P<d2>\d{1,2})(?P<s>[.-])(?P<m2>\d{1,2})(?P=s)(?P<y2>\d{4})"
    r"|(?:ngày\s+(?P<wd>\d{1,2})\s+|(?<!\d\s))tháng\s+(?P<wm>\d{1,2})(?:(?:\s+năm\s+|/)(?P<wy>\d{4}))?"
    r"|năm\s+(?P<yo>\d{4})"
    r")(?![\d/-]|\.\d)",
    re.IGNORECASE,
)


def strip_today(text: str, today: date) -> str:
    """Replace date expressions in `text` that match `today` with a space."""

    def repl(m: re.Match[str]) -> str:
        g = m.groupdict()
        day = g["id"] or g["d"] or g["d2"] or g["wd"]
        month = g["im"] or g["m"] or g["m2"] or g["wm"]
        year = g["iy"] or g["y"] or g["y2"] or g["wy"] or g["yo"]
        same = (
            (not day or int(day) == today.day)
            and (not month or int(month) == today.month)
            and (not year or int(year) in (today.year, today.year % 100))
        )
        return " " if same else m[0]

    return _DATE.sub(repl, text)


def strip_cite_marks(text: str) -> str:
    """Remove [1], [1, 2] markers the LLM slipped into the answer.

    Args:
        text: Answer text possibly containing inline citation markers.

    Returns:
        Answer text with citation markers removed and outer whitespace stripped.
    """
    return CITE_MARK.sub("", text).strip()


def match_quote(quote: str, source_text: str) -> str | None:
    """Return the verbatim source passage if the quote matches (ignoring whitespace differences).

    Args:
        quote: Quote emitted by the model.
        source_text: Retrieved chunk text the quote must come from.

    Returns:
        Verbatim source passage, or None when no match is found.
    """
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
    """Collect non-separator source lines long enough to serve as a quote.

    Args:
        source_text: Retrieved chunk text to scan.

    Returns:
        Stripped candidate lines, excluding table rules and short fragments.
    """
    out = []
    for raw in nfc(source_text).splitlines():
        line = raw.strip().strip("|").strip()
        if len(line) >= 6 and not set(line) <= set("-|: "):
            out.append(raw.strip())
    return out


def repair_quote(quote: str, answer: str, source_text: str) -> str | None:
    """Pick the source line sharing the most words / figures with the quote + answer.

    Args:
        quote: Quote emitted by the model.
        answer: Full answer text providing additional grounding signal.
        source_text: Retrieved chunk text to search.

    Returns:
        Best matching source line, or None when the overlap is too weak.
    """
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
    answer: str,
    supporting_texts: list[str],
    question: str = "",
    current_date: str | None = None,
) -> list[str]:
    """Return figures in `answer` that do not appear in `supporting_texts`, `question`, or `current_date`.

    Args:
        answer: Answer text whose figures must be grounded.
        supporting_texts: Retrieved chunk texts accepted as evidence.
        question: Original customer question, whose figures are also allowed.
        current_date: ISO date injected into the prompt; exact date strings matching it are allowed.

    Returns:
        Sorted figures present in the answer but absent from the allowed text.
    """
    allowed = numbers(question)
    for t in supporting_texts:
        allowed |= numbers(t)
    checked = nfc(answer)
    if current_date:
        try:
            checked = strip_today(checked, date.fromisoformat(current_date.strip()))
        except ValueError:  # logging-guardrail: ignore[silent-except]: non-ISO current_date skips today-date stripping
            pass
    return sorted({n for n in NUM.findall(checked) if norm_num(n) not in allowed})


def display_section(title: str, section: str) -> str:
    """Strip repeated document title prefix from a chunk section breadcrumb.

    Args:
        title: Document title expected at the head of the breadcrumb.
        section: Full section breadcrumb.

    Returns:
        Breadcrumb without the redundant title prefix, or an empty string when
        nothing but the title remains.
    """
    if title and section.startswith(title):
        section = section[len(title) :].lstrip(" >›·-")
    return "" if section == title else section


def format_sources(sources: list[tuple[int, str, str, str]]) -> str:
    """Format sanitized retrieved chunks for the LLM prompt.

    Args:
        sources: Tuples of (citation number, title, section, chunk text).

    Returns:
        Prompt blocks separated by blank lines, each headed by its citation number.
    """
    blocks = []
    for i, title, section, text in sources:
        head = f"[{i}] {title}" + (f" — {section}" if section and section != title else "")
        blocks.append(f"{head}\n{text}")
    return "\n\n".join(blocks)


def dedupe_citations(
    citations: list[dict[str, Any]],
    source_urls: dict[str, str] | None = None,
    show_quote_map: dict[str, bool] | None = None,
) -> list[dict[str, Any]]:
    """Return deduplicated, 1-indexed citation dicts enriched with optional source_url and show_quote.

    When a document has ``show_quote == False``, its verbatim ``quote`` is stripped to ``""``
    so internal text never leaks in downstream API payloads.
    """
    urls = source_urls or {}
    quote_flags = show_quote_map or {}
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for c in citations:
        doc_id = str(c.get("doc_id") or "")
        title = str(c.get("title") or doc_id)
        section = display_section(title, str(c.get("section") or ""))
        where = " · ".join(x for x in (title, section) if x)
        if not where or where in seen:
            continue
        seen.add(where)
        url = c.get("source_url") or (urls.get(doc_id) if doc_id else None)
        if doc_id and doc_id in quote_flags:
            show_quote = bool(quote_flags[doc_id])
        elif c.get("show_quote") is not None:
            show_quote = bool(c["show_quote"])
        else:
            show_quote = True
        out.append(
            {
                "index": len(out) + 1,
                "doc_id": doc_id,
                "title": title,
                "section": section,
                "quote": str(c.get("quote") or "") if show_quote else "",
                "source_url": str(url) if url else None,
                "show_quote": show_quote,
            }
        )
    return out


def format_citations(citations: list[dict[str, Any]]) -> str:
    """Format deduplicated source citations appended to the customer reply.

    Args:
        citations: Citation dictionaries carrying title, doc_id, section, and optional source_url.

    Returns:
        Rendered "Nguồn:" footer, or an empty string when no citation survives.
    """
    items = dedupe_citations(citations)
    if not items:
        return ""
    lines: list[str] = []
    for item in items:
        where = " · ".join(x for x in (item["title"], item["section"]) if x)
        suffix = f" ({item['source_url']})" if item.get("source_url") else ""
        lines.append(f"[{item['index']}] {where}{suffix}")
    return "\n\nNguồn:\n" + "\n".join(lines)


def check_citations(
    draft: CitedAnswerDraft,
    answer: str,
    by_num: dict[int, tuple[RetrievedChunk, str]],
) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    """Validate draft citations against retrieved chunks and return (citations, cited_texts, errors).

    Args:
        draft: Structured answer draft containing the model's citations.
        answer: Answer text used to repair imprecise quotes.
        by_num: Mapping of citation number to retrieved chunk and clean text.

    Returns:
        Tuple of accepted citation dictionaries, cited chunk texts, and
        validation error messages.
    """
    cites: list[dict[str, Any]] = []
    texts: list[str] = []
    errors: list[str] = []
    seen: set[tuple[str, str]] = set()
    for c in draft.citations:
        if c.source not in by_num:
            errors.append(f"nguồn [{c.source}] không tồn tại")
            logger.warning(
                "Citation rejected: referenced source does not exist",
                extra={
                    "reason": "missing_source",
                    "source": c.source,
                    "available_sources": sorted(by_num.keys()),
                },
            )
            continue
        hit, clean = by_num[c.source]
        meta = hit.chunk_metadata
        quote = match_quote(c.quote, clean) or repair_quote(c.quote, answer, clean)
        if quote is None:
            errors.append(f"trích dẫn nguồn [{c.source}] không phải nguyên văn")
            logger.warning(
                "Citation rejected: quote could not be verified verbatim against source chunk",
                extra={
                    "reason": "unverified_quote",
                    "source": c.source,
                    "doc_id": meta.doc_id,
                    "chunk_index": meta.chunk_index,
                },
            )
            continue
        key = (meta.doc_id, quote)
        if key in seen:
            continue
        seen.add(key)
        # CSV rows use commas as field separators, not digit separators. Replace them
        # before numeric grounding so adjacent numeric fields stay distinct.
        texts.append(clean.replace(",", " ") if meta.doc_type == DocType.CSV else clean)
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
        logger.warning(
            "Citation verification failed: draft contains no valid citations",
            extra={"reason": "no_citations", "available_source_count": len(by_num)},
        )
    return cites, texts, errors


def verify_draft(
    draft: CitedAnswerDraft,
    by_num: dict[int, tuple[RetrievedChunk, str]],
    question: str = "",
    current_date: str | None = None,
) -> CitationVerificationResult:
    """Verify a structured answer draft against retrieved chunks and numerical grounding rules.

    Args:
        draft: Structured answer draft to verify.
        by_num: Mapping of citation number to retrieved chunk and clean text.
        question: Original customer question, whose figures are also allowed.
        current_date: ISO date injected into the prompt; exact date strings matching it are allowed.

    Returns:
        CitationVerificationResult describing validity, accepted citations,
        cited texts, and errors.
    """
    answer = strip_cite_marks(draft.answer)
    cites, cited_texts, errors = check_citations(draft, answer, by_num)
    bad_numbers = unsupported_numbers(answer, cited_texts, question, current_date=current_date)
    if bad_numbers:
        errors.append(f"con số không có trong nguồn được trích: {', '.join(bad_numbers)}")
        logger.warning(
            "Draft verification found unsupported numbers",
            extra={
                "reason": "unsupported_numbers",
                "unsupported_number_count": len(bad_numbers),
                "accepted_citation_count": len(cites),
            },
        )
    return CitationVerificationResult(
        is_valid=bool(cites and not bad_numbers and not errors),
        answer=answer,
        citations=cites,
        cited_texts=cited_texts,
        errors=errors,
    )


class CitationVerifier:
    """Knowledge Service interface for source formatting and citation verification."""

    @staticmethod
    def display_section(title: str, section: str) -> str:
        """Strip the repeated document title prefix from a section breadcrumb.

        Args:
            title: Document title expected at the head of the breadcrumb.
            section: Full section breadcrumb.

        Returns:
            Breadcrumb without the redundant title prefix.
        """
        return display_section(title, section)

    @staticmethod
    def format_sources(sources: list[tuple[int, str, str, str]]) -> str:
        """Format sanitized retrieved chunks for the LLM prompt.

        Args:
            sources: Tuples of (citation number, title, section, chunk text).

        Returns:
            Prompt blocks separated by blank lines.
        """
        return format_sources(sources)

    @staticmethod
    def format_citations(citations: list[dict[str, Any]]) -> str:
        """Format the deduplicated citation footer for the customer reply.

        Args:
            citations: Citation dictionaries carrying title, doc_id, and section.

        Returns:
            Rendered "Nguồn:" footer, or an empty string.
        """
        return format_citations(citations)

    @staticmethod
    def strip_cite_marks(text: str) -> str:
        """Remove inline citation markers from answer text.

        Args:
            text: Answer text possibly containing citation markers.

        Returns:
            Answer text with citation markers removed.
        """
        return strip_cite_marks(text)

    @staticmethod
    def check_citations(
        draft: CitedAnswerDraft,
        answer: str,
        by_num: dict[int, tuple[RetrievedChunk, str]],
    ) -> tuple[list[dict[str, Any]], list[str], list[str]]:
        """Validate draft citations against retrieved chunks.

        Args:
            draft: Structured answer draft containing the model's citations.
            answer: Answer text used to repair imprecise quotes.
            by_num: Mapping of citation number to retrieved chunk and clean text.

        Returns:
            Tuple of accepted citations, cited chunk texts, and error messages.
        """
        return check_citations(draft, answer, by_num)

    @staticmethod
    def verify_draft(
        draft: CitedAnswerDraft,
        by_num: dict[int, tuple[RetrievedChunk, str]],
        question: str = "",
        current_date: str | None = None,
    ) -> CitationVerificationResult:
        """Verify a structured answer draft against retrieved chunks.

        Args:
            draft: Structured answer draft to verify.
            by_num: Mapping of citation number to retrieved chunk and clean text.
            question: Original customer question, whose figures are also allowed.
            current_date: ISO date injected into the prompt; exact date strings matching it are allowed.

        Returns:
            CitationVerificationResult describing the verification outcome.
        """
        return verify_draft(draft, by_num, question=question, current_date=current_date)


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
