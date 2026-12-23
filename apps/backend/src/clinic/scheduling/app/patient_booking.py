"""Booking in the patient app: the doctor and time steps after "who is this for" (E06-S03-T04; backend LLD 7.4
GET /availability and POST /appointments).

The doctor comes from the published directory by the slug of their page, the person from the signed-in
holder's family by the picker's id (`FamilyLinks.bound`: a person this holder may not book for is 404 and
logged as `security.idor_attempt`, E06-S03-AC5; `Booking.book` checks the link again, share-locked, in its own
transaction, so a removal in between stops the booking), and the times from `Availability` for patients, so a
branch with patient channels paused offers nothing. Choosing a time places a booking hold for the signed-in
holder (`SlotHolds`, 5 minutes, a countdown in server time), so the Confirm step cannot lose the slot to
someone else; a time taken meanwhile answers SLOT_TAKEN with the next free ones (E01-S08-AC4). `Booking.book`
converts the holder's hold and re-reads the calendar in its own transaction behind the database's slot guard,
so nothing is booked twice and a lapsed hold answers HOLD_EXPIRED.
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
from clinic.scheduling.app.holds import Held, HoldClaim, Holder, HoldRequest, SlotHolds
from clinic.services.clinic_settings import ClinicSettingsService

SCOPE: Final = "patient.appointments"
HOLD_SCOPE: Final = "patient.slot_holds"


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
        holds: SlotHolds,
    ) -> None:
        self._directory = directory
        self._availability = availability
        self._booking = booking
        self._family = family
        self._settings = settings
        self._holds = holds

    async def times(self, slug: str) -> DoctorTimes:
        """A published doctor's bookable times in the booking window, in time order; no patient data."""
        doctor_id, name = await self._directory.published_doctor(slug)
        days = (await self._settings.get()).booking_window_days + 1
        offers = await self._availability.doctor_slots(doctor_id, days=days, audience="patient")
        return DoctorTimes(name, [item for item in offers if item.bookable])

    async def hold(
        self,
        *,
        holder_id: UUID,
        slug: str,
        branch_id: UUID,
        start: datetime,
        client: Client,
        idempotency_key: str,
    ) -> Held:
        """Keep the chosen time for this holder while the person confirms."""
        doctor_id, _ = await self._directory.published_doctor(slug)
        return await self._holds.hold(
            HoldRequest(doctor_id=doctor_id, branch_id=branch_id, start=start, holder=Holder(holder_id)),
            scope=HOLD_SCOPE,
            key=idempotency_key,
            client=client,
        )

    async def release(self, *, holder_id: UUID, hold_id: UUID, client: Client) -> None:
        await self._holds.release(hold_id, Holder(holder_id), client)

    async def book(
        self,
        *,
        holder_id: UUID,
        person_id: UUID,
        slug: str,
        branch_id: UUID,
        start: datetime,
        hold_id: UUID,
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
                hold=HoldClaim(hold_id, Holder(holder_id)),
                family=self._family,
                ip=client.ip,
                user_agent=client.user_agent,
            ),
            OnceOnly(SCOPE, idempotency_key, str(holder_id)),
        )
        return PatientBooked(booked, person)
