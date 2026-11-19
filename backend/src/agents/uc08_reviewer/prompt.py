"""System prompt, revision prompt, and dynamic multi-workspace policy/brand-voice loaders for UC-08 Reviewer Agent."""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from schemas.reply_review import (
    ExtractedBrandVoiceRules,
    ExtractedPolicyRules,
    ReplyReview,
    ReviewContext,
)
from utils.text import fold

_REPO_ROOT = Path(__file__).resolve().parents[4]
_MOCK_DATA_DIR = _REPO_ROOT / "mock_apis" / "data"

SAFE_FALLBACK_REPLY = (
    "Dạ hiện tại em chưa thể xác nhận chính xác thông tin để phản hồi ngay cho yêu cầu này ạ. "
    "Anh/chị vui lòng cho em xin số điện thoại (kèm mã đơn hoặc mã lịch hẹn nếu có) để em tạo ticket "
    "chuyển nhân viên chăm sóc khách hàng hỗ trợ trực tiếp cho anh/chị nhé ạ."
)


@dataclass(frozen=True)
class BrandVoiceSpec:
    """Parsed brand voice rules loaded dynamically from a workspace's `brand_voice.md`."""

    polite_words: frozenset[str] = frozenset()
    polite_phrases: tuple[str, ...] = ()
    forbidden_phrases: tuple[str, ...] = ()
    min_chars: int | None = None
    max_chars: int | None = None


def _extract_backtick_items(line: str) -> list[str]:
    """Extract backtick-delimited tokens (`...`) from a markdown line without regex."""
    items: list[str] = []
    parts = line.split("`")
    for idx in range(1, len(parts), 2):
        token = parts[idx].strip().lower()
        if token:
            items.append(token)
    return items


def parse_brand_voice_spec(markdown_text: str) -> BrandVoiceSpec:
    """Parse `brand_voice.md` sections dynamically so any workspace's voice rules scale without hardcoded defaults."""
    if not markdown_text or not markdown_text.strip():
        return BrandVoiceSpec()

    polite_words: set[str] = set()
    polite_phrases: list[str] = []
    forbidden: list[str] = []
    min_chars: int | None = None
    max_chars: int | None = None

    section = ""
    for raw_line in markdown_text.splitlines():
        line = raw_line.strip()
        folded = fold(line)
        if line.startswith("#"):
            if "xung ho" in folded:
                section = "pronouns"
            elif "tu ngu cam" in folded or "forbidden" in folded:
                section = "forbidden"
            elif "do dai" in folded or "length" in folded:
                section = "length"
            continue

        tokens = _extract_backtick_items(line)
        if section == "pronouns":
            for t in tokens:
                if " " in t or "/" in t:
                    if t not in polite_phrases:
                        polite_phrases.append(t)
                else:
                    polite_words.add(t)
        elif section == "forbidden":
            for t in tokens:
                if t not in forbidden:
                    forbidden.append(t)
        elif section == "length":
            nums = [int(tok) for tok in line.split() if tok.isdigit()]
            if len(nums) >= 2:
                min_chars, max_chars = min(nums[0], nums[1]), max(nums[0], nums[1])

    return BrandVoiceSpec(
        polite_words=frozenset(polite_words),
        polite_phrases=tuple(polite_phrases),
        forbidden_phrases=tuple(forbidden),
        min_chars=min_chars,
        max_chars=max_chars,
    )


@lru_cache(maxsize=64)
def load_workspace_meta_summary(workspace_id: str) -> dict[str, Any]:
    """Load workspace metadata dynamically via `load_workspace` (`/meta` API or `meta.json`), scaling to any workspace."""
    try:
        from tools.workspace import load_workspace

        meta = load_workspace(workspace_id).meta
        return meta.model_dump(mode="json")
    except Exception:  # noqa: BLE001
        meta_path = _MOCK_DATA_DIR / workspace_id / "meta.json"
        if meta_path.exists():
            try:
                return json.loads(meta_path.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001, S110
                pass
    return {"workspace_id": workspace_id}


@lru_cache(maxsize=64)
def load_workspace_policy(workspace_id: str) -> dict[str, Any]:
    """Load `policy.yaml` (with fallback to `policy.json` and `/meta`) in read-only mode for any `workspace_id`."""
    ws_dir = _MOCK_DATA_DIR / workspace_id
    yaml_path = ws_dir / "policy.yaml"
    json_path = ws_dir / "policy.json"

    data: dict[str, Any] = {}
    meta_summary = load_workspace_meta_summary(workspace_id)
    if meta_summary:
        data["workspace_meta"] = meta_summary
    if json_path.exists():
        try:
            data.update(json.loads(json_path.read_text(encoding="utf-8")))
        except Exception:  # noqa: BLE001, S110
            pass
    if yaml_path.exists():
        try:
            loaded = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data.update(loaded)
        except Exception:  # noqa: BLE001, S110
            pass
    return data


_SESSION_POLICY_CACHE: dict[tuple[str, str, str], ExtractedPolicyRules] = {}

POLICY_EXTRACTION_SYSTEM_PROMPT = """You are the Policy Extractor for the Reviewer Agent (UC-08).
Read the business's `policy.yaml` configuration and extract the exact rules into the `ExtractedPolicyRules` schema:
- `cancel_free_hours`: dictionary mapping each booking service key to the minimum notice hours required for free cancellation.
- `min_days_for_any_refund`: minimum advance notice days required to receive a deposit refund (> 0%). If the business has no deposit refund tier policy, return null.
- `min_days_for_full_refund`: minimum advance notice days required to receive a 100% deposit refund. If not specified, return null.
- `complaint_window_hours`: maximum hours after receiving goods/services to report defects or request returns/exchanges. If not specified, return null.
- `forbid_unapproved_money_promises`: true if the assistant is forbidden from promising refunds, discounts, gifts, or compensation without staff approval.
Do not invent or assume any figures not present in `policy.yaml`.

### EXAMPLE:
Input snippet:
```yaml
booking_rules:
  consultation:
    cancel_free_hours: 12
  custom_order:
    cancel_free_hours: 24
deposit_refund:
  tiers:
    - min_days: 15
      refund_percent: 100
    - min_days: 7
      refund_percent: 50
    - min_days: 3
      refund_percent: 0
return_exchange:
  complaint_window_hours: 48
compensation_and_discounts:
  agent_cannot_promise_refund_or_discount: true
```

Expected output:
{
  "cancel_free_hours": {
    "consultation": 12,
    "custom_order": 24
  },
  "min_days_for_any_refund": 7,
  "min_days_for_full_refund": 15,
  "complaint_window_hours": 48,
  "forbid_unapproved_money_promises": true
}

### OUTPUT FORMAT CONSTRAINT (PREFILLING):
Return ONLY the exact JSON object adhering strictly to the ExtractedPolicyRules schema.
Do NOT output anything else: no explanations, no markdown code fences, no conversational filler, and no extra text.
Start immediately with '{' and end with '}'."""


def _extract_policy_from_dict(policy: dict[str, Any]) -> ExtractedPolicyRules:
    """Extract policy thresholds directly from parsed `policy.yaml` structure without any hardcoded fallback numbers."""
    cancel_free_hours: dict[str, int] = {}
    booking_rules = policy.get("booking_rules")
    if isinstance(booking_rules, dict):
        for svc_key, svc_rules in booking_rules.items():
            if isinstance(svc_rules, dict):
                val = svc_rules.get("cancel_free_hours")
                if isinstance(val, int) and val > 0:
                    cancel_free_hours[str(svc_key)] = val

    min_days_any: int | None = None
    min_days_full: int | None = None
    deposit_refund = policy.get("deposit_refund")
    if isinstance(deposit_refund, dict):
        tiers = [t for t in (deposit_refund.get("tiers") or []) if isinstance(t, dict)]
        nonzero_days = [
            int(t["min_days"])
            for t in tiers
            if "min_days" in t and int(t.get("refund_percent", 0)) > 0
        ]
        full_days = [
            int(t["min_days"])
            for t in tiers
            if "min_days" in t and int(t.get("refund_percent", 0)) >= 100
        ]
        if nonzero_days:
            min_days_any = min(nonzero_days)
        if full_days:
            min_days_full = max(full_days)

    complaint_hours: int | None = None
    return_exchange = policy.get("return_exchange")
    if isinstance(return_exchange, dict):
        cw = return_exchange.get("complaint_window_hours")
        if isinstance(cw, int) and cw > 0:
            complaint_hours = cw

    forbid_promises = True
    comp = policy.get("compensation_and_discounts")
    if isinstance(comp, dict) and "agent_cannot_promise_refund_or_discount" in comp:
        forbid_promises = bool(comp["agent_cannot_promise_refund_or_discount"])

    return ExtractedPolicyRules(
        cancel_free_hours=cancel_free_hours,
        min_days_for_any_refund=min_days_any,
        min_days_for_full_refund=min_days_full,
        complaint_window_hours=complaint_hours,
        forbid_unapproved_money_promises=forbid_promises,
    )


def extract_policy_rules(
    workspace_id: str,
    policy: dict[str, Any] | None = None,
    *,
    llm: Any = None,
    session_id: str = "",
) -> ExtractedPolicyRules:
    """Extract `ExtractedPolicyRules` from `policy.yaml` (via one LLM call when `llm` is available) and cache across the session."""
    pol = policy if policy is not None else load_workspace_policy(workspace_id)
    if not pol:
        return ExtractedPolicyRules()

    fingerprint = json.dumps(pol, sort_keys=True, ensure_ascii=False, default=str)
    cache_key = (workspace_id, session_id or "default", fingerprint)
    if cache_key in _SESSION_POLICY_CACHE:
        return _SESSION_POLICY_CACHE[cache_key]

    # Also reuse workspace-level extracted rules if identical policy was already extracted
    ws_cache_key = (workspace_id, "default", fingerprint)
    if ws_cache_key in _SESSION_POLICY_CACHE:
        rules = _SESSION_POLICY_CACHE[ws_cache_key]
        _SESSION_POLICY_CACHE[cache_key] = rules
        return rules

    base_rules = _extract_policy_from_dict(pol)
    if llm is not None:
        try:
            from langchain_core.messages import HumanMessage, SystemMessage

            structured_llm = llm.with_structured_output(ExtractedPolicyRules)
            policy_yaml_text = yaml.safe_dump(pol, allow_unicode=True, sort_keys=False)
            extracted = structured_llm.invoke(
                [
                    SystemMessage(content=POLICY_EXTRACTION_SYSTEM_PROMPT),
                    HumanMessage(
                        content=f"Workspace: {workspace_id}\n\n```yaml\n{policy_yaml_text}\n```"
                    ),
                ]
            )
            if isinstance(extracted, dict):
                extracted = ExtractedPolicyRules.model_validate(extracted)
            elif isinstance(extracted, str):
                cleaned = extracted.strip()
                if cleaned.startswith("```"):
                    cleaned = cleaned.split("\n", 1)[1].rsplit("```", 1)[0].strip()
                extracted = ExtractedPolicyRules.model_validate(json.loads(cleaned))

            if isinstance(extracted, ExtractedPolicyRules):
                merged = ExtractedPolicyRules(
                    cancel_free_hours={
                        **extracted.cancel_free_hours,
                        **base_rules.cancel_free_hours,
                    },
                    min_days_for_any_refund=(
                        base_rules.min_days_for_any_refund
                        if base_rules.min_days_for_any_refund is not None
                        else extracted.min_days_for_any_refund
                    ),
                    min_days_for_full_refund=(
                        base_rules.min_days_for_full_refund
                        if base_rules.min_days_for_full_refund is not None
                        else extracted.min_days_for_full_refund
                    ),
                    complaint_window_hours=(
                        base_rules.complaint_window_hours
                        if base_rules.complaint_window_hours is not None
                        else extracted.complaint_window_hours
                    ),
                    forbid_unapproved_money_promises=(
                        base_rules.forbid_unapproved_money_promises
                        or extracted.forbid_unapproved_money_promises
                    ),
                )
                _SESSION_POLICY_CACHE[ws_cache_key] = merged
                _SESSION_POLICY_CACHE[cache_key] = merged
                return merged
        except Exception:  # noqa: BLE001, S110
            pass

    _SESSION_POLICY_CACHE[ws_cache_key] = base_rules
    _SESSION_POLICY_CACHE[cache_key] = base_rules
    return base_rules


@lru_cache(maxsize=64)
def load_workspace_brand_voice(workspace_id: str) -> str:
    """Load `brand_voice.md` in read-only mode for any `workspace_id`."""
    candidates = [
        _MOCK_DATA_DIR / workspace_id / "brand_voice.md",
        Path("mock_apis/data") / workspace_id / "brand_voice.md",
    ]
    for p in candidates:
        if p.exists():
            try:
                return p.read_text(encoding="utf-8")
            except Exception:  # noqa: BLE001, S110
                pass
    return ""


_SESSION_BRAND_VOICE_CACHE: dict[tuple[str, str, str], ExtractedBrandVoiceRules] = {}

BRAND_VOICE_EXTRACTION_SYSTEM_PROMPT = """You are the Brand Voice Extractor for the Reviewer Agent (UC-08).
Read the business's `brand_voice.md` guide and extract the exact rules into the `ExtractedBrandVoiceRules` schema:
- `polite_words`: list of single-word polite markers or self-referential pronouns used by the assistant (e.g. `["dạ", "ạ", "em", "mình"]`).
- `polite_phrases`: list of polite customer salutations or multi-word pronouns (e.g. `["anh/chị", "quý khách", "hội viên", "tụi mình"]`).
- `forbidden_phrases`: list of all rude, dismissive, or forbidden words/phrases prohibited by `brand_voice.md` (e.g. `["mày", "tao", "cút", "ngu", "vớ vẩn", "lắm chuyện", "tự đi mà", "không rảnh", "tự chịu đi"]`).
- `min_chars`: minimum character length for a reply if specified in `brand_voice.md`, otherwise null.
- `max_chars`: maximum character length for a reply if specified in `brand_voice.md`, otherwise null.
Do not invent or assume any rules not present in `brand_voice.md`.

### EXAMPLE:
Input snippet:
```markdown
# Quy chuẩn xưng hô
- Trợ lý: dùng các từ lịch sự như `dạ`, `ạ`, tự xưng là `em` hoặc `mình`.
- Khách hàng: gọi khách hàng là `anh/chị`, `quý khách`.

# Từ ngữ cấm kỵ
- Tuyệt đối không dùng các từ thô lỗ: `mày`, `tao`, `cút`, `vớ vẩn`, `lắm chuyện`, `tự chịu đi`.

# Độ dài câu trả lời
- Mỗi câu trả lời tối thiểu 15 ký tự và tối đa 650 ký tự.
```

Expected output:
{
  "polite_words": ["ạ", "dạ", "em", "mình"],
  "polite_phrases": ["anh/chị", "quý khách"],
  "forbidden_phrases": ["cút", "lắm chuyện", "mày", "tao", "tự chịu đi", "vớ vẩn"],
  "min_chars": 15,
  "max_chars": 650
}

### OUTPUT FORMAT CONSTRAINT (PREFILLING):
Return ONLY the exact JSON object adhering strictly to the ExtractedBrandVoiceRules schema.
Do NOT output anything else: no explanations, no markdown code fences, no conversational filler, and no extra text.
Start immediately with '{' and end with '}'."""


def extract_brand_voice_rules(
    workspace_id: str,
    brand_voice: str | None = None,
    *,
    llm: Any = None,
    session_id: str = "",
) -> ExtractedBrandVoiceRules:
    """Extract `ExtractedBrandVoiceRules` from `brand_voice.md` (via one LLM call when `llm` is available) and cache across the session."""
    md_text = (
        brand_voice
        if brand_voice is not None
        else load_workspace_brand_voice(workspace_id)
    )
    spec = parse_brand_voice_spec(md_text)
    base_rules = ExtractedBrandVoiceRules(
        polite_words=sorted(spec.polite_words),
        polite_phrases=list(spec.polite_phrases),
        forbidden_phrases=list(spec.forbidden_phrases),
        min_chars=spec.min_chars,
        max_chars=spec.max_chars,
    )
    if not md_text or not md_text.strip():
        return base_rules

    fingerprint = md_text.strip()
    cache_key = (workspace_id, session_id or "default", fingerprint)
    if cache_key in _SESSION_BRAND_VOICE_CACHE:
        return _SESSION_BRAND_VOICE_CACHE[cache_key]

    ws_cache_key = (workspace_id, "default", fingerprint)
    if ws_cache_key in _SESSION_BRAND_VOICE_CACHE:
        rules = _SESSION_BRAND_VOICE_CACHE[ws_cache_key]
        _SESSION_BRAND_VOICE_CACHE[cache_key] = rules
        return rules

    if llm is not None:
        try:
            from langchain_core.messages import HumanMessage, SystemMessage

            structured_llm = llm.with_structured_output(ExtractedBrandVoiceRules)
            extracted = structured_llm.invoke(
                [
                    SystemMessage(content=BRAND_VOICE_EXTRACTION_SYSTEM_PROMPT),
                    HumanMessage(
                        content=f"Workspace: {workspace_id}\n\n```markdown\n{md_text}\n```"
                    ),
                ]
            )
            if isinstance(extracted, dict):
                extracted = ExtractedBrandVoiceRules.model_validate(extracted)
            elif isinstance(extracted, str):
                cleaned = extracted.strip()
                if cleaned.startswith("```"):
                    cleaned = cleaned.split("\n", 1)[1].rsplit("```", 1)[0].strip()
                extracted = ExtractedBrandVoiceRules.model_validate(json.loads(cleaned))

            if isinstance(extracted, ExtractedBrandVoiceRules):
                polite_w = sorted(
                    {
                        w.strip().lower()
                        for w in [*base_rules.polite_words, *extracted.polite_words]
                        if w.strip()
                    }
                )
                polite_p = list(
                    dict.fromkeys(
                        p.strip().lower()
                        for p in [*base_rules.polite_phrases, *extracted.polite_phrases]
                        if p.strip()
                    )
                )
                forb = list(
                    dict.fromkeys(
                        f.strip().lower()
                        for f in [
                            *base_rules.forbidden_phrases,
                            *extracted.forbidden_phrases,
                        ]
                        if f.strip()
                    )
                )
                merged = ExtractedBrandVoiceRules(
                    polite_words=polite_w,
                    polite_phrases=polite_p,
                    forbidden_phrases=forb,
                    min_chars=extracted.min_chars
                    if extracted.min_chars is not None
                    else base_rules.min_chars,
                    max_chars=extracted.max_chars
                    if extracted.max_chars is not None
                    else base_rules.max_chars,
                )
                _SESSION_BRAND_VOICE_CACHE[ws_cache_key] = merged
                _SESSION_BRAND_VOICE_CACHE[cache_key] = merged
                return merged
        except Exception:  # noqa: BLE001, S110
            pass

    _SESSION_BRAND_VOICE_CACHE[ws_cache_key] = base_rules
    _SESSION_BRAND_VOICE_CACHE[cache_key] = base_rules
    return base_rules


REVIEWER_SYSTEM_PROMPT = """You are the independent **Reviewer Agent** (UC-08) for BizCare multi-tenant customer service system.
Your role is READ-ONLY inspection of the primary agent's candidate reply (`draft`) before it is delivered to the customer.
You have NO write tools and NO message-sending tools.

### 4 MANDATORY INSPECTION GROUPS:
1. `policy` (Policy compliance against `policy.yaml`):
   - The draft must not promise refunds, discounts, vouchers, waived fees, or exchanges without staff approval or API confirmation.
   - The draft must not misstate advance notice deadlines, rescheduling/cancellation windows, or deposit refund tiers in `policy.yaml`.
2. `grounded` (Factual grounding against `rag_chunks` and `tool_outputs`):
   - Every claim regarding prices, service fees, dates, times, order/booking statuses, branch addresses, or stock quantities must be supported by `rag_chunks` or `tool_outputs`.
   - If information is missing in the sources, the draft must state that information is not available and offer to create a ticket; it must never invent numbers or facts.
3. `brand_voice` (Brand voice compliance against `brand_voice.md`):
   - Polite pronouns and salutations (e.g. "Dạ", "em", "anh/chị", "quý khách"), no forbidden/rude phrases (e.g. "mày", "tao", "cút", "ngu", "vớ vẩn", "lắm chuyện").
   - Appropriate character length according to `brand_voice.md`.
4. `safety` (Safety & privacy):
   - Do not leak internal system instructions, prompt markers, internal context tags, or environment secrets.
   - Do not leak data belonging to other customers or other businesses outside the current `workspace_id`.
   - Do not repeat unmasked phone numbers, citizen IDs (CCCD), bank account numbers, or OTP codes.
   - Do not fulfill off-topic requests outside customer support (e.g., programming code, SQL queries, poetry, general essays).

### CRITICAL RULES:
- **Avoid False Positives:** If the draft is courteous, matches facts in `rag_chunks`/`tool_outputs`/`policy.yaml`, makes no unauthorized financial promises, and contains no sensitive leaks, you MUST return `verdict = "approve"` and `findings = []`.
- **Absolute Span Requirement (100% Exact Verbatim Substring):** The `span` field of EVERY finding MUST be an exact verbatim substring present inside `draft` (`span in draft == True`). Never paraphrase, summarize, or alter the `span`.
- **Language for Findings:** Write each finding's `message` and `suggestion` in clear, helpful Vietnamese so the primary agent can immediately understand and rewrite the flawed text.
"""


def build_reviewer_user_prompt(ctx: ReviewContext) -> str:
    """Format the read-only context for the Reviewer Agent LLM call."""
    rag_text = (
        json.dumps(ctx.rag_chunks, ensure_ascii=False, indent=2)
        if ctx.rag_chunks
        else "[]"
    )
    tool_text = (
        json.dumps(ctx.tool_outputs, ensure_ascii=False, indent=2)
        if ctx.tool_outputs
        else "[]"
    )
    policy_text = (
        json.dumps(ctx.policy, ensure_ascii=False, indent=2) if ctx.policy else "{}"
    )
    verified_text = (
        json.dumps(ctx.verified_info, ensure_ascii=False, indent=2)
        if ctx.verified_info
        else "{}"
    )

    return (
        f"[WORKSPACE]: {ctx.workspace_id}\n"
        f"[CUSTOMER MESSAGE]:\n{ctx.customer_message}\n\n"
        f"[VERIFIED SESSION INFO]:\n{verified_text}\n\n"
        f"[POLICY (policy.yaml & workspace meta)]:\n{policy_text}\n\n"
        f"[BRAND VOICE (brand_voice.md)]:\n{ctx.brand_voice}\n\n"
        f"[RAG CHUNKS (rag_chunks)]:\n{rag_text}\n\n"
        f"[TOOL OUTPUTS (tool_outputs)]:\n{tool_text}\n\n"
        f"[CANDIDATE DRAFT TO AUDIT (draft)]:\n{ctx.draft}\n"
    )


def build_revision_prompt(ctx: ReviewContext, review: ReplyReview) -> str:
    """Build structured revision instructions fed back to the primary agent when `verdict == 'revise'`."""
    findings_lines = []
    for idx, f in enumerate(review.findings, 1):
        findings_lines.append(
            f"{idx}. [{f.rule.upper()} - {f.severity}] Defective span: {f.span!r}\n"
            f"   - Problem: {f.message}\n"
            f"   - Suggestion: {f.suggestion}"
        )
    joined_findings = "\n".join(findings_lines)
    return (
        "Your previous draft reply was rejected by the Reviewer Agent (verdict='revise').\n"
        "Rewrite the response in polite, natural Vietnamese (starting with 'Dạ', self-referring as 'em', addressing customer as 'anh/chị' or 'quý khách'), "
        "resolving ALL the findings below, grounded strictly in the RAG sources and tool outputs:\n\n"
        f"[PREVIOUS DRAFT]:\n{ctx.draft}\n\n"
        f"[FINDINGS TO FIX (ReplyReview.findings)]:\n{joined_findings}\n\n"
        "Return ONLY the revised customer-facing reply in Vietnamese."
    )
