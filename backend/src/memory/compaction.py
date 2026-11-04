"""Compaction schema, automated summary validator, and context models for UC-06.

Fulfills:
- BizCare §3.7.a (gạch 2-4: tóm tắt khi vượt ngưỡng; đủ 5 mục BizCare; validator trước khi thay thế)
- BizCare §3.7.b gạch 2 (100% bản tóm tắt sau compaction giữ đủ năm mục theo hàm kiểm tra tự động)
- de_tai_03 §UC-06 (kết thúc bằng mục 'bước tiếp theo')
- Mâu thuẫn A: tích hợp 5 mục BizCare + mục 6 'bước tiếp theo' để thỏa mãn cả 2 tài liệu.
"""

from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel, Field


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
        # Verified info formatting
        if isinstance(self.verified_info, dict):
            if self.verified_info:
                v_lines = [f"  - {k}: {v}" for k, v in self.verified_info.items()]
                v_str = "\n".join(v_lines)
            else:
                v_str = "  - Chưa có thông tin đối soát"
        else:
            v_str = f"  - {self.verified_info}"

        # Helper for list / string formatting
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

    Rules (BizCare §3.7.a gạch 4 & §3.7.b gạch 2):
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
                # SĐT có thể ở dạng nguyên số hoặc placeholder đã che
                if v_str not in text and "[SĐT]" not in text and "[REDACTED_PHONE]" not in text:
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
            f"Bản tóm tắt không đạt chuẩn kiểm tra tự động BizCare §3.7.b:\n"
            + "\n".join(f"- {r}" for r in res.reasons)
        )
