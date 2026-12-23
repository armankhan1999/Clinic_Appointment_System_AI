"""The DPO's children consent report (E06-S07-AC4, backend LLD 7 `GET /compliance/consents/report`): counts
of current consents per purpose and branch for persons under 18, computed in SQL. It carries no name, phone
or id. A person's branch is the branch of their latest appointment; a person with none counts under no
branch."""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import distinct_on

from clinic.compliance.infra.models import ConsentRecord
from clinic.db.models import Appointment, ClinicSettings, Patient
from clinic.identity.app.access import HOSPITAL, StaffPrincipal
from clinic.identity.domain.permissions import Permission
from clinic.org.infra.models import Branch
from clinic.patients.app.chain_record import DEFAULT_TIMEZONE
from clinic.shared.db.unit_of_work import SessionSource, UnitOfWork
from clinic.shared.tenancy import current_tenant


@dataclass(frozen=True, slots=True)
class ConsentCount:
    purpose: str
    branch_id: UUID | None
    branch_name: str | None
    given: int
    withdrawn: int


class ChildrenConsents:
    def __init__(self, sessions: SessionSource) -> None:
        self._sessions = sessions

    async def report(self, principal: StaffPrincipal, now: datetime) -> list[ConsentCount]:
        # The DPO alone (LLD: caller DPO). privacy.manage is held only by the DPO role (platform p006).
        principal.access.authorize(Permission.PRIVACY_MANAGE, HOSPITAL)
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            session = uow.session
            zone = ZoneInfo(await session.scalar(select(ClinicSettings.timezone)) or DEFAULT_TIMEZONE)
            today = now.astimezone(zone).date()
            current = (
                select(ConsentRecord.patient_id, ConsentRecord.purpose, ConsentRecord.action)
                .ext(distinct_on(ConsentRecord.patient_id, ConsentRecord.purpose))
                .join(Patient, Patient.id == ConsentRecord.patient_id)
                .where(
                    Patient.deleted_at.is_(None),
                    Patient.date_of_birth + text("interval '18 years'") > today,
                )
                .order_by(
                    ConsentRecord.patient_id,
                    ConsentRecord.purpose,
                    ConsentRecord.recorded_at.desc(),
                    ConsentRecord.id.desc(),
                )
                .subquery()
            )
            latest = (
                select(Appointment.patient_id, Appointment.branch_id)
                .ext(distinct_on(Appointment.patient_id))
                .order_by(Appointment.patient_id, Appointment.start_time.desc())
                .subquery()
            )
            given = func.count().filter(current.c.action == "given")
            rows = await session.execute(
                select(
                    current.c.purpose,
                    latest.c.branch_id,
                    Branch.name,
                    given.label("given"),
                    func.count().filter(current.c.action == "withdrawn").label("withdrawn"),
                )
                .select_from(current)
                .outerjoin(latest, latest.c.patient_id == current.c.patient_id)
                .outerjoin(Branch, Branch.id == latest.c.branch_id)
                .group_by(current.c.purpose, latest.c.branch_id, Branch.name)
                .order_by(current.c.purpose, Branch.name.asc().nulls_last())
            )
            return [ConsentCount(r.purpose, r.branch_id, r.name, r.given, r.withdrawn) for r in rows]
