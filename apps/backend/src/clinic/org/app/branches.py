"""Branches (facilities) of a tenant: list, edit, add, activate and deactivate (E01-S01-T02, E01-S02-T02,
E01-S02-T03; backend LLD 7.3).

Every id is looked up inside the caller's tenant (row-level security and the unit of work's filter), so
another tenant's branch is 404 and is logged as `security.cross_tenant_denied`; a branch outside the person's
roles is 404 as well (Access). Changes are audited with hashes of the before and after details in the same
transaction, and drop the tenant's cached settings, which carry the branch's time zone.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final
from uuid import UUID

import structlog
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.compliance.contracts import Compliance
from clinic.db.models import Appointment, Organisation
from clinic.identity.app.access import HOSPITAL, Place, StaffPrincipal
from clinic.identity.domain.permissions import Permission
from clinic.org.contracts import BranchView
from clinic.org.domain.branch import SLOT_OCCUPYING, UPGRADE_URL, detail_problems
from clinic.org.domain.errors import BranchHasFutureAppointments, GoLiveChecklistIncomplete
from clinic.org.infra.models import Branch
from clinic.platform.app.entitlements import Entitlements
from clinic.platform.infra.models import OnboardingChecklistItem
from clinic.services.audit import record_change
from clinic.services.clinic_settings import ClinicSettingsService
from clinic.shared.api.idempotency import claim, complete
from clinic.shared.db.unit_of_work import SessionSource, UnitOfWork
from clinic.shared.errors import (
    Conflict,
    FieldProblem,
    NotFound,
    PlanLimitReached,
    PreconditionFailed,
    ValidationProblem,
)
from clinic.shared.events import BRANCH_DEACTIVATED, BRANCH_WENT_LIVE, TENANT_SETTINGS_CHANGED
from clinic.shared.origin import Origin
from clinic.shared.outbox import DomainEvent
from clinic.shared.tenancy import current_tenant

log = structlog.get_logger(__name__)

CHAIN: Final = "F1.chain"
BRANCH_LIMIT: Final = "limit.branches"
OPEN_ITEM_STATES: Final = ("pending", "blocked")
DETAIL_FIELDS: Final = (
    "code",
    "name",
    "kind",
    "address",
    "city",
    "state_code",
    "pincode",
    "phone",
    "timezone",
    "hfr_id",
    "latitude",
    "longitude",
    "map_url",
)
_CODE_TAKEN: Final = FieldProblem("/code", "already_used", "Another branch of this hospital uses this code.")


@dataclass(frozen=True, slots=True)
class Created:
    branch: BranchView
    replayed: bool


def view(row: Branch) -> BranchView:
    return BranchView(
        row.id,
        row.code,
        row.name,
        row.kind,
        row.address,
        row.city,
        row.state_code,
        row.pincode,
        row.phone,
        row.timezone,
        row.hfr_id,
        row.status,
        row.went_live_at,
        row.latitude,
        row.longitude,
        row.map_url,
        row.patient_channels_paused,
        row.version,
        row.updated_at,
    )


def _details(row: Branch) -> dict[str, Any]:
    return {name: getattr(row, name) for name in DETAIL_FIELDS}


class Branches:
    def __init__(
        self,
        sessions: SessionSource,
        settings: ClinicSettingsService,
        entitlements: Entitlements,
        *,
        clock: Callable[[], datetime],
        security_log: Callable[..., Any] | None = None,
    ) -> None:
        self._sessions = sessions
        self._settings = settings
        self._entitlements = entitlements
        self._compliance = Compliance()
        self._clock = clock
        self._security_log = security_log or log.warning

    # --- the port for other contexts (org.contracts) ---

    async def branch(self, branch_id: UUID) -> BranchView | None:
        """One branch of the current tenant, such as its address for the next patient message
        (E01-S01-AC4)."""
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            row = await uow.session.get(Branch, branch_id)
            return None if row is None else view(row)

    async def active(self) -> list[BranchView]:
        """Branches patients, search and the assistant may use; never `setup` or `inactive` ones
        (E01-S02-AC1)."""
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            rows = await uow.session.scalars(
                select(Branch).where(Branch.status == "active").order_by(Branch.name)
            )
            return [view(row) for row in rows]

    # --- staff ---

    async def list(self, principal: StaffPrincipal) -> list[BranchView]:
        reach = principal.access.authorize(Permission.ORGANISATION_READ)
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            query = select(Branch).order_by(Branch.name, Branch.id)
            if not reach.everywhere:
                query = query.where(Branch.id.in_({grant.branch_id for grant in reach.grants}))
            return [view(row) for row in await uow.session.scalars(query)]

    async def get(self, principal: StaffPrincipal, branch_id: UUID, origin: Origin) -> BranchView:
        principal.access.authorize(Permission.ORGANISATION_READ)
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            row = await self._find(uow.session, principal, branch_id, origin, lock=False)
            principal.access.authorize(Permission.ORGANISATION_READ, Place(branch_id))
            return view(row)

    async def update(
        self,
        principal: StaffPrincipal,
        branch_id: UUID,
        expected_version: int,
        changes: Mapping[str, object],
        origin: Origin,
    ) -> BranchView:
        principal.access.authorize(Permission.BRANCHES_MANAGE)
        ctx = current_tenant()
        clean, problems = detail_problems(changes)
        async with UnitOfWork(self._sessions, ctx) as uow:
            row = await self._find(uow.session, principal, branch_id, origin, lock=True)
            principal.access.authorize(Permission.BRANCHES_MANAGE, Place(branch_id))
            if row.version != expected_version:
                raise PreconditionFailed("This branch was changed meanwhile. Please reload it and try again.")
            if (
                "code" in clean
                and clean["code"] != row.code
                and await _code_taken(uow.session, str(clean["code"]))
            ):
                problems.append(_CODE_TAKEN)
            if problems:
                raise ValidationProblem("Some branch details are not valid. Nothing was saved.", problems)
            before = _details(row)
            changed = sorted(name for name, value in clean.items() if before[name] != value)
            if not changed:
                return view(row)
            for name in changed:
                setattr(row, name, clean[name])
            row.version += 1
            row.updated_by = principal.user_id
            await _flush(uow.session)
            record_change(
                uow.session,
                actor_id=principal.user_id,
                action="branch.updated",
                entity="branch",
                entity_id=row.id,
                before=before,
                after=_details(row),
                origin=origin,
                details={"keys": changed},
            )
            uow.outbox.add(
                DomainEvent.of(
                    TENANT_SETTINGS_CHANGED,
                    row.id,
                    {"scope": "branch", "target_id": row.id, "section": "branch"},
                )
            )
            await uow.session.refresh(row)
            result = view(row)
        self._settings.invalidate(ctx.tenant_id)
        return result

    async def create(
        self,
        principal: StaffPrincipal,
        details: Mapping[str, object],
        origin: Origin,
        *,
        idempotency_key: str,
    ) -> Created:
        """A new branch in status `setup`, invisible to patients until activated (E01-S02-AC1, AC5)."""
        principal.access.authorize(Permission.ORGANISATION_MANAGE, HOSPITAL)
        await self._entitlements.require(CHAIN)
        clean, problems = detail_problems(details)
        actor = f"staff:{principal.user_id}"
        scope = f"{actor}:POST /branches"  # backend LLD 6.6: two people's keys never meet
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            replay = await claim(
                uow.session,
                scope=scope,
                key=idempotency_key,
                actor=actor,
                body=dict(details),
            )
            if replay is not None and replay.resource_id is not None:
                row = await uow.session.get(Branch, replay.resource_id)
                if row is None:
                    raise NotFound()
                return Created(view(row), replayed=True)
            if await _code_taken(uow.session, str(clean.get("code", ""))):
                problems.append(_CODE_TAKEN)
            if problems:
                raise ValidationProblem("Some branch details are not valid. Nothing was saved.", problems)
            row = Branch(**clean, status="setup", created_by=principal.user_id, updated_by=principal.user_id)
            uow.session.add(row)
            await _flush(uow.session)
            await complete(
                uow.session,
                scope=scope,
                key=idempotency_key,
                status=201,
                resource_type="branch",
                resource_id=row.id,
            )
            record_change(
                uow.session,
                actor_id=principal.user_id,
                action="branch.created",
                entity="branch",
                entity_id=row.id,
                before={},
                after=_details(row),
                origin=origin,
                details={"status": "setup"},
            )
            await uow.session.refresh(row)
            return Created(view(row), replayed=False)

    async def activate(self, principal: StaffPrincipal, branch_id: UUID, origin: Origin) -> BranchView:
        """Go-live gate, then the facility limit, then the change, in one transaction under the tenant's root
        row lock so that two activations cannot both pass the limit (E01-S02-AC2, AC3, AC6; P2-S07-AC4).
        The gate is the branch's open checklist rows plus the items compliance blocks (E02-S01-AC3)."""
        principal.access.authorize(Permission.ORGANISATION_MANAGE, HOSPITAL)
        limit = await self._entitlements.limit(BRANCH_LIMIT)
        ctx = current_tenant()
        async with UnitOfWork(self._sessions, ctx) as uow:
            await uow.session.execute(select(Organisation.tenant_id).with_for_update())
            row = await self._find(uow.session, principal, branch_id, origin, lock=True)
            if row.status == "active":
                return view(row)
            rows = (
                await uow.session.execute(
                    select(OnboardingChecklistItem.item_code, OnboardingChecklistItem.status)
                    .where(
                        OnboardingChecklistItem.branch_id == branch_id,
                        OnboardingChecklistItem.status.in_(OPEN_ITEM_STATES),
                    )
                    .order_by(OnboardingChecklistItem.item_code)
                )
            ).all()
            open_items = [{"item_code": code, "status": status} for code, status in rows] + [
                {"item_code": item.item_code, "status": item.status}
                for item in await self._compliance.checklist_items(uow.session)
                if item.status == "blocked"
            ]
            if open_items:
                raise GoLiveChecklistIncomplete(
                    f"{len(open_items)} go-live checklist items are still open.", open_items=open_items
                )
            active = await uow.session.scalar(
                select(func.count()).select_from(Branch).where(Branch.status == "active")
            )
            if (active or 0) + 1 > limit:
                raise PlanLimitReached(
                    f"Your plan includes {limit} active facilities. Request an upgrade to activate another.",
                    reason="branches",
                    limit=BRANCH_LIMIT,
                    limit_value=limit,
                    upgrade_url=UPGRADE_URL,
                )
            now = self._clock()
            before = {"status": row.status}
            row.status, row.went_live_at = "active", now
            row.version += 1
            row.updated_by = principal.user_id
            self._transition(uow, principal, origin, row, before, "branch.activated", BRANCH_WENT_LIVE, now)
            await uow.session.flush()
            await uow.session.refresh(row)
            result = view(row)
        self._settings.invalidate(ctx.tenant_id)
        return result

    async def deactivate(self, principal: StaffPrincipal, branch_id: UUID, origin: Origin) -> BranchView:
        """Refused while booked future appointments remain (E01-S02-AC4) or for the last active branch."""
        principal.access.authorize(Permission.ORGANISATION_MANAGE, HOSPITAL)
        ctx = current_tenant()
        async with UnitOfWork(self._sessions, ctx) as uow:
            await uow.session.execute(select(Organisation.tenant_id).with_for_update())
            row = await self._find(uow.session, principal, branch_id, origin, lock=True)
            if row.status == "inactive":
                return view(row)
            now = self._clock()
            booked = await uow.session.scalar(
                select(func.count())
                .select_from(Appointment)
                .where(
                    Appointment.branch_id == branch_id,
                    Appointment.status.in_(SLOT_OCCUPYING),
                    Appointment.start_time > now,
                )
            )
            if booked:
                raise BranchHasFutureAppointments(
                    f"{booked} future appointments are booked at this branch. Move or cancel them first.",
                    count=booked,
                )
            others = await uow.session.scalar(
                select(func.count())
                .select_from(Branch)
                .where(Branch.status == "active", Branch.id != branch_id)
            )
            if row.status == "active" and not others:
                raise Conflict("This is the hospital's only active branch.", reason="last_active_branch")
            before = {"status": row.status}
            row.status = "inactive"
            row.version += 1
            row.updated_by = principal.user_id
            self._transition(
                uow, principal, origin, row, before, "branch.deactivated", BRANCH_DEACTIVATED, now
            )
            await uow.session.flush()
            await uow.session.refresh(row)
            result = view(row)
        self._settings.invalidate(ctx.tenant_id)
        return result

    # --- helpers ---

    async def _find(
        self, session: AsyncSession, principal: StaffPrincipal, branch_id: UUID, origin: Origin, *, lock: bool
    ) -> Branch:
        query = select(Branch).where(Branch.id == branch_id)
        if lock:
            query = query.with_for_update()
        row = await session.scalar(query)
        if row is None:
            self._security_log(
                "security.cross_tenant_denied",
                entity="branch",
                actor=str(principal.user_id),
                client_ip=origin.ip,
            )
            raise NotFound()
        return row

    @staticmethod
    def _transition(
        uow: UnitOfWork,
        principal: StaffPrincipal,
        origin: Origin,
        row: Branch,
        before: Mapping[str, object],
        action: str,
        event: Any,
        now: datetime,
    ) -> None:
        record_change(
            uow.session,
            actor_id=principal.user_id,
            action=action,
            entity="branch",
            entity_id=row.id,
            before=before,
            after={"status": row.status},
            origin=origin,
            details={"status": row.status},
        )
        uow.outbox.add(
            DomainEvent.of(
                event, row.id, {"branch_id": row.id, "effective_at": now, "actor_id": principal.user_id}
            )
        )


async def _code_taken(session: AsyncSession, code: str) -> bool:
    return (await session.scalar(select(Branch.id).where(Branch.code == code))) is not None


async def _flush(session: AsyncSession) -> None:
    """A code taken by a concurrent writer is the same field error as one taken before."""
    try:
        await session.flush()
    except IntegrityError as exc:
        if "uq_branches_tenant_id_code" in str(exc.orig):
            raise ValidationProblem(
                "Some branch details are not valid. Nothing was saved.", [_CODE_TAKEN]
            ) from None
        raise
