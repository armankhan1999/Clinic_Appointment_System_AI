"""The outbound rules a wrong answer would make costly (P4-S07-AC2, AC3, AC5; E03-S04-AC4): marketing to
minors, quiet hours across midnight, and a template that would go out with a hole in it."""

from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

import pytest

from clinic.channels.domain.errors import TemplateRenderFailed
from clinic.channels.domain.outbound import QuietHours, channel_order, marketing_refusal, render_template

IST = ZoneInfo("Asia/Kolkata")
DOC = {"schema_version": 1, "variables": [{"name": "patient_name"}, {"name": "appointment_time"}]}


def test_marketing_needs_consent_and_an_adult_on_the_day_of_sending() -> None:
    today = date(2026, 12, 21)
    assert marketing_refusal("marketing", consented=False, born=date(1990, 1, 1), today=today) == (
        "consent_withdrawn"
    )
    assert marketing_refusal("marketing", consented=True, born=date(2008, 12, 22), today=today) == (
        "minor_marketing"
    )
    assert marketing_refusal("marketing", consented=True, born=date(2008, 12, 21), today=today) is None
    assert marketing_refusal("marketing", consented=True, born=None, today=today) == "minor_marketing"
    assert marketing_refusal("reminder", consented=False, born=None, today=today) is None


def test_a_late_evening_message_waits_for_eight_in_the_branch_s_zone() -> None:
    quiet = QuietHours()
    late = datetime(2026, 12, 21, 17, 0, tzinfo=UTC)  # 22:30 IST
    assert quiet.release_at(late, IST) == datetime(2026, 12, 22, 2, 30, tzinfo=UTC)  # 08:00 IST next day
    early = datetime(2026, 12, 21, 1, 0, tzinfo=UTC)  # 06:30 IST
    assert quiet.release_at(early, IST) == datetime(2026, 12, 21, 2, 30, tzinfo=UTC)
    assert quiet.release_at(datetime(2026, 12, 21, 6, 0, tzinfo=UTC), IST) is None  # 11:30 IST


def test_a_missing_variable_sends_nothing_and_names_template_and_variable() -> None:
    body = "Hello {{1}}, your visit is at {{2}}."
    values = {"patient_name": "Asha", "appointment_time": "10:30"}
    text, params = render_template("reminder", body, DOC, values)
    assert (text, params) == ("Hello Asha, your visit is at 10:30.", ["Asha", "10:30"])
    with pytest.raises(TemplateRenderFailed) as raised:
        render_template("reminder", body, DOC, {"patient_name": "Asha", "appointment_time": " "})
    assert raised.value.extensions == {"template": "reminder", "variable": "appointment_time"}
    assert "10:30" not in str(raised.value)


def test_channels_follow_the_preference_then_the_fallback_order() -> None:
    assert channel_order("sms", ["email", "whatsapp", "sms"]) == ["sms", "whatsapp", "email"]
    assert channel_order("whatsapp", ["email", "sms"]) == ["sms", "email"]
    assert channel_order(None, []) == []
