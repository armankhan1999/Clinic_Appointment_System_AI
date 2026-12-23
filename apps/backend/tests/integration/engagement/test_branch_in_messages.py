"""E01-S09-AC3 (E01-S09-T03): the booking confirmation and the 2-hour reminder name the branch, its address
and its map link, taken from the appointment's branch."""

import uuid
from datetime import UTC, datetime, timedelta

from clinic.domain.messages import Reply
from clinic.domain.results import ResultCode
from clinic.identity.app.staff_auth import staff_context
from clinic.services.booking import BookingService
from clinic.services.clinic_settings import ClinicSettingsService
from clinic.services.reminders import ReminderService
from clinic.shared.tenancy import tenant_scope

from ..hospitals import Hospitals, hospitals
from ..test_staff_sign_in_api import world

__all__ = ["hospitals", "world"]

TUESDAY = datetime(2031, 1, 7, 4, 30, tzinfo=UTC)  # 10:00 at Whitefield
MAP = "https://maps.example.in/whitefield"


class Outbox:
    def __init__(self) -> None:
        self.sent: list[Reply] = []

    async def send(self, chat_id: int, reply: Reply) -> None:
        self.sent.append(reply)


async def test_ac3_the_confirmation_and_the_two_hour_reminder_carry_the_branch(hospitals: Hospitals) -> None:
    north, doctor, patient, ids = hospitals.world.north, uuid.uuid7(), uuid.uuid7(), hospitals.ids
    await hospitals.run(north, "update branches set map_url = :map where code = 'whitefield'", map=MAP)
    await hospitals.run(
        north, "insert into doctors (id, name, specialty) values (:id, 'Dr. Rao', 'Ortho')", id=doctor
    )
    await hospitals.run(
        north,
        "insert into doctor_branches (doctor_id, branch_id) values (:doctor, :white)",
        doctor=doctor,
        white=ids["whitefield"],
    )
    await hospitals.run(
        north,
        "insert into doctor_schedules (doctor_id, weekday, start_time, end_time, branch_id) "
        "values (:doctor, 1, '09:00', '13:00', :white)",
        doctor=doctor,
        white=ids["whitefield"],
    )
    await hospitals.run(
        north,
        "insert into patients (id, phone, full_name, consent_at, consent_source, registered_via, "
        "telegram_user_id) values (:id, '+919812345621', 'Asha Verma', now(), 'telegram', 'bot', 424242)",
        id=patient,
    )
    await hospitals.run(north, "insert into tenant_counters (counter, prefix) values ('appointment', 'NTH')")
    settings = ClinicSettingsService(hospitals.factory)
    booked_at = TUESDAY - timedelta(days=2)
    outbox = Outbox()
    with tenant_scope(staff_context(north, uuid.uuid7())):
        booking = BookingService(hospitals.factory, settings, clock=lambda: booked_at)
        outcome = await booking.book(patient_id=patient, doctor_id=doctor, slot_start=TUESDAY, source="bot")
        reminders = ReminderService(
            hospitals.factory, settings, outbox, clock=lambda: TUESDAY - timedelta(hours=1), retry_delays=()
        )
        report = await reminders.run_once()
        view = await settings.get()
    assert outcome.code is ResultCode.OK
    assert outcome.branch is not None
    assert outcome.branch.text() == f"At: Whitefield, 2 Lake Road\nMap: {MAP}"
    assert report.sent == 1
    [reminder] = outbox.sent
    assert reminder.text.endswith(f"\nAt: Whitefield, 2 Lake Road\nMap: {MAP}")
    assert "1 Hill Road" not in reminder.text  # never the hospital's own address for a branch's visit
    assert view.address == "1 Hill Road"
