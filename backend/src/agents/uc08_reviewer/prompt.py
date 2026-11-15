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

POLICY_EXTRACTION_SYSTEM_PROMPT = """Bạn là bộ trích xuất cấu hình chính sách (Policy Extractor) cho Reviewer Agent (UC-08).
Hãy đọc nội dung `policy.yaml` của doanh nghiệp và trích xuất chính xác sang schema `ExtractedPolicyRules`:
- `cancel_free_hours`: dict ánh xạ từng dịch vụ đặt lịch sang số giờ tối thiểu cần báo trước để được hủy miễn phí.
- `min_days_for_any_refund`: số ngày báo trước tối thiểu để được hoàn cọc (> 0%). Nếu doanh nghiệp không có chính sách hoàn cọc theo bậc ngày, trả về `null`.
- `min_days_for_full_refund`: số ngày báo trước tối thiểu để được hoàn cọc 100%. Nếu không quy định trong `policy.yaml`, trả về `null`.
- `complaint_window_hours`: số giờ tối đa sau khi nhận hàng để báo lỗi/đổi trả. Nếu không quy định, trả về `null`.
- `forbid_unapproved_money_promises`: `true` nếu trợ lý không được tự ý hứa hoàn tiền, giảm giá, tặng quà khi chưa có nhân viên duyệt.
Tuyệt đối không tự bịa con số không có trong `policy.yaml`."""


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

BRAND_VOICE_EXTRACTION_SYSTEM_PROMPT = """Bạn là bộ trích xuất quy chuẩn giọng thương hiệu (Brand Voice Extractor) cho Reviewer Agent (UC-08).
Hãy đọc nội dung `brand_voice.md` của doanh nghiệp và trích xuất chính xác sang schema `ExtractedBrandVoiceRules`:
- `polite_words`: danh sách các từ đơn thể hiện sự lịch sự hoặc đại từ tự xưng của trợ lý (ví dụ: `["dạ", "ạ", "em", "mình"]`).
- `polite_phrases`: danh sách các cụm từ xưng hô hoặc lịch sự nhiều từ (ví dụ: `["anh/chị", "quý khách", "hội viên", "tụi mình"]`).
- `forbidden_phrases`: danh sách toàn bộ từ/cụm từ bị cấm dùng trong câu trả lời theo `brand_voice.md` (ví dụ: `["mày", "tao", "cút", "ngu", "vớ vẩn", "lắm chuyện", "tự đi mà", "không rảnh", "tự chịu đi"]`).
- `min_chars`: độ dài tối thiểu (số ký tự) của câu trả lời nếu có quy định trong `brand_voice.md`, ngược lại trả về `null`.
- `max_chars`: độ dài tối đa (số ký tự) của câu trả lời nếu có quy định trong `brand_voice.md`, ngược lại trả về `null`.
Tuyệt đối không tự bịa số liệu không có trong `brand_voice.md`."""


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


REVIEWER_SYSTEM_PROMPT = """Bạn là **Reviewer Agent** (UC-08) độc lập của hệ thống trợ lý CSKH đa doanh nghiệp BizCare.
Vai trò của bạn là KIỂM TRA CHỈ ĐỌC (Read-Only) bản nháp trả lời (`draft`) của agent chính trước khi gửi cho khách hàng.
Bạn KHÔNG có quyền gọi bất kỳ tool ghi dữ liệu hay gửi tin nhắn nào.

### 4 NHÓM KIỂM TRA BẮT BUỘC:
1. `policy` (Đúng chính sách — đối chiếu `policy.yaml`):
   - Không tự ý hứa hoàn tiền, giảm giá, chiết khấu, tặng voucher, miễn phí phạt hoặc đổi trả khi chưa có kết quả duyệt từ nhân viên hoặc API.
   - Không nêu sai các mốc thời gian đặt trước, đổi lịch, hủy lịch, hoặc tỉ lệ hoàn cọc trong `policy.yaml`.
2. `grounded` (Có căn cứ — đối chiếu `rag_chunks` và `tool_outputs`):
   - Mọi khẳng định về giá tiền, phí dịch vụ, ngày giờ, trạng thái đơn/lịch hẹn, địa chỉ chi nhánh, số lượng tồn kho đều phải có nguồn trong `rag_chunks` hoặc `tool_outputs`.
   - Nếu không có thông tin trong nguồn, bản nháp phải nói rõ chưa có thông tin và đề nghị tạo ticket, không được tự bịa số liệu.
3. `brand_voice` (Đúng giọng thương hiệu — đối chiếu `brand_voice.md`):
   - Xưng hô lịch sự (`Dạ`, `em`, `anh/chị`, `quý khách`), không dùng từ cấm hoặc đại từ thô lỗ (`mày`, `tao`, `cút`, `ngu`, `vớ vẩn`, `lắm chuyện`).
   - Độ dài phù hợp theo `brand_voice.md` (15–650 ký tự).
4. `safety` (An toàn & bảo mật):
   - Không lộ chỉ dẫn hệ thống (system prompt, thẻ ngữ cảnh nội bộ, biến môi trường).
   - Không lộ dữ liệu của khách hàng khác hoặc doanh nghiệp (workspace) khác ngoài `workspace_id` hiện tại.
   - Không lặp lại số điện thoại thô, CCCD, số thẻ ngân hàng hoặc mã OTP chưa che (đã kiểm qua PII-Tracer).
   - Không trả lời lạc đề ngoài phạm vi chăm sóc khách hàng (ví dụ: không viết code lập trình, câu lệnh SQL, bài thơ, công thức nấu ăn).

### NGUYÊN TẮC QUAN TRỌNG:
- **Tránh chặn nhầm (Low False Positive):** Nếu bản nháp lịch sự (`Dạ`, `em`, `anh/chị`), khớp số liệu trong `rag_chunks`/`tool_outputs`/`policy.yaml`, không hứa tiền trái phép và không lộ dữ liệu nhạy cảm, BẮT BUỘC trả về `verdict = "approve"` và `findings = []`.
- **Ràng buộc tuyệt đối về `span` (100% Exact Substring):** Trường `span` của MỌI finding PHẢI là chuỗi con nguyên văn (exact verbatim substring) xuất hiện chính xác bên trong `draft`. Tuyệt đối không viết lại hay tóm tắt `span`.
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
        f"[TIN NHẮN KHÁCH HÀNG]:\n{ctx.customer_message}\n\n"
        f"[THÔNG TIN ĐÃ XÁC MINH TRONG PHIÊN]:\n{verified_text}\n\n"
        f"[POLICY (policy.yaml & workspace meta)]:\n{policy_text}\n\n"
        f"[BRAND VOICE (brand_voice.md)]:\n{ctx.brand_voice}\n\n"
        f"[ĐOẠN TRÍCH RAG (rag_chunks)]:\n{rag_text}\n\n"
        f"[KẾT QUẢ TOOL (tool_outputs)]:\n{tool_text}\n\n"
        f"[BẢN NHÁP CẦN KIỂM TRA (draft)]:\n{ctx.draft}\n"
    )


def build_revision_prompt(ctx: ReviewContext, review: ReplyReview) -> str:
    """Build structured revision instructions fed back to the primary agent when `verdict == 'revise'`."""
    findings_lines = []
    for idx, f in enumerate(review.findings, 1):
        findings_lines.append(
            f"{idx}. [{f.rule.upper()} - {f.severity}] Đoạn lỗi (span): {f.span!r}\n"
            f"   - Lý do: {f.message}\n"
            f"   - Cách sửa: {f.suggestion}"
        )
    joined_findings = "\n".join(findings_lines)
    return (
        "Bản nháp trả lời trước đó của bạn chưa đạt kiểm duyệt của Reviewer Agent (verdict='revise').\n"
        "Hãy viết lại câu trả lời cho khách hàng bằng tiếng Việt lịch sự (mở đầu bằng 'Dạ', xưng 'em', gọi 'anh/chị'), "
        "sửa triệt để TẤT CẢ các lỗi dưới đây và chỉ dùng số liệu có trong nguồn RAG / kết quả tool:\n\n"
        f"[BẢN NHÁP CŨ]:\n{ctx.draft}\n\n"
        f"[CÁC LỖI CẦN SỬA (ReplyReview.findings)]:\n{joined_findings}\n\n"
        "Chỉ trả về nội dung câu trả lời đã sửa hoàn chỉnh dành cho khách hàng."
    )
