"""The daily job `profiles.claims_recheck` (E09-S06-AC4): published profiles are checked again against the
banned-claim list in force, so a phrase added in a new list version takes a profile already published off
the patient pages. Such a profile goes back to `unpublished` and needs an edit and a fresh publish, which
runs the check again (E09-S06-AC1); bookings already made stay as they are."""

from datetime import datetime
from typing import Final

import structlog
from sqlalchemy import select

from clinic.db.models import Doctor
from clinic.org.domain.banned_phrases import VERSION
from clinic.org.domain.claims_check import find_claims
from clinic.services.audit import AuditService
from clinic.shared.db.unit_of_work import UnitOfWork

JOB_NAME: Final = "profiles.claims_recheck"

log = structlog.get_logger(__name__)


async def recheck_published(uow: UnitOfWork, now: datetime) -> int:
    session = uow.session
    doctors = (
        await session.scalars(
            select(Doctor).where(Doctor.profile_status == "published").order_by(Doctor.id).with_for_update()
        )
    ).all()
    taken_down = 0
    for doctor in doctors:
        claims = find_claims(
            {"specialty": doctor.specialty, "qualifications": doctor.qualifications, "bio": doctor.bio}
        )
        if not claims:
            continue
        doctor.profile_status = "unpublished"
        doctor.version += 1
        taken_down += 1
        AuditService.record(
            session,
            actor_type="system",
            actor_id=JOB_NAME,
            action="doctor.profile_published",
            args={
                "doctor_id": str(doctor.id),
                "change": "unpublished_banned_claim",
                "status": doctor.profile_status,
                "fields": sorted({claim.field for claim in claims}),
                "rules": sorted({claim.rule for claim in claims}),
                "list_version": VERSION,
            },
            result="OK",
            patient_id=None,
            latency_ms=None,
        )
    if taken_down:
        log.warning("profiles_unpublished_banned_claim", job=JOB_NAME, count=taken_down, list_version=VERSION)
    return taken_down
