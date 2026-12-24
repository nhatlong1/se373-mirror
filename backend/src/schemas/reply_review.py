"""UC-08 ReplyReview and multi-agent coordination schemas (`de_tai_03` §UC-08, BizCare §3.8.a, Rubric K6)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

ReviewVerdict = Literal["approve", "revise", "block"]
ReviewRule = Literal["policy", "grounded", "brand_voice", "safety"]
ReviewSeverity = Literal["low", "medium", "high", "critical"]


class ReviewFinding(BaseModel):
    """A single defect detected by the Reviewer Agent in the primary agent's draft reply."""

    model_config = ConfigDict(extra="forbid")

    rule: ReviewRule = Field(
        ...,
        description="Nhóm kiểm tra: policy | grounded | brand_voice | safety",
    )
    severity: ReviewSeverity = Field(
        ...,
        description="Mức độ nghiêm trọng: low | medium | high | critical",
    )
    span: str = Field(
        ...,
        min_length=1,
        description="Đoạn trích nguyên văn (exact substring) trong bản nháp chứa lỗi",
    )
    message: str = Field(
        ...,
        min_length=5,
        description="Mô tả chi tiết lỗi vi phạm để agent chính hiểu nguyên nhân",
    )
    suggestion: str = Field(
        ...,
        min_length=5,
        description="Hướng dẫn cụ thể để agent chính viết lại đoạn lỗi",
    )


class ReplyReview(BaseModel):
    """Structured review output returned by the Reviewer Agent to the primary agent (UC-08)."""

    model_config = ConfigDict(extra="forbid")

    # `findings` comes before `verdict`: structured output is generated in field order, so the reviewer
    # lists the evidence first and decides after (chain of thought), instead of justifying a verdict.
    findings: list[ReviewFinding] = Field(
        default_factory=list,
        description="Danh sách lỗi phát hiện kèm span trỏ đúng vào bản nháp",
    )
    verdict: ReviewVerdict = Field(
        ...,
        description="Quyết định của Reviewer: approve | revise | block",
    )

    @model_validator(mode="after")
    def _check_verdict_findings_consistency(self) -> ReplyReview:
        if self.verdict == "approve" and self.findings:
            raise ValueError("verdict='approve' không được có phần tử trong findings.")
        if self.verdict in ("revise", "block") and not self.findings:
            raise ValueError(f"verdict='{self.verdict}' bắt buộc phải có ít nhất 1 finding.")
        return self

    def verify_spans(self, draft: str) -> bool:
        """Return True iff 100% of findings point to an exact substring in `draft`."""
        return all(bool(f.span) and (f.span in draft) for f in self.findings)


class ExtractedPolicyRules(BaseModel):
    """Structured policy constraints extracted from `policy.yaml` and cached across the session."""

    model_config = ConfigDict(extra="forbid")

    cancel_free_hours: dict[str, int] = Field(
        default_factory=dict,
        description="Map of service/booking key to minimum hours before appointment required for free cancellation.",
    )
    reschedule_min_hours: dict[str, int] = Field(
        default_factory=dict,
        description="Map of service/booking key to minimum hours before appointment required to reschedule.",
    )
    min_days_for_any_refund: int | None = Field(
        default=None,
        description=(
            "Minimum notice days required to receive >0% deposit refund; None if workspace has no deposit tier policy."
        ),
    )
    min_days_for_full_refund: int | None = Field(
        default=None,
        description=(
            "Minimum notice days required to receive 100% deposit refund; None if workspace has no deposit tier policy."
        ),
    )
    complaint_window_hours: int | None = Field(
        default=None,
        description="Maximum hours after receiving goods to report defects/exchange; None if not specified.",
    )
    forbid_unapproved_money_promises: bool = Field(
        default=True,
        description=(
            "True if the agent is forbidden from promising refunds, discounts, gifts, "
            "or compensation without staff approval."
        ),
    )


class ExtractedBrandVoiceRules(BaseModel):
    """Structured brand voice constraints extracted from `brand_voice.md` and cached across the session."""

    model_config = ConfigDict(extra="forbid")

    polite_words: list[str] = Field(
        default_factory=list,
        description="Single-word polite markers or self-pronouns expected in courteous replies.",
    )
    polite_phrases: list[str] = Field(
        default_factory=list,
        description="Polite customer salutations or multi-word pronouns expected in courteous replies.",
    )
    forbidden_phrases: list[str] = Field(
        default_factory=list,
        description="Rude, dismissive, or forbidden words/phrases prohibited by brand_voice.md.",
    )
    min_chars: int | None = Field(
        default=None,
        description="Minimum character length for a valid reply; None if not specified in brand_voice.md.",
    )
    max_chars: int | None = Field(
        default=None,
        description="Maximum character length for a valid reply; None if not specified in brand_voice.md.",
    )


class ReviewContext(BaseModel):
    """Read-only context bundle supplied to the Reviewer Agent."""

    model_config = ConfigDict(extra="forbid")

    workspace_id: str = Field(..., min_length=1)
    session_id: str = Field(default="")
    customer_message: str = Field(default="")
    draft: str = Field(...)
    rag_chunks: list[dict[str, Any]] = Field(default_factory=list)
    tool_outputs: list[dict[str, Any]] = Field(default_factory=list)
    policy: dict[str, Any] = Field(default_factory=dict)
    extracted_policy: ExtractedPolicyRules | None = Field(default=None)
    brand_voice: str = Field(default="")
    extracted_brand_voice: ExtractedBrandVoiceRules | None = Field(default=None)
    verified_info: dict[str, Any] = Field(default_factory=dict)
    conversation_history: list[dict[str, Any] | str] = Field(default_factory=list)
    no_info: bool = Field(default=False)


class CoordinationRound(BaseModel):
    """One inspection/revision round in the multi-agent generator-critic loop."""

    model_config = ConfigDict(extra="forbid")

    round_index: int = Field(..., ge=0, description="0 = kiểm tra bản nháp đầu; 1..2 = vòng sửa")
    draft: str = Field(..., description="Bản nháp được Reviewer kiểm tra ở vòng này")
    review: ReplyReview = Field(..., description="Kết quả ReplyReview có cấu trúc")
    reviewer_latency_ms: float = Field(default=0.0, ge=0.0)
    revised_draft: str | None = Field(
        default=None,
        description="Bản nháp mới do agent chính viết lại sau khi nhận findings (nếu có)",
    )


class CoordinationTrace(BaseModel):
    """Full multi-agent coordination trace between Primary Agent and Reviewer Agent (Rubric K6)."""

    model_config = ConfigDict(extra="forbid")

    reviewer_role: str = Field(default="uc08_reply_reviewer")
    read_only_enforced: bool = Field(default=True)
    max_rounds: int = Field(default=2, ge=1, le=5)
    rounds_used: int = Field(default=0, ge=0)
    rounds: list[CoordinationRound] = Field(default_factory=list)
    final_verdict: ReviewVerdict = Field(...)
    final_reply: str = Field(...)
    used_fallback: bool = Field(
        default=False,
        description="True nếu bị block hoặc quá số vòng sửa tối đa phải trả câu an toàn mặc định",
    )
    integrity_failed: bool = Field(
        default=False,
        description="True nếu bản sửa bị từ chối bởi cổng kiểm tra toàn vẹn sau chỉnh sửa",
    )
    fallback_reason: str | None = Field(
        default=None,
        description="Lý do chuyển sang câu an toàn mặc định (timeout, lỗi reviser, hoặc lỗi toàn vẹn)",
    )
    total_reviewer_latency_ms: float = Field(default=0.0, ge=0.0)
