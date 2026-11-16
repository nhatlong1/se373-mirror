"""Compaction schema, automated summary validator, and context models for UC-06.

Fulfills:
- BizCare §3.7.a (items 2-4: summarise when over the threshold; all 5 BizCare sections; validate before replacing)
- BizCare §3.7.b item 2 (100% of post-compaction summaries keep all five sections per the automated check)
- de_tai_03 §UC-06 (ends with a 'next step' section)
- Conflict A: combine the 5 BizCare sections + section 6 'next step' to satisfy both documents.
- Context Engineering: English compaction prompt & historical tool output clearing (Claude Cookbook).
"""

from __future__ import annotations

import json
import logging
import os
import re
from typing import Any

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import (
    AIMessage,
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)
from pydantic import BaseModel, Field

logger = logging.getLogger("bizcare.memory.compaction")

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

# Regex patterns matching section headers across standard markdown formats (supports both Vietnamese and English)
SECTION_PATTERNS: dict[str, re.Pattern] = {
    SECTION_CUSTOMER_NEED: re.compile(
        r"(?i)(?:^|\n)\s*(?:[#*-]+\s*)?(?:1[\.\)]\s*)?[*_~#]*(?:nhu\s+cầu(?:\s+hiện\s+tại)?(?:\s+của\s+khách)?(?:\s+hàng)?|current\s+customer\s+need|customer\s+need)[*_~#]*\s*[:\n-]",
    ),
    SECTION_VERIFIED_INFO: re.compile(
        r"(?i)(?:^|\n)\s*(?:[#*-]+\s*)?(?:2[\.\)]\s*)?[*_~#]*(?:thông\s+tin\s+đã\s+xác\s+minh|verified\s+information|verified\s+info)[*_~#]*\s*[:\n-]",
    ),
    SECTION_COMPLETED_ACTIONS: re.compile(
        r"(?i)(?:^|\n)\s*(?:[#*-]+\s*)?(?:3[\.\)]\s*)?[*_~#]*(?:việc\s+đã\s+làm|completed\s+actions|actions\s+completed)[*_~#]*\s*[:\n-]",
    ),
    SECTION_PENDING_ACTIONS: re.compile(
        r"(?i)(?:^|\n)\s*(?:[#*-]+\s*)?(?:4[\.\)]\s*)?[*_~#]*(?:việc\s+đang\s+chờ(?:\s*\(.*?\))?|pending\s+actions|pending\s+work)[*_~#]*\s*[:\n-]",
    ),
    SECTION_IN_PROGRESS_ACTIONS: re.compile(
        r"(?i)(?:^|\n)\s*(?:[#*-]+\s*)?(?:5[\.\)]\s*)?[*_~#]*(?:việc\s+đang\s+làm|in[\s-]progress\s+actions|in[\s-]progress\s+tasks)[*_~#]*\s*[:\n-]",
    ),
    SECTION_NEXT_STEP: re.compile(
        r"(?i)(?:^|\n)\s*(?:[#*-]+\s*)?(?:6[\.\)]\s*)?[*_~#]*(?:bước\s+tiếp\s+theo|next\s+step|next\s+actions?)[*_~#]*\s*[:\n-]",
    ),
}

DEFAULT_COMPACTION_TURN_THRESHOLD = 30
DEFAULT_COMPACTION_MESSAGE_THRESHOLD = 40
DEFAULT_KEEP_RECENT_MESSAGES = 6

# Tool output clearing configuration
CLEARED_TOOL_OUTPUT_PLACEHOLDER = "[Tool output cleared: historical call, details can be refetched if needed]"


def clear_historical_tool_outputs(
    messages: list[BaseMessage],
    keep_recent_tool_count: int = 3,
) -> list[BaseMessage]:
    """Context engineering tool clearing: prune bulky historical ToolMessage outputs.

    Replaces older, refetchable tool outputs with a lightweight placeholder while
    preserving message structure, tool_call_id, and recent tool outputs.
    """
    tool_indices = [i for i, m in enumerate(messages) if isinstance(m, ToolMessage)]
    if len(tool_indices) <= keep_recent_tool_count:
        return messages

    cutoff_index = tool_indices[-keep_recent_tool_count]
    updated_messages: list[BaseMessage] = []

    for i, m in enumerate(messages):
        if isinstance(m, ToolMessage) and i < cutoff_index:
            updated_messages.append(
                ToolMessage(
                    content=CLEARED_TOOL_OUTPUT_PLACEHOLDER,
                    tool_call_id=m.tool_call_id,
                    additional_kwargs=m.additional_kwargs,
                    id=m.id,
                )
            )
        else:
            updated_messages.append(m)

    return updated_messages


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

    text = (
        summary_text.to_formatted_text()
        if isinstance(summary_text, ContextSummary)
        else str(summary_text).strip()
    )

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
                if (
                    v_str not in text
                    and "[SĐT]" not in text
                    and "[REDACTED_PHONE]" not in text
                ):
                    verified_preserved = False
                    reasons.append(
                        f"Mất thông tin đã xác minh '{k}': '{v_str}' không xuất hiện trong bản tóm tắt"
                    )

    # 3. Check preservation of pending tickets if provided
    pending_preserved = True
    if expected_pending_tickets:
        for ticket_id in expected_pending_tickets:
            if ticket_id and ticket_id not in text:
                pending_preserved = False
                reasons.append(
                    f"Mất thông tin ticket đang chờ: '{ticket_id}' không xuất hiện trong bản tóm tắt"
                )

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
            "Bản tóm tắt không đạt chuẩn kiểm tra tự động BizCare §3.7.b:\n"
            + "\n".join(f"- {r}" for r in res.reasons)
        )


def get_workspace_compaction_thresholds(workspace_id: str) -> dict[str, int]:
    """Retrieve workspace-specific compaction thresholds from environment configuration."""
    turn_threshold = DEFAULT_COMPACTION_TURN_THRESHOLD
    msg_threshold = DEFAULT_COMPACTION_MESSAGE_THRESHOLD

    env_turn = os.getenv("COMPACTION_TURN_THRESHOLD")
    if env_turn and env_turn.isdigit():
        turn_threshold = int(env_turn)

    env_msg = os.getenv("COMPACTION_MESSAGE_THRESHOLD")
    if env_msg and env_msg.isdigit():
        msg_threshold = int(env_msg)

    ws_configs_raw = os.getenv("WORKSPACE_COMPACTION_CONFIG")
    if ws_configs_raw:
        try:
            ws_configs = json.loads(ws_configs_raw)
            if workspace_id in ws_configs:
                cfg = ws_configs[workspace_id]
                turn_threshold = cfg.get("turn_threshold", turn_threshold)
                msg_threshold = cfg.get("message_threshold", msg_threshold)
        except Exception:  # noqa: BLE001
            pass

    return {
        "turn_threshold": turn_threshold,
        "message_threshold": msg_threshold,
    }


def should_compact(
    workspace_id: str,
    turn_count: int,
    message_count: int,
    custom_threshold: int | None = None,
) -> bool:
    """Evaluate whether conversation history has exceeded compaction thresholds."""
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


def extract_pending_tickets_from_messages(messages: list[BaseMessage]) -> list[str]:
    """Extract pending ticket IDs created during conversation turns."""
    tickets = []
    ticket_pattern = re.compile(r"\b((?:TCK|TK)(?:-[A-Za-z0-9]+)+)\b", re.IGNORECASE)
    for m in messages:
        content = str(m.content) if m.content else ""
        for match in ticket_pattern.finditer(content):
            t_id = match.group(1).upper()
            if t_id not in tickets:
                tickets.append(t_id)
    return tickets


def build_compaction_prompt(
    messages: list[BaseMessage],
    verified_info: dict[str, Any],
    pending_tickets: list[str],
    previous_summary: str | None = None,
) -> str:
    """Build the English prompt instructing LLM to generate the 6-section context summary.

    Translated to English per user specification while maintaining strict section headers.
    """
    convo_lines = []
    for m in messages:
        if isinstance(m, HumanMessage):
            convo_lines.append(f"Customer: {m.content}")
        elif isinstance(m, AIMessage):
            if m.content:
                convo_lines.append(f"Agent: {m.content}")
        elif isinstance(m, ToolMessage):
            convo_lines.append(f"[Tool Result {m.tool_call_id}]: {m.content}")

    convo_text = "\n".join(convo_lines)
    verified_str = (
        json.dumps(verified_info, ensure_ascii=False)
        if verified_info
        else "No verified verification info yet"
    )
    tickets_str = ", ".join(pending_tickets) if pending_tickets else "None"

    # Re-compaction: merge previous summary block
    previous_block = (
        "PREVIOUS CONTEXT SUMMARY (merge and retain all valid points):\n"
        f"{previous_summary}\n\n"
        if previous_summary
        else ""
    )

    return f"""You are the BizCare Conversation Compaction Assistant (BẢN TÓM TẮT NGỮ CẢNH). Summarize the long conversation history below into a standard, structured 6-section context summary adhering strictly to all 6 mandatory sections (ĐÚNG VÀ ĐỦ 6 MỤC).

YOU MUST INCLUDE ALL 6 MANDATORY SECTION HEADERS (exact names below):
1. **Nhu cầu hiện tại của khách**: (describe primary customer request and current objective)
2. **Thông tin đã xác minh**: (you MUST preserve verified customer and order details: {verified_str})
3. **Việc đã làm**: (actions taken, tools executed, info provided to customer)
4. **Việc đang chờ**: (you MUST explicitly record pending tickets, issues, or approvals: {tickets_str})
5. **Việc đang làm**: (in-progress actions or active tasks)
6. **Bước tiếp theo**: (expected next step for the customer or system)

{previous_block}CONVERSATION HISTORY TO COMPACT:
{convo_text}

OUTPUT THE EXACT 6-SECTION FORMAT ABOVE:"""


def compact_conversation(
    messages: list[BaseMessage],
    verified_info: dict[str, Any],
    llm: BaseChatModel | None = None,
    keep_recent: int = DEFAULT_KEEP_RECENT_MESSAGES,
    force_invalid_test: bool = False,
    previous_summary: str | None = None,
    clear_tool_outputs: bool = True,
) -> CompactionResult:
    """Perform conversation compaction with LLM and enforce zero-bypass validator.

    BizCare §3.7.a:
    - Generates 6-section context summary with English compaction prompt.
    - Runs validator BEFORE replacing old conversation.
    - If validation fails, preserves 100% of the old history and records trace error.
    - Applies tool output clearing on older turns to prevent context rot.
    """
    if not messages:
        return CompactionResult(
            compacted=False,
            error_message="Danh sách tin nhắn rỗng, không thể tóm tắt",
        )

    # Optional tool clearing on historical messages before compaction
    if clear_tool_outputs:
        messages = clear_historical_tool_outputs(messages, keep_recent_tool_count=2)

    # The system prompt (and any old summary message) is not conversation: never summarise or keep it.
    messages = [m for m in messages if not isinstance(m, SystemMessage)]
    if not messages:
        return CompactionResult(
            compacted=False,
            error_message="Danh sách tin nhắn rỗng, không thể tóm tắt",
        )

    pending_tickets = extract_pending_tickets_from_messages(messages)

    # Generate summary with LLM or fallback structured generation
    summary_text = ""
    structured_summary: ContextSummary | None = None

    if force_invalid_test:
        summary_text = "Bản tóm tắt thiếu mục do kiểm thử lỗi."
    elif llm is not None:
        try:
            prompt = build_compaction_prompt(
                messages, verified_info, pending_tickets, previous_summary
            )
            ai_msg = llm.invoke([SystemMessage(content=prompt)])
            summary_text = str(ai_msg.content).strip()
        except Exception as e:
            logger.warning("LLM compaction prompt failed: %s", e)

    if not summary_text and llm is None and not force_invalid_test:
        last_human = next(
            (m.content for m in reversed(messages) if isinstance(m, HumanMessage)),
            "Yêu cầu hỗ trợ của khách hàng",
        )
        structured_summary = ContextSummary(
            customer_need=str(last_human),
            verified_info=dict(verified_info),
            completed_actions=["Tiếp nhận yêu cầu", "Tra cứu dữ liệu"],
            pending_actions=[f"Ticket hỗ trợ: {t}" for t in pending_tickets]
            or ["Không có"],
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
        logger.warning(
            "Compaction validator REJECTED summary: %s. Preserving full history.",
            val_res.reasons,
        )
        return CompactionResult(
            compacted=False,
            summary=None,
            pruned_messages=messages,  # Keep 100% full history
            validator_result=val_res,
            error_message="; ".join(val_res.reasons),
        )

    # VALIDATOR PASSED: Prune messages and retain recent turns
    start = max(len(messages) - keep_recent, 0)
    while start > 0 and not isinstance(messages[start], HumanMessage):
        start -= 1
    recent_msgs = messages[start:]
    summary_message = SystemMessage(
        content=f"[BẢN TÓM TẮT NGỮ CẢNH HỘI THOẠI TRƯỚC ĐÓ]:\n{summary_text}"
    )
    new_pruned_messages = [summary_message, *recent_msgs]

    return CompactionResult(
        compacted=True,
        summary=summary_text,
        structured_summary=structured_summary,
        pruned_messages=new_pruned_messages,
        validator_result=val_res,
    )
