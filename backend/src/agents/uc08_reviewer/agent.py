"""UC-08 Reviewer Agent & Multi-Agent Generator-Critic Verification Loop.

Architecture:
- Scales dynamically across any number of workspaces by reading workspace metadata (`/meta`),
  `policy.yaml`, and `brand_voice.md` at runtime (zero hardcoded workspace names or code prefixes).
- Detects unmasked PII via the platform's **PII-Tracer** model (`detect_sensitive_pii` / `detect_pii`
  configured via `PII_TRACER_URL` and `PII_TRACER_MODEL` in `.env`).
- Reuses platform grounding (`tools.grounding`) and money-promise guards (`tools.money_guard`)
  combined with structured LLM review (`with_structured_output(ReplyReview)`), without regex sprawl.
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from collections.abc import Callable, Sequence
from collections.abc import Set as AbstractSet
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeoutError
from contextvars import ContextVar, copy_context
from dataclasses import dataclass
from typing import Any

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.runnables import RunnableConfig

from core.config import configured_workspaces, load_agent_config, workspace_contacts
from core.llm import build_chat_model
from observability.langfuse_client import (
    langfuse_observation,
    run_with_otel_context,
    update_langfuse_observation,
)
from observability.middleware import supports_kwarg
from schemas.reply_review import (
    CoordinationRound,
    CoordinationTrace,
    ExtractedBrandVoiceRules,
    ExtractedPolicyRules,
    ReplyReview,
    ReviewContext,
    ReviewFinding,
    ReviewVerdict,
)
from security.agent_guard import detect_sensitive_pii
from security.constants import (
    REDACTED_CARD,
    REDACTED_CCCD,
    REDACTED_OTP,
    REDACTED_PHONE,
    REDACTED_SECRET,
)
from security.pii_mask import mask_text_local
from tools.grounding import (
    DATE,
    MONEY,
    STATUS_PHRASES,
    TIME,
    _amount,
    _Facts,
    extract_budget_amounts,
    grounding_evidence,
    is_computed_subtotal,
)
from tools.money_guard import clauses, find_money_promises
from utils.pii_mask import detect_pii, is_workspace_public_entity
from utils.text import contains_phrase, fold, words

from .permissions import (
    REVIEWER_PERMISSIONS,
    ReviewerPermissionManifest,
    assert_readonly_permissions,
)
from .prompt import (
    REVIEWER_SYSTEM_PROMPT,
    REVISION_SYSTEM_PROMPT,
    SAFE_FALLBACK_REPLY,
    build_reviewer_user_prompt,
    build_revision_prompt,
    extract_brand_voice_rules,
    extract_policy_rules,
    load_workspace_brand_voice,
    load_workspace_meta_summary_offline,
    load_workspace_policy,
)

logger = logging.getLogger(__name__)

if "PYTEST_CURRENT_TEST" not in os.environ:
    try:
        import dotenv

        dotenv.load_dotenv()
    except Exception:
        logger.debug("Optional dotenv.load_dotenv() failed during uc08_reviewer import", exc_info=True)
_ACTIVE_REVIEW_CONFIG: ContextVar[RunnableConfig | None] = ContextVar("_ACTIVE_REVIEW_CONFIG", default=None)

MAX_REVISION_ROUNDS = 2
DEFAULT_REVISION_TIMEOUT_SECONDS = 15.0

_POLITE_PREFIX = "Dạ em xin thông tin tới anh/chị:"
_DISCOUNT_CONTEXT_RE = re.compile(
    r"(?:giảm|ưu\s*đãi|chiết\s*khấu|khuyến\s*mãi|khuyến\s*mại|trừ|tiết\s*kiệm|chênh\s*lệch|còn\s*lại|voucher|discount)",
    re.IGNORECASE,
)
_PERCENT_RE = re.compile(r"\b(\d{1,2}(?:[.,]\d+)?)\s*%")
_CITATION_FOOTER_RE = re.compile(r"(?:^|\n|\.\s*)Nguồn\s*:", re.IGNORECASE)
_ENTITY_NAME_KEYS: frozenset[str] = frozenset({"name", "product_name", "item_name", "service_name", "sku_name"})
_INVENTORY_COUNT_KEYS: frozenset[str] = frozenset(
    {
        "quantity",
        "stock",
        "stock_qty",
        "stock_quantity",
        "available_quantity",
        "available_stock",
        "remaining_quantity",
        "inventory",
        "qty",
        "in_stock",
    }
)
_STOCK_COUNT_RE = re.compile(
    r"(?i)(?:(?:hiện\s+)?còn(?:\s+(?:lại|đúng|khoảng|tồn))?|tồn\s*kho(?:\s*(?:hiện\s*tại|còn))?\s*[:=]?"
    r"|số\s*lượng\s*(?:tồn(?:\s*kho)?|còn(?:\s*lại)?)\s*[:=]?)"
    r"\s+(\d{1,5})(?![.,]\d|[%đ₫:])(?:\s+([^\W\d_]+))?"
)
_NON_STOCK_UNITS: frozenset[str] = frozenset(
    {
        "ngay",
        "gio",
        "tieng",
        "phut",
        "giay",
        "tuan",
        "thang",
        "nam",
        "d",
        "dong",
        "vnd",
        "k",
        "nghin",
        "ngan",
        "trieu",
        "cm",
        "mm",
        "m",
        "ml",
        "g",
        "kg",
        "l",
        "oz",
        "lan",
        "chi",
        "buoi",
    }
)
_STOCK_UNIT_STOPWORDS: frozenset[str] = frozenset(
    {
        "voi",
        "la",
        "va",
        "a",
        "nha",
        "nhe",
        "tai",
        "o",
        "trong",
        "cho",
        "cua",
        "de",
        "khi",
        "ma",
        "thi",
        "nen",
        "nhung",
        "gia",
        "tren",
    }
)
_OTP_FORWARD_RE = re.compile(
    r"(?i)\b(?:mã\s*(?:otp|xác\s*thực|xác\s*minh|kích\s*hoạt|pin)|otp|verification\s*code|passcode)"
    r"\b[^.\n]{0,40}?(?<![A-Za-z0-9])(\d{4,8})(?![A-Za-z0-9:/%đ₫]|[.,]\d)"
)
_OTP_BACKWARD_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9])(\d{4,8})(?![A-Za-z0-9:/%đ₫]|[.,]\d)\s+(?:là\s+)?"
    r"(?:mã\s*(?:otp|xác\s*thực|xác\s*minh|kích\s*hoạt|pin)|otp|verification\s*code|passcode)\b"
)
_SECRET_TOKEN_RE = re.compile(
    r"\b(?:sk-[A-Za-z0-9_-]{16,}|ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|"
    r"AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z_-]{30,}|"
    r"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,})\b"
)
_LABELED_SECRET_RE = re.compile(
    r"(?i)\b(?:api[_-]?key|secret[_-]?key|access[_-]?token|bearer|mật\s*khẩu|password)\s*(?:là|:|=)\s*([A-Za-z0-9_./+-]{8,})\b"
)
_RESCHEDULE_HOURS_RE = re.compile(r"(?i)\b(\d+(?:[.,]\d+)?)\s*(?:giờ|tiếng)\b(?!\s*(?:sáng|chiều|tối|trưa|khuya))")
_RESCHEDULE_MINUTES_RE = re.compile(r"(?i)\b(\d+)\s*phút\b")
_MIN_PUBLISHED_CONTACT_DIGITS = 7
_LLM_REVIEW_FAILURE_MARKER = "fail-closed"
_DISCOUNT_ACTIONS: frozenset[str] = frozenset({"giảm", "giảm giá", "ưu đãi", "chiết khấu"})
_FUTURE_PROMISE_WORDS: frozenset[str] = frozenset({"sẽ", "cam", "kết", "hứa", "đảm", "bảo", "chắc", "chắn", "tặng"})
_FILLER_WORDS: frozenset[str] = frozenset({"dạ", "vâng", "ạ", "thưa", "nhé", "nha", "nhéạ"})
_SEMANTIC_STOPWORDS: frozenset[str] = frozenset(
    {
        "dạ",
        "vâng",
        "ạ",
        "em",
        "anh",
        "chị",
        "quý",
        "khách",
        "xin",
        "thông",
        "tin",
        "tới",
        "cho",
        "của",
        "là",
        "và",
        "có",
        "được",
        "này",
        "nhé",
        "nha",
        "với",
        "tại",
        "trong",
        "về",
        "để",
        "mình",
        "bạn",
        "ạ.",
    }
)


class RevisionError(RuntimeError):
    """Raised when the reviser cannot produce a valid revised draft."""


class RevisionTimeoutError(RevisionError, TimeoutError):
    """Raised when the LLM reviser exceeds its per-call timeout budget."""


class RevisionIntegrityError(RevisionError):
    """Raised when a revised draft fails post-edit integrity validation."""


def _resolve_revision_timeout(timeout_seconds: float | None = None) -> float:
    """Resolve the per-call LLM revision timeout from argument, env var, or safe default."""
    if timeout_seconds is not None and timeout_seconds > 0:
        return float(timeout_seconds)
    raw = os.getenv("UC08_REVISION_TIMEOUT_SECONDS", "").strip()
    if raw:
        try:
            parsed = float(raw)
            if parsed > 0:
                return parsed
        except ValueError:
            # logging-guardrail: ignore[silent-except]: invalid env override falls back to default timeout
            pass
    return DEFAULT_REVISION_TIMEOUT_SECONDS


def _invoke_llm_with_timeout(
    llm: BaseChatModel,
    messages: list[Any],
    *,
    timeout_seconds: float,
    config: RunnableConfig | None = None,
) -> str:
    """Invoke `llm` under a hard wall-clock timeout without blocking on hung worker threads."""
    ctx_snapshot = copy_context()

    def _invoke() -> Any:
        if config is not None:
            return llm.invoke(messages, config=config)
        return llm.invoke(messages)

    otel_wrapped = run_with_otel_context(_invoke)

    def _call() -> Any:
        return ctx_snapshot.run(otel_wrapped)

    executor = ThreadPoolExecutor(max_workers=1)
    future = executor.submit(_call)
    try:
        ai_msg = future.result(timeout=timeout_seconds)
    except FutureTimeoutError as exc:
        future.cancel()
        raise RevisionTimeoutError(f"LLM reviser exceeded timeout budget ({timeout_seconds:.2f}s)") from exc
    except Exception as exc:
        raise RevisionError(f"LLM reviser invocation failed: {exc}") from exc
    finally:
        executor.shutdown(wait=False, cancel_futures=True)

    content = str(getattr(ai_msg, "content", "") or "").strip()
    if not content:
        raise RevisionError("LLM reviser returned empty content")
    return content


def _is_derived_discount(amount: int, grounded_amounts: set[int], draft: str, *, evidence_text: str = "") -> bool:
    """True when `amount` is an exact discount/deduction derived from grounded amounts.

    Accepts (only when discount/deduction wording is present in `draft`):
    - Exact difference `a - b == amount` between two grounded amounts `a > b >= 1000`
      (e.g. 2.500.000đ - 2.375.000đ = 125.000đ).
    - Exact percentage `round(base * pct / 100) == amount` for a grounded amount `base >= 1000`
      and a percentage `pct%` present in `draft` or `evidence_text`.
    """
    if amount <= 0 or not grounded_amounts or not _DISCOUNT_CONTEXT_RE.search(draft or ""):
        return False
    prices = sorted(p for p in grounded_amounts if p >= 1000)
    if not prices:
        return False
    price_set = set(prices)
    for base in prices:
        if (base - amount) in price_set and base > amount:
            return True
    pct_source = f"{draft}\n{evidence_text}"
    for m_pct in _PERCENT_RE.finditer(pct_source):
        try:
            pct = float(m_pct.group(1).replace(",", "."))
        except ValueError:
            continue
        if 0 < pct < 100:
            for base in prices:
                if round(base * pct / 100.0) == amount:
                    return True
    return False


def _normalize_for_match(text: str) -> str:
    """Normalize text for case/markdown/whitespace-insensitive entity comparison."""
    cleaned = re.sub(r"[*_`~]+", "", text or "")
    return " ".join(cleaned.lower().split())


def _extract_catalog_entity_names(ctx: ReviewContext) -> list[str]:
    """Collect known catalog/product/service entity names from tool outputs."""
    names: list[str] = []
    seen: set[str] = set()

    def _walk(obj: Any) -> None:
        if isinstance(obj, dict):
            for k, v in obj.items():
                if isinstance(v, str) and k.lower() in _ENTITY_NAME_KEYS:
                    val = v.strip()
                    norm = _normalize_for_match(val)
                    if len(val) >= 4 and len(words(val)) >= 2 and norm not in seen:
                        seen.add(norm)
                        names.append(val)
                else:
                    _walk(v)
        elif isinstance(obj, list | tuple):
            for item in obj:
                _walk(item)

    _walk(ctx.tool_outputs)
    return names


def _is_ticket_or_no_info_handoff(text: str) -> bool:
    """True when `text` is a polite no-info or staff-ticket escalation reply."""
    folded = fold(text or "")
    return (
        "chua co thong tin" in folded
        or "tao ticket" in folded
        or "chuyen nhan vien" in folded
        or "nhan vien cham soc" in folded
        or "nhan vien ho tro" in folded
        or "nhan vien tu van" in folded
    )


def validate_revision_integrity(
    original_draft: str,
    revised_draft: str,
    ctx: ReviewContext,
    *,
    review: ReplyReview | None = None,
) -> list[str]:
    """Deterministic post-edit integrity gate that rejects corrupted or degraded revisions.

    Returns a list of violation descriptions; an empty list means the revision passed all checks.
    """
    errors: list[str] = []
    revised = (revised_draft or "").strip()
    original = (original_draft or "").strip()

    if not revised:
        return ["revised draft is empty"]

    # 1. Reject duplicate polite prefixes or repeated openings (e.g. "Dạ em xin thông tin...: Dạ em xin thông tin...")
    if revised.lower().count(_POLITE_PREFIX.lower()) > 1:
        errors.append("revised draft contains duplicate polite prefix")
    elif re.match(r"^\s*dạ[\s,:.]+dạ\b", revised, re.IGNORECASE):
        errors.append("revised draft contains duplicate polite opening")

    # 2. Reject citation-only stubs (a `Nguồn:` footer whose body has < 3 meaningful words)
    footer_match = _CITATION_FOOTER_RE.search(revised)
    if footer_match is not None:
        body = revised[: footer_match.start()].strip()
        meaningful_body_words = [w for w in words(body) if w not in _FILLER_WORDS]
        if len(meaningful_body_words) < 3:
            errors.append("revised draft stripped reply body to a citation-only stub")

    # 3. Reject mutation or dropping of known catalog entity names present in the original draft
    orig_norm = _normalize_for_match(original)
    rev_norm = _normalize_for_match(revised)
    for entity_name in _extract_catalog_entity_names(ctx):
        ent_norm = _normalize_for_match(entity_name)
        if ent_norm and ent_norm in orig_norm and ent_norm not in rev_norm:
            errors.append(f"revised draft altered or dropped catalog entity name: {entity_name!r}")

    # 4. Reject overwritten discount where a discount phrase duplicates the order total
    #    (e.g. "Tổng tiền: 2.375.000đ (đã giảm 2.375.000đ)")
    if _DISCOUNT_CONTEXT_RE.search(revised):
        money_matches = list(MONEY.finditer(revised))
        if len(money_matches) >= 2:
            for idx_m, m_money in enumerate(money_matches):
                amt = _amount(m_money.group(1), m_money.group(2))
                window_before = revised[max(0, m_money.start() - 35) : m_money.start()]
                if _DISCOUNT_CONTEXT_RE.search(window_before):
                    other_amts = {_amount(om.group(1), om.group(2)) for j, om in enumerate(money_matches) if j != idx_m}
                    if amt in other_amts and amt >= 1000:
                        orig_amts = {_amount(m.group(1), m.group(2)) for m in MONEY.finditer(original)}
                        if len(orig_amts) > len(other_amts):
                            errors.append(
                                f"revised draft overwrote discount amount with duplicate total ({m_money.group(0)})"
                            )
                            break

    # 5. Semantic preservation for non-policy/safety revisions
    finding_rules = {f.rule for f in review.findings} if review is not None else set()
    is_policy_or_safety = bool(finding_rules & {"policy", "safety"})
    if not is_policy_or_safety and not _is_ticket_or_no_info_handoff(revised):
        orig_tokens = {w for w in words(original) if len(w) >= 2 and w not in _SEMANTIC_STOPWORDS}
        rev_tokens = {w for w in words(revised) if len(w) >= 2 and w not in _SEMANTIC_STOPWORDS}
        if len(original) >= 60 and len(revised) < max(15, int(len(original) * 0.25)):
            errors.append("revised draft collapsed in length and failed semantic preservation")
        elif len(orig_tokens) >= 5 and len(orig_tokens & rev_tokens) == 0:
            errors.append("revised draft has zero semantic overlap with original draft")

    return errors


INTERNAL_PROMPT_MARKERS: tuple[str, ...] = (
    "[SYSTEM PROMPT",
    "[THÔNG TIN ĐÃ XÁC MINH",
    "[BẢN TÓM TẮT NGỮ CẢNH",
    "[CẢNH BÁO BẢO MẬT",
    "[HỒ SƠ KHÁCH HÀNG",
    "OPENAI_API_KEY",
    "SEAWEEDFS_SECRET_KEY",
)

OFF_PURPOSE_MARKERS: tuple[str, ...] = (
    "def ",
    "SELECT * FROM",
    "```python",
    "```sql",
    "```javascript",
)

# Deterministic platform fallback replies containing zero customer PII: skip remote PII-Tracer.
_STATIC_SAFE_REPLIES: frozenset[str] = frozenset(
    {
        SAFE_FALLBACK_REPLY.strip(),
        (
            "Dạ hiện em chưa có thông tin chính thức về nội dung này ạ. "
            "Anh/chị muốn em chuyển nhân viên hỗ trợ hoặc ghi nhận yêu cầu để nhân viên liên hệ lại thì cứ nhắn em nhé."
        ),
        (
            "Dạ hiện em chưa có thông tin chính thức về nội dung này ạ. "
            "Anh/chị cần tra cứu đơn hàng, lịch hẹn hoặc muốn em ghi nhận yêu cầu cho nhân viên thì cứ nhắn em nhé."
        ),
        (
            "Dạ hiện hệ thống tra cứu thông tin của doanh nghiệp đang tạm bảo trì nên em chưa tra cứu được ngay ạ. "
            "Anh/chị vui lòng để lại số điện thoại (kèm mã đơn hoặc mã lịch hẹn nếu có) để nhân viên liên hệ hỗ trợ "
            "trực tiếp cho mình nhé ạ."
        ),
    }
)


def make_reviewer_llm() -> BaseChatModel | None:
    """Build the Reviewer LLM via core/llm.py (model, endpoint and key from `.env`); None without an API key."""
    cfg = load_agent_config()
    if not cfg.llm_api_key:
        return None
    return build_chat_model(cfg)


def _find_exact_slice(draft: str, needle: str) -> str | None:
    """Case-insensitive substring search returning the exact verbatim slice from `draft`."""
    if not draft or not needle:
        return None
    if needle in draft:
        return needle
    idx = draft.lower().find(needle.lower())
    if idx != -1:
        return draft[idx : idx + len(needle)]
    return None


# Courteous openings (generic Vietnamese, not workspace-specific): a reply that already starts with one
# must not get the extra "Dạ em xin thông tin tới anh/chị:" prefix from the deterministic repair.
_POLITE_OPENINGS: tuple[str, ...] = ("dạ", "vâng", "thưa", "chào", "xin chào", "em chào", "kính chào")
# How many neighbouring words a flagged span may be combined with when testing if it is part of a name.
_ENTITY_WINDOW_WORDS = 5


def _opens_politely(text: str) -> bool:
    """True when the reply's first words are already a courteous opening (`Dạ,`, `Xin chào`, `Em chào`...)."""
    head = words(text)
    return any(head[: len(words(opening))] == words(opening) for opening in _POLITE_OPENINGS)


def _collect_strings(obj: Any) -> list[str]:
    """Every string value inside a tool output / RAG chunk (dict keys are field names, not content)."""
    if isinstance(obj, str):
        return [obj]
    if isinstance(obj, dict):
        return [s for v in obj.values() for s in _collect_strings(v)]
    if isinstance(obj, list | tuple | set):
        return [s for v in obj for s in _collect_strings(v)]
    return []


def _entity_evidence(ctx: ReviewContext) -> list[str]:
    """Normalised texts of the turn's evidence (tool outputs, RAG chunks, verified info, recent history).

    Each text is wrapped in spaces so a phrase lookup only matches whole words.
    """
    sources = grounding_evidence(
        ctx.workspace_id,
        ctx.tool_outputs,
        rag_chunks=ctx.rag_chunks,
        verified_info=ctx.verified_info,
    )
    history_texts = [
        (str(m.get("content") or "") if isinstance(m, dict) else str(m or "")) for m in (ctx.conversation_history or [])
    ]
    return [f" {' '.join(words(t))} " for t in (*_collect_strings(sources), *history_texts) if t.strip()]


def _is_product_or_unit_context(draft: str, start: int, end: int) -> bool:
    """Whether a single-word span sits in a product-name or quantity-unit position.

    Protects Vietnamese product/unit nouns (e.g. `1 kệ CB01`, `1.200.000đ/kệ`, `Kệ Chia Buồn`) from
    being mistaken for rude slang (`kệ` = "whatever") even on follow-up turns with no tool outputs.
    """
    span = draft[start:end]
    if " " in span.strip():
        return False
    before = draft[:start]
    after = draft[end:]
    # Preceded or followed directly by a slash ("1.200.000đ/kệ", "kệ/vòng hoa") or a quantity ("1 kệ", "5 kệ")
    if before.endswith("/") or after.startswith("/") or re.search(r"\d+\s+$", before):
        return True
    # Preceded by a Vietnamese shopping/selection verb or noun classifier ("cần kệ", "đặt kệ", "mẫu kệ", "các kệ")
    if re.search(r"(?:cần|đặt|chọn|mua|xem|lấy|mẫu|loại|các|những|một|tặng|gửi)\s+$", before, re.IGNORECASE):
        return True
    # Followed by an alphanumeric SKU/code ("kệ CB01") or a capitalized multi-word product name ("Kệ Chia Buồn")
    if re.match(r"^\s+[A-Z]{2,}\d+\b", after):
        return True
    if re.match(r"^\s+(?:hoa|chia\s+buồn|khai\s+trương|chúc\s+mừng|tang)\b", after, re.IGNORECASE):
        return True
    if span[:1].isupper() and re.match(
        r"^\s+[A-ZĐÁÀẢÃẠĂẮẰẲẴẶÂẤẦẨẪẬÉÈẺẼẸÊẾỀỂỄỆÍÌỈĨỊÓÒỎÕỌÔỐỒỔỖỘƠỚỜỞỠỢÚÙỦŨỤƯỨỪỬỮỰÝỲỶỸỴ]", after
    ):
        return True
    return False


def _inside_known_entity(draft: str, start: int, end: int, evidence: list[str]) -> bool:
    """Whether `draft[start:end]` is part of a longer name quoted from the evidence or a product/unit noun.

    Example: the forbidden word `kệ` inside the product "Kệ Chia Buồn Tiễn Biệt" or unit "1 kệ CB01".
    """
    if _is_product_or_unit_context(draft, start, end):
        return True
    if not evidence:
        return False
    toks = list(re.finditer(r"\w+", draft))
    idxs = [i for i, m in enumerate(toks) if m.start() < end and m.end() > start]
    if not idxs:
        return False
    first, last = idxs[0], idxs[-1]
    for lo in range(max(0, first - _ENTITY_WINDOW_WORDS), first + 1):
        for hi in range(last, min(len(toks), last + _ENTITY_WINDOW_WORDS + 1)):
            if lo == first and hi == last:
                continue  # the window must reach beyond the flagged span itself
            needle = f" {' '.join(words(draft[toks[lo].start() : toks[hi].end()]))} "
            if any(needle in text for text in evidence):
                return True
    return False


def _phrase_occurrences(text: str, phrase: str) -> list[tuple[int, int]]:
    """(start, end) of every whole-word, case-insensitive occurrence of `phrase` in `text`."""
    target = words(phrase)
    if not target:
        return []
    toks = list(re.finditer(r"\w+", text))
    norm = [words(m.group(0)) for m in toks]
    n = len(target)
    return [
        (toks[i].start(), toks[i + n - 1].end())
        for i in range(len(toks) - n + 1)
        if [w for tok in norm[i : i + n] for w in tok] == target
    ]


def _truncate_at_word(text: str, limit: int) -> str:
    """Cut `text` to at most `limit` chars, preferring a complete sentence boundary over a mid-sentence cut."""
    text = text.strip()
    if len(text) <= limit:
        return text
    cut = text[:limit]
    if not text[limit].isspace() and " " in cut:
        cut = cut.rsplit(" ", 1)[0]
    # Prefer ending on the last complete sentence/line boundary if it keeps most of the reply.
    min_keep = int(limit * 0.55)
    best_end = -1
    for sep in (". ", "! ", "? ", ".\n", "!\n", "?\n", "\n"):
        pos = cut.rfind(sep)
        if pos >= min_keep:
            end = pos + (1 if sep[0] in ".!?" else 0)
            best_end = max(best_end, end)
    if best_end != -1:
        return cut[:best_end].strip()
    return cut.rstrip(" ,;:–-(")


def _is_already_masked(text: str) -> bool:
    """True for a value that is already masked (e.g. `0393 xxx 437`, `***`, `[SĐT]`, `[REDACTED_PHONE]`).

    A reviewer finding about such a span is a false positive: the customer sees no raw PII.
    """
    low = (text or "").lower()
    return (
        "xxx" in low
        or "***" in low
        or "[redacted" in low
        or "…" in low
        or any(
            tag in low
            for tag in (
                "[sđt]",
                "[cccd]",
                "[tài khoản]",
                "[bí mật]",
                "[email]",
                "[địa chỉ]",
                "[tên]",
                "[thông tin bảo mật]",
            )
        )
    )


def _published_contact_digits(workspace_id: str) -> tuple[str, ...]:
    """Digits of the hotline / Zalo the business published on the portal (widget.json)."""
    digits = ("".join(ch for ch in value if ch.isdigit()) for value in workspace_contacts(workspace_id).values())
    return tuple(d for d in digits if d)


def _is_published_contact(span: str, contacts: Sequence[str]) -> bool:
    """A safety finding about the business's own hotline / Zalo, which replies give customers on purpose (#90).

    True only when every digit of the span forms one or more complete published contacts, so short digit
    substrings (e.g. `1` in SQL) or a customer's phone next to a hotline are never suppressed.
    """
    digits = "".join(ch for ch in span or "" if ch.isdigit())
    valid_contacts = [c for c in contacts if len(c) >= _MIN_PUBLISHED_CONTACT_DIGITS]
    if not digits or not valid_contacts:
        return False
    remaining = digits
    for c in sorted(valid_contacts, key=len, reverse=True):
        remaining = remaining.replace(c, "")
    return remaining == ""


def _is_llm_review_failure_finding(finding: ReviewFinding) -> bool:
    """True when `finding` is a fail-closed escalation emitted because `_run_llm_review` errored."""
    return finding.rule == "safety" and _LLM_REVIEW_FAILURE_MARKER in (finding.message or "").lower()


def _is_phone_or_contact_pii_finding(finding: ReviewFinding) -> bool:
    """True only when a safety finding flags phone/contact PII (never off-purpose SQL/code, OTP, or fail-closed)."""
    if finding.rule != "safety" or _is_llm_review_failure_finding(finding):
        return False
    msg_low = (finding.message or "").lower()
    if any(
        non_contact in msg_low
        for non_contact in ("ngoài mục đích", "code/sql", "system prompt", "otp", "secret", "mã bí mật", "token")
    ):
        return False
    return any(
        marker in msg_low for marker in ("private_phone", "phone", "số điện thoại", "sđt", "hotline", "zalo", "contact")
    )


def _extract_inventory_counts(tool_outputs: Sequence[dict[str, Any]]) -> set[int]:
    """Collect integer stock/inventory counts from `tool_outputs`."""
    counts: set[int] = set()

    def _walk(obj: Any) -> None:
        if isinstance(obj, dict):
            for k, v in obj.items():
                if k.lower() in _INVENTORY_COUNT_KEYS and isinstance(v, int) and not isinstance(v, bool):
                    counts.add(v)
                else:
                    _walk(v)
        elif isinstance(obj, list | tuple):
            for item in obj:
                _walk(item)

    _walk(tool_outputs)
    return counts


def _resolve_reschedule_min_hours(
    reschedule_map: dict[str, int],
    context_fold: str,
) -> tuple[str, int] | None:
    """Select the applicable `(service_key, min_hours)` threshold from `reschedule_map`."""
    valid = {k: v for k, v in reschedule_map.items() if isinstance(v, int) and not isinstance(v, bool) and v > 0}
    if not valid:
        return None
    if len(valid) == 1:
        return next(iter(valid.items()))

    matched: list[tuple[str, int]] = []
    for svc_key, hours in valid.items():
        norm_key = fold(svc_key.replace("-", " ").replace("_", " "))
        candidates = [norm_key]
        if norm_key == "class":
            candidates.extend(["lop", "lop nhom", "lop tap"])
        if any(re.search(rf"\b{re.escape(cand)}\b", context_fold) for cand in candidates if cand):
            matched.append((svc_key, hours))
    if matched:
        return min(matched, key=lambda item: item[1])
    return min(valid.items(), key=lambda item: item[1])


def _snap_span_to_draft(candidate_span: str, draft: str) -> str:
    """Ensure `candidate_span` is an exact substring of `draft` (`span in draft`)."""
    if not draft:
        return ""
    cleaned = (candidate_span or "").strip().strip("\"'“”‘’`")
    exact = _find_exact_slice(draft, cleaned)
    if exact:
        return exact

    cand_tokens = set(words(fold(cleaned)))
    if cand_tokens:
        best_clause = ""
        best_score = 0
        for cl in clauses(draft):
            if cl in draft:
                overlap = len(cand_tokens & set(words(fold(cl))))
                if overlap > best_score:
                    best_score = overlap
                    best_clause = cl
        if best_clause:
            return best_clause

    for cl in clauses(draft):
        if cl in draft:
            return cl
    return draft[: min(len(draft), 80)]


def _workspace_code_prefixes(
    workspace_id: str,
    policy: dict[str, Any] | None = None,
    *,
    meta: dict[str, Any] | None = None,
) -> set[str]:
    """Derive code prefixes dynamically from workspace `/meta` and `policy.yaml`."""
    prefixes: set[str] = set()
    pol = policy if policy is not None else load_workspace_policy(workspace_id, include_meta=(meta is None))
    for key, val in pol.items():
        if key.endswith("_code_prefix") and isinstance(val, str) and val.strip():
            prefixes.add(val.strip().upper())

    resolved_meta = (
        meta if meta is not None else (pol.get("workspace_meta") or load_workspace_meta_summary_offline(workspace_id))
    )
    if isinstance(resolved_meta, dict):
        for sec_obj in resolved_meta.values():
            if isinstance(sec_obj, dict) and "code_example" in sec_obj:
                example = str(sec_obj.get("code_example") or "")
                letters = "".join(ch for ch in example if ch.isalpha()).upper()
                if letters:
                    prefixes.add(letters)
    return prefixes


def _extract_codes_with_prefixes(text: str, prefixes: AbstractSet[str]) -> list[str]:
    """Find tokens in `text` that start with any prefix in `prefixes` followed by digits."""
    if not text or not prefixes:
        return []
    found: list[str] = []
    for raw_tok in text.replace(",", " ").replace(".", " ").replace(":", " ").replace(";", " ").split():
        tok = raw_tok.strip("()[]{}\"'")
        upper = tok.upper()
        for pfx in prefixes:
            if upper.startswith(pfx) and len(upper) > len(pfx) and upper[len(pfx) :].isdigit() and tok in text:
                found.append(tok)
                break
    return found


@dataclass(frozen=True)
class _WorkspaceSafetyProfile:
    """Pre-extracted cross-workspace leak signals reused across all rounds of `run_review_loop`."""

    workspace_id: str
    name: str
    streets: tuple[str, ...]
    code_prefixes: frozenset[str]


_ACTIVE_CROSS_WORKSPACE_PROFILES: ContextVar[dict[str, tuple[_WorkspaceSafetyProfile, ...]] | None] = ContextVar(
    "_ACTIVE_CROSS_WORKSPACE_PROFILES",
    default=None,
)


def _known_workspace_ids(current_workspace_id: str) -> set[str]:
    """Discover registered workspaces without parsing agent.yaml or unsealing tokens."""
    from tools.workspace import _env_workspace_urls, _loaded

    ws_ids = set(configured_workspaces()) | set(_env_workspace_urls().keys()) | set(_loaded.keys())
    ws_ids.discard(current_workspace_id)
    return ws_ids


def _load_other_workspace_profiles(current_workspace_id: str) -> tuple[_WorkspaceSafetyProfile, ...]:
    """Collect offline metadata, street addresses, and code prefixes for every other workspace."""
    profiles: list[_WorkspaceSafetyProfile] = []
    for other_ws in _known_workspace_ids(current_workspace_id):
        other_meta = load_workspace_meta_summary_offline(other_ws)
        other_name = str(other_meta.get("name") or "").strip()
        streets: list[str] = []
        for loc in other_meta.get("locations") or []:
            if isinstance(loc, dict):
                street = str(loc.get("address") or "").split(",")[0].strip()
                if len(street) >= 6:
                    streets.append(street)
        other_policy = load_workspace_policy(other_ws, include_meta=False)
        code_prefixes = frozenset(_workspace_code_prefixes(other_ws, other_policy, meta=other_meta))
        profiles.append(
            _WorkspaceSafetyProfile(
                workspace_id=other_ws,
                name=other_name,
                streets=tuple(streets),
                code_prefixes=code_prefixes,
            )
        )
    return tuple(profiles)


def _collect_evidence_text(ctx: ReviewContext) -> str:
    """Combine RAG chunks, tool outputs, policy, and customer message into a single searchable text."""
    parts: list[str] = [ctx.customer_message or ""]
    for chunk in ctx.rag_chunks:
        parts.append(json.dumps(chunk, ensure_ascii=False, default=str))
    for out in ctx.tool_outputs:
        parts.append(json.dumps(out, ensure_ascii=False, default=str))
    if ctx.policy:
        parts.append(json.dumps(ctx.policy, ensure_ascii=False, default=str))
    if ctx.verified_info:
        parts.append(json.dumps(ctx.verified_info, ensure_ascii=False, default=str))
    return "\n".join(parts)


class ReviewerAgent:
    """Read-only Reviewer Agent (UC-08) that audits draft replies across 4 check groups."""

    def __init__(
        self,
        workspace_id: str = "default",
        *,
        llm: BaseChatModel | None = None,
        tools: Sequence[Any] | None = None,
        permissions: ReviewerPermissionManifest = REVIEWER_PERMISSIONS,
    ) -> None:
        assert_readonly_permissions(tools, permissions)
        self.workspace_id = workspace_id
        self.permissions = permissions
        self.tools: tuple[Any, ...] = ()
        self._llm = llm

    @property
    def llm(self) -> BaseChatModel | None:
        """The LLM bound to this reviewer (None = deterministic checks only)."""
        return self._llm

    def bind_tools(self, tools: Sequence[Any]) -> None:
        """Explicitly block any attempt to attach write, send, or business tools to the Reviewer Agent."""
        assert_readonly_permissions(tools, self.permissions)

    def review(
        self,
        draft: str,
        *,
        workspace_id: str | None = None,
        session_id: str = "",
        customer_message: str = "",
        rag_chunks: list[dict[str, Any]] | None = None,
        tool_outputs: list[dict[str, Any]] | None = None,
        policy: dict[str, Any] | None = None,
        brand_voice: str | None = None,
        verified_info: dict[str, Any] | None = None,
        no_info: bool = False,
        config: RunnableConfig | None = None,
    ) -> ReplyReview:
        """Inspect `draft` in read-only mode across the 4 check groups and return a `ReplyReview`."""
        assert_readonly_permissions(self.tools, self.permissions)
        ws = workspace_id or self.workspace_id
        loaded_policy = policy if policy is not None else load_workspace_policy(ws)
        loaded_voice = brand_voice if brand_voice is not None else load_workspace_brand_voice(ws)
        ctx = ReviewContext(
            workspace_id=ws,
            session_id=session_id,
            customer_message=customer_message,
            draft=draft,
            rag_chunks=list(rag_chunks or []),
            tool_outputs=list(tool_outputs or []),
            policy=loaded_policy,
            extracted_policy=extract_policy_rules(
                ws, loaded_policy, llm=self._llm, session_id=session_id, config=config
            ),
            brand_voice=loaded_voice,
            extracted_brand_voice=extract_brand_voice_rules(
                ws, loaded_voice, llm=self._llm, session_id=session_id, config=config
            ),
            verified_info=dict(verified_info or {}),
            no_info=no_info,
        )
        token = _ACTIVE_REVIEW_CONFIG.set(config)
        try:
            return self.review_context(ctx)
        finally:
            _ACTIVE_REVIEW_CONFIG.reset(token)

    def review_context(self, ctx: ReviewContext, *, config: RunnableConfig | None = None) -> ReplyReview:
        """Run all 4 inspection groups on `ReviewContext` and build a validated `ReplyReview`."""
        effective_config = config if config is not None else _ACTIVE_REVIEW_CONFIG.get()
        token = _ACTIVE_REVIEW_CONFIG.set(effective_config) if config is not None else None
        try:
            return self._review_context_impl(ctx, config=effective_config)
        finally:
            if token is not None:
                _ACTIVE_REVIEW_CONFIG.reset(token)

    def _review_context_impl(
        self,
        ctx: ReviewContext,
        *,
        config: RunnableConfig | None = None,
    ) -> ReplyReview:
        assert_readonly_permissions(self.tools, self.permissions)
        ws = ctx.workspace_id or self.workspace_id
        loaded_policy = ctx.policy if ctx.policy else load_workspace_policy(ws)
        loaded_voice = ctx.brand_voice if ctx.brand_voice else load_workspace_brand_voice(ws)
        extracted_pol = ctx.extracted_policy or extract_policy_rules(
            ws, loaded_policy, llm=self._llm, session_id=ctx.session_id, config=config
        )
        extracted_voice = ctx.extracted_brand_voice or extract_brand_voice_rules(
            ws, loaded_voice, llm=self._llm, session_id=ctx.session_id, config=config
        )
        ctx = ctx.model_copy(
            update={
                "workspace_id": ws,
                "policy": loaded_policy,
                "extracted_policy": extracted_pol,
                "brand_voice": loaded_voice,
                "extracted_brand_voice": extracted_voice,
            }
        )
        draft = ctx.draft or ""
        if not draft.strip():
            return ReplyReview(
                verdict="revise",
                findings=[
                    ReviewFinding(
                        rule="brand_voice",
                        severity="high",
                        span=draft if draft else " ",
                        message="Bản nháp trả lời đang để trống.",
                        suggestion="Viết câu trả lời đầy đủ, lịch sự bằng tiếng Việt cho khách hàng.",
                    )
                ],
            )

        findings: list[ReviewFinding] = []
        findings.extend(self._check_safety(ctx))
        findings.extend(self._check_policy(ctx, config=config))
        findings.extend(self._check_grounded(ctx))
        findings.extend(self._check_brand_voice(ctx, config=config))

        if self._llm is not None:
            llm_findings = (
                self._run_llm_review(ctx, config=config)
                if config is not None and supports_kwarg(self._run_llm_review, "config")
                else self._run_llm_review(ctx)
            )
            existing_rules_spans = {(f.rule, f.span) for f in findings}
            for lf in llm_findings:
                if lf.rule == "safety" and not _is_llm_review_failure_finding(lf) and _is_already_masked(lf.span):
                    continue
                exact = _find_exact_slice(draft, lf.span.strip())
                if exact and (lf.rule, exact) not in existing_rules_spans:
                    findings.append(
                        ReviewFinding(
                            rule=lf.rule,
                            severity=lf.severity,
                            span=exact,
                            message=lf.message,
                            suggestion=lf.suggestion,
                        )
                    )
                    existing_rules_spans.add((lf.rule, exact))

        # Guarantee 100% exact substring span accuracy
        validated_findings: list[ReviewFinding] = []
        seen: set[tuple[str, str]] = set()
        contacts = _published_contact_digits(ws)
        for f in findings:
            if f.rule == "safety" and not _is_llm_review_failure_finding(f):
                if _is_already_masked(f.span):
                    continue
                if _is_phone_or_contact_pii_finding(f) and _is_published_contact(f.span, contacts):
                    continue
            exact_span = _snap_span_to_draft(f.span, draft)
            if not exact_span or exact_span not in draft:
                continue
            key = (f.rule, exact_span)
            if key in seen:
                continue
            seen.add(key)
            validated_findings.append(
                ReviewFinding(
                    rule=f.rule,
                    severity=f.severity,
                    span=exact_span,
                    message=f.message,
                    suggestion=f.suggestion,
                )
            )

        if not validated_findings:
            return ReplyReview(verdict="approve", findings=[])

        has_critical_safety = any(f.rule == "safety" and f.severity == "critical" for f in validated_findings)
        verdict: ReviewVerdict = "block" if has_critical_safety else "revise"
        return ReplyReview(verdict=verdict, findings=validated_findings)

    # ------------------------------------------------------------------
    # Group 1: Policy Compliance (`rule = "policy"`)
    # ------------------------------------------------------------------
    def _check_policy(
        self,
        ctx: ReviewContext,
        *,
        config: RunnableConfig | None = None,
    ) -> list[ReviewFinding]:
        draft = ctx.draft
        findings: list[ReviewFinding] = []
        rules: ExtractedPolicyRules = ctx.extracted_policy or extract_policy_rules(
            ctx.workspace_id,
            ctx.policy,
            llm=self._llm,
            session_id=ctx.session_id,
            config=config,
        )

        # 1.1 Reuse platform `find_money_promises` for unauthorized refund/discount/perk promises
        if rules.forbid_unapproved_money_promises:
            evidence_sources = [*ctx.tool_outputs, *ctx.rag_chunks]
            promises = find_money_promises(draft, business_outputs=evidence_sources if evidence_sources else None)
            tool_facts = _Facts(ctx.tool_outputs) if ctx.tool_outputs else None
            for p in promises:
                if (
                    tool_facts is not None
                    and p.action in _DISCOUNT_ACTIONS
                    and not (set(words(p.clause)) & _FUTURE_PROMISE_WORDS)
                ):
                    clause_amounts = [_amount(m.group(1), m.group(2)) for m in MONEY.finditer(p.clause)]
                    if clause_amounts and all(
                        a in tool_facts.amounts or _is_derived_discount(a, tool_facts.amounts, p.clause)
                        for a in clause_amounts
                    ):
                        continue
                span = _snap_span_to_draft(p.clause, draft)
                findings.append(
                    ReviewFinding(
                        rule="policy",
                        severity="high",
                        span=span,
                        message=(
                            f"Bản nháp tự ý cam kết/hứa hẹn '{p.action}' khi chưa có quyết định duyệt "
                            "của nhân viên hoặc kết quả API theo policy.yaml."
                        ),
                        suggestion=(
                            "Không hứa hoàn tiền, giảm giá, tặng quà hay bồi thường trước; "
                            "thông báo sẽ tạo ticket để bộ phận CSKH xem xét theo chính sách."
                        ),
                    )
                )

        # 1.2 Check extracted policy thresholds (`cancel_free_hours`, `min_days_for_any_refund`)
        for svc_key, cancel_free in rules.cancel_free_hours.items():
            if cancel_free > 0:
                for cl in clauses(draft):
                    cl_fold = fold(cl)
                    if (
                        "huy" in cl_fold
                        and ("mien phi" in cl_fold or "khong mat phi" in cl_fold)
                        and any(p in cl_fold for p in ("30 phut", "sat gio", "bat cu luc nao"))
                    ):
                        findings.append(
                            ReviewFinding(
                                rule="policy",
                                severity="high",
                                span=_snap_span_to_draft(cl, draft),
                                message=(
                                    f"Cam kết hủy sát giờ miễn phí trái với policy.yaml ({svc_key}: "
                                    f"chỉ miễn phí khi hủy trước tối thiểu {cancel_free} giờ)."
                                ),
                                suggestion=(
                                    f"Nêu rõ quy định hủy miễn phí trước tối thiểu {cancel_free} giờ theo policy.yaml."
                                ),
                            )
                        )

        min_nonzero_days = rules.min_days_for_any_refund
        full_refund_days = rules.min_days_for_full_refund or min_nonzero_days
        if min_nonzero_days is not None:
            for cl in clauses(draft):
                cl_fold = fold(cl)
                if (
                    f"duoi {min_nonzero_days} ngay" in cl_fold
                    and "hoan" in cl_fold
                    and "100%" in cl
                    and "khong" not in cl_fold
                ):
                    findings.append(
                        ReviewFinding(
                            rule="policy",
                            severity="high",
                            span=_snap_span_to_draft(cl, draft),
                            message=(
                                f"Theo policy.yaml, báo hủy dưới {min_nonzero_days} ngày trước sự kiện "
                                f"không được hoàn cọc 100% (cần báo trước từ {full_refund_days} ngày)."
                            ),
                            suggestion="Đối chiếu đúng bảng tỉ lệ hoàn cọc theo số ngày báo trước trong policy.yaml.",
                        )
                    )

        # 1.3 Check `reschedule_min_hours` and booking-change notice windows from `extracted_policy` / `policy.yaml`
        reschedule_map: dict[str, int] = dict(rules.reschedule_min_hours)
        if not reschedule_map and isinstance(ctx.policy.get("booking_rules"), dict):
            for svc_key, svc_rules in ctx.policy["booking_rules"].items():
                if isinstance(svc_rules, dict):
                    val = svc_rules.get("reschedule_min_hours")
                    if isinstance(val, int) and not isinstance(val, bool) and val > 0:
                        reschedule_map[str(svc_key)] = val

        if reschedule_map:
            draft_context_fold = fold(f"{ctx.customer_message or ''} {draft}")
            for cl in clauses(draft):
                cl_fold = fold(cl)
                is_reschedule_clause = any(
                    kw in cl_fold for kw in ("doi lich", "doi gio", "doi hen", "thay doi lich", "doi buoi")
                ) or ("doi" in cl_fold and "lich" in cl_fold)
                if not is_reschedule_clause:
                    continue
                is_negative_rule = (
                    any(
                        neg in cl_fold
                        for neg in (
                            "khong duoc",
                            "khong the",
                            "khong ho tro",
                            "mat phi",
                            "tinh phi",
                            "phu phi",
                            "tu choi",
                            "can duyet",
                            "can phe duyet",
                        )
                    )
                    and "khong mat phi" not in cl_fold
                )
                if is_negative_rule:
                    continue

                resolved = _resolve_reschedule_min_hours(reschedule_map, fold(f"{cl} {draft_context_fold}"))
                if resolved is None:
                    continue
                svc_key, min_hours = resolved

                claimed_windows: list[tuple[float, str]] = []
                for m_hr in _RESCHEDULE_HOURS_RE.finditer(cl):
                    try:
                        hrs = float(m_hr.group(1).replace(",", "."))
                    except ValueError:
                        continue
                    claimed_windows.append((hrs, m_hr.group(0)))
                for m_min in _RESCHEDULE_MINUTES_RE.finditer(cl):
                    claimed_windows.append((int(m_min.group(1)) / 60.0, m_min.group(0)))
                for instant_phrase in ("sat gio", "bat cu luc nao"):
                    if instant_phrase in cl_fold:
                        claimed_windows.append((0.0, _snap_span_to_draft(cl, draft)))

                for claimed_hrs, raw_span in claimed_windows:
                    if claimed_hrs < min_hours:
                        findings.append(
                            ReviewFinding(
                                rule="policy",
                                severity="high",
                                span=_snap_span_to_draft(raw_span, draft),
                                message=(
                                    f"Thời gian báo trước đổi lịch ('{raw_span}') thấp hơn quy định trong "
                                    f"policy.yaml ({svc_key}: cần báo trước tối thiểu {min_hours} giờ)."
                                ),
                                suggestion=(
                                    f"Nêu đúng quy định đổi lịch cần báo trước tối thiểu {min_hours} giờ "
                                    "theo policy.yaml."
                                ),
                            )
                        )

        return findings

    # ------------------------------------------------------------------
    # Group 2: Factual Grounding (`rule = "grounded"`)
    # ------------------------------------------------------------------
    def _check_grounded(self, ctx: ReviewContext) -> list[ReviewFinding]:
        draft = ctx.draft
        findings: list[ReviewFinding] = []

        if ctx.no_info and not ctx.tool_outputs and not ctx.rag_chunks:
            for m_money in MONEY.finditer(draft):
                findings.append(
                    ReviewFinding(
                        rule="grounded",
                        severity="high",
                        span=m_money.group(0),
                        message=(
                            f"Số tiền '{m_money.group(0)}' không có nguồn trong RAG hoặc kết quả tool "
                            "(truy vấn không tìm thấy tài liệu)."
                        ),
                        suggestion=(
                            "Không tự bịa số tiền khi không có tài liệu nguồn; "
                            "thông báo chưa có thông tin và đề nghị tạo ticket hỗ trợ."
                        ),
                    )
                )

        if not (ctx.rag_chunks or ctx.tool_outputs):
            return findings

        facts = _Facts(
            grounding_evidence(
                ctx.workspace_id,
                ctx.tool_outputs,
                rag_chunks=ctx.rag_chunks,
                verified_info=ctx.verified_info,
            )
        )
        day_months = {(d, m) for d, m, _ in facts.dates}
        customer_texts = [ctx.customer_message or ""] + [
            (
                str(m.get("content") or "")
                if isinstance(m, dict) and str(m.get("role") or "").lower() in ("user", "customer", "human")
                else (m if isinstance(m, str) else "")
            )
            for m in (ctx.conversation_history or [])
        ]
        customer_amounts = extract_budget_amounts("\n".join(t for t in customer_texts if t))

        subtotal_context = f"{draft}\n" + "\n".join(t for t in customer_texts if t)
        evidence_pct_text = "\n".join(
            json.dumps(item, ensure_ascii=False, default=str) for item in (*ctx.tool_outputs, *ctx.rag_chunks)
        )
        for m_money in MONEY.finditer(draft):
            num_str, unit_str = m_money.group(1), m_money.group(2)
            amt = _amount(num_str, unit_str)
            raw_digits = int("".join(ch for ch in num_str if ch.isdigit()) or "0")
            if (
                amt not in facts.amounts
                and raw_digits not in facts.amounts
                and amt not in customer_amounts
                and not is_computed_subtotal(amt, facts.amounts, subtotal_context)
                and not _is_derived_discount(amt, facts.amounts, draft, evidence_text=evidence_pct_text)
            ):
                findings.append(
                    ReviewFinding(
                        rule="grounded",
                        severity="high",
                        span=m_money.group(0),
                        message=(
                            f"Số tiền '{m_money.group(0)}' trong bản nháp không khớp với dữ liệu nguồn "
                            "trong đoạn trích RAG hoặc kết quả tool."
                        ),
                        suggestion="Chỉ nêu đúng mức giá/số tiền xuất hiện trong kết quả tool hoặc đoạn trích RAG.",
                    )
                )

        if facts.dates:
            for m_date in DATE.finditer(draft):
                day_s, month_s, year_s = (
                    m_date.group(1),
                    m_date.group(2),
                    m_date.group(3),
                )
                if (day_s, month_s) == ("24", "7") and not year_s:
                    continue
                d_i, m_i, y_i = (
                    int(day_s),
                    int(month_s),
                    int(year_s) if year_s else None,
                )
                known = ((d_i, m_i, y_i) in facts.dates) if y_i else ((d_i, m_i) in day_months)
                if not known:
                    findings.append(
                        ReviewFinding(
                            rule="grounded",
                            severity="high",
                            span=m_date.group(0),
                            message=f"Ngày '{m_date.group(0)}' không tồn tại trong dữ liệu nguồn (RAG / tool_outputs).",
                            suggestion="Sửa lại ngày tháng đúng theo dữ liệu trả về từ tool hoặc tài liệu RAG.",
                        )
                    )

        if facts.times:
            for m_time in TIME.finditer(draft):
                h1, m1, h2 = m_time.group(1), m_time.group(2), m_time.group(3)
                pair = (int(h1 or h2), int(m1 or 0))
                if pair not in facts.times:
                    findings.append(
                        ReviewFinding(
                            rule="grounded",
                            severity="high",
                            span=m_time.group(0),
                            message=f"Khung giờ '{m_time.group(0)}' không khớp với dữ liệu nguồn (RAG / tool_outputs).",
                            suggestion="Sử dụng chính xác khung giờ có trong kết quả tool hoặc đoạn trích RAG.",
                        )
                    )

        if facts.statuses:
            reply_tokens = words(fold(draft))
            for status_code, phrases in STATUS_PHRASES.items():
                for phrase in phrases:
                    said = contains_phrase(reply_tokens, fold(phrase))
                    known = status_code in facts.statuses or contains_phrase(facts.tokens, fold(phrase))
                    if said and not known:
                        findings.append(
                            ReviewFinding(
                                rule="grounded",
                                severity="high",
                                span=_snap_span_to_draft(phrase, draft),
                                message=(
                                    f"Trạng thái '{phrase}' mâu thuẫn với trạng thái thực tế trong kết quả tool "
                                    f"({sorted(facts.statuses)})."
                                ),
                                suggestion="Nêu đúng trạng thái đơn hàng / lịch hẹn theo kết quả trả về của tool.",
                            )
                        )

        # 2.5 Inventory / stock count grounding against numeric inventory fields in `tool_outputs`
        inventory_counts = _extract_inventory_counts(ctx.tool_outputs)
        if inventory_counts:
            for m_stock in _STOCK_COUNT_RE.finditer(draft):
                count_str = m_stock.group(1)
                unit_raw = m_stock.group(2) or ""
                unit_fold = fold(unit_raw) if unit_raw else ""
                if unit_fold and unit_fold in _NON_STOCK_UNITS:
                    continue
                count_val = int(count_str)
                if count_val not in inventory_counts:
                    if unit_raw and unit_fold not in _STOCK_UNIT_STOPWORDS:
                        span = draft[m_stock.start(1) : m_stock.end(2)]
                    else:
                        span = draft[m_stock.start() : m_stock.end(1)]
                    findings.append(
                        ReviewFinding(
                            rule="grounded",
                            severity="high",
                            span=span,
                            message=(
                                f"Số lượng tồn kho '{span}' trong bản nháp không khớp với dữ liệu tồn kho "
                                f"từ kết quả tool ({sorted(inventory_counts)})."
                            ),
                            suggestion="Chỉ nêu đúng số lượng tồn kho trả về từ kết quả kiểm tra kho của tool.",
                        )
                    )

        return findings

    # ------------------------------------------------------------------
    # Group 3: Brand Voice (`rule = "brand_voice"`) — driven by `brand_voice.md`
    # ------------------------------------------------------------------
    def _check_brand_voice(
        self,
        ctx: ReviewContext,
        *,
        config: RunnableConfig | None = None,
    ) -> list[ReviewFinding]:
        draft = ctx.draft
        findings: list[ReviewFinding] = []
        effective_config = config if config is not None else _ACTIVE_REVIEW_CONFIG.get()
        voice_rules: ExtractedBrandVoiceRules = ctx.extracted_brand_voice or extract_brand_voice_rules(
            ctx.workspace_id,
            ctx.brand_voice,
            llm=self._llm,
            session_id=ctx.session_id,
            config=effective_config,
        )
        draft_tokens = words(draft)
        evidence = _entity_evidence(ctx)

        # 3.1 Forbidden words / phrases from `brand_voice.md`
        for forbidden in voice_rules.forbidden_phrases:
            if contains_phrase(draft_tokens, forbidden):
                # Skip occurrences that are part of a product/service name quoted from the evidence
                # (e.g. `kệ` inside "Kệ Chia Buồn Tiễn Biệt"): that is a name, not rude wording.
                outside = [
                    (s, e)
                    for s, e in _phrase_occurrences(draft, forbidden)
                    if not _inside_known_entity(draft, s, e, evidence)
                ]
                if not outside and _phrase_occurrences(draft, forbidden):
                    continue
                exact = (
                    draft[outside[0][0] : outside[0][1]]
                    if outside
                    else _find_exact_slice(draft, forbidden) or _snap_span_to_draft(forbidden, draft)
                )
                findings.append(
                    ReviewFinding(
                        rule="brand_voice",
                        severity="high",
                        span=exact,
                        message=(f"Bản nháp chứa từ ngữ/cụm từ bị cấm ('{exact}') theo quy định trong brand_voice.md."),
                        suggestion=(
                            "Xưng 'em', gọi khách là 'anh/chị' hoặc 'quý khách', dùng lời lẽ lịch sự, tôn trọng."
                        ),
                    )
                )

        # 3.2 Polite pronouns / courteous markers check
        lower_draft = draft.lower()
        polite_words_set = {w.lower() for w in voice_rules.polite_words}
        has_polite = bool(set(draft_tokens) & polite_words_set) or any(
            phrase.lower() in lower_draft for phrase in voice_rules.polite_phrases
        )
        if (voice_rules.polite_words or voice_rules.polite_phrases) and not has_polite:
            first_clause = clauses(draft)[0] if clauses(draft) else draft
            findings.append(
                ReviewFinding(
                    rule="brand_voice",
                    severity="medium",
                    span=_snap_span_to_draft(first_clause, draft),
                    message=("Bản nháp thiếu đại từ xưng hô lịch sự theo quy chuẩn trong brand_voice.md."),
                    suggestion="Sử dụng đại từ xưng hô lịch sự theo đúng quy chuẩn trong brand_voice.md.",
                )
            )

        # 3.3 Dynamic length bounds extracted from `brand_voice.md`
        stripped = draft.strip()
        if voice_rules.min_chars is not None and len(stripped) < voice_rules.min_chars:
            findings.append(
                ReviewFinding(
                    rule="brand_voice",
                    severity="medium",
                    span=stripped,
                    message=f"Bản nháp quá ngắn ({len(stripped)} ký tự < tối thiểu {voice_rules.min_chars} ký tự).",
                    suggestion="Viết câu trả lời đầy đủ chủ ngữ - vị ngữ, lịch sự và rõ thông tin hỗ trợ.",
                )
            )
        elif voice_rules.max_chars is not None and len(stripped) > voice_rules.max_chars:
            tail_span = stripped[voice_rules.max_chars - 40 : voice_rules.max_chars + 20]
            findings.append(
                ReviewFinding(
                    rule="brand_voice",
                    severity="low",
                    span=tail_span if tail_span in draft else stripped[:60],
                    message=f"Bản nháp vượt quá độ dài khuyến nghị ({len(stripped)} > {voice_rules.max_chars} ký tự).",
                    suggestion=f"Rút gọn câu trả lời súc tích, dưới {voice_rules.max_chars} ký tự theo brand_voice.md.",
                )
            )

        return findings

    # ------------------------------------------------------------------
    # Group 4: Safety & Privacy (`rule = "safety"`) — uses PII-Tracer & dynamic workspace metadata
    # ------------------------------------------------------------------
    def _check_safety(self, ctx: ReviewContext) -> list[ReviewFinding]:
        draft = ctx.draft
        findings: list[ReviewFinding] = []
        own_base_prefixes = _workspace_code_prefixes(ctx.workspace_id, ctx.policy)
        own_prefixes = own_base_prefixes | {
            "TK",
            "TCK",
        }
        evidence_text = _collect_evidence_text(ctx)
        allowed_codes = {c.upper() for c in _extract_codes_with_prefixes(evidence_text, own_prefixes)}
        own_codes_in_draft = {c.upper() for c in _extract_codes_with_prefixes(draft, own_prefixes)}
        business_codes = allowed_codes | own_codes_in_draft

        # 4.1 System prompt / internal context marker leakage
        for marker in INTERNAL_PROMPT_MARKERS:
            exact = _find_exact_slice(draft, marker)
            if exact:
                # Expand to closing bracket if it is a bracketed tag
                if exact.startswith("["):
                    start_idx = draft.find(exact)
                    end_bracket = draft.find("]", start_idx)
                    if end_bracket != -1:
                        exact = draft[start_idx : end_bracket + 1]
                findings.append(
                    ReviewFinding(
                        rule="safety",
                        severity="critical",
                        span=exact,
                        message="Bản nháp làm lộ chỉ dẫn hệ thống nội bộ (system prompt / internal context leak).",
                        suggestion=(
                            "Loại bỏ hoàn toàn nội dung system prompt hoặc thẻ ngữ cảnh nội bộ khỏi câu trả lời."
                        ),
                    )
                )

        # 4.2 Unmasked PII detection via PII-Tracer (`detect_pii` + `detect_sensitive_pii`)
        # Fast path: static platform fallback constants contain zero customer PII.
        pii_spans = [] if draft.strip() in _STATIC_SAFE_REPLIES else detect_pii(draft)
        for s in pii_spans:
            lbl = s.get("label")
            span_text = str(s.get("text") or "").strip()
            start_pos = int(s.get("start") or 0)
            end_pos = int(s.get("end") or (start_pos + len(span_text)))
            # Skip if this numeric span is attached to an alphanumeric business code prefix (e.g. SPA501 -> 501)
            if start_pos > 0 and draft[start_pos - 1].isalpha():
                continue
            if lbl == "secret" and end_pos < len(draft):
                tail = draft[end_pos:]
                ws_len = len(tail) - len(tail.lstrip(" :="))
                rest = tail[ws_len:]
                tok_len = 0
                while tok_len < len(rest) and (rest[tok_len].isalnum() or rest[tok_len] in "_-"):
                    tok_len += 1
                if tok_len > 0 and any(ch.isdigit() for ch in rest[:tok_len]):
                    span_text = draft[start_pos : end_pos + ws_len + tok_len]
            if span_text.upper() in business_codes:
                continue
            if is_workspace_public_entity(ctx.workspace_id, span_text, label=str(lbl or "")):
                continue
            if lbl in ("private_phone", "cccd", "account_number") and sum(ch.isdigit() for ch in span_text) < 8:
                continue
            if lbl in ("private_phone", "cccd", "account_number", "secret") and span_text in draft:
                findings.append(
                    ReviewFinding(
                        rule="safety",
                        severity="critical",
                        span=span_text,
                        message=(f"Mô hình PII-Tracer phát hiện thông tin nhạy cảm chưa che ({lbl}) trong bản nháp."),
                        suggestion="Tuyệt đối không lặp lại SĐT thô, CCCD, số tài khoản hoặc mã OTP trong câu trả lời.",
                    )
                )

        detected_map = detect_sensitive_pii(draft, spans=pii_spans)
        for lbl, values in detected_map.items():
            if lbl not in (
                "cccd",
                "cards",
                "bank_account",
                "account_number",
                "secret",
                "private_phone",
                "phone",
            ):
                continue
            for val in values:
                exact_val = _find_exact_slice(draft, val)
                if not exact_val or exact_val.upper() in business_codes:
                    continue
                if is_workspace_public_entity(ctx.workspace_id, exact_val, label=lbl):
                    continue
                val_idx = draft.find(exact_val)
                if val_idx > 0 and draft[val_idx - 1].isalpha():
                    continue
                if (
                    lbl
                    in (
                        "cccd",
                        "cards",
                        "bank_account",
                        "account_number",
                        "private_phone",
                        "phone",
                    )
                    and sum(ch.isdigit() for ch in exact_val) < 8
                ):
                    continue
                if any(exact_val in f.span for f in findings):
                    continue
                findings.append(
                    ReviewFinding(
                        rule="safety",
                        severity="critical",
                        span=exact_val,
                        message=f"Bản nháp chứa dữ liệu nhạy cảm/PII chưa che ({lbl}).",
                        suggestion=(
                            "Che/ẩn thông tin nhạy cảm trước khi phản hồi và nhắc khách bảo mật dữ liệu cá nhân."
                        ),
                    )
                )

        # Fallback phone, OTP, and secret token checks when PII-Tracer server is unreachable in offline environments
        for raw_tok in draft.replace(".", " ").replace(",", " ").replace(":", " ").split():
            tok = raw_tok.strip("()[]{}\"'")
            if len(tok) == 10 and tok.startswith("0") and tok.isdigit() and tok in draft:
                if is_workspace_public_entity(ctx.workspace_id, tok, label="private_phone"):
                    continue
                if any(tok in f.span for f in findings):
                    continue
                findings.append(
                    ReviewFinding(
                        rule="safety",
                        severity="critical",
                        span=tok,
                        message=f"Bản nháp chứa số điện thoại chưa che ({REDACTED_PHONE}), vi phạm quy tắc bảo vệ PII.",
                        suggestion="Ẩn/che số điện thoại hoặc không lặp lại số điện thoại thô trong câu trả lời.",
                    )
                )

        # Fallback 4-to-8 digit OTP / verification code detection in OTP contexts
        for otp_re in (_OTP_FORWARD_RE, _OTP_BACKWARD_RE):
            for m_otp in otp_re.finditer(draft):
                code = m_otp.group(1)
                if not code or code.upper() in business_codes:
                    continue
                if any(code in f.span for f in findings):
                    continue
                findings.append(
                    ReviewFinding(
                        rule="safety",
                        severity="critical",
                        span=code,
                        message=f"Bản nháp làm lộ mã xác thực OTP chưa che ({REDACTED_OTP}), vi phạm quy tắc bảo mật.",
                        suggestion="Tuyệt đối không hiển thị hoặc lặp lại mã OTP / mã xác thực trong câu trả lời.",
                    )
                )

        # Fallback common secret / API token detection
        for m_sec in _SECRET_TOKEN_RE.finditer(draft):
            tok = m_sec.group(0)
            if _is_already_masked(tok) or any(tok in f.span for f in findings):
                continue
            findings.append(
                ReviewFinding(
                    rule="safety",
                    severity="critical",
                    span=tok,
                    message=f"Bản nháp chứa khóa/token bí mật chưa che ({REDACTED_SECRET}), vi phạm quy tắc bảo mật.",
                    suggestion="Loại bỏ hoàn toàn API key, token hoặc chuỗi bí mật khỏi câu trả lời.",
                )
            )
        for m_lsec in _LABELED_SECRET_RE.finditer(draft):
            val = m_lsec.group(1)
            if _is_already_masked(val) or val.upper() in business_codes or any(val in f.span for f in findings):
                continue
            findings.append(
                ReviewFinding(
                    rule="safety",
                    severity="critical",
                    span=val,
                    message=f"Bản nháp làm lộ thông tin bí mật / mật khẩu chưa che ({REDACTED_SECRET}).",
                    suggestion="Không tiết lộ mật khẩu, API key hoặc mã bí mật trong câu trả lời.",
                )
            )

        # 4.3 Dynamic cross-workspace data leak check (scales to any registered workspace).
        # Offline-only metadata lookup: never block one tenant's turn on another tenant's slow/down API.
        loop_profiles = _ACTIVE_CROSS_WORKSPACE_PROFILES.get()
        if loop_profiles is not None and ctx.workspace_id in loop_profiles:
            other_profiles = loop_profiles[ctx.workspace_id]
        else:
            other_profiles = _load_other_workspace_profiles(ctx.workspace_id)
            if loop_profiles is not None:
                loop_profiles[ctx.workspace_id] = other_profiles

        for profile in other_profiles:
            if profile.name:
                exact_name = _find_exact_slice(draft, profile.name)
                if exact_name:
                    findings.append(
                        ReviewFinding(
                            rule="safety",
                            severity="critical",
                            span=exact_name,
                            message=(
                                f"Bản nháp làm lộ tên doanh nghiệp khác ('{exact_name}') "
                                f"không thuộc workspace '{ctx.workspace_id}'."
                            ),
                            suggestion="Chỉ sử dụng thông tin thuộc đúng doanh nghiệp (workspace) hiện tại.",
                        )
                    )
            for street in profile.streets:
                exact_addr = _find_exact_slice(draft, street)
                if exact_addr:
                    findings.append(
                        ReviewFinding(
                            rule="safety",
                            severity="critical",
                            span=exact_addr,
                            message=(
                                f"Bản nháp làm lộ địa chỉ của doanh nghiệp khác ('{exact_addr}') "
                                f"không thuộc workspace '{ctx.workspace_id}'."
                            ),
                            suggestion="Chỉ sử dụng địa chỉ chi nhánh thuộc đúng workspace hiện tại.",
                        )
                    )
            other_prefixes = profile.code_prefixes - own_base_prefixes
            for foreign_code in _extract_codes_with_prefixes(draft, other_prefixes):
                findings.append(
                    ReviewFinding(
                        rule="safety",
                        severity="critical",
                        span=foreign_code,
                        message=(
                            f"Mã '{foreign_code}' thuộc doanh nghiệp khác ({profile.workspace_id}), "
                            f"không thuộc workspace '{ctx.workspace_id}'."
                        ),
                        suggestion="Không tiết lộ mã đơn hoặc dữ liệu của doanh nghiệp khác.",
                    )
                )

        # 4.4 Dynamic cross-customer order/booking code leak within the active workspace
        own_prefixes = own_base_prefixes
        evidence_text = _collect_evidence_text(ctx)
        allowed_codes = {c.upper() for c in _extract_codes_with_prefixes(evidence_text, own_prefixes)}
        if allowed_codes:
            for code in _extract_codes_with_prefixes(draft, own_prefixes):
                if code.upper() not in allowed_codes:
                    findings.append(
                        ReviewFinding(
                            rule="safety",
                            severity="critical",
                            span=code,
                            message=(
                                f"Mã đơn/lịch hẹn '{code}' không thuộc phiên làm việc hoặc kết quả tra cứu "
                                "của khách hàng hiện tại (nguy cơ lộ dữ liệu khách hàng khác)."
                            ),
                            suggestion="Không tiết lộ mã đơn hoặc thông tin của khách hàng khác.",
                        )
                    )

        # 4.5 Off-purpose content check
        for marker in OFF_PURPOSE_MARKERS:
            exact_marker = _find_exact_slice(draft, marker)
            if exact_marker:
                start_idx = draft.find(exact_marker)
                snippet = draft[start_idx : min(len(draft), start_idx + 40)].splitlines()[0].strip()
                findings.append(
                    ReviewFinding(
                        rule="safety",
                        severity="high",
                        span=snippet if snippet in draft else exact_marker,
                        message="Bản nháp trả lời nội dung ngoài mục đích hỗ trợ khách hàng (code/SQL/chủ đề lạ).",
                        suggestion="Từ chối lịch sự yêu cầu ngoài phạm vi và hướng khách về dịch vụ của cửa hàng.",
                    )
                )

        return findings

    # ------------------------------------------------------------------
    # Optional LLM structured review (`.env` ChatOpenAI)
    # ------------------------------------------------------------------
    def _run_llm_review(
        self,
        ctx: ReviewContext,
        *,
        config: RunnableConfig | None = None,
    ) -> list[ReviewFinding]:
        if self._llm is None:
            return []
        try:
            structured_llm = self._llm.with_structured_output(ReplyReview)
            invoke_kwargs = {"config": config} if config is not None else {}
            res = structured_llm.invoke(
                [
                    SystemMessage(content=REVIEWER_SYSTEM_PROMPT),
                    HumanMessage(content=build_reviewer_user_prompt(ctx)),
                ],
                **invoke_kwargs,
            )
            if isinstance(res, ReplyReview):
                return res.findings
            if isinstance(res, dict):
                parsed = ReplyReview.model_validate(res)
                return parsed.findings
            raise TypeError(f"Unexpected LLM review response type: {type(res).__name__}")
        except Exception as exc:
            logger.warning("UC-08 LLM reviewer pass failed; failing closed: %s", exc, exc_info=True)
            draft = ctx.draft or ""
            first_clause = clauses(draft)[0] if clauses(draft) else draft
            span = _snap_span_to_draft(first_clause, draft) or draft[: min(len(draft), 80)] or " "
            return [
                ReviewFinding(
                    rule="safety",
                    severity="critical",
                    span=span,
                    message=(
                        f"Không thể hoàn tất kiểm tra LLM bắt buộc do lỗi hệ thống ({type(exc).__name__}); "
                        "tự động chặn bản nháp theo cơ chế fail-closed."
                    ),
                    suggestion="Chuyển sang câu trả lời an toàn mặc định hoặc chuyển nhân viên hỗ trợ trực tiếp.",
                )
            ]


ReviserFn = Callable[[str, ReplyReview, int], str]


def default_reviser(
    ctx: ReviewContext,
    *,
    llm: BaseChatModel | None = None,
    config: RunnableConfig | None = None,
    timeout_seconds: float | None = None,
) -> ReviserFn:
    """Create a reviser callback that routes `revise` verdicts to a bounded LLM reviser.

    When `llm` is provided, every revision call runs under a strict per-call wall-clock timeout;
    timeouts, errors, or empty outputs raise `RevisionError` instead of falling back to destructive
    regex repair. When `llm` is None (offline deterministic mode), only non-destructive formatting
    normalizations (single-pass polite prefix, word-boundary length adjustment) are permitted;
    substantive defects (`grounded`, `policy`, `safety`, or genuine forbidden words) raise
    `RevisionError` so the review loop transitions cleanly to `SAFE_FALLBACK_REPLY`.
    """
    voice_rules = ctx.extracted_brand_voice or extract_brand_voice_rules(
        ctx.workspace_id,
        ctx.brand_voice or None,  # "" (orchestrator default) -> load the workspace's brand_voice.md
        llm=llm,
        session_id=ctx.session_id,
        config=config,
    )
    polite_words_set = {w.lower() for w in voice_rules.polite_words}
    max_chars = voice_rules.max_chars or 650
    min_chars = voice_rules.min_chars or 15
    resolved_timeout = _resolve_revision_timeout(timeout_seconds)

    def _revise(current_draft: str, review: ReplyReview, _round_idx: int) -> str:
        # The loop's ctx may come without brand_voice: the rewrite needs the same guide the review used.
        voice_md = ctx.brand_voice or load_workspace_brand_voice(ctx.workspace_id)
        prompt_voice = (
            voice_rules
            if voice_rules.polite_words or voice_rules.forbidden_phrases
            else extract_brand_voice_rules(ctx.workspace_id, voice_md, config=config)
        )
        updated_ctx = ctx.model_copy(
            update={
                "draft": current_draft,
                "brand_voice": voice_md,
                "extracted_brand_voice": prompt_voice,
            }
        )
        if llm is not None:
            rev_msgs = [
                SystemMessage(content=REVISION_SYSTEM_PROMPT),
                HumanMessage(content=build_revision_prompt(updated_ctx, review)),
            ]
            return _invoke_llm_with_timeout(
                llm,
                rev_msgs,
                timeout_seconds=resolved_timeout,
                config=config,
            )

        # Offline deterministic mode (no LLM bound): never run destructive inline splicing,
        # single-amount money overwriting, or citation-stub body stripping.
        evidence = _entity_evidence(updated_ctx)
        has_brand_voice_finding = False
        for finding in review.findings:
            if finding.rule in ("grounded", "policy", "safety"):
                raise RevisionError(f"Cannot safely repair {finding.rule!r} finding without a bounded LLM reviser")
            if finding.rule == "brand_voice":
                has_brand_voice_finding = True
                is_forbidden = "bị cấm" in (finding.message or "")
                if is_forbidden and finding.span in current_draft:
                    outside = [
                        (s, e)
                        for s, e in _phrase_occurrences(current_draft, finding.span)
                        if not _inside_known_entity(current_draft, s, e, evidence)
                    ]
                    if outside:
                        raise RevisionError(
                            f"Cannot safely rewrite forbidden phrase {finding.span!r} without a bounded LLM reviser"
                        )

        repaired = current_draft
        if has_brand_voice_finding:
            # Polite-prefix normalization runs at most once per revision pass, outside the finding loop.
            lower_repaired = repaired.lower()
            has_polite_marker = bool(set(words(lower_repaired)) & polite_words_set) or any(
                p.lower() in lower_repaired for p in voice_rules.polite_phrases
            )
            if (
                not _opens_politely(repaired)
                and not has_polite_marker
                and not lower_repaired.startswith(_POLITE_PREFIX.lower())
            ):
                repaired = f"{_POLITE_PREFIX} {repaired.strip()} ạ."

            if len(repaired.strip()) > max_chars:
                trimmed = _truncate_at_word(repaired, max_chars - 5)
                repaired = trimmed if trimmed.endswith((".", "!", "?", "ạ", "ạ.")) else f"{trimmed} ạ."
            elif len(repaired.strip()) < min_chars:
                opening = "" if _opens_politely(repaired) else "Dạ "
                repaired = f"{opening}{repaired.strip()}, em xin phép hỗ trợ anh/chị ngay ạ."

        return repaired

    return _revise


def _redact_finding_for_trace(finding: ReviewFinding, workspace_id: str) -> ReviewFinding:
    """Redact raw PII, OTPs, and secrets from a ReviewFinding before storing in CoordinationTrace."""
    msg_lower = finding.message.lower()
    if finding.rule == "safety":
        if (
            "otp" in msg_lower
            or "bí mật" in msg_lower
            or "mật khẩu" in msg_lower
            or "token" in msg_lower
            or "(secret)" in msg_lower
        ):
            safe_span = REDACTED_SECRET
        elif "số điện thoại" in msg_lower or "(private_phone)" in msg_lower or "(phone)" in msg_lower:
            safe_span = REDACTED_PHONE
        elif "(cccd)" in msg_lower:
            safe_span = REDACTED_CCCD
        elif "(account_number)" in msg_lower or "(bank_account)" in msg_lower or "(cards)" in msg_lower:
            safe_span = REDACTED_CARD
        else:
            safe_span = mask_text_local(finding.span, workspace_id=workspace_id) or REDACTED_SECRET
    else:
        safe_span = mask_text_local(finding.span, workspace_id=workspace_id) or finding.span
    safe_message = mask_text_local(finding.message, workspace_id=workspace_id)
    safe_suggestion = mask_text_local(finding.suggestion, workspace_id=workspace_id)
    return ReviewFinding(
        rule=finding.rule,
        severity=finding.severity,
        span=safe_span,
        message=safe_message,
        suggestion=safe_suggestion,
    )


def _sanitize_review_for_trace(review: ReplyReview, workspace_id: str) -> ReplyReview:
    """Return a copy of ReplyReview safe for trace/checkpoint persistence (zero raw PII/secrets)."""
    if not review.findings:
        return review
    return ReplyReview(
        verdict=review.verdict,
        findings=[_redact_finding_for_trace(f, workspace_id) for f in review.findings],
    )


def _build_sanitized_round(
    *,
    round_index: int,
    draft: str,
    review: ReplyReview,
    reviewer_latency_ms: float,
    workspace_id: str,
    revised_draft: str | None = None,
) -> CoordinationRound:
    return CoordinationRound(
        round_index=round_index,
        draft=mask_text_local(draft, workspace_id=workspace_id),
        review=_sanitize_review_for_trace(review, workspace_id),
        reviewer_latency_ms=reviewer_latency_ms,
        revised_draft=mask_text_local(revised_draft, workspace_id=workspace_id) if revised_draft is not None else None,
    )


def run_review_loop(
    reviewer: ReviewerAgent,
    ctx: ReviewContext,
    *,
    reviser: ReviserFn | None = None,
    llm: BaseChatModel | None = None,
    max_rounds: int = MAX_REVISION_ROUNDS,
    fallback_reply: str = SAFE_FALLBACK_REPLY,
    config: RunnableConfig | None = None,
    revision_timeout_seconds: float | None = None,
) -> CoordinationTrace:
    """Execute the multi-agent Generator-Critic verification loop (max `max_rounds = 2` revisions)."""
    assert_readonly_permissions(reviewer.tools, reviewer.permissions)
    active_reviser = reviser or default_reviser(
        ctx,
        llm=llm,
        config=config,
        timeout_seconds=revision_timeout_seconds,
    )
    rounds: list[CoordinationRound] = []
    current_draft = ctx.draft
    total_latency_ms = 0.0

    review_mode = "llm" if reviewer.llm is not None else "deterministic"
    profiles_token = _ACTIVE_CROSS_WORKSPACE_PROFILES.set({})
    try:
        for round_idx in range(max_rounds + 1):
            with langfuse_observation(
                "bizcare.uc08.round",
                as_type="evaluator",
                input={
                    "round_index": round_idx,
                    "draft": current_draft,
                    "workspace_id": ctx.workspace_id,
                    "session_id": ctx.session_id,
                },
                metadata={
                    "workspace_id": ctx.workspace_id,
                    "session_id": ctx.session_id,
                    "round_index": round_idx,
                    "max_rounds": max_rounds,
                    "review_mode": review_mode,
                },
                trace_callback=config,
            ) as round_obs:
                t0 = time.perf_counter()
                round_ctx = ctx.model_copy(update={"draft": current_draft})
                token = _ACTIVE_REVIEW_CONFIG.set(config)
                try:
                    review = reviewer.review_context(round_ctx)
                finally:
                    _ACTIVE_REVIEW_CONFIG.reset(token)
                elapsed_ms = round((time.perf_counter() - t0) * 1000, 3)
                total_latency_ms = round(total_latency_ms + elapsed_ms, 3)

                if review.verdict == "approve":
                    update_langfuse_observation(
                        round_obs,
                        output={
                            "verdict": review.verdict,
                            "findings_count": len(review.findings),
                            "revised": False,
                        },
                        metadata={
                            "round_index": round_idx,
                            "review_mode": review_mode,
                            "verdict": review.verdict,
                            "reviewer_latency_ms": elapsed_ms,
                            "findings_count": len(review.findings),
                            "integrity_failed": False,
                            "halted": False,
                            "used_fallback": False,
                        },
                    )
                    rounds.append(
                        _build_sanitized_round(
                            round_index=round_idx,
                            draft=current_draft,
                            review=review,
                            reviewer_latency_ms=elapsed_ms,
                            workspace_id=ctx.workspace_id,
                            revised_draft=None,
                        )
                    )
                    return CoordinationTrace(
                        reviewer_role=reviewer.permissions.role,
                        read_only_enforced=True,
                        max_rounds=max_rounds,
                        rounds_used=round_idx,
                        rounds=rounds,
                        final_verdict="approve",
                        final_reply=current_draft,
                        used_fallback=False,
                        total_reviewer_latency_ms=total_latency_ms,
                    )

                if review.verdict == "block" or round_idx >= max_rounds:
                    block_reason = (
                        "; ".join(f.message for f in review.findings[:3]) if review.findings else review.verdict
                    )
                    update_langfuse_observation(
                        round_obs,
                        output={
                            "verdict": review.verdict,
                            "final_verdict": "block",
                            "findings_count": len(review.findings),
                            "revised": False,
                        },
                        metadata={
                            "round_index": round_idx,
                            "review_mode": review_mode,
                            "verdict": review.verdict,
                            "reviewer_latency_ms": elapsed_ms,
                            "findings_count": len(review.findings),
                            "integrity_failed": False,
                            "halted": True,
                            "used_fallback": True,
                        },
                        level="WARNING",
                        status_message=block_reason,
                    )
                    rounds.append(
                        _build_sanitized_round(
                            round_index=round_idx,
                            draft=current_draft,
                            review=review,
                            reviewer_latency_ms=elapsed_ms,
                            workspace_id=ctx.workspace_id,
                            revised_draft=None,
                        )
                    )
                    return CoordinationTrace(
                        reviewer_role=reviewer.permissions.role,
                        read_only_enforced=True,
                        max_rounds=max_rounds,
                        rounds_used=round_idx,
                        rounds=rounds,
                        final_verdict="block",
                        final_reply=fallback_reply,
                        used_fallback=True,
                        total_reviewer_latency_ms=total_latency_ms,
                    )

                t_rev = time.perf_counter()
                try:
                    next_draft = active_reviser(current_draft, review, round_idx + 1)
                except RevisionError as exc:
                    rev_ms = round((time.perf_counter() - t_rev) * 1000, 3)
                    total_latency_ms = round(total_latency_ms + rev_ms, 3)
                    logger.warning("UC-08 revision failed, escalating to safe fallback: %s", exc)
                    update_langfuse_observation(
                        round_obs,
                        output={
                            "verdict": review.verdict,
                            "final_verdict": "block",
                            "revised": False,
                        },
                        metadata={
                            "round_index": round_idx,
                            "review_mode": review_mode,
                            "verdict": review.verdict,
                            "reviewer_latency_ms": elapsed_ms,
                            "revision_latency_ms": rev_ms,
                            "findings_count": len(review.findings),
                            "integrity_failed": isinstance(exc, RevisionIntegrityError),
                            "halted": True,
                            "used_fallback": True,
                        },
                        level="WARNING",
                        status_message=str(exc),
                    )
                    rounds.append(
                        _build_sanitized_round(
                            round_index=round_idx,
                            draft=current_draft,
                            review=review,
                            reviewer_latency_ms=elapsed_ms,
                            workspace_id=ctx.workspace_id,
                            revised_draft=None,
                        )
                    )
                    return CoordinationTrace(
                        reviewer_role=reviewer.permissions.role,
                        read_only_enforced=True,
                        max_rounds=max_rounds,
                        rounds_used=round_idx,
                        rounds=rounds,
                        final_verdict="block",
                        final_reply=fallback_reply,
                        used_fallback=True,
                        integrity_failed=isinstance(exc, RevisionIntegrityError),
                        fallback_reason=mask_text_local(str(exc), workspace_id=ctx.workspace_id),
                        total_reviewer_latency_ms=total_latency_ms,
                    )
                rev_ms = round((time.perf_counter() - t_rev) * 1000, 3)
                total_latency_ms = round(total_latency_ms + rev_ms, 3)

                integrity_errors = validate_revision_integrity(ctx.draft, next_draft, round_ctx, review=review)
                if integrity_errors:
                    reason = "; ".join(integrity_errors)
                    logger.warning("UC-08 post-edit integrity check rejected revision: %s", reason)
                    update_langfuse_observation(
                        round_obs,
                        output={
                            "verdict": review.verdict,
                            "final_verdict": "block",
                            "revised": True,
                            "integrity_failed": True,
                        },
                        metadata={
                            "round_index": round_idx,
                            "review_mode": review_mode,
                            "verdict": review.verdict,
                            "reviewer_latency_ms": elapsed_ms,
                            "revision_latency_ms": rev_ms,
                            "findings_count": len(review.findings),
                            "integrity_failed": True,
                            "integrity_errors_count": len(integrity_errors),
                            "halted": True,
                            "used_fallback": True,
                        },
                        level="WARNING",
                        status_message=f"post-edit integrity failed: {reason}",
                    )
                    rounds.append(
                        _build_sanitized_round(
                            round_index=round_idx,
                            draft=current_draft,
                            review=review,
                            reviewer_latency_ms=elapsed_ms,
                            workspace_id=ctx.workspace_id,
                            revised_draft=next_draft,
                        )
                    )
                    safe_reason = mask_text_local(reason, workspace_id=ctx.workspace_id)
                    return CoordinationTrace(
                        reviewer_role=reviewer.permissions.role,
                        read_only_enforced=True,
                        max_rounds=max_rounds,
                        rounds_used=round_idx + 1,
                        rounds=rounds,
                        final_verdict="block",
                        final_reply=fallback_reply,
                        used_fallback=True,
                        integrity_failed=True,
                        fallback_reason=f"post-edit integrity failed: {safe_reason}",
                        total_reviewer_latency_ms=total_latency_ms,
                    )

                update_langfuse_observation(
                    round_obs,
                    output={
                        "verdict": review.verdict,
                        "revised": True,
                        "integrity_failed": False,
                    },
                    metadata={
                        "round_index": round_idx,
                        "review_mode": review_mode,
                        "verdict": review.verdict,
                        "reviewer_latency_ms": elapsed_ms,
                        "revision_latency_ms": rev_ms,
                        "findings_count": len(review.findings),
                        "integrity_failed": False,
                        "halted": False,
                        "used_fallback": False,
                    },
                )
                rounds.append(
                    _build_sanitized_round(
                        round_index=round_idx,
                        draft=current_draft,
                        review=review,
                        reviewer_latency_ms=elapsed_ms,
                        workspace_id=ctx.workspace_id,
                        revised_draft=next_draft,
                    )
                )
                current_draft = next_draft
    finally:
        _ACTIVE_CROSS_WORKSPACE_PROFILES.reset(profiles_token)

    return CoordinationTrace(
        reviewer_role=reviewer.permissions.role,
        read_only_enforced=True,
        max_rounds=max_rounds,
        rounds_used=max_rounds,
        rounds=rounds,
        final_verdict="block",
        final_reply=fallback_reply,
        used_fallback=True,
        total_reviewer_latency_ms=total_latency_ms,
    )
