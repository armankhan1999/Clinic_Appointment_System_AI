"""Booking in the patient app: the doctor and time steps after "who is this for" (E06-S03-T04; backend LLD 7.4
GET /availability and POST /appointments).

The doctor comes from the published directory by the slug of their page, the person from the signed-in
holder's family by the picker's id (`FamilyLinks.bound`: a person this holder may not book for is 404 and
logged as `security.idor_attempt`, E06-S03-AC5), and the times from `Availability` for patients, so a branch
with patient channels paused offers nothing. `Booking.book` re-reads the calendar in its own transaction
behind the database's slot guard, so a time taken meanwhile answers SLOT_TAKEN with the next free ones
(E01-S08-AC4) and nothing is booked twice. The LLD's slot hold, a countdown while the patient confirms,
comes with the widget's booking (E03-S07-T01); without it the confirm step can lose the race, never
double-book.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Final
from uuid import UUID

from clinic.identity.app.staff_auth import Client
from clinic.org.app.directory import Directory
from clinic.patients.app.family import FamilyLinks, Member
from clinic.scheduling.app.availability import Availability, SlotOffer
from clinic.scheduling.app.booking import Booked, Booking, BookingRequest, OnceOnly
from clinic.services.clinic_settings import ClinicSettingsService

SCOPE: Final = "patient.appointments"


@dataclass(frozen=True, slots=True)
class DoctorTimes:
    doctor_name: str
    slots: Sequence[SlotOffer]


@dataclass(frozen=True, slots=True)
class PatientBooked:
    booked: Booked
    person: Member


class PatientBooking:
    def __init__(
        self,
        directory: Directory,
        availability: Availability,
        booking: Booking,
        family: FamilyLinks,
        settings: ClinicSettingsService,
    ) -> None:
        self._directory = directory
        self._availability = availability
        self._booking = booking
        self._family = family
        self._settings = settings

    async def times(self, slug: str) -> DoctorTimes:
        """A published doctor's bookable times in the booking window, in time order; no patient data."""
        doctor_id, name = await self._directory.published_doctor(slug)
        days = (await self._settings.get()).booking_window_days + 1
        offers = await self._availability.doctor_slots(doctor_id, days=days, audience="patient")
        return DoctorTimes(name, [item for item in offers if item.bookable])

    async def book(
        self,
        *,
        holder_id: UUID,
        person_id: UUID,
        slug: str,
        branch_id: UUID,
        start: datetime,
        client: Client,
        idempotency_key: str,
    ) -> PatientBooked:
        person = await self._family.bound(holder_id, person_id, client)
        doctor_id, _ = await self._directory.published_doctor(slug)
        booked = await self._booking.book(
            BookingRequest(
                patient_id=person.person_id,
                doctor_id=doctor_id,
                branch_id=branch_id,
                start=start,
                channel="web",
                booked_by_account_holder_id=holder_id,
                ip=client.ip,
                user_agent=client.user_agent,
            ),
            OnceOnly(SCOPE, idempotency_key, str(holder_id)),
        )
        return PatientBooked(booked, person)
