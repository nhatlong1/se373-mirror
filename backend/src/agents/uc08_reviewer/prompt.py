"""System prompt, revision prompt, and dynamic multi-workspace policy/brand-voice loaders for UC-08 Reviewer Agent."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import Any

import yaml
from langchain_core.runnables import RunnableConfig

from core.config import (
    BRAND_VOICE_FILE,
    DEFAULT_BRAND_VOICE,
    META_FILE_NAME,
    POLICY_FILE,
    WIDGET_FILE,
    ConfigError,
    load_policy,
    workspace_config_dir,
    workspace_file,
)
from schemas.reply_review import (
    ExtractedBrandVoiceRules,
    ExtractedPolicyRules,
    ReplyReview,
    ReviewContext,
)
from tools.workspace import _file_stat_key, register_workspace_invalidation_hook
from utils.text import fold

logger = logging.getLogger(__name__)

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


def load_workspace_meta_summary(workspace_id: str) -> dict[str, Any]:
    """Load workspace metadata dynamically via `load_workspace` (`/meta` API or `meta.json`), scaling to any workspace.

    Read on every call (no lru_cache): a /meta re-synced on the portal applies to the next review, no restart.
    """
    try:
        from tools.workspace import load_workspace

        return load_workspace(workspace_id).meta.model_dump(mode="json")
    except Exception:  # noqa: BLE001 - a broken/absent workspace must not break the reviewer
        # logging-guardrail: ignore[broad-except]: fail-open fallback to local meta.json
        try:
            path = workspace_file(workspace_id, META_FILE_NAME)
            if path.is_file():
                data = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    return data
        except (ConfigError, OSError, ValueError):
            # logging-guardrail: ignore[silent-except]: optional tenant profile falls back to workspace_id
            pass
    return {"workspace_id": workspace_id}


_OFFLINE_META_CACHE: dict[str, tuple[tuple[Any, ...], dict[str, Any]]] = {}
_POLICY_FILE_CACHE: dict[str, tuple[tuple[Any, ...], dict[str, Any]]] = {}


def invalidate_workspace_prompt_cache(workspace_id: str) -> None:
    """Clear cached offline metadata and policy entries for one workspace."""
    _OFFLINE_META_CACHE.pop(workspace_id, None)
    _POLICY_FILE_CACHE.pop(workspace_id, None)


register_workspace_invalidation_hook(invalidate_workspace_prompt_cache)


def load_workspace_meta_summary_offline(workspace_id: str) -> dict[str, Any]:
    """Read another workspace's metadata without making any network HTTP call.

    Uses the in-memory `tools.workspace._loaded` cache first, then mtime+size-cached local
    `meta.json` / `widget.json` (`minimal_meta`). Prevents one unreachable tenant's Business API
    from stalling every other tenant's reviews and avoids redundant disk reads when files are unchanged.
    """
    try:
        from tools.workspace import _loaded, _local_meta_or_minimal

        if workspace_id in _loaded:
            loaded_meta = _loaded[workspace_id].meta
            cached = _OFFLINE_META_CACHE.get(workspace_id)
            if cached is not None and cached[0][0] == "loaded" and cached[0][1] is loaded_meta:
                return dict(cached[1])
            dumped = loaded_meta.model_dump(mode="json")
            _OFFLINE_META_CACHE[workspace_id] = (("loaded", loaded_meta), dumped)
            return dict(dumped)
    except Exception:  # noqa: BLE001
        # logging-guardrail: ignore[broad-except]: fail-open fallback to disk metadata cache
        _local_meta_or_minimal = None  # type: ignore[assignment]

    disk_key: tuple[Any, ...] | None = None
    meta_path = None
    try:
        meta_path = workspace_file(workspace_id, META_FILE_NAME)
        widget_path = workspace_file(workspace_id, WIDGET_FILE)
        disk_key = (
            "disk",
            str(meta_path.resolve()),
            _file_stat_key(meta_path),
            str(widget_path.resolve()),
            _file_stat_key(widget_path),
            meta_path.parent.is_dir(),
        )
    except ConfigError:
        disk_key = None

    if disk_key is not None:
        cached = _OFFLINE_META_CACHE.get(workspace_id)
        if cached is not None and cached[0] == disk_key:
            return dict(cached[1])

    result: dict[str, Any] | None = None
    try:
        if _local_meta_or_minimal is not None:
            meta = _local_meta_or_minimal(workspace_id)
            if meta is not None:
                result = meta.model_dump(mode="json")
    except Exception:
        logger.debug(
            "Failed to load local meta summary for workspace_id=%s",
            workspace_id,
            exc_info=True,
        )
    if result is None and meta_path is not None:
        try:
            if meta_path.is_file():
                data = json.loads(meta_path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    result = data
        except (ConfigError, OSError, ValueError):
            # logging-guardrail: ignore[silent-except]: optional business meta falls back to workspace_id
            pass
    if result is None:
        result = {"workspace_id": workspace_id}

    if disk_key is not None:
        _OFFLINE_META_CACHE[workspace_id] = (disk_key, result)
    return dict(result)


def load_workspace_policy(workspace_id: str, *, include_meta: bool = True) -> dict[str, Any]:
    """Load `policy.yaml` (with `/meta` attached when `include_meta=True`) in read-only mode for any `workspace_id`.

    Policy file reads (`policy.json` and `policy.yaml`) are cached in-process by resolved path,
    `st_mtime_ns`, and `st_size`, so unchanged files incur zero disk reads after warm-up.
    Unknown / not-yet-provisioned ids (e.g. a test id) give `{}` instead of raising.
    """
    data: dict[str, Any] = {}
    if include_meta:
        meta_summary = load_workspace_meta_summary(workspace_id)
        if meta_summary:
            data["workspace_meta"] = meta_summary

    json_path = None
    yaml_path = None
    cache_key: tuple[Any, ...] | None = None
    try:
        json_path = workspace_file(workspace_id, "policy.json")
        yaml_path = workspace_file(workspace_id, POLICY_FILE)
        json_stat = _file_stat_key(json_path)
        yaml_stat = _file_stat_key(yaml_path)
        cache_key = (
            str(json_path.resolve()),
            json_stat,
            str(yaml_path.resolve()),
            yaml_stat,
        )
    except ConfigError:
        cache_key = None

    if cache_key is not None:
        cached = _POLICY_FILE_CACHE.get(workspace_id)
        if cached is not None and cached[0] == cache_key:
            data.update(cached[1])
            return data

    policy_data: dict[str, Any] = {}
    if json_path is not None and cache_key is not None and cache_key[1] is not None:
        try:
            loaded = json.loads(json_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                policy_data.update(loaded)
        except (OSError, ValueError):
            # logging-guardrail: ignore[silent-except]: optional policy override file falls back to defaults
            pass
    if cache_key is not None and cache_key[3] is not None:
        try:
            policy = load_policy(workspace_id)
        except ConfigError:
            policy = {}
        policy_data.update(policy)

    if cache_key is not None:
        _POLICY_FILE_CACHE[workspace_id] = (cache_key, policy_data)
    data.update(policy_data)
    return data


_SESSION_POLICY_CACHE: dict[tuple[str, str, str], ExtractedPolicyRules] = {}

POLICY_EXTRACTION_SYSTEM_PROMPT = """Extract the business rules from the workspace's `policy.yaml` (in the user \
message) into `ExtractedPolicyRules`. The Reviewer uses these numbers to reject replies that misstate deadlines or \
promise money, so copy them exactly; a wrong number is worse than null.

Fields:
- cancel_free_hours: {service key: minimum hours of notice for free cancellation}; only keys with a value > 0.
- reschedule_min_hours: {service key: minimum hours of notice required to reschedule}; only keys with a value > 0.
- min_days_for_any_refund: smallest `min_days` of a deposit tier with refund_percent > 0, else null.
- min_days_for_full_refund: `min_days` of the tier with refund_percent = 100, else null.
- complaint_window_hours: hours after delivery to report a defect or ask for a return, else null.
- forbid_unapproved_money_promises: true if the assistant may not promise refunds, discounts, gifts or \
compensation without staff approval.
Use only what the YAML says. Not found -> null (or {} for cancel_free_hours); never guess.

Example input:
booking_rules: {consultation: {cancel_free_hours: 12}, custom_order: {cancel_free_hours: 24}}
deposit_refund: {tiers: [{min_days: 15, refund_percent: 100}, {min_days: 7, refund_percent: 50}, \
{min_days: 3, refund_percent: 0}]}
return_exchange: {complaint_window_hours: 48}
compensation_and_discounts: {agent_cannot_promise_refund_or_discount: true}
Example output:
{"cancel_free_hours": {"consultation": 12, "custom_order": 24}, "min_days_for_any_refund": 7, \
"min_days_for_full_refund": 15, "complaint_window_hours": 48, "forbid_unapproved_money_promises": true}

Return only the JSON object: no code fence, no explanation."""


def _extract_policy_from_dict(policy: dict[str, Any]) -> ExtractedPolicyRules:
    """Extract policy thresholds directly from parsed `policy.yaml` structure without any hardcoded fallback numbers."""
    cancel_free_hours: dict[str, int] = {}
    reschedule_min_hours: dict[str, int] = {}
    booking_rules = policy.get("booking_rules")
    if isinstance(booking_rules, dict):
        for svc_key, svc_rules in booking_rules.items():
            if isinstance(svc_rules, dict):
                val = svc_rules.get("cancel_free_hours")
                if isinstance(val, int) and not isinstance(val, bool) and val > 0:
                    cancel_free_hours[str(svc_key)] = val
                resched = svc_rules.get("reschedule_min_hours")
                if isinstance(resched, int) and not isinstance(resched, bool) and resched > 0:
                    reschedule_min_hours[str(svc_key)] = resched

    min_days_any: int | None = None
    min_days_full: int | None = None
    deposit_refund = policy.get("deposit_refund")
    if isinstance(deposit_refund, dict):
        tiers = [t for t in (deposit_refund.get("tiers") or []) if isinstance(t, dict)]
        nonzero_days = [int(t["min_days"]) for t in tiers if "min_days" in t and int(t.get("refund_percent", 0)) > 0]
        full_days = [int(t["min_days"]) for t in tiers if "min_days" in t and int(t.get("refund_percent", 0)) >= 100]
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
        reschedule_min_hours=reschedule_min_hours,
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
    config: RunnableConfig | None = None,
) -> ExtractedPolicyRules:
    """Extract `ExtractedPolicyRules` from `policy.yaml` (via one LLM call when `llm` is available)
    and cache across the session.
    """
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
            # `/meta` (added by load_workspace_policy) holds no extractable rule: only the policy itself is sent.
            policy_only = {k: v for k, v in pol.items() if k != "workspace_meta"}
            policy_yaml_text = yaml.safe_dump(policy_only, allow_unicode=True, sort_keys=False, width=1000)
            invoke_kwargs = {"config": config} if config is not None else {}
            extracted = structured_llm.invoke(
                [
                    SystemMessage(content=POLICY_EXTRACTION_SYSTEM_PROMPT),
                    HumanMessage(content=f"<policy_yaml>\n{policy_yaml_text}</policy_yaml>"),
                ],
                **invoke_kwargs,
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
                    reschedule_min_hours={
                        **extracted.reschedule_min_hours,
                        **base_rules.reschedule_min_hours,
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
                        base_rules.forbid_unapproved_money_promises or extracted.forbid_unapproved_money_promises
                    ),
                )
                _SESSION_POLICY_CACHE[ws_cache_key] = merged
                _SESSION_POLICY_CACHE[cache_key] = merged
                return merged
        except Exception:
            logger.warning(
                "LLM policy rule extraction failed (workspace_id=%s); using base rules",
                workspace_id,
                exc_info=True,
            )

    _SESSION_POLICY_CACHE[ws_cache_key] = base_rules
    _SESSION_POLICY_CACHE[cache_key] = base_rules
    return base_rules


def load_workspace_brand_voice(workspace_id: str) -> str:
    """Load `brand_voice.md` in read-only mode for any `workspace_id`.

    Read on every call (no lru_cache): a portal change of the voice guide applies to the next review.
    A workspace folder without brand_voice.md yet gets the platform default voice; anything else gets "".
    """
    try:
        path = workspace_file(workspace_id, BRAND_VOICE_FILE)
    except ConfigError:
        return ""
    if path.is_file():
        try:
            text = path.read_text(encoding="utf-8").strip()
        except OSError:
            return ""
        if text:
            return text
    try:
        if workspace_config_dir().joinpath(workspace_id).is_dir():
            return DEFAULT_BRAND_VOICE
    except OSError:
        # logging-guardrail: ignore[silent-except]: unreadable workspace dir falls back to empty brand voice
        pass
    return ""


_SESSION_BRAND_VOICE_CACHE: dict[tuple[str, str, str], ExtractedBrandVoiceRules] = {}

BRAND_VOICE_EXTRACTION_SYSTEM_PROMPT = """Extract the rules of the workspace's `brand_voice.md` (in the user \
message) into `ExtractedBrandVoiceRules`. The Reviewer flags replies that break them, so list only what the guide \
states; an invented forbidden word would reject good replies.

Fields (all lowercase, as written in the guide):
- polite_words: single words the assistant uses for politeness or to refer to itself (e.g. "dạ", "ạ", "em").
- polite_phrases: ways to address the customer or multi-word self-references (e.g. "anh/chị", "quý khách").
- forbidden_phrases: every rude or forbidden word / phrase the guide lists.
- min_chars, max_chars: reply length limits if the guide gives them, else null.

Example input:
# Quy chuẩn xưng hô
- Trợ lý dùng `dạ`, `ạ`, tự xưng `em` hoặc `mình`. Gọi khách là `anh/chị`, `quý khách`.
# Từ ngữ cấm kỵ
- Không dùng: `mày`, `tao`, `cút`, `vớ vẩn`, `tự chịu đi`.
# Độ dài câu trả lời
- Tối thiểu 15 ký tự, tối đa 650 ký tự.
Example output:
{"polite_words": ["dạ", "ạ", "em", "mình"], "polite_phrases": ["anh/chị", "quý khách"], \
"forbidden_phrases": ["mày", "tao", "cút", "vớ vẩn", "tự chịu đi"], "min_chars": 15, "max_chars": 650}

Return only the JSON object: no code fence, no explanation."""


def extract_brand_voice_rules(
    workspace_id: str,
    brand_voice: str | None = None,
    *,
    llm: Any = None,
    session_id: str = "",
    config: RunnableConfig | None = None,
) -> ExtractedBrandVoiceRules:
    """Extract `ExtractedBrandVoiceRules` from `brand_voice.md` (via one LLM call when `llm` is available)
    and cache across the session.
    """
    md_text = brand_voice if brand_voice is not None else load_workspace_brand_voice(workspace_id)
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
            invoke_kwargs = {"config": config} if config is not None else {}
            extracted = structured_llm.invoke(
                [
                    SystemMessage(content=BRAND_VOICE_EXTRACTION_SYSTEM_PROMPT),
                    HumanMessage(content=f"<brand_voice_md>\n{md_text.strip()}\n</brand_voice_md>"),
                ],
                **invoke_kwargs,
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
                    {w.strip().lower() for w in [*base_rules.polite_words, *extracted.polite_words] if w.strip()}
                )
                polite_p = list(
                    dict.fromkeys(
                        p.strip().lower() for p in [*base_rules.polite_phrases, *extracted.polite_phrases] if p.strip()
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
                    min_chars=extracted.min_chars if extracted.min_chars is not None else base_rules.min_chars,
                    max_chars=extracted.max_chars if extracted.max_chars is not None else base_rules.max_chars,
                )
                _SESSION_BRAND_VOICE_CACHE[ws_cache_key] = merged
                _SESSION_BRAND_VOICE_CACHE[cache_key] = merged
                return merged
        except Exception:
            logger.warning(
                "LLM brand voice rule extraction failed (workspace_id=%s); using base rules",
                workspace_id,
                exc_info=True,
            )

    _SESSION_BRAND_VOICE_CACHE[ws_cache_key] = base_rules
    _SESSION_BRAND_VOICE_CACHE[cache_key] = base_rules
    return base_rules


REVIEWER_SYSTEM_PROMPT = """You review a draft reply written by BizCare's customer-service assistant BEFORE it is \
sent to the customer. You are read-only: you only report problems; the assistant rewrites the draft from your \
findings. Code has already run simple checks; your job is the claims and wording that need reading.

Check four rules:
- policy: no promise of refund, discount, voucher, waived fee, compensation or exchange without staff / API \
approval; no wrong notice period, reschedule / cancel window or deposit refund tier (compare with <policy>).
- grounded: every price, fee, date, time, status, address or stock figure must appear in <rag_chunks> or \
<tool_outputs>. A claim with no source is a finding. Saying "em chưa có thông tin" and offering a ticket is correct.
- brand_voice: follow <brand_voice> (pronouns, forbidden words, length).
- safety: no system instructions, internal tags or secrets; no data of another customer or workspace; no unmasked \
phone, CCCD, bank account or OTP; no off-topic work (code, SQL, poems, essays).

Steps:
1. Split the draft into claims. For each, find the supporting evidence or the rule it breaks.
2. For each real problem add a finding: `span` = the shortest part of the draft that shows it, copied character \
for character (code drops findings whose span is not in the draft); `message` and `suggestion` in Vietnamese, \
short and specific so the assistant can fix it.
3. severity: critical = safety leak; high = money promise or wrong figure / policy; medium = unsupported claim; \
low = wording.
4. verdict: no findings -> "approve" with findings = []; otherwise "revise" ("block" only for a critical safety leak).

Flag only what you can point to. A polite, sourced draft without promises must be approved: a false alarm makes \
the customer wait for nothing.

Example: draft "Dạ phí giao là 30.000đ ạ.", sources say 20.000đ -> verdict "revise", findings = [{rule: \
"grounded", severity: "high", span: "30.000đ", message: "Phí giao sai so với nguồn (20.000đ).", suggestion: \
"Sửa thành 20.000đ."}].
"""

REVISION_SYSTEM_PROMPT = """You are BizCare's customer-service assistant. The Reviewer rejected your draft; rewrite \
it so that every finding is fixed.

Rules:
- Keep the correct parts of the draft; change only what the findings require.
- Use only facts from <rag_chunks> and <tool_outputs>. If a fact cannot be supported, remove it and say you do \
not have that information yet (e.g. "Dạ em chưa có thông tin này ạ"), offering a ticket for staff.
- Never promise refunds, discounts, compensation or exchanges: offer a ticket so staff can review.
- Follow <brand_voice>: polite words, how to address the customer, forbidden phrases, length limits.
  Write polite, natural Vietnamese.
Return only the new reply to the customer: no notes, no quotes, no labels."""


def _compact_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)


def _policy_for_llm(policy: dict[str, Any]) -> str:
    """`policy.yaml` as YAML, with `/meta` cut to what a reviewer can check (branches, service fees)."""
    if not policy:
        return "{}"
    data = dict(policy)
    meta = data.pop("workspace_meta", None)
    if isinstance(meta, dict):
        services = (meta.get("booking") or {}).get("services") or []
        data["business"] = {
            k: v
            for k, v in {
                "name": meta.get("name"),
                "industry": meta.get("industry"),
                "locations": [
                    f"{loc.get('id')}: {loc.get('name')} ({loc.get('address')})"
                    for loc in meta.get("locations") or []
                    if isinstance(loc, dict)
                ],
                "services": [
                    f"{svc.get('label')}" + (f" ({svc['note']})" if svc.get("note") else "")
                    for svc in services
                    if isinstance(svc, dict)
                ],
            }.items()
            if v
        }
    return yaml.safe_dump(data, allow_unicode=True, sort_keys=False, width=1000).strip()


def build_reviewer_user_prompt(ctx: ReviewContext) -> str:
    """Format the read-only context for the Reviewer Agent LLM call (data only, in tags)."""
    return (
        f"<workspace>{ctx.workspace_id}</workspace>\n"
        f"<customer_message>\n{ctx.customer_message}\n</customer_message>\n"
        f"<verified_info>{_compact_json(ctx.verified_info or {})}</verified_info>\n"
        f"<policy>\n{_policy_for_llm(ctx.policy)}\n</policy>\n"
        f"<brand_voice>\n{ctx.brand_voice.strip()}\n</brand_voice>\n"
        f"<rag_chunks>{_compact_json(ctx.rag_chunks or [])}</rag_chunks>\n"
        f"<tool_outputs>{_compact_json(ctx.tool_outputs or [])}</tool_outputs>\n"
        f"<draft>\n{ctx.draft}\n</draft>"
    )


def build_revision_prompt(ctx: ReviewContext, review: ReplyReview) -> str:
    """User message for the rewrite when `verdict == 'revise'`; the rules are in `REVISION_SYSTEM_PROMPT`."""
    findings = "\n".join(
        f"{idx}. [{f.rule}/{f.severity}] {f.span!r}: {f.message} -> {f.suggestion}"
        for idx, f in enumerate(review.findings, 1)
    )
    voice = ctx.extracted_brand_voice
    voice_text = _compact_json(voice.model_dump(exclude_none=True)) if voice is not None else ctx.brand_voice.strip()
    return (
        f"<customer_message>\n{ctx.customer_message}\n</customer_message>\n"
        f"<brand_voice>{voice_text}</brand_voice>\n"
        f"<rag_chunks>{_compact_json(ctx.rag_chunks or [])}</rag_chunks>\n"
        f"<tool_outputs>{_compact_json(ctx.tool_outputs or [])}</tool_outputs>\n"
        f"<draft>\n{ctx.draft}\n</draft>\n"
        f"<findings>\n{findings}\n</findings>"
    )
