"""Waiting-hall screens and their pairing (E13-S04-AC1, AC4, AC6; backend LLD 7.3 display rows).

The branch admin creates a screen for a branch and its rooms (`pairing`). The TV at the screen's display URL
asks for a 6-digit code, valid 10 minutes, and gets a random device token, still inactive, in the same answer;
a new request replaces both. The admin types the code shown on the TV into the console: the code works
once, and the screen turns `active`, so its device token now reads that branch's feed for those rooms, with
no staff session. Revoking clears the token, so the feed refuses it at its next check. Only SHA-256 hashes
of the code and the token are stored (data LLD 3.6); a code alone grants nothing, since only a branch admin
can pair with it, and it lasts 10 minutes and one use.

Only branch admins act (`queue.displays.manage`); a screen outside the caller's branches, or another tenant's,
is 404. A wrong or expired code is 422 VALIDATION_ERROR. Audit `display.create`, `display.pair` and
`display.revoke` with the screen, branch and rooms.

The TV has no staff session: its tenant comes from the screen through `DisplayLookup` (revision 0057), and
its feed holds token labels, rooms and states only, never a name, phone, UHID or department (E13-S04-AC2).
It fails closed on sensitive departments (`_shown_on_screens`, D-97): a token shows only when none of its
doctor's departments is sensitive at the branch and either its department (its own, or else its doctor's
primary one) is on the branch and not marked sensitive, or no department can be told and the branch marks
no department sensitive at all; so a public screen never tells who waits for psychiatry or an HIV clinic.
A screen with rooms shows the tokens called to those rooms; one without rooms shows the whole branch (D-96).
Every read checks the token again, so a revoked screen gets nothing more. An unknown, unpaired or revoked
device gets one and the same refusal.
"""

import hashlib
import hmac
import secrets
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final, Protocol
from uuid import UUID

import structlog
from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased
from sqlalchemy.sql.elements import ColumnElement

from clinic.identity.app.access import Place, Reach, StaffPrincipal
from clinic.identity.app.staff_auth import Client
from clinic.identity.domain.permissions import Permission
from clinic.identity.infra.scoping import within
from clinic.org.infra.models import Branch, BranchDepartment, DoctorDepartment
from clinic.platform.app.entitlements import Entitlements
from clinic.platform.domain.settings import QUEUE
from clinic.scheduling.infra.models import DisplayDevice, QueueToken
from clinic.services.clinic_settings import ClinicSettingsService
from clinic.shared.api.idempotency import claim, complete
from clinic.shared.db.unit_of_work import SessionSource, UnitOfWork
from clinic.shared.errors import FieldProblem, NotFound, Unauthenticated, ValidationProblem
from clinic.shared.ports import AuditEntry, AuditWriter
from clinic.shared.tenancy import current_tenant

log = structlog.get_logger(__name__)

CODE_LIFETIME: Final = timedelta(minutes=10)
CODE_DIGITS: Final = 6
DISPLAY_PATH: Final = "/queue/display/{device_id}"  # the screen's page in the dashboard (frontend LLD 12.5)
_CODE_LABEL: Final = b"display-pairing-code-v1\x00"

FEED_SIZE: Final = 30  # the most recent calls a screen shows
SEEN_EVERY: Final = timedelta(seconds=60)  # how often a screen's last_seen_at is written
MAX_TOKEN_CHARS: Final = 100
NOT_PAIRED: Final = "This screen is not paired. Show its code to a branch admin."
SHOWN: Final = ("called", "in_consultation")

CREATE: Final = "display.create"
PAIR: Final = "display.pair"
REVOKE: Final = "display.revoke"


@dataclass(frozen=True, slots=True)
class DisplayView:
    device_id: UUID
    branch_id: UUID
    name: str
    rooms: tuple[str, ...]
    status: str
    paired_at: datetime | None
    last_seen_at: datetime | None
    display_path: str
    version: int


@dataclass(frozen=True, slots=True)
class IssuedCode:
    """What the TV shows (`code`, until `expires_at`) and keeps as its cookie (`device_token`)."""

    code: str
    expires_at: datetime
    device_token: str


@dataclass(frozen=True, slots=True)
class Screen:
    """A paired screen as its device token names it, before its tenant is entered."""

    tenant_id: UUID
    device_id: UUID
    token_hash: bytes


@dataclass(frozen=True, slots=True)
class CalledToken:
    label: str
    room: str | None
    status: str  # called or in_consultation
    called_at: datetime | None


@dataclass(frozen=True, slots=True)
class DisplayFeed:
    name: str
    rooms: tuple[str, ...]
    called: tuple[CalledToken, ...]  # the latest call first
    server_time: datetime


class DisplayLookup(Protocol):
    """The tenant and id of a screen, asked before there is a tenant (revision 0057)."""

    async def pairing(self, device_id: UUID) -> tuple[UUID, UUID] | None: ...

    async def paired(self, token_hash: bytes) -> tuple[UUID, UUID] | None: ...


def device_token_hash(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()


def _code_hash(device_id: UUID, code: str) -> bytes:
    return hashlib.sha256(_CODE_LABEL + device_id.bytes + code.encode()).digest()


def _view(device: DisplayDevice) -> DisplayView:
    return DisplayView(
        device.id,
        device.branch_id,
        device.name,
        tuple(device.rooms),
        device.status,
        device.paired_at,
        device.last_seen_at,
        DISPLAY_PATH.format(device_id=device.id),
        device.version,
    )


class Displays:
    def __init__(
        self,
        sessions: SessionSource,
        audit: AuditWriter,
        *,
        entitlements: Entitlements,
        clock: Callable[[], datetime],
        settings: ClinicSettingsService,
        lookup: DisplayLookup | None = None,
    ) -> None:
        """Without `lookup` no TV finds its screen: every code request is 404 and every feed 401."""
        self._sessions = sessions
        self._audit = audit
        self._entitlements = entitlements
        self._clock = clock
        self._settings = settings
        self._lookup = lookup

    async def create(
        self,
        principal: StaffPrincipal,
        branch_id: UUID,
        name: str,
        rooms: Sequence[str],
        client: Client,
        *,
        key: str,
    ) -> DisplayView:
        """One screen per Idempotency-Key: a retry answers the screen the first request made."""
        principal.access.authorize(Permission.QUEUE_DISPLAYS_MANAGE, Place(branch_id, None))
        await self._entitlements.require(QUEUE)
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            session = uow.session
            body = {"branch_id": branch_id, "name": name, "rooms": list(rooms)}
            replay = await claim(session, scope=CREATE, key=key, actor=str(principal.user_id), body=body)
            if replay is not None and replay.resource_id is not None:
                first = await session.get(DisplayDevice, replay.resource_id)
                if first is not None:
                    return _view(first)
            if await session.scalar(select(Branch.id).where(Branch.id == branch_id)) is None:
                raise NotFound("Branch not found.")
            device = DisplayDevice(
                branch_id=branch_id,
                name=name,
                rooms=list(dict.fromkeys(rooms)),
                status="pairing",
                version=1,
                created_by=principal.user_id,
                updated_by=principal.user_id,
            )
            session.add(device)
            await session.flush()
            self._write(session, CREATE, device, client)
            await complete(
                session,
                scope=CREATE,
                key=key,
                status=201,
                resource_type="display_device",
                resource_id=device.id,
            )
            return _view(device)

    async def list(self, principal: StaffPrincipal, branch_id: UUID | None) -> list[DisplayView]:
        """The screens of the caller's branches, or of one of them, revoked ones last."""
        reach = principal.access.authorize(Permission.QUEUE_DISPLAYS_MANAGE)
        await self._entitlements.require(QUEUE)
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            query = select(DisplayDevice).where(
                within(reach, branch=DisplayDevice.branch_id, department=DisplayDevice.department_id)
            )
            if branch_id is not None:
                query = query.where(DisplayDevice.branch_id == branch_id)
            rows = await uow.session.scalars(
                query.order_by(DisplayDevice.status == "revoked", DisplayDevice.name, DisplayDevice.id).limit(
                    200
                )
            )
            return [_view(each) for each in rows]

    async def waiting_screen(self, device_id: UUID) -> UUID:
        """Before a tenant: the tenant of a screen waiting to be paired, or 404 for any other id."""
        found = await self._lookup.pairing(device_id) if self._lookup is not None else None
        if found is None:
            raise NotFound("Screen not found.")
        return found[0]

    async def paired_screen(self, token: str | None) -> Screen:
        """Before a tenant: the paired screen of this device token, or the one refusal (401) for none."""
        if not token or len(token) > MAX_TOKEN_CHARS or self._lookup is None:
            raise Unauthenticated(NOT_PAIRED)
        token_hash = device_token_hash(token)
        found = await self._lookup.paired(token_hash)
        if found is None:
            raise Unauthenticated(NOT_PAIRED)
        return Screen(found[0], found[1], token_hash)

    async def feed(self, screen: Screen) -> DisplayFeed:
        """In the screen's tenant: the latest calls for its rooms, checked against its token again."""
        await self._entitlements.require(QUEUE)
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            session = uow.session
            device = await session.scalar(
                select(DisplayDevice).where(
                    DisplayDevice.id == screen.device_id,
                    DisplayDevice.status == "active",
                    DisplayDevice.device_token_hash == screen.token_hash,
                )
            )
            if device is None:
                raise Unauthenticated(NOT_PAIRED)
            now = self._clock()
            branch = await self._settings.get(device.branch_id)
            query = (
                select(QueueToken.token_label, QueueToken.room, QueueToken.status, QueueToken.called_at)
                .where(
                    QueueToken.branch_id == device.branch_id,
                    QueueToken.service_date == now.astimezone(branch.tz).date(),
                    QueueToken.status.in_(SHOWN),
                    _shown_on_screens(),
                )
                .order_by(QueueToken.called_at.desc().nulls_last(), QueueToken.id)
                .limit(FEED_SIZE)
            )
            if device.rooms:
                query = query.where(QueueToken.room.in_(device.rooms))
            if device.department_id is not None:
                query = query.where(QueueToken.department_id == device.department_id)
            called = tuple(CalledToken(*row) for row in await session.execute(query))
            if device.last_seen_at is None or now - device.last_seen_at >= SEEN_EVERY:
                device.last_seen_at = now
                await session.flush()
            return DisplayFeed(device.name, tuple(device.rooms), called, now)

    async def issue_code(self, device_id: UUID) -> IssuedCode:
        """For the TV, in the screen's tenant: a new code and a new inactive device token, replacing any
        earlier pair. A screen that is already active or revoked gets none (404), so a paired screen cannot be
        taken over by asking again."""
        await self._entitlements.require(QUEUE)
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            device = await uow.session.scalar(
                select(DisplayDevice).where(DisplayDevice.id == device_id).with_for_update()
            )
            if device is None or device.status != "pairing":
                raise NotFound("Screen not found.")
            code = f"{secrets.randbelow(10**CODE_DIGITS):0{CODE_DIGITS}d}"
            token = secrets.token_urlsafe(32)
            expires_at = self._clock() + CODE_LIFETIME
            device.pairing_code_hash = _code_hash(device.id, code)
            device.pairing_expires_at = expires_at
            device.device_token_hash = device_token_hash(token)
            device.version += 1
            await uow.session.flush()
            log.info("display_code_issued", device_id=str(device.id))
            return IssuedCode(code, expires_at, token)

    async def pair(
        self, principal: StaffPrincipal, device_id: UUID, code: str, client: Client
    ) -> DisplayView:
        """The code works once and only within its 10 minutes; anything else is 422 and changes nothing."""
        reach = principal.access.authorize(Permission.QUEUE_DISPLAYS_MANAGE)
        await self._entitlements.require(QUEUE)
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            session = uow.session
            device = await _device(session, device_id, reach)
            presented = _code_hash(device.id, code)
            if (
                device.status != "pairing"
                or device.pairing_code_hash is None
                or device.pairing_expires_at is None
                or device.pairing_expires_at <= self._clock()
                or not hmac.compare_digest(device.pairing_code_hash, presented)
            ):
                raise ValidationProblem(
                    "The code is wrong or has expired. Check the code on the screen.",
                    [FieldProblem("/code", "code_invalid", "Enter the code the screen shows now.")],
                )
            device.status = "active"
            device.paired_at = self._clock()
            device.pairing_code_hash = None
            device.pairing_expires_at = None
            device.version += 1
            device.updated_by = principal.user_id
            await session.flush()
            self._write(session, PAIR, device, client)
            return _view(device)

    async def revoke(self, principal: StaffPrincipal, device_id: UUID, client: Client) -> None:
        """The screen's token stops working; revoking a revoked screen writes nothing."""
        reach = principal.access.authorize(Permission.QUEUE_DISPLAYS_MANAGE)
        await self._entitlements.require(QUEUE)
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            session = uow.session
            device = await _device(session, device_id, reach)
            if device.status == "revoked":
                return
            device.status = "revoked"
            device.device_token_hash = None
            device.pairing_code_hash = None
            device.pairing_expires_at = None
            device.version += 1
            device.updated_by = principal.user_id
            await session.flush()
            self._write(session, REVOKE, device, client)

    def _write(self, session: AsyncSession, action: str, device: DisplayDevice, client: Client) -> None:
        self._audit.write(
            session,
            AuditEntry(
                action=action,
                entity_type="display_device",
                entity_id=str(device.id),
                branch_id=device.branch_id,
                after={"status": device.status},
                args={
                    "device_id": str(device.id),
                    "branch_id": str(device.branch_id),
                    "rooms": list(device.rooms),
                },
                ip=client.ip,
                user_agent=client.user_agent,
            ),
        )
        log.info(action, device_id=str(device.id))


def _department_of(token: type[QueueToken]) -> ColumnElement[UUID | None]:
    """The token's department, or else its doctor's primary one; NULL when neither is known."""
    primary = (
        select(DoctorDepartment.department_id)
        .where(DoctorDepartment.doctor_id == token.doctor_id, DoctorDepartment.is_primary)
        .limit(1)
        .correlate(token)
        .scalar_subquery()
    )
    return func.coalesce(token.department_id, primary)


def _shown_on_screens() -> ColumnElement[bool]:
    """Whether a token may show on a public screen; anything not proven safe is left out (D-96, D-97).

    Shown only when none of the token's doctor's departments is sensitive at the token's branch, and either
    the token's department (its own, else the doctor's primary) is on the branch with `is_sensitive` false,
    or no department can be told and the branch marks no department sensitive (the user's decision of
    31 Dec 2026: such a branch has nothing to reveal). Each subquery has its own alias of branch_departments
    and correlates to queue_tokens only, so none re-checks another's row (the HIGH finding of d24ac29).
    """
    department = _department_of(QueueToken)
    known_safe, any_sensitive, doctor_sensitive = (aliased(BranchDepartment) for _ in range(3))
    safe_department = (
        select(known_safe.department_id)
        .where(
            known_safe.branch_id == QueueToken.branch_id,
            known_safe.department_id == department,
            known_safe.is_sensitive.is_(False),
        )
        .correlate(QueueToken)
        .exists()
    )
    branch_has_sensitive = (
        select(any_sensitive.department_id)
        .where(any_sensitive.branch_id == QueueToken.branch_id, any_sensitive.is_sensitive.is_(True))
        .correlate(QueueToken)
        .exists()
    )
    # A WHERE, not a JOIN: the tenant filter names an aliased JOIN target by its table, not its alias.
    doctor_is_sensitive = (
        select(DoctorDepartment.doctor_id)
        .where(
            doctor_sensitive.department_id == DoctorDepartment.department_id,
            DoctorDepartment.doctor_id == QueueToken.doctor_id,
            doctor_sensitive.branch_id == QueueToken.branch_id,
            doctor_sensitive.is_sensitive.is_(True),
        )
        .correlate(QueueToken)
        .exists()
    )
    return and_(~doctor_is_sensitive, or_(safe_department, and_(department.is_(None), ~branch_has_sensitive)))


async def _device(session: AsyncSession, device_id: UUID, reach: Reach) -> DisplayDevice:
    device = await session.scalar(
        select(DisplayDevice)
        .where(
            DisplayDevice.id == device_id,
            within(reach, branch=DisplayDevice.branch_id, department=DisplayDevice.department_id),
        )
        .with_for_update()
    )
    if device is None:
        raise NotFound("Screen not found.")
    return device
