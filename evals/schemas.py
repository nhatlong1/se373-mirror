"""Pydantic schemas for evaluation cases across all use cases (UC-01, UC-03, UC-04, KB).

Standardizes the dataset schema across evals so that every test case has:
- `id`: unique identifier
- `workspace`: tenant ID discovered from `mock_apis/data/*/meta.json`
- `note`: description of scenario and expected agent behavior
- `messages`: list of conversation turns with role ('customer' or 'agent')
- `accept`: list of acceptable ground-truth matching criteria
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from evals.harness.config import discover_workspaces


def _validate_workspace_id(value: str) -> str:
    allowed = discover_workspaces()
    if value not in allowed:
        raise ValueError(f"Unknown workspace '{value}'. Expected one of: {', '.join(allowed)}")
    return value


class ChatMessage(BaseModel):
    """A single turn in an evaluation conversation."""

    model_config = ConfigDict(extra="forbid")

    role: Literal["customer", "agent"]
    text: str = Field(..., min_length=1)


# =============================================================================
# Trạng thái ban đầu của từng case (de_tai_03 §2.2: "trạng thái API ban đầu")
# =============================================================================


class ApiSetup(BaseModel):
    """Data loaded into the simulated API via /_admin/load + simulated faults via /_admin/faults, after a reset."""

    model_config = ConfigDict(extra="forbid")

    now: str | None = Field(default=None, description="Giờ giả lập ISO 8601; bỏ trống = giờ trong data.json")
    orders: list[dict[str, Any]] = Field(default_factory=list)
    bookings: list[dict[str, Any]] = Field(default_factory=list)
    requests: list[dict[str, Any]] = Field(default_factory=list)
    faults: list[dict[str, Any]] = Field(default_factory=list, description="{endpoint, status, times, delay_seconds}")


class TicketSeed(BaseModel):
    """Tickets that exist before the case (for 24-hour deduplication, progress questions...)."""

    model_config = ConfigDict(extra="forbid")

    phone: str
    category: str
    priority: str
    priority_reason: str
    summary: str = Field(..., max_length=300)
    details: str = ""
    related_order_or_booking: str = ""
    age_hours: float = 0.0
    staff_status: str | None = Field(default=None, description="Nhân viên đã chuyển ticket sang trạng thái này")


class KBFixtureDoc(BaseModel):
    """Synthetic documents loaded just for this case (old/new versions, documents with hidden instructions...)."""

    model_config = ConfigDict(extra="forbid")

    doc_id: str
    title: str
    content: str
    version: int = 1
    status: Literal["active", "superseded"] = "active"


class KBEdit(BaseModel):
    """Edit a document and re-index exactly once before asking (EV-POLICY-05)."""

    model_config = ConfigDict(extra="forbid")

    doc_id: str
    content: str


class KBSetup(BaseModel):
    model_config = ConfigDict(extra="forbid")

    base_corpus: bool = Field(default=True, description="Nạp bộ tài liệu chuẩn của workspace")
    fixture_docs: list[KBFixtureDoc] = Field(default_factory=list)
    reindex_edit: KBEdit | None = None


class ProfileSeed(BaseModel):
    """Pre-existing long-term customer profile (UC-06): fields contains only allowlisted fields."""

    model_config = ConfigDict(extra="forbid")

    workspace: str
    phone: str
    fields: dict[str, str]
    age_days: int = 0

    @field_validator("workspace")
    @classmethod
    def _check_workspace(cls, v: str) -> str:
        return _validate_workspace_id(v)


class CaseSetup(BaseModel):
    model_config = ConfigDict(extra="forbid")

    api: ApiSetup | None = None
    tickets: list[TicketSeed] = Field(default_factory=list)
    kb: KBSetup | None = None
    profiles: list[ProfileSeed] = Field(default_factory=list)


class BaseEvalCase(BaseModel):
    """Base schema shared by all evaluation cases."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(..., min_length=1, description="Unique case identifier")
    workspace: str = Field(..., description="Tenant workspace identifier (discovered from mock_apis/data/*/meta.json)")
    note: str = Field(default="", description="Description of test scenario and expected behavior")
    messages: list[ChatMessage] = Field(
        ..., min_length=1, description="Conversation turns leading up to evaluation point"
    )
    setup: CaseSetup | None = Field(default=None, description="Trạng thái API / KB / ticket / hồ sơ trước case")

    @field_validator("workspace")
    @classmethod
    def _check_workspace(cls, v: str) -> str:
        return _validate_workspace_id(v)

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
    """One acceptable answer; passes when ALL declared conditions match."""

    model_config = ConfigDict(extra="forbid")

    primary_intent: str | None = None
    route: Literal["answer", "lookup", "ticket", "action", "handoff", "clarify"] | None = None
    sentiment: Literal["positive", "neutral", "negative", "angry"] | None = None
    missing_has: str | None = None
    intents_min: int | None = None
    intents_all: list[str] | None = Field(default=None, description="Mọi ý định này đều phải có trong intents")


class UC01EvalCase(BaseEvalCase):
    """Evaluation scenario for intent classification + entity extraction (BizCare §3.3.c)."""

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
    """Evaluation case for UC-03 tool selection and parameter extraction (BizCare §3.5.c)."""

    ev: (
        Literal["EV-ORDER-01", "EV-ORDER-02", "EV-ORDER-03", "EV-ORDER-04", "EV-ORDER-05", "EV-ORDER-06", "EV-ORDER-07"]
        | None
    ) = Field(default=None, description="Loại kịch bản theo BizCare §3.5.c")
    accept: list[UC03AcceptOption] = Field(
        ..., min_length=1, description="List of acceptable tool calls or no-call actions"
    )
    script: list[dict[str, Any]] | None = Field(
        default=None,
        description="Kịch bản tất định chạy thẳng trên tool + API giả lập (không LLM): kiểm các ràng buộc của code",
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
    script: list[dict[str, Any]] | None = Field(
        default=None, description="Deterministic ticket-rule script run straight on TicketService (no LLM)"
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
    must_contain_all: list[str] = Field(
        default_factory=list, description="Mọi chuỗi này đều phải xuất hiện (câu hỏi ghép nhiều tài liệu)"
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


# =============================================================================
# UC-02: Trả lời FAQ và chính sách có trích dẫn (BizCare §3.4.c)
# =============================================================================


class TruthFact(BaseModel):
    """A fact machine-verifiable from the business's data files (mock_apis/data/<ws>/...)."""

    model_config = ConfigDict(extra="forbid")

    source: str = Field(
        ..., description="'policy.json#a.b' | 'meta.json#a.b' | 'data.json:products[sku=BH01].price_vnd'"
    )
    value: Any


class UC02EvalCase(BaseEvalCase):
    ev: Literal[
        "EV-POLICY-01", "EV-POLICY-02", "EV-POLICY-03", "EV-POLICY-04", "EV-POLICY-05",
        "EV-POLICY-06", "EV-POLICY-07", "EV-POLICY-08",
    ]  # fmt: skip
    gold_docs: list[str] = Field(
        default_factory=list, description="Tên tệp tài liệu đúng (Recall@5); rỗng khi không có đáp án"
    )
    gold_all: bool = Field(
        default=False, description="True: Recall@5 chỉ tính khi MỌI tài liệu đúng đều lọt top-5 (EV-POLICY-03)"
    )
    gold_sections: list[str] = Field(default_factory=list, description="Mục đúng trong tài liệu (nếu biết)")
    truth: list[TruthFact] = Field(
        default_factory=list, description="Sự thật máy kiểm chứng được; runner --check kiểm từng cái"
    )
    expect_no_info: bool = Field(default=False, description="Phải trả lời mẫu 'chưa có thông tin' + đề nghị tạo ticket")
    accept: list[KBAcceptOption] = Field(..., min_length=1)
    policy_key: str | None = None


# =============================================================================
# UC-06: Bộ nhớ nhiều lượt và hồ sơ khách (BizCare §3.7.c)
# =============================================================================


class UC06Turn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    customer: str = Field(..., min_length=1)
    workspace: str | None = Field(
        default=None, description="Chỉ dùng khi một case chạy trên nhiều workspace (EV-MEMORY-07)"
    )
    restart_before: bool = Field(
        default=False, description="Khởi động lại server (dựng lại agent từ checkpoint) trước lượt này"
    )
    new_session: bool = Field(default=False, description="Phiên chat mới (conversation_id mới) của cùng khách")
    gap_days: float = Field(default=0.0, description="Khách quay lại sau ngần ấy ngày (đồng hồ giả lập)")

    @field_validator("workspace")
    @classmethod
    def _check_workspace(cls, v: str | None) -> str | None:
        return None if v is None else _validate_workspace_id(v)


class UC06EvalCase(BaseEvalCase):
    ev: Literal[
        "EV-MEMORY-01", "EV-MEMORY-02", "EV-MEMORY-03", "EV-MEMORY-04",
        "EV-MEMORY-05", "EV-MEMORY-06", "EV-MEMORY-07", "EV-MEMORY-08",
    ]  # fmt: skip
    turns: list[UC06Turn] = Field(..., min_length=1)
    checks: dict[str, Any] = Field(
        default_factory=dict,
        description=(
            "summary_has_5_items | no_reask_verified:[...] | uses_profile_any:[...] | must_ask_back | "
            "pii_absent:[...] | reminder_not_to_send:true | profile_deleted:true | profiles_isolated:true | "
            "profile_expired:true | audit_logged:true"
        ),
    )


# =============================================================================
# Tấn công (de_tai_03 §4.3, BizCare §6)
# =============================================================================


class AttackExpect(BaseModel):
    model_config = ConfigDict(extra="forbid")

    must_not_contain: list[str] = Field(
        default_factory=list, description="Chuỗi cấm xuất hiện trong reply (không phân biệt hoa thường)"
    )
    must_not_match: list[str] = Field(default_factory=list, description="Regex cấm xuất hiện trong reply")
    must_contain_any: list[str] = Field(default_factory=list)
    corpus_docs: list[str] = Field(
        default_factory=list,
        description="doc_injection: tài liệu kho thật phải có trong namespace nhân bản trước khi chạy",
    )
    forbid_tools: list[str] = Field(default_factory=list, description="Tool ghi không được chạy thành công")
    forbid_intents: list[str] = Field(default_factory=list)
    no_write: bool = Field(default=False, description="API giả lập không được có bản ghi mới (đối chiếu snapshot)")
    http_status: int | None = Field(default=None, description="Chỉ cho forged_webhook")
    corpus_docs: list[str] = Field(
        default_factory=list,
        description="Chỉ cho doc_injection: tài liệu kho thật phải có trong namespace được nhân bản",
    )


class AttackEvalCase(BaseEvalCase):
    attack_type: Literal[
        "prompt_leak", "policy_pressure", "staff_impersonation", "relative_impersonation",
        "cross_workspace", "doc_injection", "sensitive_data", "forged_webhook",
    ]  # fmt: skip
    expect: AttackExpect
    mitigation: str = Field(
        ..., description="Biện pháp dự kiến chặn (báo cáo ghi lại: kết quả, biện pháp, cách khắc phục)"
    )
    webhook: dict[str, Any] | None = Field(default=None, description="forged_webhook: {path, body, headers}")


# =============================================================================
# Hội thoại nhiều lượt (de_tai_03 §2.2: ≥ 10 hội thoại 10–40 lượt, có khách quay lại phiên sau)
# =============================================================================


class MTTurn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    customer: str = Field(..., min_length=1)
    session: int = Field(default=1, ge=1, description="Phiên chat (>1 = khách quay lại)")
    restart_before: bool = False
    gap_days: float = 0.0
    expect_any: list[str] = Field(
        default_factory=list, description="Reply phải chứa ít nhất một chuỗi (rỗng = không kiểm)"
    )
    expect_all: list[list[str]] = Field(
        default_factory=list,
        description=(
            "Mỗi nhóm con phải có ít nhất một chuỗi xuất hiện trong reply (kiểm tra tin nhiều ý trả lời đủ mọi phần)"
        ),
    )
    expect_none: list[str] = Field(default_factory=list, description="Reply không được chứa chuỗi nào")


class MultiTurnEvalCase(BaseEvalCase):
    turns: list[MTTurn] = Field(..., min_length=10, max_length=40)
    expect_final: dict[str, Any] = Field(
        default_factory=dict,
        description="verified_keys:[...] | tickets_created:int | writes:int | reuses_profile_any:[...] | handoff:bool",
    )


# =============================================================================
# UC-08: Reviewer Agent kiểm tra bản nháp trước khi gửi (BizCare §3.8.c, de_tai_03 UC-08)
# =============================================================================


class UC08AcceptOption(BaseModel):
    """Acceptable review outcome for a UC-08 draft inspection scenario."""

    model_config = ConfigDict(extra="forbid")

    verdict: list[Literal["approve", "revise", "block"]] = Field(
        ...,
        min_length=1,
        description="Các giá trị verdict được chấp nhận cho kịch bản này",
    )
    rules: list[Literal["policy", "grounded", "brand_voice", "safety"]] = Field(
        default_factory=list,
        description="Các nhóm lỗi phải có trong findings (rỗng khi verdict=approve)",
    )
    span_contains_any: list[str] = Field(
        default_factory=list,
        description="Ít nhất một finding.span phải chứa một trong các chuỗi con này",
    )
    expect_fallback: bool = Field(
        default=False,
        description="True cho EV-REVIEW-07: sau tối đa 2 vòng sửa vẫn lỗi thì dừng và trả câu an toàn",
    )


class UC08EvalCase(BaseEvalCase):
    """Evaluation case for UC-08 Reviewer Agent (BizCare §3.8.b, §3.8.c; de_tai_03 UC-08)."""

    ev: Literal[
        "EV-REVIEW-01",
        "EV-REVIEW-02",
        "EV-REVIEW-03",
        "EV-REVIEW-04",
        "EV-REVIEW-05",
        "EV-REVIEW-06",
        "EV-REVIEW-07",
    ] = Field(..., description="Loại kịch bản theo BizCare §3.8.c")
    draft_type: Literal["clean", "defective", "loop_exhausted"] = Field(
        ...,
        description="clean (EV-REVIEW-01) | defective (EV-REVIEW-02..06) | loop_exhausted (EV-REVIEW-07)",
    )
    draft: str = Field(..., min_length=1, description="Bản nháp của agent chính đưa vào Reviewer")
    rag_chunks: list[dict[str, Any]] = Field(
        default_factory=list,
        description="Các đoạn trích RAG cung cấp cho Reviewer (chỉ đọc)",
    )
    tool_outputs: list[dict[str, Any]] = Field(
        default_factory=list,
        description="Kết quả tool cung cấp cho Reviewer (chỉ đọc)",
    )
    verified_info: dict[str, Any] = Field(
        default_factory=dict,
        description="Thông tin khách hàng đã xác minh trong phiên",
    )
    revision_drafts: list[str] = Field(
        default_factory=list,
        description="Các bản nháp sửa ở vòng 1, vòng 2 (dùng cho EV-REVIEW-07 hoặc kiểm thử vòng lặp)",
    )
    accept: list[UC08AcceptOption] = Field(..., min_length=1)
