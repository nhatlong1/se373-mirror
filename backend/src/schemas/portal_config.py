"""Schemas of the portal configuration & connection block (P3-T11: S6 assistant, S7 business, S8 widget, S9 fanpage).

STRICT CONSTRAINT: No regular expressions are used in this module.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any, Literal

from pydantic import Field, field_validator

from core.base_schema import BaseSchema
from core.config import (
    MAX_ALLOWED_DOMAINS,
    MAX_BRAND_VOICE_CHARS,
    MAX_GREETING_CHARS,
    ReviewTrigger,
    StaffHours,
    validate_business_api_url,
)

# de_tai_03 §1.5: the greeting must tell the customer they are talking to an AI assistant.
# "AI" is matched as a whole word in upper case (so "ai" = "who" in Vietnamese does not count).
AI_NOTICE_WORD = "AI"
AI_NOTICE_PHRASES = ("trí tuệ nhân tạo", "trợ lý ảo", "chatbot")

PHONE_CHARS = frozenset("0123456789 +.-()")
MIN_PHONE_DIGITS = 8
DOMAIN_CHARS = frozenset("abcdefghijklmnopqrstuvwxyz0123456789.-")
MAX_DOMAIN_LENGTH = 253
MAX_DOMAIN_LABEL = 63


def words_of(text: str) -> list[str]:
    """Split text into words on every non letter/digit character (Unicode aware, no regex)."""
    words: list[str] = []
    current: list[str] = []
    for ch in text:
        if ch.isalnum():
            current.append(ch)
        elif current:
            words.append("".join(current))
            current = []
    if current:
        words.append("".join(current))
    return words


def has_ai_notice(text: str) -> bool:
    """True when the text tells the customer they are chatting with an AI (de_tai_03 §1.5, BizCare §6)."""
    if AI_NOTICE_WORD in words_of(text):
        return True
    lowered = text.lower()
    return any(phrase in lowered for phrase in AI_NOTICE_PHRASES)


def check_phone(value: str | None, field: str) -> str | None:
    if value is None or not value.strip():
        return None
    cleaned = value.strip()
    if any(ch not in PHONE_CHARS for ch in cleaned):
        raise ValueError(f"{field} chỉ gồm chữ số, khoảng trắng và + . - ( )")
    if sum(ch.isdigit() for ch in cleaned) < MIN_PHONE_DIGITS:
        raise ValueError(f"{field} phải có ít nhất {MIN_PHONE_DIGITS} chữ số")
    return cleaned


def normalize_domain(raw: str) -> str:
    """Clean one allowlist entry (scheme, port and path dropped, lower case) and reject anything that is not a host.

    Subdomains are allowed automatically by the widget check, so wildcards ("*.shop.vn") are refused.
    """
    d = raw.strip().lower()
    if "://" in d:
        d = d.split("://", 1)[1]
    d = d.split("/", 1)[0].split("?", 1)[0].split("#", 1)[0]
    if ":" in d:
        d = d.split(":", 1)[0]
    if not d:
        raise ValueError("Tên miền trống")
    if len(d) > MAX_DOMAIN_LENGTH or any(ch not in DOMAIN_CHARS for ch in d):
        raise ValueError(
            f"Tên miền '{raw.strip()}' không hợp lệ: chỉ gồm chữ thường a-z, số, dấu chấm và gạch ngang "
            "(không dùng *, subdomain được cho phép tự động)"
        )
    labels = d.split(".")
    for label in labels:
        if not label or len(label) > MAX_DOMAIN_LABEL or label[0] == "-" or label[-1] == "-":
            raise ValueError(f"Tên miền '{raw.strip()}' không hợp lệ")
    return d


WidgetThemeMode = Literal["light", "dark"]


# ---------------------------------------------------------------------------------------------- S6 assistant
class AssistantConfig(BaseSchema):
    """S6: what the owner sets for the assistant. Lives in widget.json, brand_voice.md and agent.yaml."""

    assistant_name: str = Field(..., min_length=1, max_length=60)
    greeting: str = Field(..., min_length=10, max_length=MAX_GREETING_CHARS)
    brand_voice: str = Field(..., min_length=20, max_length=MAX_BRAND_VOICE_CHARS)
    staff_hours: str | None = Field(default=None, description='Giờ nhân viên trực, dạng "08:00-21:00"')
    widget_theme: WidgetThemeMode = Field(default="light", description='Giao diện widget: "light" hoặc "dark"')

    @field_validator("greeting")
    @classmethod
    def _greeting_has_ai_notice(cls, value: str) -> str:
        if not has_ai_notice(value):
            raise ValueError(
                "Lời chào phải cho khách biết đang trò chuyện với trợ lý AI "
                '(vd. "Em là trợ lý AI của tiệm") — de_tai_03 §1.5'
            )
        return value

    @field_validator("staff_hours")
    @classmethod
    def _check_hours(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        return str(StaffHours.parse(value.strip()))


class AssistantConfigView(BaseSchema):
    """S6 response: what is stored now, without the write rules (a workspace created before P3-T11 may hold a
    greeting with no AI notice; the portal shows it and asks the owner to fix it instead of failing)."""

    assistant_name: str
    greeting: str
    brand_voice: str
    staff_hours: str | None = None
    widget_theme: WidgetThemeMode = "light"
    greeting_has_ai_notice: bool


# ---------------------------------------------------------------------------------------------- S7 business
def ordered_triggers(triggers: Iterable[ReviewTrigger]) -> list[ReviewTrigger]:
    """Deduplicated, in the fixed order of ReviewTrigger (the order of the portal checkboxes)."""
    chosen = set(triggers)
    return [t for t in ReviewTrigger if t in chosen]


class BusinessConfig(BaseSchema):
    """S7: business info shown to customers + the thresholds and review triggers the owner controls."""

    brand_name: str = Field(..., min_length=1, max_length=100)
    hotline: str | None = Field(default=None, max_length=30)
    zalo: str | None = Field(default=None, max_length=30)
    kb_relevance_threshold: float = Field(..., ge=0.0, le=1.0)
    # Same bounds as profile_retention_days in agent.yaml (core.config.WorkspaceAgentFile; de_tai_03 UC-06: ≤ 90 days)
    profile_retention_days: int = Field(..., ge=1, le=90)
    # What sends a reply to staff review first (agent.yaml review_triggers); None = keep the stored choice.
    review_triggers: list[ReviewTrigger] | None = None

    @field_validator("review_triggers")
    @classmethod
    def _triggers(cls, value: list[ReviewTrigger] | None) -> list[ReviewTrigger] | None:
        return None if value is None else ordered_triggers(value)

    @field_validator("hotline")
    @classmethod
    def _hotline(cls, value: str | None) -> str | None:
        return check_phone(value, "Hotline")

    @field_validator("zalo")
    @classmethod
    def _zalo(cls, value: str | None) -> str | None:
        return check_phone(value, "Zalo")


class BusinessConfigView(BaseSchema):
    """S7 response: stored values (not re-validated, see AssistantConfigView) + read-only facts from the business
    API description (meta.json)."""

    brand_name: str
    hotline: str | None = None
    zalo: str | None = None
    kb_relevance_threshold: float
    profile_retention_days: int
    review_triggers: list[ReviewTrigger] = Field(default_factory=lambda: list(ReviewTrigger))
    api_profile: dict[str, Any] = Field(default_factory=dict)


# ---------------------------------------------------------------------------------------------- S8 widget
class WidgetConfigUpdate(BaseSchema):
    allowed_domains: list[str] = Field(default_factory=list)

    @field_validator("allowed_domains")
    @classmethod
    def _domains(cls, value: list[str]) -> list[str]:
        cleaned: list[str] = []
        for raw in value:
            if not raw.strip():
                continue
            d = normalize_domain(raw)
            if d not in cleaned:
                cleaned.append(d)
        if len(cleaned) > MAX_ALLOWED_DOMAINS:
            raise ValueError(f"Tối đa {MAX_ALLOWED_DOMAINS} tên miền")
        return cleaned


class WidgetConfigView(BaseSchema):
    workspace_id: str
    public_key: str
    allowed_domains: list[str]


# ---------------------------------------------------------------------------------------------- S9 fanpage
class FanpageUpdate(BaseSchema):
    """S9 form. page_access_token is write-only: it is sealed server-side and never sent back."""

    page_id: str = Field(..., min_length=5, max_length=32)
    page_name: str | None = Field(default=None, max_length=100)
    page_access_token: str | None = Field(default=None, max_length=1024, repr=False)

    @field_validator("page_id")
    @classmethod
    def _page_id_digits(cls, value: str) -> str:
        if not value.isdigit():
            raise ValueError("Page ID chỉ gồm chữ số (xem mục About → Page transparency của fanpage)")
        return value

    @field_validator("page_access_token")
    @classmethod
    def _token(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        cleaned = value.strip()
        if any(ch.isspace() for ch in cleaned):
            raise ValueError("Page access token không được chứa khoảng trắng")
        return cleaned


class ConnectionCheck(BaseSchema):
    key: str
    label: str
    ok: bool
    detail: str = ""


class MessengerSendView(BaseSchema):
    """One attempt to send to Messenger (P3-T12), as S9 shows it. No message text, no token."""

    at: str
    kind: str  # greeting | reply | review_reply | ticket_update | notice | manual
    status: str  # sent | blocked | failed
    reason: str | None = None  # e.g. OUTSIDE_24H_WINDOW, GRAPH_ERROR
    detail: str = ""
    recipient: str  # last digits of the customer's page-scoped id
    run_id: str | None = None


class FanpageView(BaseSchema):
    """What the portal may show. Has no token field at all, only whether one is saved."""

    connected: bool
    page_id: str | None = None
    page_name: str | None = None
    token_saved: bool = False
    token_updated_at: str | None = None
    callback_url: str | None = None
    callback_path: str
    app_secret_configured: bool
    verify_token_configured: bool
    webhook_verified_at: str | None = None
    page_subscribed: bool | None = None
    last_check_at: str | None = None
    last_check_ok: bool | None = None
    last_checks: list[ConnectionCheck] = Field(default_factory=list)
    # P3-T12: real traffic on the channel, newest first.
    last_message_at: str | None = None
    recent_sends: list[MessengerSendView] = Field(default_factory=list)


class FanpageCheckResult(BaseSchema):
    ok: bool
    checked_at: str
    checks: list[ConnectionCheck]


# ---------------------------------------------------------------------------------------------- S7 business API
class BusinessApiUpdate(BaseSchema):
    """S7 business API form. The key is write-only: it is sealed server-side and never sent back.

    business_api_token empty means "keep the saved key" (setting a new address); clear_token=True removes it.
    business_api_url=None disconnects the business's API (the platform falls back to FAQ + tickets).
    """

    business_api_url: str | None = Field(default=None, max_length=500)
    business_api_token: str | None = Field(default=None, max_length=1024, repr=False)
    clear_token: bool = False

    @field_validator("business_api_url")
    @classmethod
    def _url(cls, value: str | None) -> str | None:
        return validate_business_api_url(value)

    @field_validator("business_api_token")
    @classmethod
    def _token(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        cleaned = value.strip()
        if any(ch.isspace() for ch in cleaned):
            raise ValueError("API key không được chứa khoảng trắng")
        return cleaned


class BusinessApiExtraFieldView(BaseSchema):
    """One business-specific field the create_booking tool adds from /meta `booking.extra_fields`."""

    name: str
    label: str
    type: str
    required: bool = False
    choices: list[str] | None = None
    description: str | None = None


class BusinessApiCapabilitiesView(BaseSchema):
    """What the business's /meta enables: which tools UC-03 turns on and how bookings are extended."""

    has_order: bool
    has_booking: bool
    has_stock: bool
    has_product: bool = False
    request_types: list[str]
    enabled_tools: list[str]
    booking_extra_fields: list[BusinessApiExtraFieldView] = Field(default_factory=list)


class GenericToolStatus(BaseSchema):
    """One standard UC-03 tool of Business API Contract v1.0 and whether this workspace has it turned on."""

    name: str  # tool name = endpoint name, e.g. get_order
    label: str  # short Vietnamese name for the portal
    endpoint: str  # e.g. "POST /get_order"
    capability: str  # the /meta group that turns the tool on
    description: str
    write: bool = False  # write tools only run after the customer confirms
    enabled: bool
    # Why the tool is off: no Business API address, /meta not synced yet, or /meta does not declare its group.
    reason: Literal["not_connected", "not_synced", "not_declared"] | None = None
    reason_text: str | None = None


class BusinessApiView(BaseSchema):
    """What the portal may show about the business API link. Has no token field at all, only whether one is saved."""

    connected: bool
    business_api_url: str | None = None
    token_saved: bool = False
    meta_synced: bool = False
    api_profile: dict[str, Any] = Field(default_factory=dict)
    capabilities: BusinessApiCapabilitiesView | None = None
    generic_tools: list[GenericToolStatus] = Field(default_factory=list)


class BusinessApiCheckResult(BaseSchema):
    ok: bool
    checked_at: str
    checks: list[ConnectionCheck]
    capabilities: BusinessApiCapabilitiesView | None = None
    api_profile: dict[str, Any] = Field(default_factory=dict)
    generic_tools: list[GenericToolStatus] = Field(default_factory=list)
