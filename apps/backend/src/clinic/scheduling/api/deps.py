"""The scheduling services of one app, built once at start-up (backend LLD 6.9)."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated

from fastapi import Depends, Request

from clinic.channels.app.outbound import Outbound
from clinic.org.contracts import Fees
from clinic.payments.contracts import PaymentHolds
from clinic.platform.app.entitlements import Entitlements
from clinic.scheduling.app.availability import Availability
from clinic.scheduling.app.booking import Booking
from clinic.scheduling.app.displays import Displays
from clinic.scheduling.app.holds import SlotHolds
from clinic.scheduling.app.queue import OpdQueue
from clinic.scheduling.app.queue_desk import DoctorDesk
from clinic.scheduling.app.queue_moves import QueueMoves, TransferNotices
from clinic.services.clinic_settings import ClinicSettingsService
from clinic.shared.db.unit_of_work import SessionSource
from clinic.shared.ports import AuditWriter


@dataclass(frozen=True)
class SchedulingServices:
    availability: Availability
    booking: Booking
    holds: SlotHolds
    queue: OpdQueue
    desk: DoctorDesk
    moves: QueueMoves
    displays: Displays


def build_scheduling(
    router: SessionSource,
    settings: ClinicSettingsService,
    fees: Fees,
    audit: AuditWriter,
    *,
    entitlements: Entitlements,
    clock: Callable[[], datetime],
    payments: PaymentHolds | None = None,
    outbound: Outbound | None = None,
) -> SchedulingServices:
    """`payments`: patients' bookings in a pay-to-confirm department wait for payment (E19-S02).
    `entitlements`: the OPD queue serves only hospitals whose plan has it (F13). `outbound`: tells the patient
    of a queue transfer (E13-S03-AC2); without it a transfer tells nobody."""
    availability = Availability(router, settings, clock=clock)
    holds = SlotHolds(router, settings, availability, audit)
    booking = Booking(router, settings, availability, fees, audit, payments, holds=holds)
    queue = OpdQueue(router, settings, audit, entitlements=entitlements, clock=clock)
    desk = DoctorDesk(router, settings, audit, entitlements=entitlements, clock=clock)
    moves = QueueMoves(
        router, settings, audit, entitlements=entitlements, clock=clock, notices=TransferNotices(outbound)
    )
    displays = Displays(router, audit, entitlements=entitlements, clock=clock)
    return SchedulingServices(availability, booking, holds, queue, desk, moves, displays)


def scheduling_services(request: Request) -> SchedulingServices:
    services: SchedulingServices = request.app.state.scheduling
    return services


Scheduling = Annotated[SchedulingServices, Depends(scheduling_services)]
