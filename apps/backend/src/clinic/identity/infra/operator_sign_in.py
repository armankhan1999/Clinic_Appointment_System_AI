"""Operator sign-in and sessions over platform revisions p002 and p015, through two database roles (D-71).

`signin` logs in as clinic_ops_signin, the only role that runs the sign-in functions: it reads a password
hash, opens a session and stamps an operator's sign-in time, and nothing else. `ops` logs in as
clinic_platform_ops: it resolves and ends sessions and reads operators without their hashes, and can never
open a session. Both engines search the platform schema only (schema_translate_map), and neither touches
tenant data, so neither sets a tenant context.
"""

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import (
    Column,
    DateTime,
    Integer,
    MetaData,
    Table,
    Text,
    Uuid,
    cast,
    column,
    func,
    select,
)
from sqlalchemy.dialects.postgresql import INET
from sqlalchemy.ext.asyncio import AsyncEngine

_TIME = DateTime(timezone=True)
# Only the columns the ops role may read (p002 OPERATOR_READ_COLUMNS, OPERATOR_SESSION_READ_COLUMNS).
_platform = MetaData()
_operators = Table(
    "operators",
    _platform,
    Column("id", Uuid, primary_key=True),
    Column("email", Text),
    Column("display_name", Text),
    Column("role", Text),
    Column("status", Text),
)
_sessions = Table(
    "operator_sessions",
    _platform,
    Column("id", Uuid, primary_key=True),
    Column("mfa_at", _TIME),
)
_grants = Table(
    "operator_access_grants",
    _platform,
    Column("id", Uuid, primary_key=True),
    Column("operator_id", Uuid),
    Column("tenant_id", Uuid),
    Column("scope", Text),
    Column("status", Text),
    Column("expires_at", _TIME),
)
MAX_ACTIVE_GRANTS = 50


@dataclass(frozen=True, slots=True)
class Begun:
    locked_until: datetime | None
    operator_id: UUID | None
    password_hash: str | None = field(repr=False)


@dataclass(frozen=True, slots=True)
class Opened:
    outcome: str  # sent | too_many_codes
    expires_at: datetime | None


@dataclass(frozen=True, slots=True)
class Renewed:
    outcome: str  # sent | too_many_codes | too_soon | gone
    email: str | None = field(repr=False)
    expires_at: datetime | None
    retry_at: datetime | None


@dataclass(frozen=True, slots=True)
class Completed:
    outcome: str  # signed_in | wrong | locked | gone
    attempts_left: int
    locked_until: datetime | None
    operator_id: UUID | None
    expires_at: datetime | None


@dataclass(frozen=True, slots=True)
class NewOperatorSession:
    session_id: UUID
    token_hash: bytes = field(repr=False)
    ip: str | None
    user_agent: str | None


@dataclass(frozen=True, slots=True)
class LiveSession:
    session_id: UUID
    operator_id: UUID
    expires_at: datetime
    mfa_at: datetime
    email: str = field(repr=False)
    display_name: str
    role: str


@dataclass(frozen=True, slots=True)
class ActiveGrant:
    grant_id: UUID
    tenant_id: UUID
    scope: str
    expires_at: datetime


class SqlOperatorSignIn:
    def __init__(self, signin: AsyncEngine, ops: AsyncEngine, platform_schema: str) -> None:
        self._signin = signin
        self._ops = ops
        self._functions: Any = getattr(func, platform_schema)

    # --- clinic_ops_signin ---

    async def begin(self, lock_key: bytes, email: str) -> Begun:
        row = await self._signin_row(
            self._functions.begin_operator_sign_in(lock_key, email),
            column("locked_until", _TIME),
            column("operator_id", Uuid),
            column("password_hash", Text),
        )
        return Begun(row.locked_until, row.operator_id, row.password_hash)

    async def open(self, attempt_id: UUID, operator_id: UUID, lock_key: bytes, code_hash: bytes) -> Opened:
        row = await self._signin_row(
            self._functions.open_operator_sign_in(attempt_id, operator_id, lock_key, code_hash),
            column("outcome", Text),
            column("expires_at", _TIME),
        )
        return Opened(row.outcome, row.expires_at)

    async def renew(self, attempt_id: UUID, code_hash: bytes) -> Renewed:
        row = await self._signin_row(
            self._functions.renew_operator_sign_in_code(attempt_id, code_hash),
            column("outcome", Text),
            column("email", Text),
            column("expires_at", _TIME),
            column("retry_at", _TIME),
        )
        return Renewed(row.outcome, row.email, row.expires_at, row.retry_at)

    async def complete(
        self,
        attempt_id: UUID,
        code_hash: bytes,
        new: NewOperatorSession,
        *,
        absolute: timedelta,
        idle: timedelta,
    ) -> Completed:
        row = await self._signin_row(
            self._functions.complete_operator_sign_in(
                attempt_id,
                code_hash,
                new.session_id,
                new.token_hash,
                absolute,
                idle,
                cast(new.ip, INET),
                new.user_agent,
            ),
            column("outcome", Text),
            column("attempts_left", Integer),
            column("locked_until", _TIME),
            column("operator_id", Uuid),
            column("expires_at", _TIME),
        )
        return Completed(row.outcome, row.attempts_left, row.locked_until, row.operator_id, row.expires_at)

    async def _signin_row(self, function: Any, *columns: Any) -> Any:
        answer = function.table_valued(*columns).alias("answer")
        async with self._signin.begin() as conn:
            return (await conn.execute(select(answer))).one()

    # --- clinic_platform_ops ---

    async def resolve(self, token_hash: bytes, idle: timedelta) -> LiveSession | None:
        """The live session of this hash, its idle limit moved on, with its operator; None for any other."""
        live = (
            self._functions.resolve_operator_session(token_hash, idle)
            .table_valued(
                column("session_id", Uuid), column("operator_id", Uuid), column("expires_at", _TIME)
            )
            .alias("live")
        )
        query = (
            select(
                live.c.session_id,
                live.c.operator_id,
                live.c.expires_at,
                _sessions.c.mfa_at,
                _operators.c.email,
                _operators.c.display_name,
                _operators.c.role,
            )
            .select_from(live)
            .join(_sessions, _sessions.c.id == live.c.session_id)
            .join(_operators, _operators.c.id == live.c.operator_id)
        )
        async with self._ops.begin() as conn:
            row = (await conn.execute(query)).one_or_none()
        if row is None:
            return None
        return LiveSession(
            row.session_id, row.operator_id, row.expires_at, row.mfa_at, row.email, row.display_name, row.role
        )

    async def end(self, token_hash: bytes) -> bool:
        async with self._ops.begin() as conn:
            ended: bool | None = await conn.scalar(select(self._functions.end_operator_session(token_hash)))
        return bool(ended)

    async def active_grants(self, operator_id: UUID) -> list[ActiveGrant]:
        query = (
            select(_grants.c.id, _grants.c.tenant_id, _grants.c.scope, _grants.c.expires_at)
            .where(
                _grants.c.operator_id == operator_id,
                # approve_operator_access (p002) starts a grant at approval; p002's guard also allows a
                # later "active" state, so both count while the end time is ahead.
                _grants.c.status.in_(("approved", "active")),
                _grants.c.expires_at > func.now(),
            )
            .order_by(_grants.c.expires_at, _grants.c.id)
            .limit(MAX_ACTIVE_GRANTS)
        )
        async with self._ops.connect() as conn:
            rows = (await conn.execute(query)).all()
        return [ActiveGrant(row.id, row.tenant_id, row.scope, row.expires_at) for row in rows]
