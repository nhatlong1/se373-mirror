"""Mask customers' sensitive information (pii_mask) with the PII-Tracer model — §4.4 and UC-06.

The brief requires: all data stored in memory / logs / traces must go through `pii_mask` FIRST, masking national ID
numbers, bank card/account numbers, passwords, OTPs and detailed addresses (policy.yaml `pii_masking.fields`).
Instead of only matching a regex per type, this adapter calls the PII-Tracer model running on llama-server
(pii_tracer_client/, BIOES token classification + Viterbi) so it also recognises person names, emails and addresses.

Two levels:
    mask_text(text)   fully masks with a [TYPE_NAME] placeholder — for memory / logs / traces.
    redact_text(text) partially masks, keeping a few characters — when the shape of the data must stay readable.

When the PII-Tracer server is unreachable (offline demo, server down), it falls back to regex phone masking
(utils.text.mask_phones) so pii_mask NEVER breaks the chat flow — and writes a one-time warning to stderr so
unmasked logs are not missed.
"""

from __future__ import annotations

import functools
import re
import sys
import time
from pathlib import Path
from typing import Any

from core.config import load_agent_config
from utils.text import mask_phones as regex_mask_phones

_ISO_TIMESTAMP_RE = re.compile(r"^\d{4}-\d{2}-\d{2}[T\s]\d{2}:\d{2}:\d{2}")


# Client PII-Tracer vendored trong repo (vendor/pii_tracer_client): model head + tokenizer nhúng
# sẵn trong assets/, chỉ cần numpy + tokenizers + safetensors, không cần PyTorch.
# Đưa thư mục vendor vào sys.path NGAY LÚC IMPORT MODULE (không đợi đến lúc gọi hàm) để mọi
# lệnh `import pii_tracer_client` từ đâu cũng chạy được, không phụ thuộc thứ tự import.
_VENDOR_DIR = Path(__file__).resolve().parents[3] / "vendor"  # backend/src/utils -> <repo>/vendor
if _VENDOR_DIR.is_dir() and str(_VENDOR_DIR) not in sys.path:
    sys.path.insert(0, str(_VENDOR_DIR))

# Context patterns for passwords, OTPs, and developer tokens
_SECRET_KEYWORD_RE = re.compile(
    r"(?i)\b(?:mật\s+khẩu|mat\s+khau|password|pass|mã\s+xác\s+thực|ma\s+xac\s+thuc|mã\s+otp|otp|token|api[_\s-]?key)\b"
)
_SECRET_EXPLICIT_RE = re.compile(
    r'(?i)(?:["\']?\b(?:mật\s+khẩu|mat\s+khau|password|pass|mã\s+xác\s+thực|ma\s+xac\s+thuc|mã\s+otp|otp|token|api[_\s-]?key)\b["\']?[\s:="]*(?:của\s+(?:tôi|bạn|em|mình|khách|quý\s+khách)\s+là|là)?[\s:="]*|\bpass[:=]\s*)([^\s,;"\']+)'
)


def _import_client():
    from pii_tracer_client import PiiTracerClient

    return PiiTracerClient


# Nhãn của PII-Tracer được coi là nhạy cảm cho đề tài này. CCCD là nhãn riêng của model VN.
SENSITIVE_LABELS = frozenset({"cccd", "private_phone", "private_email", "private_person", "private_address"})
# account_number: thẻ / tài khoản ngân hàng; secret: OTP / mật khẩu.
LABEL_VI = {
    "cccd": "CCCD",
    "private_phone": "SĐT",
    "private_email": "EMAIL",
    "private_person": "TÊN",
    "private_address": "ĐỊA CHỈ",
    "account_number": "TÀI KHOẢN",
    "secret": "BÍ MẬT",  # pragma: allowlist secret
}

_client = None  # nạp lười: đọc heads.safetensors + tokenizer một lần duy nhất
_degraded = False  # đã cảnh báo hạ cấp chưa (chỉ cảnh báo một lần)
_FAILURE_COOLDOWN_SECONDS = 60.0
_cooldown_until = 0.0  # monotonic timestamp; > now => skip remote PII-Tracer after a timeout


def _is_timeout_error(exc: BaseException) -> bool:
    """True when `exc` (or its cause chain) came from a socket/HTTP timeout."""
    cur: BaseException | None = exc
    seen: set[int] = set()
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        if isinstance(cur, TimeoutError) or "timed out" in str(cur).lower():
            return True
        cur = cur.__cause__ or cur.__context__
    return False


def _in_cooldown() -> bool:
    return _cooldown_until > 0.0 and time.monotonic() < _cooldown_until


def _record_failure(exc: BaseException) -> None:
    global _cooldown_until
    if _is_timeout_error(exc):
        _cooldown_until = time.monotonic() + _FAILURE_COOLDOWN_SECONDS


def _placeholder(label: str) -> str:
    return f"[{LABEL_VI.get(label, label.upper())}]"


def _get_client():
    global _client
    if _client is None:
        cfg = load_agent_config()  # PII_TRACER_URL / PII_TRACER_TIMEOUT (core/config.py)
        _client = _import_client()(endpoint=cfg.pii_tracer_url, timeout=cfg.pii_tracer_timeout_seconds)
    return _client


# Mã nghiệp vụ KHÔNG phải PII: mã đơn MMxxxx, đăng ký gói MSxxxx, lịch TVxxxx/BKSxxxx,
# yêu cầu YCxxxx/RQxxxx, gói định kỳ GDxxxx, mã hội viên MBxxxx. Model đôi khi nhận nhầm
# mã số thành account_number; che mã thì tra cứu/duyệt không còn chạy được, nên bỏ qua.
_BUSINESS_CODE_RE = re.compile(r"\b(?:MM|MS|TV|BKS|YC|RQ|GD|MB|TCK|TK)(?:-[A-Za-z0-9]+)*-?\d{3,}\b", re.IGNORECASE)

# Placeholders đã được che từ trước (tránh model phân loại nhầm phần chữ trong placeholder thành PII khác)
_PLACEHOLDER_RE = re.compile(r"\[[A-ZÀ-Ỹa-z\s_]+\]")

# SĐT Việt Nam 10 số bắt đầu bằng 0 (model đôi khi gán nhãn account_number cho SĐT).
_VN_PHONE_10_RE = re.compile(r"^0\d{9}$")

# Regex dự phòng khi KHÔNG gọi được PII-Tracer (server down): che thêm CCCD 12 số và thẻ/tài khoản
# 13-19 số — cùng nguyên tắc với memory.sanitizer.EXTRA_PATTERNS. SĐT vẫn do utils.text.mask_phones lo.
_FALLBACK_PATTERNS = [
    (
        re.compile(r"(?<!\d)(?:0\d{2}[ . \-]?\d{3}[ . \-]?\d{3}[ . \-]?\d{3}|\d{12})(?!\d)"),
        "[CCCD]",
    ),
    (re.compile(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)"), "[TÀI KHOẢN]"),
]

# Định danh NỘI BỘ của workflow (node / intent / skill / mã use case) KHÔNG phải PII:
# uc01, uc01_reply, uc08_review, fast_reply, load_context, chitchat, out_of_scope, human_request,
# order_status, reschedule_cancel, refund_return, discount_request, intent-extraction,
# policy-answer, order-lookup, reply-review, ticket-triage...
# Model đôi khi nhận nhầm các token này thành tên người / tài khoản (vd "order-status" -> [TÊN]),
# nên cần một "cửa" bỏ qua rẻ tiền TRƯỚC khi gọi remote PII-Tracer. Chỉ áp dụng khi toàn bộ chuỗi
# là các token định danh nội bộ có phân cách; chuỗi có bất kỳ token khác (chữ khác, số thô, SĐT,
# CCCD...) sẽ vẫn đi qua model đầy đủ nên thông tin PII thật không bao giờ bị bỏ sót.
# Lưu ý: tiền tố UC-xx (uc01...uc99, không giới hạn ở các use case đang có) để bất kỳ mã nào
# dạng "ucNN" cũng không kích hoạt remote call.
_INTERNAL_CODE_RE = re.compile(r"uc\d{2}(?:_reply|_review)?", re.IGNORECASE)
_INTERNAL_WORD_RE = re.compile(r"[a-z][a-z_]*", re.IGNORECASE)
_INTERNAL_TOKEN_SEPARATOR_RE = re.compile(r"[\s,\-_:/|()\[\]\"'>=]+")
_INTERNAL_STOPWORDS = frozenset(
    {
        "out",
        "of",
        "scope",
        "chitchat",
        "chat",
        "reply",
        "review",
        "fast",
        "load",
        "context",
        "classify",
        "check",
        "open",
        "await",
        "deliver",
        "human",
        "extraction",
        "policy",
        "answer",
        "order",
        "intent",
        "triage",
        "ticket",
        "status",
        "request",
        "lookup",
        "reschedule",
        "cancel",
        "refund",
        "return",
        "discount",
    }
)


def _is_internal_token(token: str) -> bool:
    if _INTERNAL_CODE_RE.fullmatch(token):
        return True
    return bool(_INTERNAL_WORD_RE.fullmatch(token)) and (token.lower() in _INTERNAL_STOPWORDS)


def is_internal_workflow_token(text: str) -> bool:
    """True when the whole string is only internal workflow identifiers (never PII).

    Deliberately strict: every token must be an internal identifier (``uc01``/``uc08_review``-style
    code, or a hyphen/underscore identifier made of known workflow words such as ``intent-extraction``,
    ``order_status``, ``human_request``). Anything else — free text, digits, phone numbers, CCCD, card
    numbers, mixed masked + unmasked PII — returns False so the remote PII-Tracer still runs on it.
    """
    if not text or not text.strip():
        return True
    tokens = [t for t in _INTERNAL_TOKEN_SEPARATOR_RE.split(text) if t]
    # Chỉ chấp nhận chữ số nằm trong mã ucNN; mọi chữ số khác (SĐT, CCCD, thẻ...) -> không bỏ qua.
    return bool(tokens) and all(_is_internal_token(t) for t in tokens)


def should_skip_remote_masking(text: str) -> bool:
    """Cheap local gate shared by ``mask_text`` / ``redact_text`` / ``mask_text_comprehensive``.

    Skips the remote PII-Tracer only for empty text, timestamps, and strings whose whole content is
    internal workflow identifiers (``uc03``, ``uc08_review``, ``intent-extraction``...) — see
    ``is_internal_workflow_token``. Already-masked placeholders are handled by the dedicated
    placeholder fast paths below; text mixing a placeholder with raw PII still gets full detection.
    """
    if not text or not text.strip():
        return True
    return is_internal_workflow_token(text.strip())


def _overlaps_business_code(text: str, start: int, end: int) -> bool:
    """True if [start, end) lies entirely inside a business code (MM10131, BKS001, TV2003...)."""
    for m in _BUSINESS_CODE_RE.finditer(text):
        if m.start() <= start and end <= m.end():
            return True
    return False


def _make_business_code_aware(text: str, spans):
    """Tighten model spans that only exist because a business code was read as a name/account number.

    The model often fuses surrounding conversation into one span (``MM10131 sđt`` -> private_person,
    ``MM10131 sđt 0393826437`` -> account_number). Removing just the code leaves the real PII in that
    span undetected, so the span is replaced by aligned sub-spans over any phone/card/CCCD it contains.
    The leftover words (``sđt`` / ``Đơn``) are only kept as a name when nothing else in the span is PII
    and they still look like a name; otherwise the span is dropped entirely.
    """
    from pii_tracer_client.decoder import PredictedSpan
    from pii_tracer_client.postprocess import is_vietnamese_cccd

    out = []
    for s in spans:
        codes = [m for m in _BUSINESS_CODE_RE.finditer(text) if s.start <= m.start() and m.end() <= s.end()]
        if not codes:
            out.append(s)
            continue
        de_coded = text[s.start : s.end]
        for m in reversed(codes):
            de_coded = de_coded[: m.start() - s.start] + " " * (m.end() - m.start()) + de_coded[m.end() - s.start :]
        found = []
        for m in re.finditer(r"(?:\+?84|0)\d[\d .\-()]{7,}\d|\d[\d .\-]{11,}\d", de_coded):
            digits = re.sub(r"\D", "", m.group())
            if is_vietnamese_cccd(m.group()):
                lbl = "cccd"
            elif _VN_PHONE_10_RE.fullmatch(digits):
                lbl = "private_phone"
            elif 12 <= len(digits) <= 19:
                lbl = "account_number"
            else:
                continue
            found.append((s.start + m.start(), s.start + m.end(), lbl))
        if found:
            out.extend(PredictedSpan(a, b, lbl, s.score) for a, b, lbl in found)
        elif any(ch.isupper() for ch in de_coded.replace("sđt", "").strip()):
            out.append(s)
    return out


def _drop_existing_placeholder_spans(text: str, spans):
    """Skip any span that overlaps / is nested inside an existing [TYPE_NAME] placeholder."""
    placeholders = [(m.start(), m.end()) for m in _PLACEHOLDER_RE.finditer(text)]
    if not placeholders:
        return spans
    out = []
    for s in spans:
        if any(not (s.end <= p_start or s.start >= p_end) for p_start, p_end in placeholders):
            continue
        out.append(s)
    return out


def _complete_digit_boundary(text: str, spans):
    """Extend a numeric span left/right to cover adjacent digits if the model missed edge digits."""
    from pii_tracer_client.decoder import PredictedSpan
    from pii_tracer_client.postprocess import is_vietnamese_cccd

    out = []
    for s in spans:
        if s.label not in {
            "private_phone",
            "account_number",
            "cccd",
            "other_pii",
            "secret",
        }:
            out.append(s)
            continue
        original = text[s.start : s.end]
        if not any(ch.isdigit() for ch in original):
            out.append(s)
            continue

        start, end = s.start, s.end
        # Chỉ mở rộng sang trái khi ký tự liền kề là số hoặc phân cách đơn kèm số
        while start > 0 and (
            text[start - 1].isdigit() or (text[start - 1] in ".- " and start > 1 and text[start - 2].isdigit())
        ):
            start -= 1
        # Chỉ mở rộng sang phải khi ký tự liền kề là số hoặc phân cách đơn kèm số
        while end < len(text) and (
            text[end].isdigit() or (text[end] in ".- " and end + 1 < len(text) and text[end + 1].isdigit())
        ):
            end += 1
        # Trim ký tự phân cách ở hai mép
        while start < end and text[start] in " .-()+":
            start += 1
        while end > start and text[end - 1] in " .-()+":
            end -= 1

        span_text = text[start:end]
        if span_text and sum(ch.isdigit() for ch in span_text) > sum(ch.isdigit() for ch in original):
            new_label = "cccd" if is_vietnamese_cccd(span_text) else s.label
            s = PredictedSpan(start, end, new_label, s.score)
        elif is_vietnamese_cccd(span_text):
            s = PredictedSpan(s.start, s.end, "cccd", s.score)
        out.append(s)
    return out


def _clean_and_resolve_spans(text: str, spans):
    """Drop false labels, trim stray edges on numeric spans and resolve nested span conflicts."""
    from pii_tracer_client.decoder import PredictedSpan
    from pii_tracer_client.postprocess import is_vietnamese_cccd, is_vietnamese_phone

    cleaned = []
    for s in spans:
        span_text = text[s.start : s.end].strip()
        if not span_text:
            continue
        if _BUSINESS_CODE_RE.fullmatch(span_text):
            continue
        # Tên người trong tiếng Việt phải có ký tự viết hoa; danh từ thường không viết hoa là nhận nhầm
        if s.label == "private_person" and not any(ch.isupper() for ch in span_text):
            continue
        # Nếu model gán private_person nhưng ngữ cảnh trước đó là mật khẩu / token -> sửa thành secret
        if s.label == "private_person":
            preceding = text[: s.start]
            if _SECRET_KEYWORD_RE.search(preceding[-30:]):
                s = PredictedSpan(s.start, s.end, "secret", s.score)

        # Các nhãn số / định danh: CCCD, tài khoản, SĐT, OTP
        if s.label in {"account_number", "cccd", "private_phone", "other_pii"}:
            num_digits = sum(ch.isdigit() for ch in span_text)
            if num_digits == 0:
                continue
            start, end = s.start, s.end
            # Trim ký tự chữ / từ hội thoại không phải số ở đầu
            while start < end and not (text[start].isdigit() or (s.label == "private_phone" and text[start] in "+(")):
                start += 1
            # Trim ký tự chữ / từ hội thoại thừa ở cuối
            while end > start and not (
                text[end - 1].isdigit() or (s.label == "private_phone" and text[end - 1] == ")")
            ):
                end -= 1
            if start >= end:
                continue
            trimmed_text = text[start:end]
            if sum(ch.isdigit() for ch in trimmed_text) == 0:
                continue
            # Span số nằm gọn trong một mã nghiệp vụ (vd model gán nhãn riêng "10131" của "MM10131")
            # -> đây là mã đơn/đặt lịch, không phải SĐT / số tài khoản.
            if _overlaps_business_code(text, start, end):
                continue

            lbl = s.label
            clean_digits = re.sub(r"[ .\-]", "", trimmed_text)
            if is_vietnamese_cccd(trimmed_text):
                lbl = "cccd"
            elif is_vietnamese_phone(trimmed_text) or _VN_PHONE_10_RE.fullmatch(clean_digits):
                lbl = "private_phone"
            cleaned.append(PredictedSpan(start, end, lbl, s.score))
        else:
            cleaned.append(s)

    # Giải quyết xung đột span đè nhau: ưu tiên điểm tin cậy cao hơn, span ngắn gọn hơn
    sorted_spans = sorted(cleaned, key=lambda s: (-s.score, s.end - s.start))
    accepted = []
    for s in sorted_spans:
        if any(not (s.end <= a.start or s.start >= a.end) for a in accepted):
            continue
        accepted.append(s)
    return accepted


def _prepare_spans(text: str, spans):
    """Normalise the whole span list before replacing."""
    spans = _make_business_code_aware(text, spans)
    spans = _drop_existing_placeholder_spans(text, spans)
    spans = _clean_and_resolve_spans(text, spans)
    spans = _complete_digit_boundary(text, spans)
    # Bổ sung các secret/password/token theo ngữ cảnh nếu model bị bỏ sót
    from pii_tracer_client.decoder import PredictedSpan

    for m in _SECRET_EXPLICIT_RE.finditer(text):
        val = m.group(1).strip()
        if val and not val.startswith("["):
            v_start = m.start(1)
            v_end = m.end(1)
            if not any(not (v_end <= s.start or v_start >= s.end) for s in spans):
                spans.append(PredictedSpan(v_start, v_end, "secret", 0.99))
    return _clean_and_resolve_spans(text, spans)


def _apply_spans(text: str, spans, *, partial: bool) -> str:
    """Mask each span from right to left so earlier spans' offsets do not shift."""
    if partial:
        from pii_tracer_client.postprocess import partial_redact_span

    masked = text
    for s in sorted(spans, key=lambda s: -s.start):
        if partial:
            rep = partial_redact_span(text[s.start : s.end], s.label)
        else:
            rep = _placeholder(s.label)
        masked = masked[: s.start] + rep + masked[s.end :]
    return masked


def _regex_mask(text: str) -> str:
    """Fallback when the model cannot be called: mask phones, plus CCCD/card/card-like numbers with a regex.

    The phone-only fallback (utils.text.mask_phones) leaves CCCD / bank cards in clear text, which would
    weaken PII protection whenever the PII-Tracer server is down. The extra patterns mirror
    memory.sanitizer.EXTRA_PATTERNS so the regex-only path still covers the same identifiers.
    """
    global _degraded
    if not _degraded:
        _degraded = True
        print(
            "[pii_mask] Không gọi được PII-Tracer — chỉ che SĐT bằng regex (hạ cấp).",
            file=sys.stderr,
        )
    masked = regex_mask_phones(text)
    for pattern, rep in _FALLBACK_PATTERNS:
        masked = pattern.sub(rep, masked)
    return masked


@functools.lru_cache(maxsize=2048)
def _predict_spans_cached(text: str) -> tuple[Any, ...]:
    """Single shared cache of prepared PII spans across `detect_pii`, `mask_text`, and `redact_text`.

    Raises on transport failure so failures are never pinned into the cache; timeouts trip the
    short circuit-breaker cooldown so one slow/unreachable tracer does not stall a turn for minutes.
    """
    if _in_cooldown():
        raise TimeoutError("PII-Tracer in cooldown after recent timeout")
    try:
        spans, _ = _get_client().predict(text)
    except Exception as exc:  # noqa: BLE001
        _record_failure(exc)
        raise
    return tuple(_prepare_spans(text, spans))


def detect_pii(text: str) -> list[dict]:
    """Detect sensitive spans in the text with the PII-Tracer model; returns nothing if the server fails.

    Shares `_predict_spans_cached` with `mask_text` / `redact_text` so a draft already masked during
    memory persistence is an instant cache hit in the UC-08 reviewer.
    """
    if not text or not text.strip():
        return []
    try:
        spans = _predict_spans_cached(text)
    except Exception:  # noqa: BLE001
        return []
    return [
        {
            "start": s.start,
            "end": s.end,
            "label": s.label,
            "score": round(s.score, 3),
            "text": text[s.start : s.end],
        }
        for s in spans
    ]


def clear_pii_caches() -> None:
    """Clear the in-process PII detection/masking cache and reset the timeout cooldown."""
    global _cooldown_until
    _cooldown_until = 0.0
    _predict_spans_cached.cache_clear()


# Explicit cache controls for tests / long-running workers after a tracer restart.
detect_pii.cache_clear = clear_pii_caches  # type: ignore[attr-defined]


def _is_trivial_ascii_token(text: str) -> bool:
    """Short single ASCII token without spaces or digits cannot contain PII."""
    return len(text) <= 30 and text.isascii() and " " not in text and not any(ch.isdigit() for ch in text)


def mask_text(text: str) -> str:
    """Mask ALL detected sensitive data — run before writing to memory / logs / traces."""
    if not text or not text.strip():
        return text or ""
    # Fast path: already redacted token / timestamp / internal workflow identifier (không gọi remote model)
    if should_skip_remote_masking(text) or _is_trivial_ascii_token(text):
        return text

    try:
        spans = _predict_spans_cached(text)
        return _apply_spans(text, spans, partial=False)
    except Exception:  # noqa: BLE001
        return _regex_mask(text)


mask_text.cache_clear = clear_pii_caches  # type: ignore[attr-defined]


def redact_text(text: str) -> str:
    """Partially mask (keep leading/trailing chars) so the data shape stays readable in traces."""
    if not text or not text.strip():
        return text or ""
    if should_skip_remote_masking(text) or _is_trivial_ascii_token(text):
        return text

    try:
        spans = _predict_spans_cached(text)
        return _apply_spans(text, spans, partial=True)
    except Exception:  # noqa: BLE001
        return _regex_mask(text)


redact_text.cache_clear = clear_pii_caches  # type: ignore[attr-defined]


def mask_args(value: Any) -> Any:
    """Recursively mask phone/card/OTP/CCCD values in tool parameters before storing the trace."""
    if isinstance(value, dict):
        return {k: mask_args(v) for k, v in value.items()}
    if isinstance(value, list):
        return [mask_args(v) for v in value]
    return mask_text(value) if isinstance(value, str) else value
