"""Hospital settings with branch overrides through the real API and database, row-level security on (P2-S06;
E03-S10-AC1, AC3-AC5; E09-S08-AC1-AC4). The hospitals are described in `hospitals.py`.
"""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from structlog.testing import capture_logs

from clinic.identity.app.staff_auth import staff_context
from clinic.platform.domain.settings import PROFILE_FIELDS
from clinic.services.clinic_settings import ClinicSettingsService
from clinic.shared.errors import Forbidden, NotFound
from clinic.shared.origin import Origin
from clinic.shared.tenancy import tenant_scope

from .api_harness import api_client
from .hospitals import BRANCH, TENANT, Hospitals, hospitals, pointers, where
from .test_staff_sign_in_api import world

__all__ = ["hospitals", "world"]


async def test_ac1_a_branch_override_applies_to_that_branch_only(hospitals: Hospitals) -> None:
    """P2-S06-AC1: Whitefield uses 120 before its override and 60 after; the other branches keep 120."""
    whitefield, koramangala = hospitals.ids["whitefield"], hospitals.ids["koramangala"]
    service = hospitals.service()
    with tenant_scope(staff_context(hospitals.world.north, uuid.uuid7())):
        assert (await service.effective_settings(whitefield)).cutoff_minutes == 120
    changed = await hospitals.patch(BRANCH.format(whitefield), {"cutoff_minutes": 60}, '"1"')
    assert changed.status_code == 200, changed.text
    assert changed.headers["ETag"] == '"2"'
    assert where(changed, "cutoff_minutes") == (60, "branch", 120)
    fresh = hospitals.service()  # another process: its cache was never filled
    with tenant_scope(staff_context(hospitals.world.north, uuid.uuid7())):
        view = await fresh.effective_settings(whitefield)
        assert (view.cutoff_minutes, view.sources["cutoff_minutes"]) == (60, "branch")
        assert (await fresh.effective_settings(koramangala)).cutoff_minutes == 120
        assert (await fresh.effective_settings()).cutoff_minutes == 120


async def test_ac2_each_value_shows_its_source_and_reset_removes_the_override(hospitals: Hospitals) -> None:
    whitefield = hospitals.ids["whitefield"]
    path = BRANCH.format(whitefield)
    first = await hospitals.world.client.get(path)
    assert (first.status_code, first.headers["ETag"]) == (200, '"1"')
    assert where(first, "emergency.casualty_number") == ("112", "tenant", "112")
    assert "clinic_name" not in first.json()["branch_keys"]
    saved = await hospitals.patch(
        path, {"emergency_casualty_number": "1066", "booking_window_days": 14}, '"1"'
    )
    assert where(saved, "emergency.casualty_number") == ("1066", "branch", "112")
    reset = await hospitals.patch(path, {"emergency_casualty_number": None}, saved.headers["ETag"])
    assert reset.status_code == 200, reset.text
    assert where(reset, "emergency.casualty_number") == ("112", "tenant", "112")
    assert where(reset, "booking_window_days") == (14, "branch", 30)
    [stored] = await hospitals.run(
        hospitals.world.north,
        "select overrides_doc from branch_settings where branch_id = :id",
        id=whitefield,
    )
    assert stored.overrides_doc == {"schema_version": 1, "booking_window_days": 14}


async def test_ac3_out_of_range_values_name_every_field_and_change_nothing(hospitals: Hospitals) -> None:
    path = BRANCH.format(hospitals.ids["whitefield"])
    refused = await hospitals.patch(path, {"cutoff_minutes": 1441, "booking_window_days": 0}, '"1"')
    assert refused.status_code == 422
    assert refused.headers["content-type"].startswith("application/problem+json")
    assert set(pointers(refused)) == {"/cutoff_minutes", "/booking_window_days"}
    hospital = await hospitals.patch(TENANT, {"cutoff_minutes": -1, "booking_window_days": 366})
    assert set(pointers(hospital)) == {"/cutoff_minutes", "/booking_window_days"}
    assert await hospitals.run(hospitals.world.north, "select 1 from branch_settings") == []
    [row] = await hospitals.run(hospitals.world.north, "select version, cutoff_minutes from clinic_settings")
    assert (row.version, row.cutoff_minutes) == (1, 120)


async def test_ac3_a_stale_or_missing_version_is_refused(hospitals: Hospitals) -> None:
    path = BRANCH.format(hospitals.ids["whitefield"])
    assert (await hospitals.world.client.patch(path, json={"cutoff_minutes": 30})).status_code == 428
    assert (await hospitals.patch(path, {"cutoff_minutes": 30}, '"1"')).status_code == 200
    stale = await hospitals.patch(path, {"cutoff_minutes": 45}, '"1"')
    assert (stale.status_code, stale.json()["code"]) == (412, "PRECONDITION_FAILED")
    hospital = await hospitals.patch(TENANT, {"cutoff_minutes": 90}, '"7"')
    assert hospital.status_code == 412


async def test_ac4_another_tenants_branch_is_not_found_and_logged(hospitals: Hospitals) -> None:
    path = BRANCH.format(hospitals.ids["chennai"])
    with capture_logs() as logs:
        read = await hospitals.world.client.get(path)
        write = await hospitals.world.client.patch(
            path, json={"cutoff_minutes": 5}, headers={"If-Match": '"1"'}
        )
    assert (read.status_code, write.status_code) == (404, 404)
    assert [line["event"] for line in logs].count("security.cross_tenant_denied") == 2
    assert await hospitals.run(hospitals.world.south, "select 1 from branch_settings") == []


async def test_ac4_a_branch_admin_reaches_only_their_branch(hospitals: Hospitals) -> None:
    """Whitefield's admin cannot see or change Koramangala (404) or the hospital's own settings (403)."""
    service = hospitals.service()
    principal = await hospitals.principal("branch_admin", "whitefield")
    origin = Origin("203.0.113.9", "pytest")
    with tenant_scope(staff_context(hospitals.world.north, principal.user_id)):
        page = await service.update_branch(
            principal, hospitals.ids["whitefield"], 1, {"cutoff_minutes": 60}, origin
        )
        assert page.values["cutoff_minutes"].source == "branch"
        with pytest.raises(NotFound):
            await service.branch(principal, hospitals.ids["koramangala"], origin)
        with pytest.raises(NotFound):
            await service.update_branch(
                principal, hospitals.ids["koramangala"], 1, {"cutoff_minutes": 5}, origin
            )
        with pytest.raises(Forbidden):
            await service.update_tenant(principal, 1, {"cutoff_minutes": 5}, origin)
        desk = await hospitals.principal("front_desk_executive", "whitefield")
        with pytest.raises(Forbidden):
            await service.update_branch(desk, hospitals.ids["whitefield"], 2, {"cutoff_minutes": 5}, origin)
    [row] = await hospitals.run(hospitals.world.north, "select count(*) as n from branch_settings")
    assert row.n == 1


async def test_ac5_the_change_is_audited_announced_and_seen_by_other_processes_in_30_s(
    hospitals: Hospitals,
) -> None:
    now = [0.0]
    other_process = ClinicSettingsService(hospitals.factory, clock=lambda: now[0])
    north = hospitals.world.north
    with tenant_scope(staff_context(north, uuid.uuid7())):
        assert (await other_process.get()).cutoff_minutes == 120
    changed = await hospitals.patch(TENANT, {"cutoff_minutes": 90, "staff_hours_text": "8 to 8"}, '"1"')
    assert changed.status_code == 200, changed.text
    [audit] = await hospitals.audit(north, "settings.changed")
    assert audit["keys"] == ["cutoff_minutes", "staff_hours_text"]
    assert audit["changes"] == [{"key": "cutoff_minutes", "before": 120, "after": 90}]
    assert len(audit["before_hash"]) == len(audit["after_hash"]) == 64
    assert audit["before_hash"] != audit["after_hash"]
    assert "8 to 8" not in str(audit), "free text is kept as a hash"
    events = await hospitals.run(
        north, "select payload from outbox_events where event_type = 'tenant.settings_changed'"
    )
    assert sorted(row.payload["section"] for row in events) == ["booking", "general"]
    with tenant_scope(staff_context(north, uuid.uuid7())):
        now[0] = 29.0
        assert (await other_process.get()).cutoff_minutes == 120
        now[0] = 30.0
        assert (await other_process.get()).cutoff_minutes == 90


async def test_e09_s08_profile_fields_default_hide_and_registration_stays(hospitals: Hospitals) -> None:
    """E09-S08-AC1-AC4: every factual field shows by default, hiding is audited, registration cannot hide."""
    service = hospitals.service()
    north = hospitals.world.north
    with tenant_scope(staff_context(north, uuid.uuid7())):
        default = await service.profile_visibility()
    assert (default.visible_fields, default.rating_summaries_public) == (frozenset(PROFILE_FIELDS), False)
    first = await hospitals.world.client.get(TENANT)
    assert "ratings.public_summaries" not in first.json()["settings"], "not offered in R1 (E09-S06-AC3)"
    shown = [name for name in PROFILE_FIELDS if name not in ("languages", "hpr_id")]
    hidden = await hospitals.patch(TENANT, {"profiles": {"visible_fields": shown}}, '"1"')
    assert hidden.status_code == 200, hidden.text
    with tenant_scope(staff_context(north, uuid.uuid7())):
        # A newly started process; the first one's cache keeps the old value for up to 30 s.
        assert (await hospitals.service().profile_visibility()).visible_fields == frozenset(shown)
    [audit] = await hospitals.audit(north, "settings.profiles.updated")
    assert (audit["entity"], audit["user_agent"], audit["ip"]) == (
        "clinic_settings",
        "pytest-browser",
        "127.0.0.1",
    )
    assert set(audit) >= {"before_hash", "after_hash", "entity_id"}
    no_registration = [name for name in shown if name != "registration_number"]
    refused = await hospitals.patch(TENANT, {"profiles": {"visible_fields": no_registration}}, '"2"')
    assert refused.status_code == 422
    assert pointers(refused) == {"/profiles/visible_fields": "required_field_cannot_be_hidden"}


async def test_e03_s10_web_chat_on_for_one_branch_only(hospitals: Hospitals) -> None:
    """E03-S10-AC1, AC5."""
    whitefield, koramangala = hospitals.ids["whitefield"], hospitals.ids["koramangala"]
    on = await hospitals.patch(BRANCH.format(whitefield), {"channels": {"web_chat": True}}, '"1"')
    assert where(on, "channels.web_chat") == (True, "branch", False)
    other = await hospitals.world.client.get(BRANCH.format(koramangala))
    assert where(other, "channels.web_chat") == (False, "tenant", False)
    [audit] = await hospitals.audit(hospitals.world.north, "settings.channels.updated")
    assert audit["changes"] == [{"key": "channels.web_chat", "before": False, "after": True}]
    assert (audit["entity"], audit["scope"]) == ("branch_settings", "branch")


async def test_e03_s10_switching_a_channel_off_with_queued_messages_needs_confirmation(
    hospitals: Hospitals,
) -> None:
    """E03-S10-AC3 with Telegram, the channel that has a queue in this release: 12 reminders wait."""
    north, whitefield = hospitals.world.north, hospitals.ids["whitefield"]
    doctor, patient = uuid.uuid7(), uuid.uuid7()
    await hospitals.run(
        north, "insert into doctors (id, name, specialty) values (:id, 'Dr Rao', 'Cardiology')", id=doctor
    )
    await hospitals.run(
        north,
        "insert into patients (id, phone, full_name, consent_at, consent_source, registered_via) "
        "values (:id, '+12025550142', 'Ravi Nair', now(), 'staff_verbal', 'staff')",
        id=patient,
    )
    start = datetime.now(UTC) + timedelta(days=2)
    for slot in range(6):
        appointment = uuid.uuid7()
        await hospitals.run(
            north,
            "insert into appointments (id, doctor_id, branch_id, patient_id, start_time, end_time, status, "
            "source) values (:id, :doctor, :branch, :patient, :start, :end, 'booked', 'staff')",
            id=appointment,
            doctor=doctor,
            branch=whitefield,
            patient=patient,
            start=start + timedelta(minutes=15 * slot),
            end=start + timedelta(minutes=15 * slot + 15),
        )
        for kind in ("24h", "2h"):
            await hospitals.run(
                north,
                "insert into reminders (appointment_id, type) values (:id, :kind)",
                id=appointment,
                kind=kind,
            )
    path = BRANCH.format(whitefield)
    asked = await hospitals.patch(path, {"channels": {"telegram": False}}, '"1"')
    assert (asked.status_code, asked.json()["queued_messages"], asked.json()["reason"]) == (
        409,
        12,
        "fallback_confirmation_required",
    )
    assert await hospitals.run(north, "select 1 from branch_settings") == []
    confirmed = await hospitals.patch(
        path, {"channels": {"telegram": False}, "confirm_fallback": True}, '"1"'
    )
    assert confirmed.status_code == 200, confirmed.text
    assert where(confirmed, "channels.telegram") == (False, "branch", True)


async def test_e03_s10_regional_languages_need_the_regional_feature(hospitals: Hospitals) -> None:
    """Backend LLD 11.3: Tamil is F10.regional; English and Hindi are in every plan; channels never gated."""
    refused = await hospitals.patch(TENANT, {"enabled_languages": ["en", "ta"]}, '"1"')
    assert (refused.status_code, refused.json()["code"], refused.json()["feature"]) == (
        403,
        "FEATURE_NOT_IN_PLAN",
        "F10.regional",
    )
    hindi = await hospitals.patch(
        TENANT, {"enabled_languages": ["en", "hi"], "default_language": "hi"}, '"1"'
    )
    assert hindi.status_code == 200, hindi.text
    await hospitals.entitle(hospitals.world.north, "F10.regional")
    # The running API keeps entitlements for up to 60 s (P2-S07); a new process reads them at once.
    async with api_client(hospitals.world.settings, hospitals.factory, mail=hospitals.world.mail) as client:
        client.headers["User-Agent"] = "pytest-browser"
        await hospitals.world.sign_in(client)
        tamil = await client.patch(
            TENANT, json={"enabled_languages": ["en", "hi", "ta"]}, headers={"If-Match": '"2"'}
        )
    assert tamil.status_code == 200, tamil.text
    not_enabled = await hospitals.patch(
        BRANCH.format(hospitals.ids["whitefield"]), {"default_language": "te"}, '"1"'
    )
    assert pointers(not_enabled) == {"/default_language": "not_enabled"}
