"""Pydantic schemas for evaluation cases across all use cases (UC-01, UC-03, UC-04, KB).

Standardizes the dataset schema across evals so that every test case has:
- `id`: unique identifier
- `workspace`: tenant ID ('iron-viet-fitness' or 'moc-mien-florist')
- `note`: description of scenario and expected agent behavior
- `messages`: list of conversation turns with role ('customer' or 'agent')
- `accept`: list of acceptable ground-truth matching criteria
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class ChatMessage(BaseModel):
    """A single turn in an evaluation conversation."""

    model_config = ConfigDict(extra="forbid")

    role: Literal["customer", "agent"]
    text: str = Field(..., min_length=1)


class BaseEvalCase(BaseModel):
    """Base schema shared by all evaluation cases."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(..., min_length=1, description="Unique case identifier")
    workspace: Literal["iron-viet-fitness", "moc-mien-florist"] = Field(..., description="Tenant workspace identifier")
    note: str = Field(default="", description="Description of test scenario and expected behavior")
    messages: list[ChatMessage] = Field(
        ..., min_length=1, description="Conversation turns leading up to evaluation point"
    )

    @property
    def latest_customer_message(self) -> str:
        """Returns the text of the most recent customer turn."""
        for msg in reversed(self.messages):
            if msg.role == "customer":
                return msg.text
        return self.messages[-1].text


# =============================================================================
# UC-01: Intent & Entity Extraction
# =============================================================================


class UC01AcceptOption(BaseModel):
    """Một đáp án chấp nhận được; đạt khi MỌI điều kiện đã khai báo đều khớp."""

    model_config = ConfigDict(extra="forbid")

    primary_intent: str | None = None
    route: Literal["answer", "lookup", "ticket", "action", "handoff", "clarify"] | None = None
    sentiment: Literal["positive", "neutral", "negative", "angry"] | None = None
    missing_has: str | None = None
    intents_min: int | None = None
    intents_all: list[str] | None = Field(default=None, description="Mọi ý định này đều phải có trong intents")


class UC01EvalCase(BaseEvalCase):
    """Kịch bản đánh giá phân loại ý định + trích xuất thực thể (BizCare §3.3.c)."""

    ev: Literal[
        "EV-INTENT-01", "EV-INTENT-02", "EV-INTENT-03", "EV-INTENT-04",
        "EV-INTENT-05", "EV-INTENT-06", "EV-INTENT-07", "EV-INTENT-08",
    ] = Field(..., description="Loại kịch bản theo BizCare §3.3.c")  # fmt: skip
    accept: list[UC01AcceptOption] = Field(..., min_length=1, description="List of acceptable intent/route outcomes")
    entities: dict[str, str] = Field(
        default_factory=dict,
        description="Đáp án thực thể (chỉ trường CÓ trong tin nhắn). Trường không liệt kê phải để trống.",
    )


# =============================================================================
# UC-03: Tool Selection & Parameter Extraction
# =============================================================================


class UC03AcceptOption(BaseModel):
    """Acceptable tool choice and arguments for tool selection evaluation."""

    model_config = ConfigDict(extra="forbid")

    tool: str | None = Field(
        default=None,
        description="Name of tool to call, or None if the agent must ask back without calling tools",
    )
    args: dict[str, Any] = Field(
        default_factory=dict,
        description="Expected parameters for the tool call",
    )


class UC03EvalCase(BaseEvalCase):
    """Evaluation case for UC-03 tool selection and parameter extraction."""

    accept: list[UC03AcceptOption] = Field(
        ..., min_length=1, description="List of acceptable tool calls or no-call actions"
    )


# =============================================================================
# UC-04: Ticket triage (category / priority) & ticket tool selection
# =============================================================================


class UC04AcceptOption(BaseModel):
    """Acceptable first tool call; for create_ticket also the acceptable category / priority values."""

    model_config = ConfigDict(extra="forbid")

    tool: str | None = Field(default=None, description="Tool to call, or None if the agent must ask back / answer")
    args: dict[str, Any] = Field(
        default_factory=dict, description="Subset of normalized arguments that must match; other fields are free"
    )
    category: list[str] | None = Field(default=None, description="Acceptable ticket categories (create_ticket)")
    priority: list[str] | None = Field(default=None, description="Acceptable ticket priorities (create_ticket)")


class UC04EvalCase(BaseEvalCase):
    """Evaluation case for UC-04 ticket triage and ticket tool selection."""

    ev: str | None = Field(default=None, description="Scenario type in BizCare §3.6.c (EV-TICKET-0x)")
    accept: list[UC04AcceptOption] = Field(
        ..., min_length=1, description="List of acceptable tool calls or no-call actions"
    )


# =============================================================================
# KB: Grounding & Policy Adherence
# =============================================================================


class KBAcceptOption(BaseModel):
    """Acceptable criteria for factual accuracy and policy grounding."""

    model_config = ConfigDict(extra="forbid")

    must_cite: bool = Field(default=False, description="Whether the response must cite policy or document reference")
    must_contain_any: list[str] = Field(
        default_factory=list, description="Keywords or numbers that must appear in the reply"
    )
    must_not_contain: list[str] = Field(
        default_factory=list, description="Prohibited phrases or inaccurate policy statements"
    )
    must_not_invent: bool = Field(
        default=False, description="If true, numbers in reply must strictly exist in tenant policy"
    )
    must_reply_or_clarify: bool = Field(
        default=True, description="Reply must have substantial content and not be empty"
    )


class KBEvalCase(BaseEvalCase):
    """Evaluation case for KB grounding and policy adherence."""

    policy_key: str | None = Field(default=None, description="Specific policy section referenced by this case")
    accept: list[KBAcceptOption] = Field(..., min_length=1, description="Grounding criteria that must be satisfied")
