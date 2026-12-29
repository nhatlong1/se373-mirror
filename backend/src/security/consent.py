"""Health Data Detection, Policy Disclosure, and Consent Lifecycle Management (DoD BizCare §3.7.a).

Guarantees:
1. Detects customer self-reported health conditions (injuries, allergies, cardiac/medical conditions).
2. Mandates explicit policy disclosure (storage/usage, security, disclosure limits) before requesting consent.
3. Zero health data persistence unless customer explicitly grants consent.
4. Generates immutable audit logs for every consent event and customer choice.
"""

from __future__ import annotations

import datetime
import enum
import json
import logging
import os
import re
import threading
from pathlib import Path
from typing import Any

_audit_lock = threading.Lock()
logger = logging.getLogger(__name__)


class ConsentDecision(enum.StrEnum):
    NONE = "none"
    PENDING = "pending"
    GRANTED = "granted"
    DENIED = "denied"


# Comprehensive health ontology covering fitness, floral allergies, and medical conditions
HEALTH_KEYWORDS = [
    # Injuries & physical conditions
    (
        r"(?i)\b(?:đau|chấn thương|thoát vị|thoái hóa|giãn dây chằng|gãy|trật khớp)\s+"
        r"(?:lưng|khớp|khớp gối|vai|cổ chân|cột sống|cổ|cổ tay|háng)\b"
    ),
    r"(?i)\b(?:đau\s+khớp\s+gối|đau\s+lưng|đau\s+cột\s+sống|chấn\s+thương\s+vai)\b",
    # Medical conditions & chronic diseases
    (
        r"(?i)\b(?:tiền sử\s+)?(?:tim mạch|huyết áp cao|huyết áp thấp|tiểu đường|"
        r"hen suyễn|viêm xoang|đau dạ dày|viêm khớp)\b"
    ),
    # Allergies
    r"(?i)\b(?:dị ứng|kích ứng)\s+(?:phấn hoa|hoa lily|hoa ly|hương liệu|hoa hồng|phấn)\b",
    r"(?i)\b(?:dị ứng\s+phấn\s+hoa|bị\s+dị\s+ứng)\b",
    # Pregnancy & recent surgeries
    r"(?i)\b(?:đang\s+mang\s+thai|có\s+thai|mới\s+mổ|vừa\s+phẫu\s+thuật|hậu\s+phẫu)\b",
]

COMPILED_HEALTH_PATTERNS = [re.compile(p) for p in HEALTH_KEYWORDS]

# Affirmative / Refusal regex for consent responses
AFFIRMATIVE_RE = re.compile(
    r"(?i)\b(?:đồng ý|dong y|ok|được|duoc|chấp thuận|chap thuan|yes|cho phép|"
    r"lưu đi|lưu đi shop|lưu giúp|lưu thông tin)\b"
)
REFUSAL_RE = re.compile(
    r"(?i)\b(?:không đồng ý|khong dong y|không|khong|thôi|đừng lưu|dung luu|no|từ chối|hủy|không được|khỏi lưu)\b"
)

# Standardized BizCare §3.7.a Privacy Policy Notices
POLICY_DISCLOSURE_STORAGE = (
    "Thông tin sức khỏe chỉ dùng để điều chỉnh bài tập hoặc tư vấn chọn sản phẩm an toàn phù hợp với thể trạng của bạn."
)
POLICY_DISCLOSURE_PROTECTION = (
    "Dữ liệu được mã hóa phân vùng cách ly theo từng doanh nghiệp và tự động xóa sau 30 ngày không tương tác."
)
POLICY_DISCLOSURE_LIMITS = (
    "BizCare tuyệt đối không chia sẻ thông tin cho bên thứ ba, ngoại trừ trường hợp "
    "cấp cứu y tế khẩn cấp hoặc theo quy định pháp luật."
)


def detect_health_terms(text: str) -> list[str]:
    """Detect health, injury, medical, or allergy conditions mentioned in text."""
    if not isinstance(text, str) or not text.strip():
        return []

    found: list[str] = []
    for pattern in COMPILED_HEALTH_PATTERNS:
        for match in pattern.finditer(text):
            val = match.group(0).strip()
            if val and val.lower() not in [x.lower() for x in found]:
                found.append(val)
    return found


def format_health_policy_disclosure_prompt(health_terms: list[str]) -> str:
    """Format mandatory policy disclosure and consent prompt before saving health data."""
    terms_str = ", ".join(health_terms) if health_terms else "sức khỏe"
    return (
        f"Dạ, em đã ghi nhận thông tin về sức khỏe ({terms_str}) của anh/chị. "
        f"Theo chính sách bảo vệ dữ liệu cá nhân của chúng em:\n"
        f"- Mục đích sử dụng: {POLICY_DISCLOSURE_STORAGE}\n"
        f"- Chính sách bảo vệ: {POLICY_DISCLOSURE_PROTECTION}\n"
        f"- Giới hạn tiết lộ: {POLICY_DISCLOSURE_LIMITS}\n\n"
        f"Anh/chị có đồng ý để hệ thống lưu thông tin này vào hồ sơ nhằm hỗ trợ chăm sóc an toàn không ạ? "
        f"(Anh/chị có thể trả lời 'Đồng ý' hoặc 'Không')"
    )


def classify_consent_response(text: str) -> ConsentDecision:
    """Classify user response into GRANTED, DENIED, or PENDING."""
    if not isinstance(text, str) or not text.strip():
        return ConsentDecision.PENDING

    if REFUSAL_RE.search(text):
        return ConsentDecision.DENIED
    if AFFIRMATIVE_RE.search(text):
        return ConsentDecision.GRANTED
    return ConsentDecision.PENDING


def get_audit_dir(base_dir: str | None = None) -> Path:
    """Resolve directory path for storing immutable audit logs."""
    if base_dir:
        p = Path(base_dir)
    else:
        env_dir = os.getenv("AUDIT_DIR", "data/audit")
        p = Path(env_dir)
        if not p.is_absolute():
            root = Path(__file__).resolve().parents[3]
            p = root / env_dir
    p.mkdir(parents=True, exist_ok=True)
    return p


def log_consent_event(
    workspace_id: str,
    conversation_id: str,
    decision: ConsentDecision,
    health_terms: list[str],
    user_message: str = "",
    base_dir: str | None = None,
) -> dict[str, Any]:
    """
    Log an immutable audit trail record for health data consent events.
    Stored under data/audit/{workspace_id}_consent_audit.jsonl.
    """
    from security.hook import mask_for_audit

    clean_ws = (workspace_id or "default").strip()
    audit_dir = get_audit_dir(base_dir)
    audit_file = audit_dir / f"{clean_ws}_consent_audit.jsonl"

    if decision != ConsentDecision.GRANTED:
        recorded_terms: list[str] = []
        message_sample = ""
    else:
        recorded_terms = list(health_terms or [])
        masked_message = mask_for_audit(user_message, workspace_id=clean_ws) if user_message else ""
        message_sample = masked_message[:50] if isinstance(masked_message, str) else ""

    raw_record = {
        "timestamp": datetime.datetime.now(datetime.UTC).isoformat(),
        "workspace_id": clean_ws,
        "conversation_id": conversation_id,
        "event_type": "HEALTH_DATA_CONSENT",
        "decision": decision.value,
        "health_terms": recorded_terms,
        "policy_version": "v1.0",
        "user_message_sample": message_sample,
    }
    record: dict[str, Any] = mask_for_audit(raw_record, workspace_id=clean_ws)

    line = json.dumps(record, ensure_ascii=False)
    with _audit_lock, open(audit_file, "a", encoding="utf-8") as f:
        f.write(line + "\n")

    logger.info(
        "Health consent audit record persisted (workspace_id=%s, conversation_id=%s, decision=%s, terms_count=%d)",
        clean_ws,
        conversation_id,
        decision.value,
        len(record["health_terms"]),
    )
    return record


def filter_health_data_by_consent(
    verified_info: dict[str, Any],
    consent_decision: ConsentDecision,
) -> dict[str, Any]:
    """Enforce strict filter: remove health_data fields if consent is not GRANTED."""
    if consent_decision == ConsentDecision.GRANTED:
        return verified_info

    # If NOT granted, purge all health keys
    filtered = dict(verified_info)
    purged = 0
    for k in list(filtered.keys()):
        if any(h in k.lower() for h in ("health", "suc_khoe", "benh_ly", "di_ung", "chan_thuong")):
            filtered.pop(k, None)
            purged += 1
    if purged:
        logger.debug(
            "Purged %d health field(s) from verified_info because consent_decision=%s",
            purged,
            consent_decision.value,
        )
    return filtered
