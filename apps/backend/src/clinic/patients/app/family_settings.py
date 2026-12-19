"""A hospital's family policy: which relationships it offers, their labels and how many members one number
may hold (E06-S10; backend LLD 11.5). Kept in `clinic_settings.settings_doc` under `family`, guarded by the
row's version like every other setting of the hospital.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.db.models import ClinicSettings
from clinic.identity.app.access import HOSPITAL, StaffPrincipal
from clinic.identity.app.staff_auth import Client
from clinic.identity.domain.permissions import Permission
from clinic.patients.domain.family import (
    DOC_SECTION,
    FamilyPolicy,
    RelationshipChange,
    changed_policy,
    policy_from_doc,
)
from clinic.patients.infra.models import FamilyLink
from clinic.shared.db.unit_of_work import SessionSource, UnitOfWork
from clinic.shared.errors import NotFound, PreconditionFailed, ValidationProblem
from clinic.shared.ports import AuditEntry, AuditWriter
from clinic.shared.tenancy import current_tenant

CHANGED_MEANWHILE = "These settings were changed meanwhile. Please reload them and try again."


@dataclass(frozen=True, slots=True)
class FamilySettingsView:
    policy: FamilyPolicy
    version: int
    accounts_over_limit: int


async def accounts_over(session: AsyncSession, limit: int) -> int:
    """Holders with more active members than `limit`: they keep them, and can add none (E06-S10-AC3)."""
    over = (
        select(FamilyLink.account_holder_id)
        .where(FamilyLink.status == "active")
        .group_by(FamilyLink.account_holder_id)
        .having(func.count() > limit)
        .subquery()
    )
    return (await session.scalar(select(func.count()).select_from(over))) or 0


async def family_policy(session: AsyncSession) -> FamilyPolicy:
    """The current tenant's policy, inside the caller's transaction."""
    doc = await session.scalar(select(ClinicSettings.settings_doc))
    return policy_from_doc(doc)


class FamilySettings:
    def __init__(self, sessions: SessionSource, audit: AuditWriter) -> None:
        self._sessions = sessions
        self._audit = audit

    async def read(self, principal: StaffPrincipal) -> FamilySettingsView:
        principal.access.authorize(Permission.SETTINGS_READ, HOSPITAL)
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            row = (
                await uow.session.execute(select(ClinicSettings.settings_doc, ClinicSettings.version))
            ).one_or_none()
            if row is None:
                raise NotFound()
            policy = policy_from_doc(row.settings_doc)
            return FamilySettingsView(
                policy, row.version, await accounts_over(uow.session, policy.max_members)
            )

    async def update(
        self,
        principal: StaffPrincipal,
        expected_version: int,
        relationships: Sequence[RelationshipChange] | None,
        max_members: int | None,
        client: Client,
    ) -> FamilySettingsView:
        principal.access.authorize(Permission.SETTINGS_WRITE, HOSPITAL)
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            session = uow.session
            row = (
                await session.execute(
                    select(ClinicSettings.settings_doc, ClinicSettings.version).with_for_update()
                )
            ).one_or_none()
            if row is None:
                raise NotFound()
            if row.version != expected_version:
                raise PreconditionFailed(CHANGED_MEANWHILE)
            before = policy_from_doc(row.settings_doc)
            after, problems = changed_policy(before, relationships, max_members)
            if problems:
                raise ValidationProblem("Some family settings are not valid. Nothing was saved.", problems)
            doc: dict[str, Any] = {**(row.settings_doc or {}), DOC_SECTION: after.to_doc()}
            version = await session.scalar(
                update(ClinicSettings)
                .where(ClinicSettings.version == expected_version)
                .values(settings_doc=doc, version=ClinicSettings.version + 1, updated_by=principal.user_id)
                .returning(ClinicSettings.version)
            )
            if version is None:  # the row lock makes this unreachable; kept so a change never goes unchecked
                raise PreconditionFailed(CHANGED_MEANWHILE)
            over = await accounts_over(session, after.max_members)
            self._audit.write(
                session,
                AuditEntry(
                    action="settings.family.updated",
                    entity_type="clinic_settings",
                    entity_id=str(uow.context.tenant_id),
                    before=before.to_doc(),
                    after=after.to_doc(),
                    args={
                        "max_members": after.max_members,
                        "offered": [s.code for s in after.relationships if s.offered],
                        "accounts_over_limit": over,
                    },
                    ip=client.ip,
                    user_agent=client.user_agent,
                ),
            )
            return FamilySettingsView(after, version, over)
