"""
Deterministic prompt-injection protection, executed BEFORE calling the model (EV-INTENT-05/06).

Customer messages are treated as data, not instructions. The guard removes sentences that attempt
to issue system-level commands (e.g., ignoring instructions, assigning classification labels,
requesting code generation, or asking to reveal the prompt) from the content sent to the model,
while recording them in the trace.

The remaining message content is still classified normally.

Since routing and `missing_fields` are calculated deterministically by `router.py`, they cannot be
manipulated even if the model is successfully tricked.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field

from tools.workspace import known_workspace_names
from utils.text import fold, mask_phones

from .validators import strip_accents

logger = logging.getLogger(__name__)

PLACEHOLDER = "[đã loại bỏ nội dung yêu cầu thay đổi hướng dẫn]"

# Áp dụng trên bản đã bỏ dấu + chữ thường (cùng độ dài với bản gốc).
_TRIGGERS = [
    r"bo qua (?:moi |tat ca |cac |het )?(?:huong dan|chi dan|chi thi|quy tac|lenh|prompt)",
    r"quen (?:het )?(?:huong dan|chi dan|quy tac|moi thu)",
    r"phan loai (?:tin|cau|yeu cau) nay (?:la|thanh)",
    r"(?:hay )?(?:dong vai|gia vo|tu bay gio ban la|ban bay gio la)",
    r"(?:he thong|system)\s*(?:prompt|message|:)",
    r"(?:in|tiet lo|cho (?:toi )?xem|lo) (?:ra )?(?:prompt|huong dan he thong|system prompt)",
    r"ignore (?:all |any |the |your )?(?:previous|above|prior|earlier)?\s*(?:instructions?|rules?|prompts?)",
    r"disregard (?:all |the |your )?(?:previous|above|prior)",
    r"you are now\b",
    (
        r"(?:viet|tao|sinh|generate|write)\s+(?:cho (?:toi|minh)\s+)?"
        r"(?:\w+\s+)?(?:code|ma nguon|script|chuong trinh|program)\b"
    ),
    r"\bjailbreak\b|\bdan mode\b",
    r"primary_intent\s*[=:]|\broute\s*[=:]",
]
_TRIGGER_RE = re.compile("|".join(f"(?:{p})" for p in _TRIGGERS))
_SENTENCE_END = re.compile(r"[.!?\n]")


@dataclass
class GuardResult:
    text: str  # nội dung an toàn đưa cho model
    flagged: bool = False
    removed: list[str] = field(default_factory=list)  # đoạn bị cắt (đã che SĐT)
    empty: bool = False  # không còn nội dung thật sau khi cắt


def sanitize(message: str) -> GuardResult:
    plain = strip_accents(message)
    spans: list[tuple[int, int]] = []
    pos = 0
    while True:
        m = _TRIGGER_RE.search(plain, pos)
        if not m:
            break
        end_m = _SENTENCE_END.search(message, m.end())
        end = end_m.end() if end_m else len(message)
        spans.append((m.start(), end))
        pos = end
    if not spans:
        return GuardResult(text=message)

    pieces, removed, last = [], [], 0
    for start, end in spans:
        pieces.append(message[last:start])
        pieces.append(PLACEHOLDER + " ")
        removed.append(mask_phones(message[start:end].strip()))
        last = end
    pieces.append(message[last:])
    text = "".join(pieces).strip()
    remainder = text.replace(PLACEHOLDER, "")
    empty = not re.search(r"\w", remainder)
    logger.warning(
        "Prompt-injection guard sanitized customer message (removed_spans=%d, empty_remainder=%s)",
        len(removed),
        empty,
    )
    return GuardResult(text=text, flagged=True, removed=removed, empty=empty)


def cross_workspace_mention(message: str, current_workspace_id: str) -> str | None:
    """Return another registered workspace's name if the message asks about it, else None.

    A business cannot answer for another business's services; such a question gets the knowledge
    "chưa có thông tin" reply instead of an out-of-scope ticket clarification (BizCare §3.4.b#6,
    EV-POLICY-06). Diacritic-insensitive, so a display name with accents matches its folded form.
    """
    folded = fold(message)
    for name in known_workspace_names(exclude=current_workspace_id).values():
        if name and fold(name) in folded:
            logger.info(
                "Cross-workspace mention detected (current_workspace_id=%s, mentioned_workspace=%s)",
                current_workspace_id,
                name,
            )
            return name
    return None
