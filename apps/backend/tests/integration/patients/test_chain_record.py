"""One patient record across a chain's branches (E01-S07-AC1 to AC5; E01-S07-T04).

North Hospital's Koramangala clinic is a separate legal entity; Main and Whitefield share the default record
group. South Hospital is another tenant with the same phone number.
"""

import uuid
from dataclasses import replace
from datetime import UTC, date, datetime

import pytest
from pydantic import ValidationError
from sqlalchemy import true

from clinic.compliance.infra.audit_log import SqlAuditWriter
from clinic.identity.app.access import Access
from clinic.identity.app.staff_auth import Client, staff_context
from clinic.patients.api.staff import PersonQuery
from clinic.patients.app.chain_record import CROSS_BRANCH_VIEWED, PersonRecord, group_of_slot
from clinic.patients.app.registry import PersonDirectory, Registry
from clinic.services.availability import AvailabilityService
from clinic.services.booking import BookingService
from clinic.services.clinic_settings import ClinicSettingsService
from clinic.services.staff_ops import NewPatient, OperationRefusedError, StaffOpsService
from clinic.shared.crypto import Crypto
from clinic.shared.db.unit_of_work import UnitOfWork
from clinic.shared.errors import Forbidden, NotFound
from clinic.shared.origin import Origin
from clinic.shared.tenancy import current_tenant, tenant_scope

from ..factories import fictional_phone
from ..hospitals import Hospitals, hospitals
from ..patient_doubles import local_crypto
from ..test_staff_sign_in_api import world

__all__ = ["hospitals", "world"]

CLIENT = Client("203.0.113.7", "pytest")
VISITS = """
insert into appointments (patient_id, doctor_id, branch_id, start_time, end_time, source, status) values
 (:person, :doctor, :whitefield, timestamptz '2031-01-06 04:30+00', timestamptz '2031-01-06 04:45+00',
  'staff', 'booked'),
 (:person, :doctor, :koramangala, timestamptz '2031-01-07 04:30+00', timestamptz '2031-01-07 04:45+00',
  'staff', 'booked')
"""


async def register(hospitals: Hospitals, crypto: Crypto, tenant: uuid.UUID, e164: str) -> uuid.UUID:
    with tenant_scope(staff_context(tenant, uuid.uuid7())):
        keys = await crypto.keys(current_tenant())
        async with UnitOfWork(hospitals.factory, current_tenant()) as uow:
            holder = await Registry().register_verified_phone(uow.session, keys, e164)
    return holder.holder_id


async def share_records(hospitals: Hospitals, on: bool) -> None:
    await hospitals.run(
        hospitals.world.north,
        "update clinic_settings set settings_doc = settings_doc "
        "|| jsonb_build_object('share_patient_record_across_branches', cast(:on as boolean))",
        on=on,
    )


async def visits(hospitals: Hospitals, person: uuid.UUID) -> None:
    """A Phase 1 person of the default record group, seen at Whitefield and at Koramangala."""
    north, doctor, ids = hospitals.world.north, uuid.uuid7(), hospitals.ids
    await hospitals.run(
        north, "insert into doctors (id, name, specialty) values (:id, 'Dr. Iyer', 'Ortho')", id=doctor
    )
    await hospitals.run(
        north,
        "insert into patients (id, phone, full_name, consent_at, consent_source, registered_via) "
        "values (:id, '+919000000001', 'Asha Verma', now(), 'staff_verbal', 'staff')",
        id=person,
    )
    await hospitals.run(
        north,
        VISITS,
        person=person,
        doctor=doctor,
        whitefield=ids["whitefield"],
        koramangala=ids["koramangala"],
    )


async def test_search_keeps_to_the_tenant_and_the_branch_record_group(hospitals: Hospitals) -> None:
    """AC1, AC2, AC5 and T04: one holder per group, nothing of tenant B, a notice for another group."""
    north, south = hospitals.world.north, hospitals.world.south
    await hospitals.run(north, "update branches set legal_entity_code = 'kor_llp' where code = 'koramangala'")
    crypto, number = local_crypto(), fictional_phone()
    holder = await register(hospitals, crypto, north, number)
    assert await register(hospitals, crypto, north, number) == holder  # AC1: never a second holder
    await register(hospitals, crypto, south, number)
    directory = PersonDirectory(hospitals.factory, crypto, SqlAuditWriter(b"test-secret"))
    desk = await hospitals.principal("front_desk_executive")
    with tenant_scope(staff_context(north, desk.user_id)):
        everywhere = await directory.search_by_mobile(desk, number, CLIENT)
        whitefield = await directory.search_by_mobile(
            desk, number, CLIENT, branch_id=hospitals.ids["whitefield"]
        )
        koramangala = await directory.search_by_mobile(
            desk, number, CLIENT, branch_id=hospitals.ids["koramangala"]
        )
        with pytest.raises(NotFound):  # South's branch is not North's: 404, no hint
            await directory.search_by_mobile(desk, number, CLIENT, branch_id=hospitals.ids["chennai"])
    assert [f.account_holder_id for f in everywhere.families] == [holder]  # AC2: South's holder never
    assert [f.account_holder_id for f in whitefield.families] == [holder]
    assert not whitefield.records_not_shared
    assert (koramangala.families, koramangala.unlinked, koramangala.records_not_shared) == ((), (), True)

    await share_records(hospitals, True)
    with tenant_scope(staff_context(north, desk.user_id)):
        shared = await directory.search_by_mobile(
            desk, number, CLIENT, branch_id=hospitals.ids["koramangala"]
        )
    assert ([f.account_holder_id for f in shared.families], shared.records_not_shared) == ([holder], False)
    [audit] = [row for row in await hospitals.audit(north, "patients.searched") if row["records_not_shared"]]
    assert audit["account_holder_ids"] == []


async def test_other_branches_are_minimised_and_audited_and_chain_roles_see_all(hospitals: Hospitals) -> None:
    """AC3 and AC4; another tenant's person is 404."""
    north = hospitals.world.north
    person = uuid.uuid7()
    await visits(hospitals, person)
    ids = hospitals.ids
    record = PersonRecord(hospitals.factory, SqlAuditWriter(b"test-secret"))
    desk = await hospitals.principal("front_desk_executive", "koramangala")
    chain = await hospitals.principal("call_centre_agent")
    with tenant_scope(staff_context(north, desk.user_id)):
        scoped = await record.view(desk, person, CLIENT)
        full = await record.view(chain, person, CLIENT)
    by_branch = {each.branch_name: each for each in scoped.appointments}
    assert by_branch["Koramangala"].full
    assert by_branch["Koramangala"].doctor_name == "Dr. Iyer"
    minimised = by_branch["Whitefield"]
    assert not minimised.full
    assert (minimised.appointment_id, minimised.ref, minimised.start_time, minimised.doctor_name) == (
        None,
        None,
        None,
        None,
    )
    assert str(minimised.on) == "2031-01-06"
    assert all(each.full for each in full.appointments)
    assert len(full.appointments) == 2
    rows = await hospitals.run(
        north,
        "select branch_id, patient_id, actor_id from audit_log where action = :action",
        action=CROSS_BRANCH_VIEWED,
    )
    assert [(r.branch_id, r.patient_id) for r in rows] == [
        (ids["whitefield"], person)
    ]  # the chain role: none

    with tenant_scope(staff_context(hospitals.world.south, desk.user_id)), pytest.raises(NotFound):
        await record.view(chain, person, CLIENT)
    with tenant_scope(staff_context(north, desk.user_id)), pytest.raises(Forbidden):
        await record.view(replace(chain, access=Access()), person, CLIENT)


async def test_another_record_group_is_404_and_its_branches_are_left_out(hospitals: Hospitals) -> None:
    """AC5 and CTL-15: staff of a branch in another legal entity cannot open the person by id, and nobody sees
    the person's appointments at that entity's branches, until the hospital shares records."""
    north, ids = hospitals.world.north, hospitals.ids
    person = uuid.uuid7()
    await visits(hospitals, person)
    await hospitals.run(north, "update branches set legal_entity_code = 'kor_llp' where code = 'koramangala'")
    record = PersonRecord(hospitals.factory, SqlAuditWriter(b"test-secret"))
    desk = await hospitals.principal("front_desk_executive", "koramangala")
    chain = await hospitals.principal("call_centre_agent")
    with tenant_scope(staff_context(north, desk.user_id)):
        with pytest.raises(NotFound):
            await record.view(desk, person, CLIENT)
        everywhere = await record.view(chain, person, CLIENT)
    assert [each.branch_id for each in everywhere.appointments] == [ids["whitefield"]]

    await share_records(hospitals, True)
    with tenant_scope(staff_context(north, desk.user_id)):
        shared = await record.view(desk, person, CLIENT)
    assert {(each.branch_id, each.full) for each in shared.appointments} == {
        (ids["koramangala"], True),
        (ids["whitefield"], False),
    }


async def test_a_branch_admin_cannot_turn_record_sharing_on(hospitals: Hospitals) -> None:
    """T04: the record-group setting is the chain's privacy decision, not a branch admin's."""
    north = hospitals.world.north
    admin = await hospitals.principal("branch_admin")
    with tenant_scope(staff_context(north, admin.user_id)), pytest.raises(Forbidden):
        await hospitals.service().update_tenant(
            admin, 1, {"share_patient_record_across_branches": True}, Origin("203.0.113.9", "pytest")
        )


async def test_a_walk_in_takes_the_record_group_of_the_branch_of_the_slot(hospitals: Hospitals) -> None:
    """A person first registered by booking them belongs to the group of the roster's branch (E01-S07-AC1)."""
    north, doctor = hospitals.world.north, uuid.uuid7()
    await hospitals.run(north, "update branches set legal_entity_code = 'kor_llp' where code = 'koramangala'")
    await hospitals.run(
        north, "insert into doctors (id, name, specialty) values (:id, 'Dr. Rao', 'Ortho')", id=doctor
    )
    await hospitals.run(
        north,
        "insert into doctor_branches (doctor_id, branch_id) "
        "values (:doctor, :koramangala), (:doctor, :whitefield)",
        doctor=doctor,
        koramangala=hospitals.ids["koramangala"],
        whitefield=hospitals.ids["whitefield"],
    )
    await hospitals.run(
        north,
        "insert into doctor_schedules (doctor_id, weekday, start_time, end_time, branch_id) values "
        "(:doctor, 0, '09:00', '13:00', :koramangala), (:doctor, 1, '09:00', '13:00', :whitefield)",
        doctor=doctor,
        koramangala=hospitals.ids["koramangala"],
        whitefield=hospitals.ids["whitefield"],
    )
    monday, tuesday = datetime(2031, 1, 6, 4, 30, tzinfo=UTC), datetime(2031, 1, 7, 4, 30, tzinfo=UTC)
    with tenant_scope(staff_context(north, uuid.uuid7())):
        async with UnitOfWork(hospitals.factory, current_tenant()) as uow:
            assert await group_of_slot(uow.session, doctor, monday, true()) == "kor_llp"
            assert await group_of_slot(uow.session, doctor, tuesday, true()) == "default"
            with pytest.raises(LookupError):
                await group_of_slot(uow.session, doctor, monday.replace(hour=12), true())


async def test_a_walk_in_is_never_registered_for_a_slot_outside_reach_or_a_refused_booking(
    hospitals: Hospitals,
) -> None:
    """Security review of E01-S07: a Whitefield desk cannot reach Koramangala's roster through a walk-in,
    and a person registered for a booking that is then refused is not kept."""
    north, doctor, ids = hospitals.world.north, uuid.uuid7(), hospitals.ids
    await hospitals.run(
        north, "insert into doctors (id, name, specialty) values (:id, 'Dr. Rao', 'Ortho')", id=doctor
    )
    await hospitals.run(
        north,
        "insert into doctor_branches (doctor_id, branch_id) values (:doctor, :kor), (:doctor, :white)",
        doctor=doctor,
        kor=ids["koramangala"],
        white=ids["whitefield"],
    )
    await hospitals.run(
        north,
        "insert into doctor_schedules (doctor_id, weekday, start_time, end_time, branch_id) values "
        "(:doctor, 0, '09:00', '13:00', :kor), (:doctor, 1, '09:00', '13:00', :white)",
        doctor=doctor,
        kor=ids["koramangala"],
        white=ids["whitefield"],
    )
    await hospitals.run(north, "insert into tenant_counters (counter, prefix) values ('appointment', 'NTH')")
    monday, tuesday = datetime(2031, 1, 6, 4, 30, tzinfo=UTC), datetime(2031, 1, 7, 4, 30, tzinfo=UTC)
    settings = ClinicSettingsService(hospitals.factory)

    def desk_ops(now: datetime) -> StaffOpsService:
        booking = BookingService(hospitals.factory, settings, clock=lambda: now)
        availability = AvailabilityService(hospitals.factory, settings, clock=lambda: now)
        return StaffOpsService(hospitals.factory, settings, booking, availability, clock=lambda: now)

    desk = await hospitals.principal("front_desk_executive", "whitefield")
    walk_in = NewPatient("Ravi Kumar", "+919812345601", verbal_consent=True)
    with tenant_scope(staff_context(north, desk.user_id)):
        with pytest.raises(OperationRefusedError) as unreached:  # Koramangala's Monday session
            await desk_ops(datetime(2031, 1, 5, tzinfo=UTC)).book(
                desk, doctor_id=doctor, start=monday, patient_id=None, new_patient=walk_in
            )
        with pytest.raises(OperationRefusedError) as too_far:  # Whitefield's, beyond the booking window
            await desk_ops(datetime(2030, 1, 5, tzinfo=UTC)).book(
                desk, doctor_id=doctor, start=tuesday, patient_id=None, new_patient=walk_in
            )
        assert await hospitals.run(north, "select id from patients where full_name = 'Ravi Kumar'") == []
        booked = await desk_ops(datetime(2031, 1, 5, tzinfo=UTC)).book(
            desk, doctor_id=doctor, start=tuesday, patient_id=None, new_patient=walk_in
        )
    assert unreached.value.code == too_far.value.code == "SLOT_UNAVAILABLE"
    [kept] = await hospitals.run(
        north, "select id, record_group from patients where full_name = 'Ravi Kumar'"
    )
    assert (booked.patient.id, kept.record_group) == (kept.id, "default")
    refused = await hospitals.run(
        north,
        "select patient_id, result from audit_log where action = 'appointment.book' and result <> 'OK'",
    )
    assert [(row.patient_id, row.result) for row in refused] == [(None, "SLOT_UNAVAILABLE")]


async def test_pages_end_at_whole_days_and_the_cursor_is_a_day(hospitals: Hospitals) -> None:
    """A minimised appointment's time cannot be found by paging: the cursor is a hospital day only."""
    north, ids, person = hospitals.world.north, hospitals.ids, uuid.uuid7()
    await visits(hospitals, person)  # one at Whitefield on 6 Jan and one at Koramangala on 7 Jan
    await hospitals.run(
        north,
        "insert into appointments (patient_id, doctor_id, branch_id, start_time, end_time, source, status) "
        "select :person, doctor_id, branch_id, start_time - n * interval '1 day', "
        "end_time - n * interval '1 day', 'staff', 'completed' "
        "from appointments, generate_series(1, 60) as n "
        "where patient_id = :person and branch_id = :whitefield",
        person=person,
        whitefield=ids["whitefield"],
    )
    record = PersonRecord(hospitals.factory, SqlAuditWriter(b"test-secret"))
    desk = await hospitals.principal("front_desk_executive", "koramangala")
    with tenant_scope(staff_context(north, desk.user_id)):
        first = await record.view(desk, person, CLIENT)
        assert first.next_before is not None
        assert isinstance(first.next_before, date)
        assert not isinstance(first.next_before, datetime)
        second = await record.view(desk, person, CLIENT, before=first.next_before)
    assert first.next_before in {each.on for each in first.appointments}
    assert all(each.on < first.next_before for each in second.appointments)
    assert len(first.appointments) + len(second.appointments) == 62
    with pytest.raises(ValidationError):
        PersonQuery.model_validate({"before": "2031-01-06T04:30:00+00:00"})
