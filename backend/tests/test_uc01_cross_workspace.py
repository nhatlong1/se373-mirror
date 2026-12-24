"""EV-POLICY-06 / BizCare §3.4.b#6: a question about ANOTHER workspace's services must get
"chưa có thông tin", not an out-of-scope ticket clarification. Deterministic guard, no LLM reliance.
"""

from __future__ import annotations

from agents.uc01_intent_extraction.guard import cross_workspace_mention
from agents.uc01_intent_extraction.tenant import TenantProfile
from agents.uc01_intent_extraction.workflow import UC01Workflow
from business_api.contract import BusinessMeta
from tools.workspace import known_workspace_names

CURRENT = "moc-mien-florist"
OTHER = "iron-viet-fitness"


def _profile() -> TenantProfile:
    return TenantProfile.from_meta(
        BusinessMeta.model_validate(
            {
                "workspace_id": CURRENT,
                "name": "Mộc Miên Florist",
                "industry": "florist",
                "locations": [],
                "order": {"label": "don hoa", "code_example": "MM10001"},
                "booking": {
                    "label": "lich tu van",
                    "code_example": "TV2001",
                    "services": [{"id": "s", "label": "s"}],
                },
                "request_types": ["refund", "exchange"],
            }
        )
    )


class ExplodingClassifier:
    def classify(self, *a, **k):
        raise AssertionError("classifier must not be called for a cross-workspace question")


def test_other_workspace_is_discovered_without_current():
    names = known_workspace_names(exclude=CURRENT)
    assert CURRENT not in names
    assert names.get(OTHER)  # iron-viet-fitness discovered from its meta


def test_cross_workspace_question_is_detected():
    msg = "Giá gói PT 1 kèm 1 bên Iron Việt Fitness là bao nhiêu?"
    assert cross_workspace_mention(msg, CURRENT)


def test_own_business_question_is_not_cross_workspace():
    assert cross_workspace_mention("Bó Nắng Sớm giá bao nhiêu?", CURRENT) is None


def test_own_workspace_name_is_not_flagged():
    assert cross_workspace_mention("Mộc Miên Florist mở cửa mấy giờ?", CURRENT) is None


def test_classify_returns_no_info_for_cross_workspace_question():
    wf = UC01Workflow(
        classifier=ExplodingClassifier(),
        profile_loader=lambda ws: _profile(),
        ticket_creator=lambda *a: {"ok": True, "ticket_id": "TK1"},
    )
    out = wf.classify("Giá gói PT 1 kèm 1 bên Iron Việt Fitness là bao nhiêu?", CURRENT)
    response = out.get("response") or ""
    assert "chưa có thông tin" in response.lower()
    assert out.get("route") == "answer"
    # Must not name the other business (no cross-workspace leak).
    assert "iron" not in response.lower()
