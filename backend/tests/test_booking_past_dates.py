"""Issue #91: no booking in the past, and a day/month without a year means its next occurrence.

Layers covered:
- UC-01 (`validators.next_occurrence`, `clean_entities`, `build_system_prompt`): "20/03" already past this year
  becomes next year, in the business's timezone from /meta.
- UC-03 (`build_uc03_system_prompt`): the current time (with the hour) of the business and the rules
  "never book in the past" / "always write the year".
- Business API (mock_apis): list_available_slots / create_booking / reschedule_booking refuse a past day or time
  with a clear Vietnamese message.
"""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest
from fastapi.testclient import TestClient

from agents.uc01_intent_extraction.prompt import build_system_prompt
from agents.uc01_intent_extraction.schemas import Entities
from agents.uc01_intent_extraction.tenant import TenantProfile
from agents.uc01_intent_extraction.validators import clean_entities, next_occurrence
from agents.uc03_agent.prompt import build_uc03_system_prompt
from business_api.contract import BookingCapability
from mock_apis.app import create_app
from mock_apis.store import Store
from tools.workspace import load_workspace
from utils.clock import business_now

TODAY = date(2026, 12, 20)
PROFILE = TenantProfile(workspace_id="tiem-test", name="Tiệm Test", industry="hoa tươi", timezone="Asia/Ho_Chi_Minh")
MM = "moc-mien-florist"


# ---------------------------------------------------------------- UC-01: năm của ngày không ghi năm
@pytest.mark.parametrize(
    ("llm_value", "message", "expected"),
    [
        # ngày/tháng đã qua trong năm, khách không ghi năm -> sang năm sau
        ("2026-03-20", "cho em đặt lịch 20/03", "2027-03-20"),
        ("2026-03-20T09:00", "20/3 lúc 9h còn chỗ không", "2027-03-20T09:00"),
        ("2026-03-20", "ngày 20 tháng 3 nhé shop", "2027-03-20"),
        ("2026-12-19", "đặt 19/12 được không", "2027-12-19"),  # hôm qua viết dạng ngày/tháng
        # ngày/tháng sắp tới -> giữ nguyên
        ("2026-12-25", "đặt 25/12", "2026-12-25"),
        ("2027-01-05", "5/1 được không", "2027-01-05"),
        # hôm nay nhưng đã qua giờ: vẫn là hôm nay (UC-03 / Business API báo đã qua)
        ("2026-12-20T08:00", "hôm nay 8h", "2026-12-20T08:00"),
        # ngày tương đối hoặc có ghi năm -> giữ nguyên, không tự đổi năm
        ("2026-12-19", "hôm qua shop có mở cửa không", "2026-12-19"),
        ("2026-03-20", "đặt ngày 20/03/2026", "2026-03-20"),
        ("2026-03-20", "ngày 20 tháng 3 năm 2026", "2026-03-20"),
        # số tiền "20.000" không phải ngày/tháng
        ("2026-03-20", "phí 20.000đ, đặt ngày 20/3", "2027-03-20"),
    ],
)
def test_next_occurrence(llm_value, message, expected):
    assert next_occurrence(llm_value, message, TODAY) == expected


def test_feb_29_with_no_next_leap_day_is_asked_again():
    # 01/03/2028: 29/02/2028 đã qua và 2029 không có ngày 29/02 -> không suy ra được
    assert next_occurrence("2028-02-29", "đặt 29/2", date(2028, 3, 1)) is None
    report = clean_entities(
        Entities(date_time="2028-02-29"),
        "đặt 29/2",
        PROFILE,
        now=datetime.fromisoformat("2028-03-01T09:00:00+07:00"),
    )
    assert report.entities.date_time == ""
    assert "date_time" in report.invalid


def test_clean_entities_rolls_year_in_the_business_timezone():
    # 18:30 UTC ngày 19/12 = 01:30 ngày 20/12 ở Việt Nam: theo lịch của tiệm, 19/12 đã qua.
    utc_evening = datetime(2026, 12, 19, 18, 30, tzinfo=UTC)
    report = clean_entities(Entities(date_time="2026-12-19"), "đặt 19/12", PROFILE, now=utc_evening)
    assert report.entities.date_time == "2027-12-19"
    assert report.invalid == []


def test_uc01_prompt_shows_business_local_date_and_time():
    utc_evening = datetime(2026, 12, 19, 18, 30, tzinfo=UTC)
    prompt = build_system_prompt(PROFILE, now=utc_evening)
    assert "relative dates from now = 2026-12-20 01:30 (Sunday)" in prompt
    assert "a day/month with no year that has already passed this year is next year" in prompt


def test_tenant_profile_reads_timezone_from_meta():
    meta = load_workspace(MM).meta
    assert TenantProfile.from_meta(meta).timezone == meta.timezone


def test_business_now_converts_to_business_timezone():
    utc_evening = datetime(2026, 12, 19, 18, 30, tzinfo=UTC)
    assert business_now("Asia/Ho_Chi_Minh", utc_evening).isoformat() == "2026-12-20T01:30:00+07:00"
    # tên múi giờ sai -> dùng múi giờ mặc định của hợp đồng /meta, không lùi về UTC
    assert business_now("Not/AZone", utc_evening).utcoffset().total_seconds() == 7 * 3600


# ---------------------------------------------------------------- UC-03: prompt
def test_uc03_prompt_has_current_time_and_past_and_year_rules():
    meta = load_workspace(MM).meta
    prompt = build_uc03_system_prompt(meta)
    now = business_now(meta.timezone)
    assert f"Today: {now:%Y-%m-%d} " in prompt  # ngày theo múi giờ của tiệm, kèm giờ
    assert "Never look up slots, book or reschedule for a day or time that is already past" in prompt
    assert "Always write a date in full with its year (dd/mm/yyyy)" in prompt


# ---------------------------------------------------------------- Business API (mock): chặn ngày/giờ đã qua
MM_BOOKING_CAP = BookingCapability.model_validate(
    {
        "label": "lịch tư vấn hoa cưới / sự kiện",
        "code_example": "TV2001",
        "services": [
            {"id": "studio", "label": "Tư vấn tại studio Ninh Kiều"},
            {"id": "online", "label": "Tư vấn online qua Zalo / Google Meet"},
            {"id": "onsite", "label": "Khảo sát tận nơi"},
        ],
        "customer_fields": ["full_name"],
        "extra_fields": [
            {
                "name": "event_type",
                "label": "Loại sự kiện",
                "type": "choice",
                "required": True,
                "choices": ["wedding", "opening", "conference", "party"],
            },
            {"name": "event_date", "label": "Ngày diễn ra sự kiện", "type": "date", "required": True},
        ],
    }
)


def _api(now: str) -> TestClient:
    store = Store(MM, ":memory:")
    store.meta = store.meta.model_copy(update={"booking": MM_BOOKING_CAP})
    api = TestClient(create_app(MM, store))
    api.post("/_admin/load", json={"now": now})
    return api


def _message(response) -> str:
    return response.json()["error"]["message"]


def test_list_slots_for_yesterday_is_refused():
    api = _api("2026-10-21T10:00:00+07:00")
    res = api.post("/list_available_slots", json={"date": "2026-10-20"})
    assert res.status_code == 422
    assert _message(res) == "Ngày 20/10/2026 đã qua, vui lòng chọn từ hôm nay (21/10/2026) trở đi."


def test_today_slot_that_already_started_is_marked_past():
    api = _api("2026-10-21T10:00:00+07:00")
    slots = {s["slot_id"]: s for s in api.post("/list_available_slots", json={"date": "2026-10-21"}).json()["slots"]}
    past = slots["studio@2026-10-21T09:00"]
    assert past["available"] is False
    assert past["reason"] == "Khung giờ này đã qua."


def test_create_booking_in_the_past_is_refused_with_past_reason():
    api = _api("2026-10-21T10:00:00+07:00")
    res = api.post(
        "/create_booking",
        json={
            "slot_id": "studio@2026-10-21T09:00",  # hôm nay, đã qua giờ
            "customer": {"phone": "0909888777", "full_name": "Đỗ Thị Kiều Oanh"},
            "extra": {"event_type": "wedding", "event_date": "2027-03-20"},
        },
    )
    assert res.status_code == 409
    assert "khung giờ này đã qua" in _message(res)
    assert "đặt trước tối thiểu" not in _message(res)


def test_reschedule_to_a_past_slot_is_refused_with_past_reason():
    api = _api("2026-10-16T08:00:00+07:00")  # TV2004: tư vấn online 14:00 hôm nay
    res = api.post(
        "/reschedule_booking",
        json={"booking_code": "TV2004", "phone": "0918222333", "new_slot_id": "online@2026-10-14T14:00"},
    )
    assert res.status_code == 409
    assert "khung giờ này đã qua" in _message(res)


def test_upcoming_slot_is_still_bookable():
    api = _api("2026-10-16T08:00:00+07:00")
    slots = {s["slot_id"]: s for s in api.post("/list_available_slots", json={"date": "2026-10-21"}).json()["slots"]}
    assert slots["studio@2026-10-21T09:00"]["available"] is True
