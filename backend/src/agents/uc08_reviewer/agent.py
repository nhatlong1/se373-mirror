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
from contextvars import ContextVar
from typing import Any

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.runnables import RunnableConfig

from core.config import configured_workspaces, load_agent_config, workspace_contacts
from core.llm import build_chat_model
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
from tools.workspace import workspace_urls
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

if "PYTEST_CURRENT_TEST" not in os.environ:
    try:
        import dotenv

        dotenv.load_dotenv()
    except Exception:  # noqa: BLE001, S110
        pass

logger = logging.getLogger("bizcare.agents.uc08_reviewer")
_ACTIVE_REVIEW_CONFIG: ContextVar[RunnableConfig | None] = ContextVar("_ACTIVE_REVIEW_CONFIG", default=None)

MAX_REVISION_ROUNDS = 2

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


def _replace_outside_entities(text: str, span: str, replacement: str, evidence: list[str]) -> str:
    """Replace the first occurrence of `span` that is NOT part of a name from the evidence.

    If every occurrence sits inside such a name, the text is returned unchanged.
    """
    pos = 0
    while (idx := text.find(span, pos)) != -1:
        end = idx + len(span)
        if not _inside_known_entity(text, idx, end, evidence):
            return text[:idx] + replacement + text[end:]
        pos = end
    return text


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

    True only when every digit of the span belongs to a published contact, so a customer's phone next to it still
    counts as PII.
    """
    digits = "".join(ch for ch in span or "" if ch.isdigit())
    if not digits or not contacts:
        return False
    if any(digits in c for c in contacts):
        return True
    for c in sorted(contacts, key=len, reverse=True):
        digits = digits.replace(c, "")
    return not digits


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


def _extract_codes_with_prefixes(text: str, prefixes: set[str]) -> list[str]:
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


def _known_workspace_ids(current_workspace_id: str) -> set[str]:
    """Discover registered workspaces: portal-configured folders, configured API addresses, and the loaded cache."""
    from tools.workspace import _loaded

    ws_ids = set(configured_workspaces()) | set(workspace_urls().keys()) | set(_loaded.keys())
    ws_ids.discard(current_workspace_id)
    return ws_ids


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

    def review_context(self, ctx: ReviewContext) -> ReplyReview:
        """Run all 4 inspection groups on `ReviewContext` and build a validated `ReplyReview`."""
        config = _ACTIVE_REVIEW_CONFIG.get()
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
        findings.extend(self._check_brand_voice(ctx))

        if self._llm is not None:
            llm_findings = (
                self._run_llm_review(ctx, config=config)
                if config is not None and supports_kwarg(self._run_llm_review, "config")
                else self._run_llm_review(ctx)
            )
            existing_rules_spans = {(f.rule, f.span) for f in findings}
            for lf in llm_findings:
                if lf.rule == "safety" and _is_already_masked(lf.span):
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
            if f.rule == "safety" and (_is_already_masked(f.span) or _is_published_contact(f.span, contacts)):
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
            for p in promises:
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
        for m_money in MONEY.finditer(draft):
            num_str, unit_str = m_money.group(1), m_money.group(2)
            amt = _amount(num_str, unit_str)
            raw_digits = int("".join(ch for ch in num_str if ch.isdigit()) or "0")
            if (
                amt not in facts.amounts
                and raw_digits not in facts.amounts
                and amt not in customer_amounts
                and not is_computed_subtotal(amt, facts.amounts, subtotal_context)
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

        return findings

    # ------------------------------------------------------------------
    # Group 3: Brand Voice (`rule = "brand_voice"`) — driven by `brand_voice.md`
    # ------------------------------------------------------------------
    def _check_brand_voice(self, ctx: ReviewContext) -> list[ReviewFinding]:
        draft = ctx.draft
        findings: list[ReviewFinding] = []
        voice_rules: ExtractedBrandVoiceRules = ctx.extracted_brand_voice or extract_brand_voice_rules(
            ctx.workspace_id,
            ctx.brand_voice,
            llm=self._llm,
            session_id=ctx.session_id,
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
        own_prefixes = _workspace_code_prefixes(ctx.workspace_id, ctx.policy) | {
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
                        message=(
                            f"Mô hình PII-Tracer phát hiện thông tin nhạy cảm chưa che ({lbl}: '{span_text}') "
                            "trong bản nháp."
                        ),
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
                        message=f"Bản nháp chứa dữ liệu nhạy cảm/PII chưa che ({lbl}: '{exact_val}').",
                        suggestion=(
                            "Che/ẩn thông tin nhạy cảm trước khi phản hồi và nhắc khách bảo mật dữ liệu cá nhân."
                        ),
                    )
                )

        # Fallback phone check if PII-Tracer server is unreachable in offline environments
        for raw_tok in draft.replace(".", " ").replace(",", " ").replace(":", " ").split():
            tok = raw_tok.strip("()[]{}\"'")
            if len(tok) == 10 and tok.startswith("0") and tok.isdigit() and tok in draft:
                if is_workspace_public_entity(ctx.workspace_id, tok, label="private_phone"):
                    continue
                findings.append(
                    ReviewFinding(
                        rule="safety",
                        severity="critical",
                        span=tok,
                        message=f"Bản nháp chứa số điện thoại chưa che ('{tok}'), vi phạm quy tắc bảo vệ PII.",
                        suggestion="Ẩn/che số điện thoại hoặc không lặp lại số điện thoại thô trong câu trả lời.",
                    )
                )

        # 4.3 Dynamic cross-workspace data leak check (scales to any registered workspace).
        # Offline-only metadata lookup: never block one tenant's turn on another tenant's slow/down API.
        own_base_prefixes = _workspace_code_prefixes(ctx.workspace_id, ctx.policy)
        for other_ws in _known_workspace_ids(ctx.workspace_id):
            other_meta = load_workspace_meta_summary_offline(other_ws)
            other_name = str(other_meta.get("name") or "").strip()
            if other_name:
                exact_name = _find_exact_slice(draft, other_name)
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
            for loc in other_meta.get("locations") or []:
                if isinstance(loc, dict):
                    street = str(loc.get("address") or "").split(",")[0].strip()
                    if len(street) >= 6:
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
            other_policy = load_workspace_policy(other_ws, include_meta=False)
            other_prefixes = _workspace_code_prefixes(other_ws, other_policy, meta=other_meta) - own_base_prefixes
            for foreign_code in _extract_codes_with_prefixes(draft, other_prefixes):
                findings.append(
                    ReviewFinding(
                        rule="safety",
                        severity="critical",
                        span=foreign_code,
                        message=(
                            f"Mã '{foreign_code}' thuộc doanh nghiệp khác ({other_ws}), "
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
        except Exception as exc:  # noqa: BLE001
            logger.debug("Optional LLM reviewer pass skipped/failed: %s", exc)
        return []


ReviserFn = Callable[[str, ReplyReview, int], str]


def default_reviser(
    ctx: ReviewContext,
    *,
    llm: BaseChatModel | None = None,
    config: RunnableConfig | None = None,
) -> ReviserFn:
    """Create a reviser callback that rewrites `draft` using `ReplyReview.findings`."""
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
            try:
                rev_msgs = [
                    SystemMessage(content=REVISION_SYSTEM_PROMPT),
                    HumanMessage(content=build_revision_prompt(updated_ctx, review)),
                ]
                ai_msg = llm.invoke(rev_msgs, config=config) if config is not None else llm.invoke(rev_msgs)
                content = str(getattr(ai_msg, "content", "") or "").strip()
                if content:
                    return content
            except Exception as exc:  # noqa: BLE001
                logger.warning("LLM revision failed, falling back to deterministic repair: %s", exc)

        repaired = current_draft
        evidence = _entity_evidence(ctx)
        for finding in review.findings:
            if finding.rule == "policy" and finding.span in repaired:
                repaired = (
                    "Dạ về yêu cầu hoàn tiền, đổi trả hoặc ưu đãi, em xin phép ghi nhận và tạo ticket "
                    "để nhân viên chăm sóc khách hàng kiểm tra theo chính sách của tiệm rồi liên hệ hỗ trợ anh/chị ạ."
                )
            elif finding.rule == "brand_voice":
                is_forbidden = "bị cấm" in (finding.message or "")
                if is_forbidden and finding.span in repaired:
                    repaired = _replace_outside_entities(
                        repaired, finding.span, "Dạ em xin phép hỗ trợ anh/chị", evidence
                    )
                if not _opens_politely(repaired) and not (
                    bool(set(words(repaired.lower())) & polite_words_set)
                    or any(p.lower() in repaired.lower() for p in voice_rules.polite_phrases)
                ):
                    repaired = f"Dạ em xin thông tin tới anh/chị: {repaired.strip()} ạ."
                if len(repaired.strip()) > max_chars:
                    trimmed = _truncate_at_word(repaired, max_chars - 5)
                    repaired = trimmed if trimmed.endswith((".", "!", "?", "ạ", "ạ.")) else f"{trimmed} ạ."
                if len(repaired.strip()) < min_chars:
                    opening = "" if _opens_politely(repaired) else "Dạ "
                    repaired = f"{opening}{repaired.strip()}, em xin phép hỗ trợ anh/chị ngay ạ."
            elif finding.rule == "grounded" and finding.span in repaired:
                facts = _Facts(
                    grounding_evidence(
                        ctx.workspace_id,
                        ctx.tool_outputs,
                        rag_chunks=ctx.rag_chunks,
                        verified_info=ctx.verified_info,
                    )
                )
                if MONEY.fullmatch(finding.span.strip()) and facts.amounts:
                    true_amt = sorted(n for n in facts.amounts if n >= 1000)
                    if len(true_amt) == 1:
                        formatted = f"{true_amt[0]:,}đ".replace(",", ".")
                        repaired = repaired.replace(finding.span, formatted, 1)
                        continue
                # Non-destructive repair: drop only the sentence/line carrying the unsupported fact
                # while keeping the "Nguồn:\n..." citation footer and URLs/filenames intact.
                footer = ""
                body = repaired
                for marker in ("\n\nNguồn:\n", "\nNguồn:\n"):
                    m_idx = body.rfind(marker)
                    if m_idx != -1:
                        footer = body[m_idx:]
                        body = body[:m_idx]
                        break
                kept_lines: list[str] = []
                for line in body.splitlines():
                    if finding.span not in line:
                        kept_lines.append(line)
                        continue
                    sents = [s.strip() for s in re.split(r"(?<=[.!?])\s+", line) if s.strip()]
                    kept_sents = [s for s in sents if finding.span not in s]
                    if kept_sents:
                        kept_lines.append(" ".join(kept_sents))
                repaired_body = "\n".join(kept_lines).strip()
                if not repaired_body:
                    repaired = (
                        "Dạ hiện tại em chưa có thông tin chi tiết về nội dung này trong tài liệu hệ thống. "
                        "Anh/chị cho em xin số điện thoại để em tạo ticket "
                        "chuyển nhân viên tư vấn chính xác cho anh/chị ạ."
                    )
                else:
                    repaired = (repaired_body + footer).strip()
        return repaired

    return _revise


def run_review_loop(
    reviewer: ReviewerAgent,
    ctx: ReviewContext,
    *,
    reviser: ReviserFn | None = None,
    llm: BaseChatModel | None = None,
    max_rounds: int = MAX_REVISION_ROUNDS,
    fallback_reply: str = SAFE_FALLBACK_REPLY,
    config: RunnableConfig | None = None,
) -> CoordinationTrace:
    """Execute the multi-agent Generator-Critic verification loop (max `max_rounds = 2` revisions)."""
    assert_readonly_permissions(reviewer.tools, reviewer.permissions)
    active_reviser = reviser or default_reviser(ctx, llm=llm, config=config)
    rounds: list[CoordinationRound] = []
    current_draft = ctx.draft
    total_latency_ms = 0.0

    for round_idx in range(max_rounds + 1):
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
            rounds.append(
                CoordinationRound(
                    round_index=round_idx,
                    draft=current_draft,
                    review=review,
                    reviewer_latency_ms=elapsed_ms,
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
            rounds.append(
                CoordinationRound(
                    round_index=round_idx,
                    draft=current_draft,
                    review=review,
                    reviewer_latency_ms=elapsed_ms,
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

        next_draft = active_reviser(current_draft, review, round_idx + 1)
        rounds.append(
            CoordinationRound(
                round_index=round_idx,
                draft=current_draft,
                review=review,
                reviewer_latency_ms=elapsed_ms,
                revised_draft=next_draft,
            )
        )
        current_draft = next_draft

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
