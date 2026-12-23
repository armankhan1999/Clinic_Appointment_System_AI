"""The doctor-side organisation services of one app: price list, rosters, holidays and profiles, built at
start-up."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated

from fastapi import Depends, Request

from clinic.assistant.contracts import AiTasks
from clinic.org.app.fee_master import FeeItems
from clinic.org.app.holidays import Holidays
from clinic.org.app.profiles import DoctorProfiles
from clinic.org.app.rosters import Rosters
from clinic.services.clinic_settings import ClinicSettingsService
from clinic.shared.api.pagination import Cursors
from clinic.shared.db.unit_of_work import SessionSource
from clinic.shared.ports import AuditWriter


@dataclass(frozen=True)
class DoctorServices:
    fees: FeeItems
    rosters: Rosters
    holidays: Holidays
    profiles: DoctorProfiles


def build_doctor_services(
    router: SessionSource,
    settings: ClinicSettingsService,
    audit: AuditWriter,
    cursor_secret: bytes,
    *,
    clock: Callable[[], datetime],
    tasks: AiTasks | None = None,
) -> DoctorServices:
    return DoctorServices(
        fees=FeeItems(router, audit, Cursors(cursor_secret, "fee-items")),
        rosters=Rosters(router, settings, audit, clock),
        holidays=Holidays(router, audit),
        profiles=DoctorProfiles(router, audit, clock, tasks=tasks),
    )


def doctor_services(request: Request) -> DoctorServices:
    services: DoctorServices = request.app.state.doctor_services
    return services


Doctors = Annotated[DoctorServices, Depends(doctor_services)]
