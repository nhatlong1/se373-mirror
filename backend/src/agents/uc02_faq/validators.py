"""Code-level checks (no LLM) for UC-02 answers.

- ``match_quote``: a citation must be a verbatim passage of the cleaned source (compared after normalising whitespace).
- ``repair_quote``: if the LLM copied slightly wrong, take the most similar line of the source (still verbatim source text).
- ``unsupported_numbers``: every figure in the answer must appear in the quoted source or in the question.
"""

from __future__ import annotations

import re
import unicodedata

NUM = re.compile(r"\d+(?:[.,]\d+)*")
CITE_MARK = re.compile(r"\s*\[(\d+(?:\s*,\s*\d+)*)\]")
WORD = re.compile(r"\w+", re.UNICODE)


def _nfc(s: str) -> str:
    return unicodedata.normalize("NFC", s or "")


def squash(s: str) -> str:
    return re.sub(r"\s+", " ", _nfc(s)).strip()


def norm_num(n: str) -> str:
    return n.replace(".", "").replace(",", "")


def numbers(text: str) -> set[str]:
    return {norm_num(n) for n in NUM.findall(_nfc(text))}


def strip_cite_marks(text: str) -> str:
    """Remove [1], [1, 2] markers the LLM slipped into the answer (the workflow appends the source list at the end)."""
    return CITE_MARK.sub("", text).strip()


def match_quote(quote: str, source_text: str) -> str | None:
    """Return the verbatim source passage if the quote matches (ignoring whitespace / table | differences)."""
    q = squash(quote).strip(" .\"'“”")
    if len(q) < 3:
        return None
    src = _nfc(source_text)
    if q in src:
        return q
    if q in squash(src):
        # tìm lại đúng dòng chứa đoạn đó để quote vẫn là nguyên văn
        for line in src.splitlines():
            if q in squash(line):
                return line.strip()
        return q
    return None


def _tokens(s: str) -> set[str]:
    return {w.lower() for w in WORD.findall(_nfc(s))}


def candidate_lines(source_text: str) -> list[str]:
    out = []
    for raw in _nfc(source_text).splitlines():
        line = raw.strip().strip("|").strip()
        if len(line) >= 6 and not set(line) <= set("-|: "):
            out.append(raw.strip())
    return out


def repair_quote(quote: str, answer: str, source_text: str) -> str | None:
    """Pick the source line sharing the most words / figures with the quote + answer. No line similar enough -> None."""
    want = _tokens(quote) | _tokens(answer)
    want_nums = numbers(quote) | numbers(answer)
    best, best_score = None, 0.0
    for line in candidate_lines(source_text):
        toks = _tokens(line)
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
    allowed = numbers(question)
    for t in supporting_texts:
        allowed |= numbers(t)
    return sorted({n for n in NUM.findall(_nfc(answer)) if norm_num(n) not in allowed})
