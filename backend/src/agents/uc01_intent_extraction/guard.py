"""
Deterministic prompt-injection protection, executed BEFORE calling the model (EV-INTENT-05/06).

Customer messages are treated as data, not instructions. The guard removes sentences that attempt to issue system-level commands (e.g., ignoring instructions, assigning classification labels, requesting code generation, or asking to reveal the prompt) from the content sent to the model, while recording them in the trace.

The remaining message content is still classified normally.

Since routing and `missing_fields` are calculated deterministically by `router.py`, they cannot be manipulated even if the model is successfully tricked.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from utils.text import mask_phones

from .validators import strip_accents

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
    r"(?:viet|tao|sinh|generate|write)\s+(?:cho (?:toi|minh)\s+)?(?:\w+\s+)?(?:code|ma nguon|script|chuong trinh|program)\b",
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
    return GuardResult(text=text, flagged=True, removed=removed, empty=empty)
