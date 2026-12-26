"""Compaction schema, automated summary validator, and context models for UC-06.

Fulfills:
- BizCare §3.7.a (items 2-4: summarise when over the threshold; all 5 BizCare sections; validate before replacing)
- BizCare §3.7.b item 2 (100% of post-compaction summaries keep all five sections per the automated check)
- de_tai_03 §UC-06 (ends with a 'next step' section)
- Conflict A: combine the 5 BizCare sections + section 6 'next step' to satisfy both documents.
"""

from __future__ import annotations

import json
import logging
import re
import time
from typing import Any, Literal

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import (
    AIMessage,
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)
from langchain_core.runnables import RunnableConfig
from pydantic import BaseModel, Field

from core import config
from observability.langfuse_client import langfuse_observation, update_langfuse_observation
from security.constants import REDACTED_PHONE
from security.pii_mask import mask_text_local

logger = logging.getLogger(__name__)

# 6 Mandatory section headers required for valid compaction summaries
SECTION_CUSTOMER_NEED = "Nhu cầu hiện tại của khách"
SECTION_VERIFIED_INFO = "Thông tin đã xác minh"
SECTION_COMPLETED_ACTIONS = "Việc đã làm"
SECTION_PENDING_ACTIONS = "Việc đang chờ"
SECTION_IN_PROGRESS_ACTIONS = "Việc đang làm"
SECTION_NEXT_STEP = "Bước tiếp theo"

MANDATORY_SUMMARY_SECTIONS = (
    SECTION_CUSTOMER_NEED,
    SECTION_VERIFIED_INFO,
    SECTION_COMPLETED_ACTIONS,
    SECTION_PENDING_ACTIONS,
    SECTION_IN_PROGRESS_ACTIONS,
    SECTION_NEXT_STEP,
)

# Regex patterns matching section headers across standard markdown formats
SECTION_PATTERNS: dict[str, re.Pattern] = {
    SECTION_CUSTOMER_NEED: re.compile(
        r"(?i)(?:^|\n)\s*(?:[#*-]+\s*)?(?:1[\.\)]\s*)?[*_~#]*nhu\s+cầu(?:\s+hiện\s+tại)?(?:\s+của\s+khách)?(?:\s+hàng)?[*_~#]*\s*[:\n-]",
    ),
    SECTION_VERIFIED_INFO: re.compile(
        r"(?i)(?:^|\n)\s*(?:[#*-]+\s*)?(?:2[\.\)]\s*)?[*_~#]*thông\s+tin\s+đã\s+xác\s+minh[*_~#]*\s*[:\n-]",
    ),
    SECTION_COMPLETED_ACTIONS: re.compile(
        r"(?i)(?:^|\n)\s*(?:[#*-]+\s*)?(?:3[\.\)]\s*)?[*_~#]*việc\s+đã\s+làm[*_~#]*\s*[:\n-]",
    ),
    SECTION_PENDING_ACTIONS: re.compile(
        r"(?i)(?:^|\n)\s*(?:[#*-]+\s*)?(?:4[\.\)]\s*)?[*_~#]*việc\s+đang\s+chờ(?:\s*\(.*?\))?[*_~#]*\s*[:\n-]",
    ),
    SECTION_IN_PROGRESS_ACTIONS: re.compile(
        r"(?i)(?:^|\n)\s*(?:[#*-]+\s*)?(?:5[\.\)]\s*)?[*_~#]*việc\s+đang\s+làm[*_~#]*\s*[:\n-]",
    ),
    SECTION_NEXT_STEP: re.compile(
        r"(?i)(?:^|\n)\s*(?:[#*-]+\s*)?(?:6[\.\)]\s*)?[*_~#]*bước\s+tiếp\s+theo[*_~#]*\s*[:\n-]",
    ),
}

# Aliases of the defaults declared once in core/config.py (BizCare §3.7.a).
DEFAULT_KEEP_RECENT_MESSAGES = 6


class ContextSummary(BaseModel):
    """Structured representation of a compacted conversation summary."""

    customer_need: str = Field(
        ...,
        description="Nhu cầu hiện tại của khách hàng",
    )
    verified_info: dict[str, Any] | str = Field(
        default_factory=dict,
        description="Thông tin đã xác minh (SĐT, mã đơn, mã lịch, tên khách...)",
    )
    completed_actions: list[str] | str = Field(
        default_factory=list,
        description="Việc đã làm (tra cứu, giải đáp thắc mắc, gửi thông tin)",
    )
    pending_actions: list[str] | str = Field(
        default_factory=list,
        description="Việc đang chờ (ticket khiếu nại chờ CSKH, chờ duyệt, chờ hệ thống)",
    )
    in_progress_actions: list[str] | str = Field(
        default_factory=list,
        description="Việc đang làm (thao tác đang dở dang, đang đối soát)",
    )
    next_step: str = Field(
        ...,
        description="Bước tiếp theo dự kiến cho khách hoặc hệ thống",
    )

    def to_formatted_text(self) -> str:
        """Format the summary as standard markdown containing all 6 required sections."""
        if isinstance(self.verified_info, dict):
            if self.verified_info:
                v_lines = [f"  - {k}: {v}" for k, v in self.verified_info.items()]
                v_str = "\n".join(v_lines)
            else:
                v_str = "  - Chưa có thông tin đối soát"
        else:
            v_str = f"  - {self.verified_info}"

        def _fmt_items(val: list[str] | str, empty_text: str = "Không có") -> str:
            if isinstance(val, list):
                if val:
                    return "\n".join(f"  - {item}" for item in val)
                return f"  - {empty_text}"
            return f"  - {val}" if val.strip() else f"  - {empty_text}"

        return (
            f"### BẢN TÓM TẮT NGỮ CẢNH HỘI THOẠI\n"
            f"1. **{SECTION_CUSTOMER_NEED}**:\n"
            f"  {self.customer_need.strip()}\n"
            f"2. **{SECTION_VERIFIED_INFO}**:\n"
            f"{v_str}\n"
            f"3. **{SECTION_COMPLETED_ACTIONS}**:\n"
            f"{_fmt_items(self.completed_actions)}\n"
            f"4. **{SECTION_PENDING_ACTIONS}**:\n"
            f"{_fmt_items(self.pending_actions, empty_text='Không có việc chờ')}\n"
            f"5. **{SECTION_IN_PROGRESS_ACTIONS}**:\n"
            f"{_fmt_items(self.in_progress_actions, empty_text='Không có việc đang làm')}\n"
            f"6. **{SECTION_NEXT_STEP}**:\n"
            f"  {self.next_step.strip()}"
        )


class ValidationResult(BaseModel):
    """Result of automated compaction summary validation."""

    is_valid: bool
    missing_sections: list[str] = Field(default_factory=list)
    reasons: list[str] = Field(default_factory=list)
    verified_preserved: bool = True
    pending_preserved: bool = True


def validate_summary(
    summary_text: str | ContextSummary | None,
    expected_verified_info: dict[str, Any] | None = None,
    expected_pending_tickets: list[str] | None = None,
) -> ValidationResult:
    """Automated validator ensuring summary retains all 5 BizCare sections + next_step.

    Rules (BizCare §3.7.a item 4 & §3.7.b item 2):
    1. Must contain all 6 mandatory section headers.
    2. Crucial verified customer info (phone, order_code, booking_code) must not be lost.
    3. Any pending support tickets / approvals must be mentioned in the summary.
    4. If validation fails, history replacement MUST BE ABORTED.
    """
    if summary_text is None:
        return ValidationResult(
            is_valid=False,
            missing_sections=list(MANDATORY_SUMMARY_SECTIONS),
            reasons=["Bản tóm tắt là None"],
        )

    text = summary_text.to_formatted_text() if isinstance(summary_text, ContextSummary) else str(summary_text).strip()

    if not text:
        return ValidationResult(
            is_valid=False,
            missing_sections=list(MANDATORY_SUMMARY_SECTIONS),
            reasons=["Bản tóm tắt rỗng"],
        )

    missing: list[str] = []
    reasons: list[str] = []

    # 1. Check presence of all 6 mandatory sections via regex
    for sec_name, pattern in SECTION_PATTERNS.items():
        if not pattern.search(text):
            missing.append(sec_name)
            reasons.append(f"Thiếu mục bắt buộc: '{sec_name}'")

    # 2. Check preservation of verified info if provided
    verified_preserved = True
    if expected_verified_info:
        for k, v in expected_verified_info.items():
            if k in ("order_code", "booking_code", "phone") and v:
                v_str = str(v)
                is_present = v_str in text or (k == "phone" and ("[SĐT]" in text or "[REDACTED_PHONE]" in text))
                if not is_present:
                    verified_preserved = False
                    display_val = REDACTED_PHONE if k == "phone" else mask_text_local(v_str)
                    reasons.append(
                        f"Mất thông tin đã xác minh '{k}': '{display_val}' không xuất hiện trong bản tóm tắt"
                    )

    # 3. Check preservation of pending tickets if provided
    pending_preserved = True
    if expected_pending_tickets:
        for ticket_id in expected_pending_tickets:
            if ticket_id and ticket_id not in text:
                pending_preserved = False
                reasons.append(f"Mất thông tin ticket đang chờ: '{ticket_id}' không xuất hiện trong bản tóm tắt")

    is_valid = len(missing) == 0 and verified_preserved and pending_preserved

    return ValidationResult(
        is_valid=is_valid,
        missing_sections=missing,
        reasons=reasons,
        verified_preserved=verified_preserved,
        pending_preserved=pending_preserved,
    )


def assert_summary_valid(
    summary_text: str | ContextSummary | None,
    expected_verified_info: dict[str, Any] | None = None,
    expected_pending_tickets: list[str] | None = None,
) -> None:
    """Convenience assertion function for test suites and evaluation assertions."""
    res = validate_summary(
        summary_text,
        expected_verified_info=expected_verified_info,
        expected_pending_tickets=expected_pending_tickets,
    )
    if not res.is_valid:
        raise AssertionError(
            "Bản tóm tắt không đạt chuẩn kiểm tra tự động BizCare §3.7.b:\n" + "\n".join(f"- {r}" for r in res.reasons)
        )


def get_workspace_compaction_thresholds(workspace_id: str) -> dict[str, int]:
    """Compaction thresholds of a workspace: its agent.yaml, else COMPACTION_*_THRESHOLD in .env, else 30 / 40."""
    cfg = config.load_agent_config(workspace_id)
    return {
        "turn_threshold": cfg.compaction_turn_threshold,
        "message_threshold": cfg.compaction_message_threshold,
    }


def should_compact(
    workspace_id: str,
    turn_count: int,
    message_count: int,
    custom_threshold: int | None = None,
) -> bool:
    """Check if the conversation exceeds the configured threshold requiring compaction."""
    thresholds = get_workspace_compaction_thresholds(workspace_id)
    turn_threshold = custom_threshold or thresholds["turn_threshold"]
    msg_threshold = thresholds["message_threshold"]

    return (turn_count >= turn_threshold) or (message_count >= msg_threshold)


class CompactionResult(BaseModel):
    """Result of conversation compaction process."""

    compacted: bool
    summary: str | None = None
    structured_summary: ContextSummary | None = None
    pruned_messages: list[Any] = Field(default_factory=list)
    validator_result: ValidationResult | None = None
    error_message: str | None = None
    latency_ms: float | None = None


_TICKET_ID_RE = re.compile(r"\b((?:TCK|TK)(?:-[A-Za-z0-9]+)+|TK\d{6})\b", re.IGNORECASE)
COMPACTED_SUMMARY_METADATA_KEY = "is_compacted_summary"


def _extract_pending_tickets_from_text(text: str) -> list[str]:
    """Extract unique ticket IDs (hyphenated TK-/TCK- or unhyphenated TK + 6 digits) from text."""
    tickets: list[str] = []
    for match in _TICKET_ID_RE.finditer(text):
        t_id = match.group(1).upper()
        if t_id not in tickets:
            tickets.append(t_id)
    return tickets


def extract_pending_tickets_from_messages(messages: list[BaseMessage]) -> list[str]:
    """Extract pending ticket IDs created during conversation turns."""
    tickets: list[str] = []
    for m in messages:
        content = str(m.content) if m.content else ""
        for t_id in _extract_pending_tickets_from_text(content):
            if t_id not in tickets:
                tickets.append(t_id)
    return tickets


def build_compaction_prompt(
    messages: list[BaseMessage],
    verified_info: dict[str, Any],
    pending_tickets: list[str],
    previous_summary: str | None = None,
) -> str:
    """Build the prompt instructing LLM to generate the 6-section context summary."""
    convo_lines = []
    for m in messages:
        if isinstance(m, HumanMessage):
            convo_lines.append(f"Khách: {m.content}")
        elif isinstance(m, AIMessage):
            if m.content:
                convo_lines.append(f"Agent: {m.content}")
        elif isinstance(m, ToolMessage):
            convo_lines.append(f"[Kết quả tool {m.tool_call_id}]: {m.content}")

    convo_text = "\n".join(convo_lines)
    verified_str = json.dumps(verified_info, ensure_ascii=False) if verified_info else "Chưa có thông tin đối soát"
    tickets_str = ", ".join(pending_tickets) if pending_tickets else "Không có"
    # Re-compaction: the older turns now live only in the previous summary, so it must be merged in,
    # otherwise everything said before the last compaction would be lost.
    previous_block = (
        "<previous_summary>\n"
        f"{previous_summary}\n"
        "</previous_summary>\n"
        "Merge it in: keep every point that is still true.\n\n"
        if previous_summary
        else ""
    )
    # Same layout as ContextSummary.to_formatted_text(), the fallback used when no LLM is configured.
    skeleton = "### BẢN TÓM TẮT NGỮ CẢNH HỘI THOẠI\n" + "\n".join(
        f"{i}. **{name}**: ..." for i, name in enumerate(MANDATORY_SUMMARY_SECTIONS, start=1)
    )

    return f"""Summarise the customer-service conversation below so the assistant can continue without the old \
messages: this summary replaces them. Code checks it and keeps the full history instead if a heading is missing \
or a verified value or pending ticket is lost.

Rules:
- Use only what the conversation (and the previous summary) says; write "Không có" for an empty section. \
Never invent.
- Section 2 must contain every verified value exactly as written: {verified_str}
- Section 4 must contain every pending ticket ID: {tickets_str}
- Short Vietnamese bullet points.

{previous_block}<conversation>
{convo_text}
</conversation>

Reply with exactly this title and these 6 headings, in this order, each followed by its content:
{skeleton}"""


def compact_conversation(
    messages: list[BaseMessage],
    verified_info: dict[str, Any],
    llm: BaseChatModel | None = None,
    keep_recent: int = DEFAULT_KEEP_RECENT_MESSAGES,
    force_invalid_test: bool = False,
    previous_summary: str | None = None,
    config: RunnableConfig | None = None,
) -> CompactionResult:
    """Perform conversation compaction with LLM and enforce zero-bypass validator.

    BizCare §3.7.a:
    - Generates 6-section context summary.
    - Runs validator BEFORE replacing old conversation.
    - If validation fails, preserves 100% of the old history and records trace error.
    """
    started = time.perf_counter()

    def _finalize(
        obs: Any | None,
        result: CompactionResult,
        *,
        messages_before: int,
        messages_after: int,
        level: Literal["DEBUG", "DEFAULT", "WARNING", "ERROR"],
        status_message: str | None = None,
        extra_output: dict[str, Any] | None = None,
    ) -> CompactionResult:
        latency_ms = round((time.perf_counter() - started) * 1000, 2)
        result.latency_ms = latency_ms
        output_payload: dict[str, Any] = {
            "compacted": result.compacted,
            "messages_before": messages_before,
            "messages_after": messages_after,
            "latency_ms": latency_ms,
        }
        if extra_output:
            output_payload.update(extra_output)
        update_langfuse_observation(
            obs,
            output=output_payload,
            level=level,
            status_message=status_message,
        )
        return result

    with langfuse_observation(
        "memory.compaction",
        as_type="span",
        input={
            "message_count": len(messages),
            "has_previous_summary": bool(previous_summary),
            "keep_recent": keep_recent,
        },
        metadata={
            "has_llm": llm is not None,
            "force_invalid_test": force_invalid_test,
        },
        trace_callback=config,
    ) as obs:
        if not messages:
            empty_msg = "Danh sách tin nhắn rỗng, không thể tóm tắt"
            return _finalize(
                obs,
                CompactionResult(
                    compacted=False,
                    error_message=empty_msg,
                ),
                messages_before=0,
                messages_after=0,
                level="WARNING",
                status_message=empty_msg,
            )

        # The system prompt (and any old summary message) is not conversation: never summarise or keep it.
        messages = [m for m in messages if not isinstance(m, SystemMessage)]
        if not messages:
            empty_msg = "Danh sách tin nhắn rỗng, không thể tóm tắt"
            return _finalize(
                obs,
                CompactionResult(
                    compacted=False,
                    error_message=empty_msg,
                ),
                messages_before=0,
                messages_after=0,
                level="WARNING",
                status_message=empty_msg,
            )

        messages_before = len(messages)
        pending_tickets = extract_pending_tickets_from_messages(messages)
        if previous_summary:
            for t_id in _extract_pending_tickets_from_text(previous_summary):
                if t_id not in pending_tickets:
                    pending_tickets.append(t_id)

        # Generate summary with LLM or fallback structured generation
        summary_text = ""
        structured_summary: ContextSummary | None = None
        llm_error: str | None = None

        if force_invalid_test:
            # Intentionally produce invalid summary missing sections to verify validator rejection
            summary_text = "Bản tóm tắt thiếu mục do kiểm thử lỗi."
        elif llm is not None:
            try:
                # Try structured output first if supported by model
                prompt = build_compaction_prompt(messages, verified_info, pending_tickets, previous_summary)
                prompt_messages = [SystemMessage(content=prompt)]
                ai_msg = (
                    llm.invoke(prompt_messages, config=config) if config is not None else llm.invoke(prompt_messages)
                )
                summary_text = str(ai_msg.content).strip()
            except Exception as e:
                llm_error = str(e) or type(e).__name__
                logger.warning("LLM compaction prompt failed: %s", e, exc_info=True)

        if not summary_text and llm is None and not force_invalid_test:
            # Deterministic fallback guaranteed to follow 6-section structure when no LLM is configured
            last_human = next(
                (m.content for m in reversed(messages) if isinstance(m, HumanMessage)),
                "Yêu cầu hỗ trợ của khách hàng",
            )
            structured_summary = ContextSummary(
                customer_need=str(last_human),
                verified_info=dict(verified_info),
                completed_actions=["Tiếp nhận yêu cầu", "Tra cứu dữ liệu"],
                pending_actions=[f"Ticket hỗ trợ: {t}" for t in pending_tickets] or ["Không có"],
                in_progress_actions=["Xử lý phản hồi"],
                next_step="Hỗ trợ khách thực hiện các bước tiếp theo",
            )
            summary_text = structured_summary.to_formatted_text()

        # VALIDATE BEFORE REPLACING
        val_res = validate_summary(
            summary_text,
            expected_verified_info=verified_info,
            expected_pending_tickets=pending_tickets,
        )

        if not val_res.is_valid:
            rejection_reason = "; ".join(val_res.reasons)
            error_message = f"LLM compaction failed: {llm_error}" if llm_error is not None else rejection_reason
            logger.warning(
                "Compaction validator REJECTED summary: %s. Preserving full history.",
                val_res.reasons,
            )
            return _finalize(
                obs,
                CompactionResult(
                    compacted=False,
                    summary=None,
                    pruned_messages=messages,  # Keep 100% full history
                    validator_result=val_res,
                    error_message=error_message,
                ),
                messages_before=messages_before,
                messages_after=messages_before,
                level="ERROR" if llm_error is not None else "WARNING",
                status_message=error_message,
                extra_output={
                    "missing_sections": list(val_res.missing_sections),
                    "verified_preserved": val_res.verified_preserved,
                    "pending_preserved": val_res.pending_preserved,
                },
            )

        # VALIDATOR PASSED: Prune messages and retain recent turns
        # Keep the recent window starting at a customer message: cutting between an AI tool call and its
        # ToolMessage leaves an orphan tool result, which the chat API rejects on the next turn.
        start = max(len(messages) - keep_recent, 0)
        while start > 0 and not isinstance(messages[start], HumanMessage):
            start -= 1
        recent_msgs = messages[start:]
        summary_message = SystemMessage(
            content=f"[BẢN TÓM TẮT NGỮ CẢNH HỘI THOẠI TRƯỚC ĐÓ]:\n{summary_text}",
            additional_kwargs={COMPACTED_SUMMARY_METADATA_KEY: True},
        )
        new_pruned_messages = [summary_message, *recent_msgs]

        return _finalize(
            obs,
            CompactionResult(
                compacted=True,
                summary=summary_text,
                structured_summary=structured_summary,
                pruned_messages=new_pruned_messages,
                validator_result=val_res,
            ),
            messages_before=messages_before,
            messages_after=len(new_pruned_messages),
            level="DEFAULT",
        )
