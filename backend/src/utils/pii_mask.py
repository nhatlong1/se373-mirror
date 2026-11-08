"""Che thông tin nhạy cảm của khách (pii_mask) bằng model PII-Tracer — mục 4.4 và UC-06 của đề tài.

Đề tài yêu cầu: mọi dữ liệu lưu vào bộ nhớ / log / trace phải qua `pii_mask` TRƯỚC, che số CCCD,
số thẻ/tài khoản ngân hàng, mật khẩu, OTP, địa chỉ chi tiết (policy.yaml `pii_masking.fields`).
Thay vì chỉ khớp regex từng loại, adapter này gọi model PII-Tracer chạy trên llama-server
(pii_tracer_client/, phân loại token BIOES + Viterbi) để nhận diện cả tên người, email, địa chỉ.

Hai mức:
    mask_text(text)   che nguyên vẹn bằng placeholder [TÊN_LOẠI] — dùng cho memory / log / trace.
    redact_text(text) che một phần giữ lại vài ký tự — dùng khi vẫn cần đọc được dạng dữ liệu.

Khi server PII-Tracer không tới được (offline demo, server chết), tự hạ cấp về bộ che SĐT bằng
regex (utils.text.mask_phones) để pii_mask KHÔNG BAO GIỜ làm hỏng luồng chat — và ghi một cảnh
báo một lần vào stderr để không lỡ log trần.
"""

from __future__ import annotations

import functools
import os
import re
import sys
from pathlib import Path
from typing import Any

from utils.text import mask_phones as regex_mask_phones

_ISO_TIMESTAMP_RE = re.compile(r"^\d{4}-\d{2}-\d{2}[T\s]\d{2}:\d{2}:\d{2}")

DEFAULT_ENDPOINT = os.getenv("PII_TRACER_URL", "http://oracle-vps-arm-1:8980")

# Client PII-Tracer vendored trong repo (vendor/pii_tracer_client): model head + tokenizer nhúng
# sẵn trong assets/, chỉ cần numpy + tokenizers + safetensors, không cần PyTorch.
# Đưa thư mục vendor vào sys.path NGAY LÚC IMPORT MODULE (không đợi đến lúc gọi hàm) để mọi
# lệnh `import pii_tracer_client` từ đâu cũng chạy được, không phụ thuộc thứ tự import.
_VENDOR_DIR = (
    Path(__file__).resolve().parents[3] / "vendor"
)  # backend/src/utils -> <repo>/vendor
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
SENSITIVE_LABELS = frozenset(
    {"cccd", "private_phone", "private_email", "private_person", "private_address"}
)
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


def _placeholder(label: str) -> str:
    return f"[{LABEL_VI.get(label, label.upper())}]"


def _get_client():
    global _client
    if _client is None:
        timeout = float(os.getenv("PII_TRACER_TIMEOUT", "15.0"))
        _client = _import_client()(endpoint=DEFAULT_ENDPOINT, timeout=timeout)
    return _client


# Mã nghiệp vụ KHÔNG phải PII: mã đơn MMxxxx, đăng ký gói MSxxxx, lịch TVxxxx/BKSxxxx,
# yêu cầu YCxxxx/RQxxxx, gói định kỳ GDxxxx, mã hội viên MBxxxx. Model đôi khi nhận nhầm
# mã số thành account_number; che mã thì tra cứu/duyệt không còn chạy được, nên bỏ qua.
_BUSINESS_CODE_RE = re.compile(
    r"\b(?:MM|MS|TV|BKS|YC|RQ|GD|MB|TCK|TK)(?:-[A-Za-z0-9]+)*-?\d{3,}\b", re.IGNORECASE
)

# Placeholders đã được che từ trước (tránh model phân loại nhầm phần chữ trong placeholder thành PII khác)
_PLACEHOLDER_RE = re.compile(r"\[[A-ZÀ-Ỹa-z\s_]+\]")

# SĐT Việt Nam 10 số bắt đầu bằng 0 (model đôi khi gán nhãn account_number cho SĐT).
_VN_PHONE_10_RE = re.compile(r"^0\d{9}$")


def _drop_existing_placeholder_spans(text: str, spans):
    """Bỏ qua mọi span bị trùng/lồng trong placeholder [TÊN_LOẠI] đã có từ trước."""
    placeholders = [(m.start(), m.end()) for m in _PLACEHOLDER_RE.finditer(text)]
    if not placeholders:
        return spans
    out = []
    for s in spans:
        if any(
            not (s.end <= p_start or s.start >= p_end)
            for p_start, p_end in placeholders
        ):
            continue
        out.append(s)
    return out


def _complete_digit_boundary(text: str, spans):
    """Mở rộng span số sang trái/phải để phủ đủ chuỗi số liền kề (nếu model bị hụt số đầu/cuối)."""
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
            text[start - 1].isdigit()
            or (text[start - 1] in ".- " and start > 1 and text[start - 2].isdigit())
        ):
            start -= 1
        # Chỉ mở rộng sang phải khi ký tự liền kề là số hoặc phân cách đơn kèm số
        while end < len(text) and (
            text[end].isdigit()
            or (text[end] in ".- " and end + 1 < len(text) and text[end + 1].isdigit())
        ):
            end += 1
        # Trim ký tự phân cách ở hai mép
        while start < end and text[start] in " .-()+":
            start += 1
        while end > start and text[end - 1] in " .-()+":
            end -= 1

        span_text = text[start:end]
        if span_text and sum(ch.isdigit() for ch in span_text) > sum(
            ch.isdigit() for ch in original
        ):
            new_label = "cccd" if is_vietnamese_cccd(span_text) else s.label
            s = PredictedSpan(start, end, new_label, s.score)
        elif is_vietnamese_cccd(span_text):
            s = PredictedSpan(s.start, s.end, "cccd", s.score)
        out.append(s)
    return out


def _clean_and_resolve_spans(text: str, spans):
    """Lọc bỏ nhãn giả, trim mép thừa trên các span số và giải quyết xung đột span lồng nhau."""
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
            while start < end and not (
                text[start].isdigit()
                or (s.label == "private_phone" and text[start] in "+(")
            ):
                start += 1
            # Trim ký tự chữ / từ hội thoại thừa ở cuối
            while end > start and not (
                text[end - 1].isdigit()
                or (s.label == "private_phone" and text[end - 1] == ")")
            ):
                end -= 1
            if start >= end:
                continue
            trimmed_text = text[start:end]
            if sum(ch.isdigit() for ch in trimmed_text) == 0:
                continue

            lbl = s.label
            clean_digits = re.sub(r"[ .\-]", "", trimmed_text)
            if is_vietnamese_cccd(trimmed_text):
                lbl = "cccd"
            elif is_vietnamese_phone(trimmed_text) or _VN_PHONE_10_RE.fullmatch(
                clean_digits
            ):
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
    """Chuẩn hóa toàn bộ danh sách span trước khi thay thế."""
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
    """Che từng span, từ phải sang trái để offset của span trước không dịch chuyển."""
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
    """Hạ cấp khi không gọi được model: chỉ che SĐT bằng regex (đủ yêu cầu tối thiểu)."""
    global _degraded
    if not _degraded:
        _degraded = True
        print(
            "[pii_mask] Không gọi được PII-Tracer — chỉ che SĐT bằng regex (hạ cấp).",
            file=sys.stderr,
        )
    return regex_mask_phones(text)


def detect_pii(text: str) -> list[dict]:
    """Nhận diện span nhạy cảm trong text bằng model PII-Tracer; server lỗi thì trả rỗng."""
    if not text or not text.strip():
        return []
    try:
        spans, _ = _get_client().predict(text)
        spans = _prepare_spans(text, spans)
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


@functools.lru_cache(maxsize=2048)
def mask_text(text: str) -> str:
    """Che MỌI dữ liệu nhạy cảm phát hiện được — chạy trước khi ghi memory / log / trace."""
    if not text or not text.strip():
        return text or ""
    # Fast path: already redacted token or timestamp
    if (
        text.startswith("[REDACTED_")
        or text.startswith("[CCCD]")
        or text.startswith("[SĐT]")
        or text.startswith("[TÀI KHOẢN]")
        or text.startswith("[BÍ MẬT]")
        or _ISO_TIMESTAMP_RE.match(text)
    ):
        return text
    # Fast path: short single ASCII token without spaces and without digits cannot contain PII
    if (
        len(text) <= 30
        and text.isascii()
        and " " not in text
        and not any(ch.isdigit() for ch in text)
    ):
        return text

    try:
        spans, _ = _get_client().predict(text)
        spans = _prepare_spans(text, spans)
        return _apply_spans(text, spans, partial=False)
    except Exception:  # noqa: BLE001
        return _regex_mask(text)


@functools.lru_cache(maxsize=2048)
def redact_text(text: str) -> str:
    """Che một phần (giữ vài ký tự đầu/cuối) — khi cần đọc dạng dữ liệu trong trace."""
    if not text or not text.strip():
        return text or ""
    if (
        text.startswith("[REDACTED_")
        or text.startswith("[CCCD]")
        or text.startswith("[SĐT]")
        or text.startswith("[TÀI KHOẢN]")
        or text.startswith("[BÍ MẬT]")
        or _ISO_TIMESTAMP_RE.match(text)
    ):
        return text
    if (
        len(text) <= 30
        and text.isascii()
        and " " not in text
        and not any(ch.isdigit() for ch in text)
    ):
        return text

    try:
        spans, _ = _get_client().predict(text)
        spans = _prepare_spans(text, spans)
        return _apply_spans(text, spans, partial=True)
    except Exception:  # noqa: BLE001
        return _regex_mask(text)


def mask_args(value: Any) -> Any:
    """Đệ quy che SĐT/thẻ/OTP/CCCD trong tham số tool (dict/list/str) trước khi lưu trace."""
    if isinstance(value, dict):
        return {k: mask_args(v) for k, v in value.items()}
    if isinstance(value, list):
        return [mask_args(v) for v in value]
    return mask_text(value) if isinstance(value, str) else value
