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
import json
import logging
import re
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from core.config import META_FILE_NAME, WIDGET_FILE, load_agent_config, workspace_file
from utils.text import mask_phone

logger = logging.getLogger(__name__)

_ISO_TIMESTAMP_RE = re.compile(r"^\d{4}-\d{2}-\d{2}[T\s]\d{2}:\d{2}(?::\d{2})?(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})?$")
_ISO_DATETIME_IN_TEXT_RE = re.compile(
    r"\b\d{4}-\d{2}-\d{2}[T\s]\d{2}:\d{2}(?::\d{2})?(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})?\b"
)
_PLAIN_DATE_ONLY_RE = re.compile(r"^(?:\d{1,2}[/\-.]\d{1,2}(?:[/\-.]\d{2,4})?|\d{4}-\d{2}-\d{2}|\d{1,2}:\d{2})$")
_DOC_FILENAME_RE = re.compile(
    r"\b[A-Za-z0-9][A-Za-z0-9._-]{2,}\.(?:md|csv|pdf|txt|json|yaml|yml|docx)\b",
    re.IGNORECASE,
)
_MASKED_PHONE_RE = re.compile(r"\b0\d{2,3}\s*(?:x{3,4}|\*{3,4})\s*\d{3,4}\b", re.IGNORECASE)
_DOB_CONTEXT_RE = re.compile(
    r"(?i)\b(?:ngày\s+sinh|ngay\s+sinh|sinh\s+ngày|sinh\s+ngay|năm\s+sinh|nam\s+sinh|dob|date\s+of\s+birth)\b"
)
_CURRENCY_TRAILING_RE = re.compile(r"^\s*(?:đ|₫|vnd|vnđ|đồng|k(?:\b|$))", re.IGNORECASE)
_BANK_CONTEXT_RE = re.compile(
    r"(?i)\b(?:stk|số\s+tài\s+khoản|so\s+tai\s+khoan|tài\s+khoản|tai\s+khoan|tk|thẻ|the|visa|mastercard|atm|ngân\s+hàng|ngan\s+hang|chuyển\s+khoản|chuyen\s+khoan|vietcombank|vcb|techcombank|acb|bidv|vietinbank|vpbank|tpbank|mbbank|sacombank)\b"
)
_PUBLIC_URL_RE = re.compile(r"^(?:https?://|www\.)", re.IGNORECASE)
_URL_SECRET_PARAM_RE = re.compile(
    r"(?i)([?&](?:token|access_token|refresh_token|id_token|api_key|apikey|key|secret|client_secret|password|passwd|auth|signature|sig)=)(?!\[)([^&\s#\"'<>]+)"
)


# Client PII-Tracer vendored trong repo (vendor/pii_tracer_client): model head + tokenizer nhúng
# sẵn trong assets/, chỉ cần numpy + tokenizers + safetensors, không cần PyTorch.
# Đưa thư mục vendor vào sys.path NGAY LÚC IMPORT MODULE (không đợi đến lúc gọi hàm) để mọi
# lệnh `import pii_tracer_client` từ đâu cũng chạy được, không phụ thuộc thứ tự import.
_VENDOR_DIR = Path(__file__).resolve().parents[3] / "vendor"  # backend/src/utils -> <repo>/vendor
if _VENDOR_DIR.is_dir() and str(_VENDOR_DIR) not in sys.path:
    sys.path.insert(0, str(_VENDOR_DIR))

# Context patterns for passwords, OTPs, and developer tokens.
# Tách riêng OTP (chỉ khớp 4-6 chữ số) với mật khẩu/token để không bao giờ nhận nhầm câu hướng dẫn
# nội bộ như "không lặp lại mã OTP trong câu trả lời" thành "mã OTP [BÍ MẬT] câu trả lời".
_SECRET_KEYWORD_RE = re.compile(r"(?i)\b(?:mật\s+khẩu|mat\s+khau|password|token|api[_\s-]?key)\b")
_OTP_EXPLICIT_RE = re.compile(
    r'(?i)(["\']?\b(?:mã\s+xác\s+thực|ma\s+xac\s+thuc|verification\s+code|mã\s+otp|otp)\b["\']?[\s:="]*(?:của\s+(?:tôi|bạn|em|mình|khách|quý\s+khách)\s+là|là)?[\s:="]*)([0-9]{4,6})\b'
)
_PASSWORD_EXPLICIT_RE = re.compile(
    r'(?i)(["\']?\b(?:mật\s+khẩu|mat\s+khau|password)\b["\']?(?P<sep>[\s:="]*(?:của\s+(?:tôi|bạn|em|mình|khách|quý\s+khách)\s+là|là)[\s:="]*|\s*[:=]\s*["\']?|\s+)|\bpass(?P<psep>[:=]\s*))([^\s,;"\']+)'
)
_BEARER_EXPLICIT_RE = re.compile(r"(?i)(Bearer\s+)(?!\[)([a-zA-Z0-9_\-\.]{10,})")
_API_KEY_EXPLICIT_RE = re.compile(
    r"(?<![A-Za-z0-9_-])(?:"
    r"sk-lf-[a-zA-Z0-9_\-]{8,}"
    r"|pk-lf-[a-zA-Z0-9_\-]{8,}"
    r"|sk-[a-zA-Z0-9_\-]{10,}"
    r"|EAAG[a-zA-Z0-9]{10,}"
    r"|ghp_[a-zA-Z0-9]{10,}"
    r"|lsv2_pt_[a-zA-Z0-9_\-]{10,}"
    r"|AIza[0-9A-Za-z_\-]{20,}"
    r"|eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}"
    r")(?![A-Za-z0-9_-])"
)
_SECRET_VALUE_STOPWORDS = frozenset(
    {
        "trong",
        "của",
        "cua",
        "cho",
        "vào",
        "vao",
        "để",
        "de",
        "khi",
        "này",
        "nay",
        "hay",
        "hoặc",
        "hoac",
        "và",
        "va",
        "qua",
        "nếu",
        "neu",
        "trên",
        "tren",
        "từ",
        "tu",
        "không",
        "khong",
        "nhé",
        "nhe",
        "ạ",
        "mới",
        "moi",
        "cũ",
        "cu",
        "đăng",
        "dang",
        "nhập",
        "nhap",
        "cá",
        "ca",
        "nhân",
        "nhan",
        "bảo",
        "bao",
        "mật",
        "mat",
        "khách",
        "khach",
        "hàng",
        "hang",
        "tài",
        "tai",
        "khoản",
        "khoan",
        "câu",
        "cau",
        "trả",
        "tra",
        "lời",
        "loi",
        "bạn",
        "ban",
        "tôi",
        "toi",
        "mình",
        "minh",
        "quý",
        "quy",
        "vui",
        "lòng",
        "long",
    }
)


def _import_client():
    from pii_tracer_client import PiiTracerClient

    return PiiTracerClient


# Nhãn của PII-Tracer được coi là nhạy cảm cho đề tài này. CCCD là nhãn riêng của model VN.
SENSITIVE_LABELS = frozenset({"cccd", "private_phone", "private_email", "private_person", "private_address"})
# account_number: thẻ / tài khoản ngân hàng; secret: OTP / mật khẩu.
# Đầy đủ mọi nhãn từ vendor/pii_tracer_client/assets/pii_head_config.json để KHÔNG BAO GIỜ lọt nhãn
# thô tiếng Anh ([PRIVATE_DATE], [PRIVATE_URL], [OTHER_PII]).
LABEL_VI = {
    "cccd": "CCCD",
    "private_phone": "SĐT",
    "private_email": "EMAIL",
    "private_person": "TÊN",
    "private_address": "ĐỊA CHỈ",
    "account_number": "TÀI KHOẢN",
    "secret": "BÍ MẬT",  # pragma: allowlist secret
    "private_date": "NGÀY SINH",
    "private_url": "LIÊN KẾT",
    "other_pii": "THÔNG TIN KHÁC",
}

_extra_cache_clearers: list[Callable[[], None]] = []


def register_pii_cache_clearer(fn: Callable[[], None]) -> None:
    """Register downstream caches (e.g. security.pii_mask) so clear_pii_caches resets all of them."""
    if fn not in _extra_cache_clearers:
        _extra_cache_clearers.append(fn)


@dataclass(frozen=True)
class _WorkspacePublicEntities:
    """Public business identity loaded from widget.json & meta.json so shop info is never masked as customer PII."""

    names: frozenset[str] = frozenset()
    street_keys: frozenset[str] = frozenset()
    addresses: frozenset[str] = frozenset()
    phones_digits: frozenset[str] = frozenset()


_EMPTY_PUBLIC_ENTITIES = _WorkspacePublicEntities()
_BRAND_SUFFIXES = (" florist", " fitness", " gym", " spa", " studio", " shop", " store")
_LEADING_HOUSE_NUM_RE = re.compile(r"^\s*(?:số\s+)?(\d+[A-Za-z0-9/-]*)\b", re.IGNORECASE)
_VI_GREETING_PRONOUN_STOPWORDS = frozenset(
    {
        "dạ",
        "da",
        "vâng",
        "vang",
        "chào",
        "chao",
        "xin",
        "em",
        "anh",
        "chị",
        "chi",
        "tôi",
        "toi",
        "mình",
        "minh",
        "bạn",
        "ban",
        "quý",
        "quy",
        "khách",
        "khach",
        "hàng",
        "hang",
        "shop",
        "tiệm",
        "tiem",
        "cửa",
        "cua",
        "chính",
        "chinh",
        "nhánh",
        "nhanh",
        "studio",
        "cơ",
        "co",
        "sở",
        "so",
        "phòng",
        "phong",
        "tập",
        "tap",
        "trợ",
        "tro",
        "lý",
        "ly",
        "ở",
        "o",
        "tại",
        "tai",
        "là",
        "la",
        "của",
        "và",
        "va",
    }
)


def _norm_space_lower(text: str) -> str:
    return " ".join((text or "").lower().split())


def _phone_digit_variants(raw: str) -> set[str]:
    digits = "".join(ch for ch in (raw or "") if ch.isdigit())
    if len(digits) < 8:
        return set()
    variants = {digits}
    if digits.startswith("0") and len(digits) >= 9:
        variants.add("84" + digits[1:])
    elif digits.startswith("84") and len(digits) >= 10:
        variants.add("0" + digits[2:])
    return variants


def _file_mtime_ns(path: Path) -> int:
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return -1


@functools.lru_cache(maxsize=64)
def _load_workspace_public_entities_cached(
    workspace_id: str,
    widget_mtime_ns: int,
    meta_mtime_ns: int,
) -> _WorkspacePublicEntities:
    del widget_mtime_ns, meta_mtime_ns  # part of cache key for live config reloads
    names: set[str] = set()
    street_keys: set[str] = set()
    addresses: set[str] = set()
    phones_digits: set[str] = set()

    def _add_brand_name(raw_name: Any) -> None:
        if not isinstance(raw_name, str):
            return
        norm = _norm_space_lower(raw_name)
        if not norm:
            return
        names.add(norm)
        for suffix in _BRAND_SUFFIXES:
            if norm.endswith(suffix):
                stem = norm[: -len(suffix)].strip()
                if len(stem) >= 4:
                    names.add(stem)

    def _add_address(raw_addr: Any) -> None:
        if not isinstance(raw_addr, str):
            return
        full_norm = _norm_space_lower(raw_addr)
        if not full_norm:
            return
        addresses.add(full_norm)
        no_paren = _norm_space_lower(re.sub(r"\([^)]*\)", " ", raw_addr))
        if no_paren:
            addresses.add(no_paren)
        street_part = no_paren.split(",", 1)[0].strip() if no_paren else full_norm.split(",", 1)[0].strip()
        if len(street_part) >= 6:
            street_keys.add(street_part)

    widget_path = workspace_file(workspace_id, WIDGET_FILE)
    if widget_path.is_file():
        try:
            widget_data = json.loads(widget_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            widget_data = None
        if isinstance(widget_data, dict):
            _add_brand_name(widget_data.get("brand_name"))
            assistant = widget_data.get("assistant_name")
            if isinstance(assistant, str) and assistant.strip():
                names.add(_norm_space_lower(assistant))
            for phone_key in ("hotline", "zalo"):
                val = widget_data.get(phone_key)
                if isinstance(val, str):
                    phones_digits.update(_phone_digit_variants(val))

    meta_path = workspace_file(workspace_id, META_FILE_NAME)
    if meta_path.is_file():
        try:
            meta_data = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            meta_data = None
        if isinstance(meta_data, dict):
            _add_brand_name(meta_data.get("name"))
            for loc in meta_data.get("locations") or []:
                if not isinstance(loc, dict):
                    continue
                loc_name = loc.get("name")
                if isinstance(loc_name, str) and loc_name.strip():
                    names.add(_norm_space_lower(loc_name))
                loc_id = loc.get("id")
                if isinstance(loc_id, str) and loc_id.strip():
                    names.add(_norm_space_lower(loc_id))
                _add_address(loc.get("address"))

    if not (names or street_keys or addresses or phones_digits):
        return _EMPTY_PUBLIC_ENTITIES
    return _WorkspacePublicEntities(
        names=frozenset(names),
        street_keys=frozenset(street_keys),
        addresses=frozenset(addresses),
        phones_digits=frozenset(phones_digits),
    )


def _get_workspace_public_entities(workspace_id: str | None) -> _WorkspacePublicEntities:
    if not workspace_id or not isinstance(workspace_id, str):
        return _EMPTY_PUBLIC_ENTITIES
    ws = workspace_id.strip()
    if not ws:
        return _EMPTY_PUBLIC_ENTITIES
    try:
        w_path = workspace_file(ws, WIDGET_FILE)
        m_path = workspace_file(ws, META_FILE_NAME)
    except Exception:  # noqa: BLE001
        # logging-guardrail: ignore[broad-except]: fail-open PII helper called from logging path; avoid logger recursion
        return _EMPTY_PUBLIC_ENTITIES
    return _load_workspace_public_entities_cached(ws, _file_mtime_ns(w_path), _file_mtime_ns(m_path))


def is_workspace_public_entity(workspace_id: str | None, text: str, *, label: str = "") -> bool:
    """True when `text` matches a public entity configured for `workspace_id` (brand, assistant, hotline, branch)."""
    if not workspace_id or not text or not text.strip():
        return False
    entities = _get_workspace_public_entities(workspace_id)
    if entities is _EMPTY_PUBLIC_ENTITIES:
        return False

    norm = _norm_space_lower(text)
    lbl = (label or "").lower()

    if lbl in ("", "private_phone", "phone", "account_number"):
        digits = "".join(ch for ch in text if ch.isdigit())
        if digits and (digits in entities.phones_digits or bool(_phone_digit_variants(text) & entities.phones_digits)):
            return True

    if lbl in ("", "private_person", "person"):
        if norm in entities.names:
            return True
        for pub_name in entities.names:
            if len(pub_name) >= 4 and (pub_name in norm or (len(norm) >= 4 and norm in pub_name)):
                return True

    if lbl in ("", "private_address", "address"):
        if norm in entities.names or norm in entities.addresses:
            return True
        if any(street in norm for street in entities.street_keys):
            return True
        # Nhãn chi nhánh ghép tên thương hiệu + tên chi nhánh (vd "Mộc Miên Cái Răng ở", "cửa hàng Mộc Miên Ninh Kiều")
        remainder = norm
        matched_pub = False
        for pub_name in sorted(entities.names, key=len, reverse=True):
            if len(pub_name) >= 4 and pub_name in remainder:
                remainder = remainder.replace(pub_name, " ")
                matched_pub = True
        if matched_pub:
            rem_words = [w.strip(".,;:!?()-–—\"'") for w in remainder.split()]
            rem_words = [w for w in rem_words if w]
            if not rem_words or all(w in _VI_GREETING_PRONOUN_STOPWORDS for w in rem_words):
                return True
        # Cho phép phần địa chỉ con của cửa hàng (vd "phường Ninh Kiều, TP. Cần Thơ"), nhưng KHÔNG
        # whitelist địa chỉ khách có số nhà khác trên cùng con đường (vd "45 Trần Văn Hoài" vs "86 Trần Văn Hoài").
        span_house = _LEADING_HOUSE_NUM_RE.match(norm)
        for addr in entities.addresses:
            if len(norm) >= 8 and norm in addr:
                if span_house:
                    addr_house = _LEADING_HOUSE_NUM_RE.match(addr)
                    if addr_house and addr_house.group(1).lower() != span_house.group(1).lower():
                        continue
                return True

    return False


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
    """Trip the circuit breaker on timeouts, connection errors, or 5xx responses."""
    global _cooldown_until
    if _is_timeout_error(exc) or isinstance(exc, OSError | ConnectionError):
        _cooldown_until = time.monotonic() + _FAILURE_COOLDOWN_SECONDS
    else:
        status = getattr(getattr(exc, "response", None), "status_code", None)
        if isinstance(status, int) and status >= 500:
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
# yêu cầu YCxxxx/RQxxxx, gói định kỳ GDxxxx, mã hội viên MBxxxx, mã chi nhánh CN01/CN02,
# mã sản phẩm/tài liệu GT01/BH01/SP01/DOC-..., và mã kỹ thuật (run-..., call_..., tc_...).
# Model đôi khi nhận nhầm mã số thành account_number; che mã thì tra cứu/duyệt không còn chạy được, nên bỏ qua.
_BUSINESS_CODE_RE = re.compile(
    r"\b(?:"
    r"(?:MM|MS|TV|BKS|YC|RQ|GD|MB|TCK|TK)(?:-[A-Za-z0-9]+)*-?\d{3,}"
    r"|CN\d{1,3}"
    r"|(?:GT|BH|SP|DV|DOC)[-_]?[A-Za-z0-9]*\d{2,}"
    r"|(?:run|call|tc|rev|rv|act|slot|conv|sess|thread|usr)[-_][A-Za-z0-9_-]{3,}"
    r")\b",
    re.IGNORECASE,
)

# Placeholders đã được che từ trước (tránh model phân loại nhầm phần chữ trong placeholder thành PII khác)
_PLACEHOLDER_RE = re.compile(r"\[[A-ZÀ-Ỹa-z0-9\s_]+\]")

# SĐT Việt Nam 10 số bắt đầu bằng 0 (model đôi khi gán nhãn account_number cho SĐT).
_VN_PHONE_10_RE = re.compile(r"^0\d{9}$")

# Regex dự phòng khi KHÔNG gọi được PII-Tracer (server down / timeout):
# Bảo vệ deterministic CCCD (12 số), thẻ/tài khoản (13-19 số), SĐT (10 số & +84), OTP, mật khẩu,
# token/API key, email, và địa chỉ chi tiết (số nhà + đường/phố/hẻm/ngõ).
_FALLBACK_CCCD_RE = re.compile(r"(?<!\d)(?:0\d{2}[ .\-]?\d{3}[ .\-]?\d{3}[ .\-]?\d{3}|\d{12})(?!\d)")
_FALLBACK_CARD_RE = re.compile(r"(?<!\d)\d(?:[ -]?\d){12,18}(?!\d)")
_FALLBACK_PHONE_RE = re.compile(r"(?<!\d)(?:(?:\+84|0)(?:[ .\-]?\d){9})(?!\d)")
_FALLBACK_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,}\b")
_FALLBACK_DETAILED_ADDRESS_RE = re.compile(
    r"(?i)(?:"
    r"\bsố\s+\d+[A-Za-z0-9/-]*\s+(?:đường|duong|phố|pho|hẻm|hem|ngõ|ngo|ngách|ngach)\s+[^\n.;!?]{2,80}"
    r"|\b\d+(?:/\d+[A-Za-z]?)+\s+(?:đường|duong|phố|pho|hẻm|hem|ngõ|ngo)\s+[^\n.;!?]{2,80}"
    r"|\b(?:hẻm|hem|ngõ|ngo)\s+\d+[A-Za-z0-9/-]*(?:\s+(?:ngách|ngach)\s+\d+[A-Za-z0-9/-]*)?(?:\s+số\s+\d+[A-Za-z0-9/-]*)?\s+[^\n.;!?]{2,80}"
    r")"
)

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

    Skips the remote PII-Tracer only for empty text, pure timestamps/dates, doc filenames, and
    strings whose whole content is internal workflow identifiers (``uc03``, ``uc08_review``,
    ``intent-extraction``...). Already-masked placeholders are handled by the dedicated placeholder
    fast paths below; text mixing a placeholder with raw PII still gets full detection.
    """
    if not text or not text.strip():
        return True
    stripped = text.strip()
    if (
        _ISO_TIMESTAMP_RE.fullmatch(stripped)
        or _PLAIN_DATE_ONLY_RE.fullmatch(stripped)
        or _DOC_FILENAME_RE.fullmatch(stripped)
        or _BUSINESS_CODE_RE.fullmatch(stripped)
    ):
        return True
    return is_internal_workflow_token(stripped)


def _overlaps_pattern(pattern: re.Pattern[str], text: str, start: int, end: int) -> bool:
    """True if [start, end) overlaps any match of `pattern` in `text`."""
    for m in pattern.finditer(text):
        if not (end <= m.start() or start >= m.end()):
            return True
    return False


def _overlaps_business_code(text: str, start: int, end: int) -> bool:
    """True if [start, end) lies inside or overlaps a business/technical code (MM10131, CN02, BKS001, run-...)."""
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
        codes = [m for m in _BUSINESS_CODE_RE.finditer(text) if s.start <= m.start() and m.end() <= s.end]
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
        else:
            # Never keep the original span over a business code (e.g. "Đơn MM10131 sđt" -> "[TÊN]").
            # Only preserve a separate multi-word capitalized person name outside the code itself.
            for seg in re.finditer(r"[^\s,;:]+(?:\s+[^\s,;:]+)*", de_coded):
                words_in_seg = [
                    w for w in seg.group().split() if w.lower() not in {"sđt", "sdt", "đơn", "mã", "lịch", "gói"}
                ]
                cap_words = [w for w in words_in_seg if w[0].isupper()]
                if len(cap_words) >= 2 and s.label == "private_person":
                    out.append(PredictedSpan(s.start + seg.start(), s.start + seg.end(), s.label, s.score))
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
        if _BUSINESS_CODE_RE.fullmatch(span_text) or _DOC_FILENAME_RE.fullmatch(span_text):
            continue
        if _overlaps_pattern(_DOC_FILENAME_RE, text, s.start, s.end) or _overlaps_pattern(
            _MASKED_PHONE_RE, text, s.start, s.end
        ):
            continue

        # Ngày đặt lịch / giờ hẹn bình thường (22/10, 2026-10-22T14:00, 14:00) KHÔNG phải PII;
        # chỉ giữ private_date khi đứng sau ngữ cảnh ngày sinh tường minh.
        if s.label == "private_date":
            preceding = text[max(0, s.start - 25) : s.start]
            if not _DOB_CONTEXT_RE.search(preceding):
                continue

        # Public URLs (KB docs, shop website) are not PII unless they carry secret query params
        if s.label == "private_url" and _PUBLIC_URL_RE.match(span_text) and not _URL_SECRET_PARAM_RE.search(span_text):
            continue

        # Tên người trong tiếng Việt phải có ký tự viết hoa; danh từ thường / đại từ xưng hô không phải tên riêng
        if s.label == "private_person":
            if not any(ch.isupper() for ch in span_text):
                continue
            person_tokens = [w.strip(".,;:!?()-–—\"'").lower() for w in span_text.split()]
            person_tokens = [w for w in person_tokens if w]
            if not person_tokens or all(w in _VI_GREETING_PRONOUN_STOPWORDS for w in person_tokens):
                continue
            # Nếu model gán private_person nhưng ngữ cảnh trước đó là mật khẩu / token -> sửa thành secret
            preceding = text[max(0, s.start - 30) : s.start]
            if _SECRET_KEYWORD_RE.search(preceding):
                s = PredictedSpan(s.start, s.end, "secret", s.score)

        # Bỏ các mảnh câu mở đầu / giới từ ngắn bị model gắn nhầm private_address (vd "Dạ,", "cửa hàng chính", "ở")
        if s.label == "private_address":
            addr_tokens = [w.strip(".,;:!?()-–—\"'").lower() for w in span_text.split()]
            addr_tokens = [w for w in addr_tokens if w]
            if len(span_text) < 4 or not addr_tokens or all(w in _VI_GREETING_PRONOUN_STOPWORDS for w in addr_tokens):
                continue

        # Các nhãn số / định danh: CCCD, tài khoản, SĐT, other_pii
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
            # Span số nằm gọn trong một mã nghiệp vụ / mã chi nhánh / timestamp (vd CN02 -> "02", MM10131 -> "10131")
            if (
                _overlaps_business_code(text, start, end)
                or _overlaps_pattern(_ISO_DATETIME_IN_TEXT_RE, text, start, end)
                or (start > 0 and text[start - 1].isalpha())
            ):
                continue

            lbl = s.label
            clean_digits = re.sub(r"\D", "", trimmed_text)
            if is_vietnamese_cccd(trimmed_text):
                lbl = "cccd"
            elif is_vietnamese_phone(trimmed_text) or _VN_PHONE_10_RE.fullmatch(clean_digits):
                lbl = "private_phone"
            elif lbl == "cccd" and len(clean_digits) != 12:
                continue
            elif lbl == "private_phone" and not (9 <= len(clean_digits) <= 12):
                continue
            elif lbl == "account_number":
                # Bỏ qua giá tiền (250000, 150.000đ...), mã ngắn (< 8 chữ số) và số 8-9 chữ số không có ngữ cảnh bank
                if len(clean_digits) < 8 or len(clean_digits) > 19:
                    continue
                if _CURRENCY_TRAILING_RE.match(text[end : end + 10]):
                    continue
                if len(clean_digits) <= 9 and not _BANK_CONTEXT_RE.search(
                    text[max(0, start - 35) : min(len(text), end + 25)]
                ):
                    continue
            # Ignore short numbers (<9 digits) or currency amounts misclassified as generic PII
            elif lbl == "other_pii" and (len(clean_digits) < 9 or _CURRENCY_TRAILING_RE.match(text[end : end + 10])):
                continue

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


def _is_explicit_password_match(m: re.Match[str]) -> bool:
    """Return True when a `_PASSWORD_EXPLICIT_RE` match captures a real password value."""
    val = m.group(4).strip()
    if not val or val.startswith("["):
        return False
    sep = m.group("sep") or m.group("psep") or ""
    has_explicit_sep = (":" in sep) or ("=" in sep) or ("là" in sep.lower()) or ("la" in sep.lower())
    cleaned_word = val.strip(".,;:!?()[]{}\"'").lower()
    return has_explicit_sep or cleaned_word not in _SECRET_VALUE_STOPWORDS


def _mask_explicit_passwords(text: str, placeholder: str = "[BÍ MẬT]") -> str:
    """Mask explicit password values in `text` using `_PASSWORD_EXPLICIT_RE` and the shared guard."""
    return _PASSWORD_EXPLICIT_RE.sub(
        lambda m: f"{m.group(1)}{placeholder}" if _is_explicit_password_match(m) else m.group(0),
        text,
    )


def _mask_cccd_and_card(
    text: str,
    *,
    workspace_id: str | None = None,
    skip_business_codes: bool = False,
    cccd_placeholder: str = "[CCCD]",
    card_placeholder: str = "[TÀI KHOẢN]",
) -> str:
    """Mask CCCD (12 digits) and bank card/account (13-19 digits), preserving public workspace entities."""
    masked = text

    def _replace_cccd(m: re.Match[str]) -> str:
        raw = m.group(0)
        if skip_business_codes and _overlaps_business_code(masked, m.start(), m.end()):
            return raw
        if is_workspace_public_entity(workspace_id, raw, label="private_phone"):
            return raw
        return cccd_placeholder

    masked = _FALLBACK_CCCD_RE.sub(_replace_cccd, masked)

    def _replace_card(m: re.Match[str]) -> str:
        raw = m.group(0)
        if skip_business_codes and _overlaps_business_code(masked, m.start(), m.end()):
            return raw
        if is_workspace_public_entity(workspace_id, raw, label="account_number"):
            return raw
        return card_placeholder

    return _FALLBACK_CARD_RE.sub(_replace_card, masked)


def _iter_explicit_secret_spans(text: str):
    """Yield `(start, end)` spans for explicit OTPs, passwords, Bearer tokens, and API keys."""
    for m in _OTP_EXPLICIT_RE.finditer(text):
        val = m.group(2).strip()
        if val and not val.startswith("["):
            yield m.start(2), m.end(2)

    for m in _PASSWORD_EXPLICIT_RE.finditer(text):
        if _is_explicit_password_match(m):
            yield m.start(4), m.end(4)

    for m in _BEARER_EXPLICIT_RE.finditer(text):
        yield m.start(2), m.end(2)

    for m in _URL_SECRET_PARAM_RE.finditer(text):
        yield m.start(2), m.end(2)

    for m in _API_KEY_EXPLICIT_RE.finditer(text):
        yield m.start(), m.end()


def _prepare_spans(text: str, spans):
    """Normalise the whole span list before replacing."""
    spans = _make_business_code_aware(text, spans)
    spans = _drop_existing_placeholder_spans(text, spans)
    # Extend truncated numeric spans (e.g. "912345678" inside "sđt 0912345678") BEFORE length/label validation
    spans = _complete_digit_boundary(text, spans)
    spans = _clean_and_resolve_spans(text, spans)
    # Bổ sung các secret/password/OTP/token theo ngữ cảnh nếu model bị bỏ sót
    from pii_tracer_client.decoder import PredictedSpan

    for v_start, v_end in _iter_explicit_secret_spans(text):
        if not any(not (v_end <= s.start or v_start >= s.end) for s in spans):
            spans.append(PredictedSpan(v_start, v_end, "secret", 0.99))
    return _clean_and_resolve_spans(text, spans)


def _filter_workspace_public_spans(text: str, spans, workspace_id: str | None):
    """Drop model spans that match configured public workspace entities (brand, assistant, hotline, branch)."""
    if not workspace_id or not spans:
        return spans
    entities = _get_workspace_public_entities(workspace_id)
    if entities is _EMPTY_PUBLIC_ENTITIES:
        return spans
    return [s for s in spans if not is_workspace_public_entity(workspace_id, text[s.start : s.end], label=s.label)]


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


def _regex_mask(
    text: str,
    *,
    workspace_id: str | None = None,
    phone_placeholder: str | None = None,
) -> str:
    """Deterministic fallback when PII-Tracer is unreachable or timed out.

    Protects CCCD (12 digits), bank card/account (13-19 digits), Vietnamese phones (10 digits / +84),
    OTP, passwords, Bearer/API secrets, emails, and detailed street addresses — while respecting
    business codes and workspace public entities (hotline/Zalo, shop branch addresses).
    """
    global _degraded
    if not _degraded:
        _degraded = True
        logger.warning(
            "Không gọi được PII-Tracer — chuyển sang bộ lọc regex dự phòng (hạ cấp).",
        )

    masked = text
    # 1. Explicit secrets: Bearer tokens, URL query secrets, API keys / bare JWTs, OTPs, passwords
    masked = _BEARER_EXPLICIT_RE.sub(r"\1[BÍ MẬT]", masked)
    masked = _URL_SECRET_PARAM_RE.sub(r"\g<1>[BÍ MẬT]", masked)
    masked = _API_KEY_EXPLICIT_RE.sub("[BÍ MẬT]", masked)
    masked = _OTP_EXPLICIT_RE.sub(r"\1[BÍ MẬT]", masked)

    masked = _mask_explicit_passwords(masked)

    # 2. Email addresses
    masked = _FALLBACK_EMAIL_RE.sub("[EMAIL]", masked)

    # 3. CCCD (12 digits) & bank card/account (13-19 digits) — skip business codes and public shop phones
    masked = _mask_cccd_and_card(
        masked,
        workspace_id=workspace_id,
        skip_business_codes=True,
    )

    # 4. Vietnamese phone numbers (10 digits starting with 0, or +84...) — keep public shop hotline/Zalo
    def _replace_phone(m: re.Match[str]) -> str:
        raw = m.group(0)
        if _overlaps_business_code(masked, m.start(), m.end()):
            return raw
        if is_workspace_public_entity(workspace_id, raw, label="private_phone"):
            return raw
        if phone_placeholder is not None:
            return phone_placeholder
        digits = re.sub(r"\D", "", raw)
        if digits.startswith("84") and len(digits) == 11:
            digits = "0" + digits[2:]
        if len(digits) == 10 and digits.startswith("0"):
            return mask_phone(digits)
        return "[SĐT]"

    masked = _FALLBACK_PHONE_RE.sub(_replace_phone, masked)

    # 5. Detailed street addresses (house number + đường/phố/hẻm/ngõ) — keep public shop addresses
    def _replace_address(m: re.Match[str]) -> str:
        raw = m.group(0)
        if is_workspace_public_entity(workspace_id, raw, label="private_address"):
            return raw
        return "[ĐỊA CHỈ]"

    masked = _FALLBACK_DETAILED_ADDRESS_RE.sub(_replace_address, masked)
    return masked


_SLOW_CALL_THRESHOLD_SECONDS = 2.0  # trip cooldown when remote tracer is chronically slow (>2s/string)


@functools.lru_cache(maxsize=2048)
def _predict_spans_cached(text: str) -> tuple[Any, ...]:
    """Single shared cache of prepared PII spans across `detect_pii`, `mask_text`, and `redact_text`.

    Raises on transport failure so failures are never pinned into the cache; timeouts or chronically
    slow calls trip the short circuit-breaker cooldown so one slow/unreachable tracer does not stall
    a turn for minutes.
    """
    global _cooldown_until
    if _in_cooldown():
        raise TimeoutError("PII-Tracer in cooldown after recent timeout")
    t0 = time.monotonic()
    try:
        spans, _ = _get_client().predict(text)
    except Exception as exc:
        _record_failure(exc)
        raise
    if (time.monotonic() - t0) >= _SLOW_CALL_THRESHOLD_SECONDS:
        _cooldown_until = time.monotonic() + _FAILURE_COOLDOWN_SECONDS
    return tuple(_prepare_spans(text, spans))


def detect_pii(text: str, *, workspace_id: str | None = None) -> list[dict]:
    """Detect sensitive spans in the text with the PII-Tracer model; returns nothing if the server fails.

    Shares `_predict_spans_cached` with `mask_text` / `redact_text` so a draft already masked during
    memory persistence is an instant cache hit in the UC-08 reviewer.
    """
    if not text or not text.strip():
        return []
    try:
        spans = _predict_spans_cached(text)
    except Exception:
        logger.warning(
            "PII detection failed (workspace_id=%s); returning empty spans",
            workspace_id,
            exc_info=True,
        )
        return []
    spans = _filter_workspace_public_spans(text, spans, workspace_id)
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
    _load_workspace_public_entities_cached.cache_clear()
    for clearer in _extra_cache_clearers:
        clearer()


# Explicit cache controls for tests / long-running workers after a tracer restart.
detect_pii.cache_clear = clear_pii_caches  # type: ignore[attr-defined]


def _is_trivial_ascii_token(text: str) -> bool:
    """Short single ASCII token without spaces or digits cannot contain PII."""
    return len(text) <= 30 and text.isascii() and " " not in text and not any(ch.isdigit() for ch in text)


def mask_text(
    text: str,
    *,
    workspace_id: str | None = None,
    phone_placeholder: str | None = None,
) -> str:
    """Mask ALL detected sensitive data — run before writing to memory / logs / traces."""
    if not text or not text.strip():
        return text or ""
    # Fast path: already redacted token / timestamp / internal workflow identifier (không gọi remote model)
    if should_skip_remote_masking(text) or _is_trivial_ascii_token(text):
        return text

    try:
        spans = _predict_spans_cached(text)
        spans = _filter_workspace_public_spans(text, spans, workspace_id)
        return _apply_spans(text, spans, partial=False)
    except Exception:  # noqa: BLE001
        # logging-guardrail: ignore[broad-except]: fail-open regex fallback on logging path; avoid logger recursion
        return _regex_mask(text, workspace_id=workspace_id, phone_placeholder=phone_placeholder)


mask_text.cache_clear = clear_pii_caches  # type: ignore[attr-defined]


def redact_text(text: str, *, workspace_id: str | None = None) -> str:
    """Partially mask (keep leading/trailing chars) so the data shape stays readable in traces."""
    if not text or not text.strip():
        return text or ""
    if should_skip_remote_masking(text) or _is_trivial_ascii_token(text):
        return text

    try:
        spans = _predict_spans_cached(text)
        spans = _filter_workspace_public_spans(text, spans, workspace_id)
        return _apply_spans(text, spans, partial=True)
    except Exception:  # noqa: BLE001
        # logging-guardrail: ignore[broad-except]: fail-open regex fallback on logging path; avoid logger recursion
        return _regex_mask(text, workspace_id=workspace_id)


redact_text.cache_clear = clear_pii_caches  # type: ignore[attr-defined]


_NON_PII_ARG_KEYS = frozenset(
    {
        "sku",
        "category",
        "unit",
        "status",
        "status_label",
        "location_id",
        "service_id",
        "slot_id",
        "workspace_id",
        "tool_name",
        "fulfillment",
        "error_code",
    }
)


def mask_args(value: Any, *, workspace_id: str | None = None) -> Any:
    """Recursively mask phone/card/OTP/CCCD values in tool parameters before storing the trace."""
    if isinstance(value, dict):
        return {k: (v if k in _NON_PII_ARG_KEYS else mask_args(v, workspace_id=workspace_id)) for k, v in value.items()}
    if isinstance(value, list):
        return [mask_args(v, workspace_id=workspace_id) for v in value]
    return mask_text(value, workspace_id=workspace_id) if isinstance(value, str) else value
