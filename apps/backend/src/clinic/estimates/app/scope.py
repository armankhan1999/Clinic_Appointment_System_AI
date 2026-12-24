"""Which patients an estimates or insurance write may name (E01-S07 record groups; security checklist item 5).

A patient is named only at a branch whose record group holds them, and only while the record is live (not
deleted, not merged into another). Every failing case answers with the same `/patient_id` not_found problem,
so the answer never says whether an id exists elsewhere. Every path of this context that takes a patient id
calls `require_patient` with the branch the caller was authorized for.
"""

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.db.models import Patient
from clinic.patients.app.chain_record import record_group_for
from clinic.shared.errors import FieldProblem

PATIENT_NOT_FOUND = FieldProblem("/patient_id", "not_found", "No such patient at this branch.")


async def patient_problem(
    session: AsyncSession, patient_id: uuid.UUID, branch_id: uuid.UUID
) -> FieldProblem | None:
    """None when the patient is live and in the branch's record group; otherwise the one not_found problem."""
    group = await record_group_for(session, branch_id)
    if group is None:
        return PATIENT_NOT_FOUND
    found = await session.scalar(
        select(Patient.id).where(
            Patient.id == patient_id,
            Patient.deleted_at.is_(None),
            Patient.merged_into_id.is_(None),
            Patient.record_group == group,
        )
    )
    return None if found is not None else PATIENT_NOT_FOUND
