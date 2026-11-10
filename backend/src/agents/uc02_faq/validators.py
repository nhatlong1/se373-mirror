"""Kiểm tra bằng code (không dùng LLM) cho câu trả lời UC-02.

- ``match_quote``: trích dẫn phải là đoạn nguyên văn trong nguồn đã làm sạch (so sau khi chuẩn hoá khoảng trắng).
- ``repair_quote``: LLM chép sai một chút thì lấy dòng trong nguồn giống nhất (vẫn là nguyên văn nguồn).
- ``unsupported_numbers``: con số trong câu trả lời phải có trong nguồn được trích hoặc trong câu hỏi.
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
    """Bỏ các dấu [1], [1, 2] LLM lỡ chèn vào câu trả lời (danh sách nguồn do workflow gắn ở cuối)."""
    return CITE_MARK.sub("", text).strip()


def match_quote(quote: str, source_text: str) -> str | None:
    """Trả đoạn nguyên văn trong nguồn nếu quote khớp (bỏ qua khác biệt khoảng trắng / dấu | của bảng)."""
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
    """Chọn dòng của nguồn trùng nhiều từ / con số nhất với quote + câu trả lời. Không có dòng nào đủ giống -> None."""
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


def unsupported_numbers(answer: str, supporting_texts: list[str], question: str = "") -> list[str]:
    allowed = numbers(question)
    for t in supporting_texts:
        allowed |= numbers(t)
    return sorted({n for n in NUM.findall(_nfc(answer)) if norm_num(n) not in allowed})
