"""Taking an account holder out of use (data LLD 3.5: status active, blocked or erased).

Each change ends the holder's patient sessions and open codes in the same unit of work, so nothing signed in
outlives it. Erasure (E02, the privacy build) must call `PatientAccess.end_holder_access` the same way.
"""

from uuid import UUID

from sqlalchemy import select, update

from clinic.identity.app.patient_ports import PatientAccess
from clinic.patients.infra.models import AccountHolder
from clinic.shared.db.unit_of_work import SessionSource, UnitOfWork
from clinic.shared.errors import NotFound
from clinic.shared.ports import AuditEntry, AuditWriter
from clinic.shared.tenancy import current_tenant


def _actor_id() -> UUID | None:
    """`updated_by` names a staff member; another actor leaves it empty (data LLD 1.7)."""
    actor = current_tenant().actor
    if actor.kind != "staff":
        return None
    try:
        return UUID(actor.audit_id)
    except ValueError:
        return None


class HolderLifecycle:
    def __init__(self, sessions: SessionSource, access: PatientAccess, audit: AuditWriter) -> None:
        self._sessions = sessions
        self._access = access
        self._audit = audit

    async def block(self, holder_id: UUID) -> None:
        """The number can no longer sign in or book here; its links and records stay."""
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            status = await uow.session.scalar(
                select(AccountHolder.status).where(AccountHolder.id == holder_id).with_for_update()
            )
            if status is None:
                raise NotFound()
            if status != "active":
                return
            await uow.session.execute(
                update(AccountHolder)
                .where(AccountHolder.id == holder_id)
                .values(status="blocked", version=AccountHolder.version + 1, updated_by=_actor_id())
            )
            ended = await self._access.end_holder_access(uow.session, holder_id)
            self._audit.write(
                uow.session,
                AuditEntry(
                    action="patients.holder_blocked",
                    entity_type="account_holder",
                    entity_id=str(holder_id),
                    before={"status": status},
                    after={"status": "blocked"},
                    args={"sessions_ended": ended},
                ),
            )
