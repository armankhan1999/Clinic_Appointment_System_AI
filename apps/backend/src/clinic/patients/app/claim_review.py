"""The front desk's review of profile claims (E06-S06-AC1, AC2; D-92; backend LLD 7.3 GET /profile-claims,
POST .../uphold and .../reject).

Three kinds of item wait here: a claim a caregiver disputed during its window; a claim held for the desk
(revision 0049: no caregiver heard of it by the end of the window, the claimant's earlier claim on the person
was disputed or rejected, or another number claimed the person meanwhile); and a claim refused after three
mismatches (it has no person; the desk follows up with the number that tried). A Registration desk or
Front-desk executive decides against the claim version they read (If-Match). Upholding a dispute completes
the claim at once, with the same re-checks as the end of the window (`ClaimCompletion`); rejecting it ends the
claim and the caregivers keep everything. Rejecting a refused item records that it was reviewed, with the
note. Every decision writes `family.profile_claim_decided`; the queue shows only claims in the reviewer's
record groups (by the person, or by the claimant's number for a refused claim), and another group's claim is
404.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Final, Literal
from uuid import UUID

import structlog
from sqlalchemy import func, or_, select
from sqlalchemy.orm import InstrumentedAttribute
from sqlalchemy.sql.selectable import ScalarSelect

from clinic.db.models import Patient
from clinic.identity.app.access import Reach, StaffPrincipal
from clinic.identity.app.staff_auth import Client
from clinic.identity.domain.permissions import Permission
from clinic.patients.app.chain_record import reached_groups, reaches_group
from clinic.patients.app.claim_window import DECIDED, ClaimCompletion
from clinic.patients.infra.models import AccountHolder, ProfileClaim
from clinic.shared.api.pagination import CursorPage, Cursors
from clinic.shared.db.unit_of_work import SessionSource, UnitOfWork
from clinic.shared.errors import Conflict, NotFound, PreconditionFailed
from clinic.shared.ports import AuditEntry, AuditWriter
from clinic.shared.tenancy import current_tenant

log = structlog.get_logger(__name__)

type Kind = Literal["dispute", "held", "refused"]
DECIDABLE: Final = ("disputed", "held")

DECIDED_ALREADY: Final = "This claim was already decided."
CHANGED_MEANWHILE: Final = "This claim was changed meanwhile. Please reload and try again."
WAITING: Final = or_(
    ProfileClaim.status.in_(DECIDABLE),
    (ProfileClaim.status == "refused") & ProfileClaim.reviewed_at.is_(None),
)


@dataclass(frozen=True, slots=True)
class ClaimItem:
    claim_id: UUID
    kind: Kind
    status: str
    person_id: UUID | None
    person_name: str | None
    claimant_last4: str | None
    disputed_by_last4: str | None
    created_at: datetime
    completes_at: datetime | None
    disputed_at: datetime | None
    hold_reason: str | None
    version: int


class ClaimReview:
    def __init__(
        self, sessions: SessionSource, audit: AuditWriter, cursors: Cursors, completion: ClaimCompletion
    ) -> None:
        self._sessions = sessions
        self._audit = audit
        self._cursors = cursors
        self._completion = completion

    async def waiting(
        self, principal: StaffPrincipal, *, limit: int, cursor: str | None
    ) -> CursorPage[ClaimItem]:
        """Oldest first, by id (the claim's UUIDv7 challenge id, so in the order the claims came)."""
        reach = principal.access.authorize(Permission.PATIENTS_IDENTITY_DECIDE)
        # Subqueries, not aliases of one table: the tenant filter's criteria do not follow two aliases of
        # account_holders into one statement.
        claimant_group = _of_holder(AccountHolder.record_group, ProfileClaim.claimant_id)
        query = (
            select(
                ProfileClaim,
                Patient.full_name,
                _of_holder(AccountHolder.phone_last4, ProfileClaim.claimant_id).label("phone_last4"),
                _of_holder(AccountHolder.phone_last4, ProfileClaim.disputed_by).label("disputer"),
            )
            .outerjoin(Patient, Patient.id == ProfileClaim.patient_id)
            .where(WAITING)
            .order_by(ProfileClaim.id)
            .limit(limit + 1)
        )
        if cursor is not None:
            query = query.where(ProfileClaim.id > self._cursors.decode(cursor))
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            groups = await reached_groups(uow.session, reach)
            if groups is not None:
                query = query.where(func.coalesce(Patient.record_group, claimant_group).in_(groups))
            rows = (await uow.session.execute(query)).all()
        items = [_item(row.ProfileClaim, row.full_name, row.phone_last4, row.disputer) for row in rows]
        return self._cursors.page(items, limit, [item.claim_id for item in items])

    async def uphold(
        self, principal: StaffPrincipal, claim_id: UUID, expected_version: int, client: Client
    ) -> ClaimItem:
        """The dispute fails: the claim completes now, or is cancelled if the record changed meanwhile."""
        reach = principal.access.authorize(Permission.PATIENTS_IDENTITY_DECIDE)
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            claim = await self._locked(uow, reach, claim_id, expected_version)
            if claim.status not in DECIDABLE:
                raise Conflict(DECIDED_ALREADY, reason="already_decided")
            now = await _now(uow)
            claim.reviewed_by, claim.reviewed_at = principal.user_id, now
            await self._completion.complete(uow, claim, now, staff_id=principal.user_id, client=client)
            self._decided(uow, claim, "upheld", client)
            return await self._reread(uow, claim)

    async def reject(
        self, principal: StaffPrincipal, claim_id: UUID, expected_version: int, client: Client, *, reason: str
    ) -> ClaimItem:
        """A disputed claim ends and the caregivers keep everything; a refused claim is marked reviewed."""
        reach = principal.access.authorize(Permission.PATIENTS_IDENTITY_DECIDE)
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            claim = await self._locked(uow, reach, claim_id, expected_version)
            now = await _now(uow)
            if claim.status in DECIDABLE:
                claim.reviewed_by, claim.reviewed_at, claim.reason = principal.user_id, now, reason
                await self._completion.close(
                    uow, claim, now, "rejected", "desk_rejected", staff_id=principal.user_id, client=client
                )
            elif claim.status == "refused" and claim.reviewed_at is None:
                claim.reviewed_by, claim.reviewed_at, claim.reason = principal.user_id, now, reason
                claim.version += 1
                claim.updated_by = principal.user_id
                self._decided(uow, claim, "reviewed", client)
            else:
                raise Conflict(DECIDED_ALREADY, reason="already_decided")
            return await self._reread(uow, claim)

    async def _locked(
        self, uow: UnitOfWork, reach: Reach, claim_id: UUID, expected_version: int
    ) -> ProfileClaim:
        session = uow.session
        claim = await session.scalar(
            select(ProfileClaim).where(ProfileClaim.id == claim_id).with_for_update()
        )
        if claim is None:
            raise NotFound()
        if claim.patient_id is not None:
            group = await session.scalar(select(Patient.record_group).where(Patient.id == claim.patient_id))
        else:
            group = await session.scalar(
                select(AccountHolder.record_group).where(AccountHolder.id == claim.claimant_id)
            )
        if group is None or not await reaches_group(
            session, reach, group, Permission.PATIENTS_IDENTITY_DECIDE
        ):
            raise NotFound()
        if claim.version != expected_version:
            raise PreconditionFailed(CHANGED_MEANWHILE)
        return claim

    def _decided(self, uow: UnitOfWork, claim: ProfileClaim, decision: str, client: Client) -> None:
        self._audit.write(
            uow.session,
            AuditEntry(
                DECIDED,
                "profile_claim",
                str(claim.id),
                patient_id=claim.patient_id,
                after={"status": claim.status, "decision": decision},
                args={"decision": decision},
                ip=client.ip,
                user_agent=client.user_agent,
            ),
        )
        log.info(DECIDED, decision=decision)

    async def _reread(self, uow: UnitOfWork, claim: ProfileClaim) -> ClaimItem:
        session = uow.session
        await session.flush()
        await session.refresh(claim)
        name = None
        if claim.patient_id is not None:
            name = await session.scalar(select(Patient.full_name).where(Patient.id == claim.patient_id))
        last4 = await session.scalar(
            select(AccountHolder.phone_last4).where(AccountHolder.id == claim.claimant_id)
        )
        disputer = None
        if claim.disputed_by is not None:
            disputer = await session.scalar(
                select(AccountHolder.phone_last4).where(AccountHolder.id == claim.disputed_by)
            )
        return _item(claim, name, last4, disputer)


def _of_holder[T](
    column: InstrumentedAttribute[T],
    holder_id: InstrumentedAttribute[UUID] | InstrumentedAttribute[UUID | None],
) -> ScalarSelect[T]:
    return select(column).where(AccountHolder.id == holder_id).scalar_subquery()


def _item(claim: ProfileClaim, name: str | None, last4: str | None, disputer: str | None) -> ClaimItem:
    return ClaimItem(
        claim.id,
        "refused" if claim.patient_id is None else "dispute" if claim.hold_reason is None else "held",
        claim.status,
        claim.patient_id,
        name,
        last4,
        disputer,
        claim.created_at,
        claim.completes_at,
        claim.disputed_at,
        claim.hold_reason,
        claim.version,
    )


async def _now(uow: UnitOfWork) -> datetime:
    now: datetime = (await uow.session.execute(select(func.now()))).scalar_one()
    return now
