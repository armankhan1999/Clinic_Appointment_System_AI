"""The daily job `consent.age_of_majority` (E06-S07-AC3, backend LLD 8.5): a person a guardian consented for
as a child, who has turned 18 in the tenant's zone and has not consented for themselves since, gets
`consent_review_due_at`, so their next interaction asks them for their own consent. The flag is set once:
a person who has consented since their 18th birthday is not flagged again."""

from datetime import datetime
from typing import Any, Final, cast
from zoneinfo import ZoneInfo

import structlog
from sqlalchemy import CursorResult, and_, exists, func, literal, select, text, update

from clinic.compliance.infra.models import ConsentRecord
from clinic.db.models import ClinicSettings, Patient
from clinic.patients.app.chain_record import DEFAULT_TIMEZONE
from clinic.shared.db.unit_of_work import UnitOfWork

JOB_NAME: Final = "consent.age_of_majority"

log = structlog.get_logger(__name__)


async def flag_new_adults(uow: UnitOfWork, now: datetime) -> int:
    session = uow.session
    zone = ZoneInfo(await session.scalar(select(ClinicSettings.timezone)) or DEFAULT_TIMEZONE)
    today = now.astimezone(zone).date()
    adult_on = Patient.date_of_birth + text("interval '18 years'")
    as_child = exists().where(
        ConsentRecord.patient_id == Patient.id,
        ConsentRecord.on_behalf_of_minor.is_(True),
    )
    own_since = exists().where(
        ConsentRecord.patient_id == Patient.id,
        ConsentRecord.action == "given",
        ConsentRecord.on_behalf_of_minor.is_(False),
        ConsentRecord.recorded_at >= func.timezone(literal(zone.key), adult_on),
    )
    flagged = await session.execute(
        update(Patient)
        .where(
            Patient.deleted_at.is_(None),
            Patient.consent_review_due_at.is_(None),
            Patient.date_of_birth.is_not(None),
            and_(adult_on <= today, as_child, ~own_since),
        )
        .values(consent_review_due_at=now, version=Patient.version + 1)
        .execution_options(synchronize_session=False)
    )
    count = cast(CursorResult[Any], flagged).rowcount
    if count:
        log.info("new_adults_flagged", job=JOB_NAME, count=count)
    return count
