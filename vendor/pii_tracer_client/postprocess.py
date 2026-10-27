from __future__ import annotations

import re
import unicodedata

from .decoder import PredictedSpan, strip_span_whitespace

# 12-digit Vietnamese CCCD digit structure:
#   0 + province code (01..96) + century/gender code (0..3) + 2-digit birth year + 6-digit serial
_VN_CCCD_DIGITS_RE = re.compile(r"^0(?:0[1-9]|[1-8]\d|9[0-6])[0-3]\d{8}$")

# Allowed surface layouts for a 12-digit CCCD:
#   - 12 contiguous digits: 079195001234
#   - 3-3-3-3 grouped:      001 200 007 654
#   - 4-4-4 grouped:        0791.9600.7788 or 0481-9700-3322
#   - 3-3-6 grouped:        079-093-009871
_VN_CCCD_SURFACE_RE = re.compile(
    r"^(?:\d{12}|\d{3}([ .\-])\d{3}\1\d{3}\1\d{3}|\d{4}([ .\-])\d{4}\2\d{4}|\d{3}([ .\-])\d{3}\3\d{6})$"
)

# Vietnamese +84 international phone number surface pattern
_VN_PLUS84_PHONE_RE = re.compile(
    r"^(?:\(\+84\)|\+84)[\s.\-]*(?:\(0\)|0)?[\s.\-]*(?:\d[\s.\-]*){8,10}$"
)

# Sub-span matcher to split merged CCCD + phone spans (e.g. "001098001029 +84369852147")
_COMPOUND_TOKEN_RE = re.compile(
    r"(?:\(\+84\)|\+84)[\s.\-]*(?:\(0\)|0)?[\s.\-]*(?:\d[\s.\-]*){8,10}\d"
    r"|\b0\d{2}(?:[ .\-]?\d{3}){3}\b"
    r"|\b0\d{3}(?:[ .\-]?\d{4}){2}\b"
    r"|\b0\d{2}[ .\-]\d{3}[ .\-]\d{6}\b"
)

# Currency detection regexes (VND / VNĐ / đ / ₫ / đồng)
_CURRENCY_SPAN_RE = re.compile(
    r"^\s*\d[\d.,\s]*(?:đ|₫|vnd|vnđ|đồng)(?:/\w+)?\s*$",
    re.IGNORECASE,
)
_PURE_NUMERIC_RE = re.compile(r"^\s*\d[\d.,]*\s*$")
_RIGHT_CURRENCY_UNIT_RE = re.compile(
    r"^\s*(?:đ|₫|vnd|vnđ|đồng)(?:\b|/|\s|[.,;!)-\]]|$)",
    re.IGNORECASE,
)

# Boundary bleed cleanup regexes
_ADDR_LEADING_CURRENCY_RE = re.compile(
    r"^(?:[\d.,\s]*(?:đ|₫|vnd|vnđ|đồng)\s+)?(?:tại\s+địa\s+chỉ|địa\s+chỉ|đ/c|tại|tai|ở|về|đến|at|to|from|loc|add)\s*[:=\-]?\s+",
    re.IGNORECASE,
)
_PERSON_LEADING_HONORIFIC_RE = re.compile(
    r"^(?:khách\s+hàng|học\s+viên|bệnh\s+nhân|anh|chị|ông|bà|cô|chú|bác|bạn|em)\s+",
    re.IGNORECASE,
)
_PERSON_TRAILING_CURRENCY_RE = re.compile(
    r"\s+\d[\d.,]*(?:\s*(?:đ|₫|vnd|vnđ|đồng))(?:\b|/|\s|$).*$",
    re.IGNORECASE,
)
_ID_LEADING_LABEL_RE = re.compile(
    r"^(?:(?:số|thẻ|mã(?:\s+định\s+danh)?)\s+)?(?:mst/cccd|tax/cccd\s+id|cccd(?:\s+số|\s+number)?|căn\s+cước(?:\s+công\s+dân)?|số\s+định\s+danh(?:\s+cá\s+nhân)?|định\s+danh\s+mức\s+\d+\s+số|national\s+id|citizen\s+id|vietnamese\s+id|nat_id|id|sđt|đt|tel|phone|mobile|msisdn)\s*[:=\-]?\s*",
    re.IGNORECASE,
)
_STANDALONE_LABEL_KEYWORD_RE = re.compile(
    r"^(?:cccd|căn\s+cước|cmnd|mst|sđt|đt|tel|phone|id|tax)$",
    re.IGNORECASE,
)
_TIME_OF_DAY_RE = re.compile(
    r"^(?:trước\s+|sau\s+|lúc\s+)?(?:\d{1,2}\s*giờ(?:\s*\d{1,2}\s*phút)?\s*)?(?:sáng|trưa|chiều|tối|đêm)$",
    re.IGNORECASE,
)

# Non-person Vietnamese banking/transaction vocabulary (unaccented uppercase)
_NON_PERSON_BANKING_WORDS = frozenset(
    {
        "TIEN",
        "BAO",
        "LANH",
        "NOP",
        "CHUYEN",
        "KHOAN",
        "THANH",
        "TOAN",
        "DAT",
        "COC",
        "HOC",
        "PHI",
        "LUONG",
        "THUE",
        "HOAN",
        "UNG",
        "TAM",
        "THU",
        "CUOC",
        "VAY",
    }
)


def _strip_accents(s: str) -> str:
    s = s.replace("đ", "d").replace("Đ", "D")
    return "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")


def is_vietnamese_cccd(span_text: str) -> bool:
    """Return True if span_text is a valid 12-digit Vietnamese CCCD number."""
    s = span_text.strip()
    if not _VN_CCCD_SURFACE_RE.match(s):
        return False
    digits = re.sub(r"[ .\-]", "", s)
    return bool(_VN_CCCD_DIGITS_RE.match(digits))


def is_vietnamese_phone(span_text: str) -> bool:
    """Return True if span_text is a Vietnamese +84 phone number."""
    return bool(_VN_PLUS84_PHONE_RE.match(span_text.strip()))


def _is_currency_false_positive(text: str, span: PredictedSpan) -> bool:
    """Return True if a predicted numeric/PII span is actually a VND currency amount."""
    span_text = text[span.start : span.end]
    if _CURRENCY_SPAN_RE.match(span_text):
        return True
    if _PURE_NUMERIC_RE.match(span_text):
        right_ctx = text[span.end : span.end + 12]
        if _RIGHT_CURRENCY_UNIT_RE.match(right_ctx):
            return True
    return False


def _is_non_person_banking_phrase(span_text: str) -> bool:
    """Return True if an unaccented phrase consists solely of banking transaction words."""
    normalized = _strip_accents(span_text).upper()
    words = re.findall(r"[A-Z]+", normalized)
    if not words:
        return True
    return all(w in _NON_PERSON_BANKING_WORDS for w in words)


def _split_compound_span(text: str, span: PredictedSpan) -> list[PredictedSpan]:
    """Split a single span that merged adjacent CCCD and phone tokens."""
    if span.label not in {"private_phone", "other_pii", "account_number", "secret"}:
        return [span]
    span_text = text[span.start : span.end]
    matches = list(_COMPOUND_TOKEN_RE.finditer(span_text))
    if len(matches) < 2:
        return [span]

    sub_spans: list[PredictedSpan] = []
    for m in matches:
        sub_start = span.start + m.start()
        sub_end = span.start + m.end()
        sub_spans.append(PredictedSpan(sub_start, sub_end, span.label, span.score))
    return sub_spans


def postprocess_spans(
    text: str,
    spans: list[PredictedSpan],
    relabel_cccd_as: str = "cccd",
) -> list[PredictedSpan]:
    """Post-process decoded spans:
    1. Split merged CCCD + phone spans.
    2. Trim currency/preposition bleed on addresses and person names.
    3. Filter out VND/đ currency false positives and #-prefixed reference IDs.
    4. Accurately relabel 12-digit Vietnamese CCCDs vs +84 phone numbers.
    """
    expanded: list[PredictedSpan] = []
    for s in spans:
        expanded.extend(_split_compound_span(text, s))

    refined: list[PredictedSpan] = []
    for s in expanded:
        start, end, label, score = s.start, s.end, s.label, s.score
        span_text = text[start:end]

        # Clean private_address boundary bleed
        if label == "private_address":
            m_lead = _ADDR_LEADING_CURRENCY_RE.match(span_text)
            if m_lead:
                start += m_lead.end()
                span_text = text[start:end]
            # Strip trailing sentence period if not ending in a single-letter abbreviation
            if span_text.endswith(".") and not re.search(r"\b[A-Za-z]\.$", span_text):
                end -= 1
                span_text = text[start:end]

        # Clean private_person leading honorifics, trailing currency bleed, and banking phrases
        elif label == "private_person":
            m_hon = _PERSON_LEADING_HONORIFIC_RE.match(span_text)
            if m_hon and start + m_hon.end() < end:
                start += m_hon.end()
                span_text = text[start:end]
            m_tail = _PERSON_TRAILING_CURRENCY_RE.search(span_text)
            if m_tail:
                end = start + m_tail.start()
                span_text = text[start:end]
            if _is_non_person_banking_phrase(span_text):
                continue

        # Drop non-PII time-of-day words (e.g. "chiều" in "5 giờ chiều")
        elif label == "private_date":
            if _TIME_OF_DAY_RE.match(span_text.strip()):
                continue

        # Trim leading label keywords (e.g. "CCCD 079197009900" -> "079197009900")
        if label in {"other_pii", "account_number", "private_phone", "secret"}:
            if _STANDALONE_LABEL_KEYWORD_RE.match(span_text.strip()):
                continue
            m_lbl = _ID_LEADING_LABEL_RE.match(span_text)
            if m_lbl and start + m_lbl.end() < end:
                start += m_lbl.end()
                span_text = text[start:end]

        cand = PredictedSpan(start, end, label, score)

        # Drop currency false positives on numeric/ID labels
        if label in {"other_pii", "account_number", "private_phone", "secret"}:
            if _is_currency_false_positive(text, cand):
                continue
            # Drop #-prefixed ticket/order/reference lookalikes (e.g. #849123456, #079301009988)
            if span_text.startswith("#") or (start > 0 and text[start - 1] == "#"):
                continue

        # Relabel 12-digit Vietnamese CCCD vs +84 phone
        if is_vietnamese_cccd(span_text):
            label = relabel_cccd_as
        elif label in {"other_pii", "account_number"} and is_vietnamese_phone(span_text):
            label = "private_phone"

        if start < end:
            refined.append(PredictedSpan(start, end, label, score))

    return strip_span_whitespace(text, refined)


# ---------------------------------------------------------------------------
# Type-based partial redaction scheme
# ---------------------------------------------------------------------------


def _redact_keep_first_n_digits(span_text: str, keep_first: int = 4) -> str:
    """Keep first `keep_first` digits, mask remaining digits with '*', preserve separators."""
    out: list[str] = []
    seen_digits = 0
    for ch in span_text:
        if ch.isdigit():
            seen_digits += 1
            out.append(ch if seen_digits <= keep_first else "*")
        else:
            out.append(ch)
    return "".join(out)


def _redact_keep_last_n_digits(span_text: str, keep_last: int = 4) -> str:
    """Keep last `keep_last` digits, mask preceding digits with '*', preserve formatting."""
    total_digits = sum(1 for ch in span_text if ch.isdigit())
    mask_count = max(0, total_digits - keep_last)
    out: list[str] = []
    seen_digits = 0
    for ch in span_text:
        if ch.isdigit():
            seen_digits += 1
            out.append("*" if seen_digits <= mask_count else ch)
        else:
            out.append(ch)
    return "".join(out)


def _redact_keep_first_n_chars(span_text: str, keep_first: int = 4) -> str:
    """Keep first `keep_first` non-space characters (or 1 if short), mask remaining alphanumerics."""
    non_space_total = sum(1 for ch in span_text if not ch.isspace())
    effective_keep = keep_first if non_space_total > keep_first else max(1, non_space_total - 1)
    out: list[str] = []
    seen = 0
    for ch in span_text:
        if ch.isspace():
            out.append(ch)
        else:
            seen += 1
            if seen <= effective_keep:
                out.append(ch)
            elif ch.isalnum():
                out.append("*")
            else:
                out.append(ch)
    return "".join(out)


def _redact_email(span_text: str, keep_first: int = 4) -> str:
    """Keep email host (@domain) and partially redact local part keeping up to `keep_first` chars."""
    if "@" not in span_text:
        return _redact_keep_first_n_chars(span_text, keep_first=keep_first)
    local, domain = span_text.split("@", 1)
    if len(local) > keep_first:
        masked_local = local[:keep_first] + "*" * (len(local) - keep_first)
    elif len(local) > 1:
        masked_local = local[0] + "*" * (len(local) - 1)
    else:
        masked_local = "*"
    return f"{masked_local}@{domain}"


def _redact_address(span_text: str, keep_first: int = 4) -> str:
    """Keep first `keep_first` non-space chars and the final coarse city/province segment."""
    if "," in span_text:
        head, last_segment = span_text.rsplit(",", 1)
        redacted_head = _redact_keep_first_n_chars(head, keep_first=keep_first)
        return f"{redacted_head},{last_segment}"
    return _redact_keep_first_n_chars(span_text, keep_first=keep_first)


def _redact_url(span_text: str, keep_first: int = 4) -> str:
    """Keep URL scheme + host and partially redact path/query."""
    m = re.match(r"^(https?://[^/\s]+/)(.*)$", span_text, re.IGNORECASE)
    if m:
        prefix, rest = m.group(1), m.group(2)
        if not rest:
            return prefix
        return prefix + _redact_keep_first_n_chars(rest, keep_first=keep_first)
    return _redact_keep_first_n_chars(span_text, keep_first=keep_first)


def _redact_date(span_text: str) -> str:
    """Keep 4-digit year if present and mask day/month digits."""
    m_year = re.search(r"\b(19\d{2}|20\d{2})\b", span_text)
    if m_year:
        y_start, y_end = m_year.span()
        out: list[str] = []
        for idx, ch in enumerate(span_text):
            if y_start <= idx < y_end:
                out.append(ch)
            elif ch.isdigit():
                out.append("*")
            else:
                out.append(ch)
        return "".join(out)
    return _redact_keep_first_n_chars(span_text, keep_first=4)


def partial_redact_span(
    span_text: str,
    label: str,
    *,
    phone_keep_last: int = 4,
    default_keep_first: int = 4,
) -> str:
    """Type-dependent partial redaction for a detected PII span:
    - cccd:            Keep first 4 digits, mask remaining 8 digits (e.g. '0791********')
    - private_phone:   Keep last 3-4 digits, mask preceding digits (e.g. '+** *** **3 456')
    - private_email:   Keep '@domain' host, partial-redact local part keeping first 4 chars
    - private_person:  Keep first 4 non-space chars, mask remaining letters (e.g. 'Alic* ******')
    - private_address: Keep first 4 non-space chars + coarse city/province tail
    - private_url:     Keep scheme + host, partial-redact path/query
    - private_date:    Keep 4-digit year, mask day/month
    - account_number / other_pii / secret: Keep first 4 chars/digits, mask remainder
    """
    norm_label = label.lower()
    if norm_label == "cccd" or (
        norm_label in {"other_pii", "account_number"} and is_vietnamese_cccd(span_text)
    ):
        return _redact_keep_first_n_digits(span_text, keep_first=default_keep_first)
    if norm_label == "private_phone":
        return _redact_keep_last_n_digits(span_text, keep_last=phone_keep_last)
    if norm_label == "private_email":
        return _redact_email(span_text, keep_first=default_keep_first)
    if norm_label == "private_person":
        return _redact_keep_first_n_chars(span_text, keep_first=default_keep_first)
    if norm_label == "private_address":
        return _redact_address(span_text, keep_first=default_keep_first)
    if norm_label == "private_url":
        return _redact_url(span_text, keep_first=default_keep_first)
    if norm_label == "private_date":
        return _redact_date(span_text)
    return _redact_keep_first_n_chars(span_text, keep_first=default_keep_first)
