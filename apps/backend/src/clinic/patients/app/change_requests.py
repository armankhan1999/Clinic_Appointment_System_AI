"""The front desk's review of patient-requested changes (E06-S08-AC3; backend LLD 7.3 GET
/patient-change-requests, POST .../approve and .../reject; data LLD 3.5 patient_change_requests).

A caregiver's date of birth reaches the person only here: a Registration desk or Front-desk executive approves
it against the request version they read, in one unit of work that writes the date, bumps the person's
version and keeps the old value as the audit row's before hash, and emits `person.updated` for duplicate
matching to score the person again (E07-S05). A rejection changes nothing on the person. Both decisions write
`family.member_updated`; the caregiver's family page stops showing the change as waiting. The queue shows
only persons in the reviewer's reach.
"""

from dataclasses import dataclass
from datetime import date, datetime
from typing import Final, Literal
from uuid import UUID

import structlog
from sqlalchemy import func, select, update

from clinic.db.models import Patient
from clinic.identity.app.access import StaffPrincipal
from clinic.identity.app.staff_auth import Client
from clinic.identity.domain.permissions import Permission
from clinic.patients.app.chain_record import reached_groups, reaches_group
from clinic.patients.app.family_edits import NEW_VALUE, OLD_VALUE, UPDATED
from clinic.patients.infra.models import AccountHolder, PatientChangeRequest
from clinic.shared.api.pagination import CursorPage, Cursors
from clinic.shared.crypto import Crypto, TenantKeys
from clinic.shared.db.unit_of_work import SessionSource, UnitOfWork
from clinic.shared.errors import Conflict, NotFound, PreconditionFailed
from clinic.shared.events import PERSON_UPDATED
from clinic.shared.outbox import DomainEvent
from clinic.shared.ports import AuditEntry, AuditWriter
from clinic.shared.tenancy import current_tenant

log = structlog.get_logger(__name__)

type Decision = Literal["approved", "rejected"]

DECIDED: Final = "This change was already decided."
CHANGED_MEANWHILE: Final = "This change request was changed meanwhile. Please reload and try again."


@dataclass(frozen=True, slots=True)
class ChangeItem:
    request_id: UUID
    person_id: UUID
    person_name: str
    field: str
    old_value: date | None
    requested_value: date
    holder_last4: str | None
    requested_at: datetime
    status: str
    version: int


class ChangeRequests:
    def __init__(self, sessions: SessionSource, audit: AuditWriter, crypto: Crypto, cursors: Cursors) -> None:
        self._sessions = sessions
        self._audit = audit
        self._crypto = crypto
        self._cursors = cursors

    async def pending(
        self, principal: StaffPrincipal, *, limit: int, cursor: str | None
    ) -> CursorPage[ChangeItem]:
        """Oldest first, by id (a UUIDv7, so in the order the requests came)."""
        reach = principal.access.authorize(Permission.PATIENTS_IDENTITY_DECIDE)
        keys = await self._crypto.keys(current_tenant())
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            session = uow.session
            query = (
                select(PatientChangeRequest, Patient.full_name, AccountHolder.phone_last4)
                .join(Patient, Patient.id == PatientChangeRequest.patient_id)
                .join(AccountHolder, AccountHolder.id == PatientChangeRequest.requested_by)
                .where(PatientChangeRequest.status == "pending", Patient.deleted_at.is_(None))
                .order_by(PatientChangeRequest.id)
                .limit(limit + 1)
            )
            groups = await reached_groups(session, reach)
            if groups is not None:
                query = query.where(Patient.record_group.in_(groups))
            if cursor is not None:
                query = query.where(PatientChangeRequest.id > self._cursors.decode(cursor))
            rows = (await session.execute(query)).all()
        items = [_item(keys, row[0], row[1], row[2]) for row in rows]
        return self._cursors.page(items, limit, [item.request_id for item in items])

    async def decide(
        self,
        principal: StaffPrincipal,
        request_id: UUID,
        decision: Decision,
        expected_version: int,
        client: Client,
        *,
        reason: str | None = None,
    ) -> ChangeItem:
        reach = principal.access.authorize(Permission.PATIENTS_IDENTITY_DECIDE)
        keys = await self._crypto.keys(current_tenant())
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            session = uow.session
            request = await session.scalar(
                select(PatientChangeRequest).where(PatientChangeRequest.id == request_id).with_for_update()
            )
            if request is None:
                raise NotFound()
            person = await session.scalar(
                select(Patient)
                .where(Patient.id == request.patient_id, Patient.deleted_at.is_(None))
                .with_for_update()
            )
            if person is None or not await reaches_group(
                session, reach, person.record_group, Permission.PATIENTS_IDENTITY_DECIDE
            ):
                raise NotFound()
            if request.version != expected_version:
                raise PreconditionFailed(CHANGED_MEANWHILE)
            if request.status != "pending":
                raise Conflict(DECIDED, reason="already_decided")
            requested = date.fromisoformat(keys.open_text(NEW_VALUE, request.id, request.new_value_ct))
            before = {
                "date_of_birth": None if person.date_of_birth is None else person.date_of_birth.isoformat()
            }
            if decision == "approved":
                await session.execute(
                    update(Patient)
                    .where(Patient.id == person.id)
                    .values(
                        date_of_birth=requested, version=Patient.version + 1, updated_by=principal.user_id
                    )
                )
            decided = await session.scalar(select(func.now()))  # first: no autoflush of half a decision
            request.status = decision
            request.reviewed_by = principal.user_id
            request.reviewed_at = decided
            request.reason = reason
            request.updated_by = principal.user_id
            request.version = PatientChangeRequest.version + 1
            await session.flush()
            await session.refresh(request)
            after = {"date_of_birth": requested.isoformat()} if decision == "approved" else before
            self._audit.write(
                session,
                AuditEntry(
                    action=UPDATED,
                    entity_type="patient",
                    entity_id=str(person.id),
                    patient_id=person.id,
                    before=before,
                    after=after,
                    args={
                        "change_request_id": str(request.id),
                        "field": request.field,
                        "decision": decision,
                        "account_holder_id": str(request.requested_by),
                        "source": "change_request",
                    },
                    ip=client.ip,
                    user_agent=client.user_agent,
                ),
            )
            if decision == "approved":
                uow.outbox.add(
                    DomainEvent.of(
                        PERSON_UPDATED, person.id, {"person_id": person.id, "source": "change_request"}
                    )
                )
            log.info(UPDATED, source="change_request", decision=decision)
            holder_last4 = await session.scalar(
                select(AccountHolder.phone_last4).where(AccountHolder.id == request.requested_by)
            )
            return _item(keys, request, person.full_name, holder_last4)


def _item(keys: TenantKeys, request: PatientChangeRequest, name: str | None, last4: str | None) -> ChangeItem:
    old = (
        None if request.old_value_ct is None else keys.open_text(OLD_VALUE, request.id, request.old_value_ct)
    )
    return ChangeItem(
        request.id,
        request.patient_id,
        name or "",
        request.field,
        None if old is None else date.fromisoformat(old),
        date.fromisoformat(keys.open_text(NEW_VALUE, request.id, request.new_value_ct)),
        last4,
        request.created_at,
        request.status,
        request.version,
    )
