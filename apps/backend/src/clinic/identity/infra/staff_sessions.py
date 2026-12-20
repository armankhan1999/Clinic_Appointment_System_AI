"""Server-side staff sessions in platform.staff_sessions (platform revisions p002 and p006).

Only functions reach the table. `resolve` runs before the tenant is known; every other call takes the tenant
from the transaction's context, so no caller can name another hospital's session.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import DateTime, Uuid, column, func, select, update
from sqlalchemy.dialects.postgresql import INET
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.db.models import StaffSession
from clinic.identity.app.access import SessionFacts
from clinic.identity.domain.devices import device_name
from clinic.identity.domain.sign_in import SESSION_IDLE, TOUCH_AFTER
from clinic.identity.infra.local_identity import refused_by_platform
from clinic.shared.db import platform_call, tenant_lookup
from clinic.shared.db.unit_of_work import SessionSource

_TIME = DateTime(timezone=True)


@dataclass(frozen=True, slots=True)
class LiveSession:
    session_id: UUID
    tenant_id: UUID
    staff_user_id: UUID
    facts: SessionFacts


@dataclass(frozen=True, slots=True)
class OpenSession:
    """One entry of a session list; the raw browser header stays in the database."""

    id: UUID
    device: str | None
    signed_in_at: datetime
    last_seen_at: datetime


@dataclass(frozen=True, slots=True)
class StaffTenant:
    """A hospital where the same person has an account."""

    tenant_id: UUID
    staff_user_id: UUID
    name: str
    status: str


class SqlStaffSessions:
    def __init__(self, sessions: SessionSource, platform_schema: str) -> None:
        self._sessions = sessions
        self._functions: Any = getattr(func, platform_schema)

    async def resolve(self, token_hash: bytes, *, touch: bool) -> LiveSession | None:
        """The live session behind a cookie. It also ends a session past the idle limit and, with `touch`,
        counts this request as activity, so it commits."""
        found = self._functions.resolve_staff_session(
            token_hash, SESSION_IDLE, TOUCH_AFTER if touch else None
        ).table_valued(
            column("session_id", Uuid),
            column("tenant_id", Uuid),
            column("staff_user_id", Uuid),
            column("auth_method"),
            column("mfa_at", _TIME),
            column("reauth_at", _TIME),
            column("active_branch_id", Uuid),
            column("created_at", _TIME),
            column("expires_at", _TIME),
            column("tenant_status"),
            column("db_cluster_id", Uuid),
        )
        rows = await platform_call(self._sessions, select(found.alias("session")))
        if not rows:
            return None
        [row] = rows
        return LiveSession(
            row.session_id,
            row.tenant_id,
            row.staff_user_id,
            SessionFacts(row.auth_method, row.expires_at, row.mfa_at, row.reauth_at),
        )

    async def tenants_of_subject(self, subject: str) -> list[StaffTenant]:
        found = self._functions.staff_tenants_for_sub(subject).table_valued(
            column("tenant_id", Uuid),
            column("staff_user_id", Uuid),
            column("display_name"),
            column("tenant_status"),
            column("db_cluster_id", Uuid),
        )
        rows = await tenant_lookup(self._sessions, select(found.alias("tenant")))
        return [_tenant(row) for row in rows]

    async def tenants_of(self, session: AsyncSession, staff_user_id: UUID) -> list[StaffTenant]:
        found = self._functions.list_staff_tenants(staff_user_id).table_valued(
            column("tenant_id", Uuid),
            column("staff_user_id", Uuid),
            column("display_name"),
            column("tenant_status"),
        )
        return [_tenant(row) for row in await session.execute(select(found.alias("tenant")))]

    async def open_sessions(self, session: AsyncSession, staff_user_id: UUID) -> list[OpenSession]:
        """The person's live sessions in this transaction's tenant, the last used first: at most 100 new ones
        and the few of the Phase 1 sign-in."""
        found = self._functions.list_staff_sessions(staff_user_id).table_valued(
            column("session_id", Uuid),
            column("auth_method"),
            column("created_at", _TIME),
            column("last_seen_at", _TIME),
            column("expires_at", _TIME),
            column("created_ip", INET),
            column("user_agent"),
        )
        rows = await session.execute(select(found.alias("open")))
        legacy = await session.execute(
            select(StaffSession.id, StaffSession.created_at, StaffSession.last_seen_at)
            .where(
                StaffSession.staff_user_id == staff_user_id,
                StaffSession.revoked_at.is_(None),
                StaffSession.expires_at > func.now(),
                StaffSession.last_seen_at > func.now() - SESSION_IDLE,
            )
            .order_by(StaffSession.last_seen_at.desc())
            .limit(100)
        )
        sessions = [
            OpenSession(row.session_id, device_name(row.user_agent), row.created_at, row.last_seen_at)
            for row in rows
        ]
        sessions += [OpenSession(row.id, None, row.created_at, row.last_seen_at) for row in legacy]
        return sorted(sessions, key=lambda each: each.last_seen_at, reverse=True)

    async def switch(
        self, session: AsyncSession, *, old_hash: bytes, new_hash: bytes, staff_user_id: UUID
    ) -> tuple[UUID, datetime] | None:
        """End the session behind `old_hash` and open one in this transaction's tenant; None when it was
        switched or ended meanwhile, or the two accounts are not one person's."""
        session_id = uuid.uuid7()
        switch = self._functions.switch_staff_session(
            old_hash, session_id, staff_user_id, new_hash, type_=_TIME
        )
        try:
            expires_at: datetime = (await session.execute(select(switch))).scalar_one()
        except DBAPIError as exc:
            if not refused_by_platform(exc):
                raise
            return None
        return session_id, expires_at

    async def revoke(
        self, session: AsyncSession, staff_user_id: UUID, reason: str, session_id: UUID | None = None
    ) -> int:
        """End one session of a staff user, or all of them and any sign-in that waits for its code. The
        sessions are the new ones and those of the Phase 1 sign-in; answers how many ended."""
        ended: int = (
            await session.execute(
                select(self._functions.revoke_staff_session(staff_user_id, session_id, reason))
            )
        ).scalar_one()
        if session_id is not None and ended:
            return ended
        legacy = (
            update(StaffSession)
            .where(StaffSession.staff_user_id == staff_user_id, StaffSession.revoked_at.is_(None))
            .values(revoked_at=func.now())
            .returning(StaffSession.id)
        )
        if session_id is not None:
            legacy = legacy.where(StaffSession.id == session_id)
        return ended + len((await session.scalars(legacy)).all())


def _tenant(row: Any) -> StaffTenant:
    return StaffTenant(row.tenant_id, row.staff_user_id, row.display_name, row.tenant_status)
