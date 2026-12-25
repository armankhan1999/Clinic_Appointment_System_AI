"""Legal holds: the DPO places one on a patient, an insurance case or a complaint, and releases it with a
reason (E02-S05-T02, E02-S05-AC3; backend LLD 7.3 `/legal-holds`; data LLD 3.15, 5.2).

Retention (revision 0055) and erasure skip what an active hold covers. Placing a hold takes the tenant's hold
lock exclusively: a retention batch holds it shared while it runs, so a hold either is seen by a batch or
waits for that batch to commit, and is never missed by one in flight. Releasing needs no lock: a batch that
still sees the hold only keeps records one night longer.

The target must be the hospital's own (404 otherwise). Both changes need a fresh sign-in and are audited with
ids only; the reasons are personal text and reach the audit row only as hashes of the before and after images.
"""

from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Final, Literal
from uuid import UUID, uuid7

import structlog
from sqlalchemy import Select, func, select

from clinic.compliance.infra.models import LegalHold
from clinic.db.models import Patient
from clinic.engagement.infra.models import Complaint
from clinic.estimates.infra.models import InsuranceCase
from clinic.identity.app.access import HOSPITAL, StaffPrincipal
from clinic.identity.domain.permissions import Permission
from clinic.payments.app.common import require_fresh_sign_in
from clinic.shared.api.idempotency import claim, complete
from clinic.shared.db.unit_of_work import SessionSource, UnitOfWork
from clinic.shared.errors import Conflict, NotFound, PreconditionFailed
from clinic.shared.origin import Origin
from clinic.shared.ports import AuditEntry, AuditWriter
from clinic.shared.tenancy import current_tenant

log = structlog.get_logger(__name__)

type HoldScope = Literal["patient", "insurance_case", "complaint"]
type HoldFilter = Literal["active", "released", "all"]

HOLDS_SHOWN: Final = 200
SCOPE: Final = "legal_holds"


@dataclass(frozen=True, slots=True)
class HoldView:
    id: UUID
    scope: str
    target_id: UUID
    reason: str
    status: str
    placed_by: UUID
    placed_at: datetime
    released_by: UUID | None
    released_at: datetime | None
    release_reason: str | None
    version: int
    replayed: bool = False  # the hold an earlier request with the same Idempotency-Key placed


def hold_lock_key(tenant_id: UUID) -> str:
    """The key revision 0055's retention_batch takes shared; spelled the same in both places."""
    return f"legal_holds:{tenant_id}"


class LegalHolds:
    def __init__(self, sessions: SessionSource, audit: AuditWriter, *, step_up_max_age: timedelta) -> None:
        self._sessions = sessions
        self._audit = audit
        self._step_up_max_age = step_up_max_age

    async def list(self, principal: StaffPrincipal, status: HoldFilter) -> tuple[HoldView, ...]:
        principal.access.authorize(Permission.RETENTION_MANAGE, HOSPITAL)
        query = (
            select(LegalHold).order_by(LegalHold.created_at.desc(), LegalHold.id.desc()).limit(HOLDS_SHOWN)
        )
        if status != "all":
            query = query.where(LegalHold.status == status)
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            return tuple(_view(row) for row in await uow.session.scalars(query))

    async def place(
        self,
        principal: StaffPrincipal,
        scope: HoldScope,
        target_id: UUID,
        reason: str,
        origin: Origin,
        *,
        idempotency_key: str,
    ) -> HoldView:
        principal.access.authorize(Permission.RETENTION_MANAGE, HOSPITAL)
        actor = f"staff:{principal.user_id}"
        body = {"scope": scope, "target_id": target_id, "reason": reason}
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            await require_fresh_sign_in(
                uow, principal, self._step_up_max_age, "Please sign in again to place a legal hold."
            )
            replay = await claim(
                uow.session, scope=f"{actor}:{SCOPE}", key=idempotency_key, actor=actor, body=body
            )
            if replay is not None and replay.resource_id is not None:
                earlier = await uow.session.get(LegalHold, replay.resource_id)
                if earlier is None:
                    raise NotFound()
                return replace(_view(earlier), replayed=True)
            if await uow.session.scalar(_target(scope, target_id)) is None:
                raise NotFound("No such record in this hospital.")
            key = hold_lock_key(uow.context.tenant_id)
            await uow.session.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(key, 0))))
            hold = LegalHold(
                id=uuid7(),
                scope=scope,
                patient_id=target_id if scope == "patient" else None,
                insurance_case_id=target_id if scope == "insurance_case" else None,
                complaint_id=target_id if scope == "complaint" else None,
                reason=reason,
                placed_by=principal.user_id,
            )
            uow.session.add(hold)
            await uow.session.flush()
            await uow.session.refresh(hold)
            await complete(
                uow.session,
                scope=f"{actor}:{SCOPE}",
                key=idempotency_key,
                status=201,
                resource_type="legal_hold",
                resource_id=hold.id,
            )
            self._audit.write(
                uow.session,
                AuditEntry(
                    action="legal_hold.placed",
                    entity_type="legal_holds",
                    entity_id=str(hold.id),
                    patient_id=hold.patient_id,
                    after={"scope": scope, "target": str(target_id), "reason": reason},
                    args={"scope": scope},
                    ip=origin.ip,
                    user_agent=origin.user_agent,
                ),
            )
            view = _view(hold)
        log.info("legal_hold_placed", hold_id=str(view.id), scope=scope)
        return view

    async def release(
        self, principal: StaffPrincipal, hold_id: UUID, reason: str, expected_version: int, origin: Origin
    ) -> HoldView:
        principal.access.authorize(Permission.RETENTION_MANAGE, HOSPITAL)
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            await require_fresh_sign_in(
                uow, principal, self._step_up_max_age, "Please sign in again to release a legal hold."
            )
            hold = await uow.session.scalar(
                select(LegalHold).where(LegalHold.id == hold_id).with_for_update()
            )
            if hold is None:
                raise NotFound("No such legal hold in this hospital.")
            if hold.version != expected_version:
                raise PreconditionFailed()
            if hold.status != "active":
                raise Conflict("This legal hold is already released.")
            hold.status = "released"
            hold.released_by = principal.user_id
            hold.released_at = (await uow.session.execute(select(func.now()))).scalar_one()
            hold.release_reason = reason
            hold.version += 1
            await uow.session.flush()
            await uow.session.refresh(hold)
            self._audit.write(
                uow.session,
                AuditEntry(
                    action="legal_hold.released",
                    entity_type="legal_holds",
                    entity_id=str(hold.id),
                    patient_id=hold.patient_id,
                    before={"status": "active"},
                    after={"status": "released", "reason": reason},
                    args={"scope": hold.scope},
                    ip=origin.ip,
                    user_agent=origin.user_agent,
                ),
            )
            view = _view(hold)
        log.info("legal_hold_released", hold_id=str(view.id))
        return view


def _target(scope: HoldScope, target_id: UUID) -> Select[UUID]:
    """The hospital's own record the hold names (RLS and the tenant filter scope it)."""
    match scope:
        case "patient":
            return select(Patient.id).where(Patient.id == target_id)
        case "insurance_case":
            return select(InsuranceCase.id).where(InsuranceCase.id == target_id)
        case "complaint":
            return select(Complaint.id).where(Complaint.id == target_id)


def _view(row: LegalHold) -> HoldView:
    target = row.patient_id or row.insurance_case_id or row.complaint_id
    if target is None:  # ck_legal_holds_one
        raise RuntimeError("a legal hold names no record")
    return HoldView(
        id=row.id,
        scope=row.scope,
        target_id=target,
        reason=row.reason,
        status=row.status,
        placed_by=row.placed_by,
        placed_at=row.created_at,
        released_by=row.released_by,
        released_at=row.released_at,
        release_reason=row.release_reason,
        version=row.version,
    )
