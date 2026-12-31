"""Hospital and branch settings for staff (P2-S06-T03, E03-S10-T02, E09-S08-T02) and the effective-settings
port the other contexts read (P2-S06-T02).

A branch stores only what differs from the hospital; a key set to None is removed again ('Reset to hospital
default'). Both levels carry a row version for If-Match. A change is audited and announced as
`tenant.settings_changed` in its transaction, and drops this process's cached settings of the tenant at once;
other processes see it within the cache time of `ClinicSettingsService` (30 s, P2-S06-AC5).
"""

import copy
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, time
from typing import Any, Final, Protocol
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.channels.app.branch_routing import usable_central_queue
from clinic.db.models import ClinicSettings, StaffUser
from clinic.identity.app.access import HOSPITAL, Place, StaffPrincipal
from clinic.identity.domain.permissions import Permission
from clinic.org.infra.models import Branch
from clinic.platform.app.entitlements import Entitlements, FeatureState
from clinic.platform.contracts import ProfileVisibility
from clinic.platform.domain.settings import (
    BY_NAME,
    CENTRAL_QUEUE,
    CHAIN,
    CHANNELS,
    DOCUMENTS,
    JOURNEYS,
    ON_CALL_DOCTOR,
    QUEUE,
    RATING_SUMMARIES_PUBLIC,
    REGIONAL_LANGUAGES,
    REQUIRED_PROFILE_FIELDS,
    SCHEMA_VERSION,
    SHARE_RECORD_ACROSS_BRANCHES,
    Effective,
    branch_overrides,
    effective,
    locales_needing_regional,
    remove_path,
    set_path,
    tenant_values,
)
from clinic.platform.infra.models import BranchSettings, FeatureSwitch
from clinic.services.audit import record_change
from clinic.services.clinic_settings import ClinicSettingsService, ClinicSettingsView, columns_of
from clinic.shared.db.unit_of_work import SessionSource, UnitOfWork
from clinic.shared.errors import (
    Conflict,
    FieldProblem,
    NotFound,
    PreconditionFailed,
    ValidationProblem,
)
from clinic.shared.events import TENANT_SETTINGS_CHANGED
from clinic.shared.origin import Origin
from clinic.shared.outbox import DomainEvent
from clinic.shared.tenancy import current_tenant

log = structlog.get_logger(__name__)

# Free text and contact numbers: audit rows keep their hashes only, never the words (CTL-57).
TEXT_KEYS: Final = frozenset(
    {"clinic_name", "phone", "address", "staff_hours_text", "emergency.casualty_number", "emergency_phrases"}
)
AUDIT_ACTIONS: Final[Mapping[str, str]] = {
    "channels": "settings.channels.updated",
    "profiles": "settings.profiles.updated",
    "documents": "documents.settings_update",
}
DEFAULT_ACTION: Final = "settings.changed"
# A branch without a branch_settings row inherits everything; its first write creates version 2.
UNSAVED_VERSION: Final = 1


@dataclass(frozen=True, slots=True)
class SettingsPage:
    """What a settings screen shows: each value with its source, and the version for If-Match."""

    version: int
    branch_id: UUID | None
    values: Mapping[str, Effective]
    updated_at: datetime | None


class QueuedMessages(Protocol):
    """Messages already queued for patients on one channel, which would go out by the fallback instead."""

    async def count(self, session: AsyncSession, channel: str, branch_ids: Sequence[UUID] | None) -> int: ...


class TenantSettings:
    def __init__(
        self,
        sessions: SessionSource,
        cache: ClinicSettingsService,
        entitlements: Entitlements,
        queued: QueuedMessages,
        *,
        key_service: bool,
        security_log: Callable[..., Any] | None = None,
    ) -> None:
        self._sessions = sessions
        self._cache = cache
        self._entitlements = entitlements
        self._queued = queued
        self._key_service = key_service  # numbers can be sealed with their blind index
        self._security_log = security_log or log.warning

    # --- the port for other contexts ---

    async def effective_settings(self, branch_id: UUID | None = None) -> ClinicSettingsView:
        """The values a branch works with and where each comes from (`sources`); the hospital's without
        a branch."""
        return await self._cache.get(branch_id)

    async def feature_states(self) -> dict[str, FeatureState]:
        """Each feature switch of the plan: on, not in the plan, or turned off by the hospital's admin for
        every branch (P2-S07-AC2). A branch's own switch is not the hospital's state."""
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            off = set(
                (
                    await uow.session.scalars(
                        select(FeatureSwitch.feature_code).where(
                            FeatureSwitch.branch_id.is_(None), FeatureSwitch.enabled.is_(False)
                        )
                    )
                ).all()
            )
        return await self._entitlements.states(off)

    async def profile_visibility(self) -> ProfileVisibility:
        view = await self._cache.get()
        return ProfileVisibility(view.visible_profile_fields, RATING_SUMMARIES_PUBLIC)

    # --- staff ---

    async def tenant(self, principal: StaffPrincipal) -> SettingsPage:
        principal.access.authorize(Permission.SETTINGS_READ)
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            row = await _tenant_row(uow.session, lock=False)
        return _tenant_page(row)

    async def update_tenant(
        self,
        principal: StaffPrincipal,
        expected_version: int,
        changes: Mapping[str, object],
        origin: Origin,
        *,
        confirm_fallback: bool = False,
    ) -> SettingsPage:
        principal.access.authorize(Permission.SETTINGS_WRITE, HOSPITAL)
        if SHARE_RECORD_ACROSS_BRANCHES in changes:
            # A privacy decision for the chain (E01-S07-T04): a branch admin's settings.write is not enough.
            principal.access.authorize(Permission.ORGANISATION_MANAGE, HOSPITAL)
        ctx = current_tenant()
        async with UnitOfWork(self._sessions, ctx) as uow:
            row = await _tenant_row(uow.session, lock=True)
            if row.version != expected_version:
                raise PreconditionFailed(
                    "These settings were changed meanwhile. Please reload and try again."
                )
            before = tenant_values(columns_of(row), row.settings_doc)
            after = {**before, **changes}
            changed = sorted(name for name in changes if changes[name] != before[name])
            if not changed:
                return _tenant_page(row)
            _check_tenant(after)
            self._check_record_groups(before, after)
            await _check_central_queue(uow.session, changes)
            await self._check_plan(changes, after)
            overriding = await _branches_overriding(uow.session)
            for channel in _switched_off(before, after):
                keep_on = [branch for branch, keys in overriding.items() if f"channels.{channel}" in keys]
                await self._confirm_fallback(uow.session, channel, None, keep_on, confirm_fallback)
            doc = copy.deepcopy(row.settings_doc) if row.settings_doc else {}
            doc.setdefault("schema_version", SCHEMA_VERSION)
            for name in changed:
                key = BY_NAME[name]
                if key.column is not None:
                    setattr(row, key.column, after[name])
                else:
                    set_path(doc, name, after[name])
            row.settings_doc = doc
            row.version += 1
            row.updated_by = principal.user_id
            self._record(uow, principal, origin, "tenant", ctx.tenant_id, before, after, changed)
            await uow.session.flush()
            await uow.session.refresh(row, ["updated_at"])  # set by the database on update
            page = _tenant_page(row)
        self._cache.invalidate(ctx.tenant_id)
        return page

    def _check_record_groups(self, before: Mapping[str, object], after: Mapping[str, object]) -> None:
        """Separate records per legal entity need sealed numbers: without them a registration could not
        keep a number another group holds, and its refusal would tell that the number is there."""
        separating = before[SHARE_RECORD_ACROSS_BRANCHES] and not after[SHARE_RECORD_ACROSS_BRANCHES]
        if separating and not self._key_service:
            message = "Separate patient records per legal entity need the key service. Set it up first."
            raise ValidationProblem(
                message, [FieldProblem(f"/{SHARE_RECORD_ACROSS_BRANCHES}", "key_service_required", message)]
            )

    async def branch(self, principal: StaffPrincipal, branch_id: UUID, origin: Origin) -> SettingsPage:
        principal.access.authorize(Permission.SETTINGS_READ)
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            await self._branch(
                uow.session, principal, branch_id, Permission.SETTINGS_READ, origin, lock=False
            )
            row = await _tenant_row(uow.session, lock=False)
            stored = await _branch_row(uow.session, branch_id)
        return _branch_page(row, branch_id, stored)

    async def update_branch(
        self,
        principal: StaffPrincipal,
        branch_id: UUID,
        expected_version: int,
        changes: Mapping[str, object | None],
        origin: Origin,
        *,
        confirm_fallback: bool = False,
    ) -> SettingsPage:
        principal.access.authorize(Permission.SETTINGS_WRITE)
        ctx = current_tenant()
        async with UnitOfWork(self._sessions, ctx) as uow:
            await self._branch(
                uow.session, principal, branch_id, Permission.SETTINGS_WRITE, origin, lock=True
            )
            row = await _tenant_row(uow.session, lock=False)
            stored = await _branch_row(uow.session, branch_id)
            if (stored.version if stored else UNSAVED_VERSION) != expected_version:
                raise PreconditionFailed("This branch's settings were changed meanwhile. Please reload them.")
            not_overridable = sorted(name for name in changes if not BY_NAME[name].branch)
            if not_overridable:
                raise ValidationProblem(
                    "Only the hospital can change these settings.",
                    [
                        FieldProblem(_pointer(name), "not_overridable", "Set this for the whole hospital.")
                        for name in not_overridable
                    ],
                )
            hospital = tenant_values(columns_of(row), row.settings_doc)
            doc: dict[str, Any] = copy.deepcopy(stored.overrides_doc) if stored else {}
            before_overrides = branch_overrides(doc)
            before = {name: each.value for name, each in effective(hospital, before_overrides).items()}
            for name, value in changes.items():
                if value is None:
                    remove_path(doc, name)
                else:
                    set_path(doc, name, value)
            after_overrides = branch_overrides(doc)
            after = {name: each.value for name, each in effective(hospital, after_overrides).items()}
            changed = sorted(
                name
                for name in changes
                if before_overrides.get(name) != after_overrides.get(name) or before[name] != after[name]
            )
            if not changed:
                return _branch_page(row, branch_id, stored)
            _check_branch(after, hospital)
            await _check_on_call_doctor(uow.session, changes)
            await self._check_plan({name: after[name] for name in changed}, after)
            for channel in _switched_off(before, after):
                await self._confirm_fallback(uow.session, channel, [branch_id], [], confirm_fallback)
            doc["schema_version"] = SCHEMA_VERSION
            if stored is None:
                stored = BranchSettings(branch_id=branch_id, overrides_doc=doc, version=UNSAVED_VERSION + 1)
                stored.created_by = principal.user_id
                uow.session.add(stored)
            else:
                stored.overrides_doc = doc
                stored.version += 1
            stored.updated_by = principal.user_id
            self._record(uow, principal, origin, "branch", branch_id, before, after, changed)
            await uow.session.flush()
            await uow.session.refresh(stored, ["updated_at"])  # set by the database on insert or update
            page = _branch_page(row, branch_id, stored)
        self._cache.invalidate(ctx.tenant_id)
        return page

    # --- rules ---

    async def _branch(
        self,
        session: AsyncSession,
        principal: StaffPrincipal,
        branch_id: UUID,
        permission: Permission,
        origin: Origin,
        *,
        lock: bool,
    ) -> None:
        """The branch exists in this tenant and is within the person's reach, else 404 (P2-S06-AC4). The lock
        orders concurrent writers of one branch, so the first override row is created once."""
        query = select(Branch.id).where(Branch.id == branch_id)
        if lock:
            query = query.with_for_update()
        if await session.scalar(query) is None:
            self._security_log(
                "security.cross_tenant_denied",
                entity="branch",
                actor=str(principal.user_id),
                client_ip=origin.ip,
            )
            raise NotFound()
        principal.access.authorize(permission, Place(branch_id))

    async def _check_plan(self, changes: Mapping[str, object], after: Mapping[str, object]) -> None:
        """Regional languages are feature F10.regional (backend LLD 11.3); English and Hindi are in every
        plan. Channels are never gated. The travel buffer between branches is a chain's setting (F1.chain);
        the queue settings are the OPD queue's (F13); document settings are e-prescriptions' (F15), and the
        on-call doctor alone may also be set with care journeys (F17)."""
        if "roster.travel_buffer_minutes" in changes or SHARE_RECORD_ACROSS_BRANCHES in changes:
            await self._entitlements.require(CHAIN)
        if any(name.startswith("queue.") for name in changes):
            await self._entitlements.require(QUEUE)
        if any(BY_NAME[name].section == "documents" for name in changes) and not (
            set(changes) == {ON_CALL_DOCTOR} and JOURNEYS in await self._entitlements.enabled()
        ):
            await self._entitlements.require(DOCUMENTS)
        languages: list[str] = []
        if "default_language" in changes:
            languages.append(str(after["default_language"]))
        if "enabled_languages" in changes:
            languages.extend(str(each) for each in _as_list(after["enabled_languages"]))
        if locales_needing_regional(languages):
            await self._entitlements.require(REGIONAL_LANGUAGES)

    async def _confirm_fallback(
        self,
        session: AsyncSession,
        channel: str,
        branch_ids: Sequence[UUID] | None,
        keep_on: Sequence[UUID],
        confirmed: bool,
    ) -> None:
        """E03-S10-AC3: switching a channel off while messages wait for it needs the admin's confirmation."""
        if confirmed:
            return
        waiting = await self._queued.count(session, channel, branch_ids)
        if keep_on:
            waiting -= await self._queued.count(session, channel, keep_on)
        if waiting > 0:
            raise Conflict(
                f"{waiting} queued messages will use the fallback channel. Confirm to switch {channel} off.",
                reason="fallback_confirmation_required",
                channel=channel,
                queued_messages=waiting,
            )

    def _record(
        self,
        uow: UnitOfWork,
        principal: StaffPrincipal,
        origin: Origin,
        scope: str,
        target_id: UUID,
        before: Mapping[str, object],
        after: Mapping[str, object],
        changed: Sequence[str],
    ) -> None:
        by_action: dict[str, list[str]] = {}
        for name in changed:
            section = BY_NAME[name].section
            by_action.setdefault(AUDIT_ACTIONS.get(section, DEFAULT_ACTION), []).append(name)
        for action, names in by_action.items():
            record_change(
                uow.session,
                actor_id=principal.user_id,
                action=action,
                entity="clinic_settings" if scope == "tenant" else "branch_settings",
                entity_id=target_id,
                before={name: before[name] for name in names},
                after={name: after[name] for name in names},
                origin=origin,
                details={
                    "scope": scope,
                    "keys": names,
                    "changes": [
                        {
                            "key": name,
                            "before": _audit_value(before[name]),
                            "after": _audit_value(after[name]),
                        }
                        for name in names
                        if name not in TEXT_KEYS
                    ],
                },
            )
        for section in sorted({BY_NAME[name].section for name in changed}):
            uow.outbox.add(
                DomainEvent.of(
                    TENANT_SETTINGS_CHANGED,
                    target_id,
                    {"scope": scope, "target_id": target_id, "section": section},
                )
            )


def _pointer(name: str) -> str:
    return "/" + name.replace(".", "/")


def _as_list(value: object) -> list[object]:
    return list(value) if isinstance(value, list | tuple) else []


def _audit_value(value: object) -> object:
    if isinstance(value, list | tuple):
        return [str(each) for each in value]
    if isinstance(value, bool | int | str) or value is None:
        return value
    return str(value)


def _switched_off(before: Mapping[str, object], after: Mapping[str, object]) -> list[str]:
    return [
        channel
        for channel in CHANNELS
        if before[f"channels.{channel}"] is True and after[f"channels.{channel}"] is False
    ]


def _check_tenant(after: Mapping[str, object]) -> None:
    problems: list[FieldProblem] = []
    try:
        ZoneInfo(str(after["timezone"]))
    except ZoneInfoNotFoundError, ValueError:
        problems.append(
            FieldProblem("/timezone", "invalid_time_zone", "Use an IANA time zone, such as Asia/Kolkata.")
        )
    morning, afternoon = after["morning_end"], after["afternoon_end"]
    if isinstance(morning, time) and isinstance(afternoon, time) and morning >= afternoon:
        problems.append(
            FieldProblem(
                "/afternoon_end", "must_be_after_morning_end", "The afternoon must end after the morning."
            )
        )
    enabled = _as_list(after["enabled_languages"])
    if after["default_language"] not in enabled:
        problems.append(
            FieldProblem(
                "/default_language", "not_enabled", "Choose one of the hospital's enabled languages."
            )
        )
    hidden = sorted(REQUIRED_PROFILE_FIELDS - set(map(str, _as_list(after["profiles.visible_fields"]))))
    if hidden:
        problems.append(
            FieldProblem(
                "/profiles/visible_fields",
                "required_field_cannot_be_hidden",
                "Registration council and number are always shown: the doctor directory needs them.",
            )
        )
    if problems:
        raise ValidationProblem("Some settings are not valid. Nothing was saved.", problems)


async def _check_central_queue(session: AsyncSession, changes: Mapping[str, object]) -> None:
    """E01-S06-AC2: the queue must be this tenant's, active and of no branch."""
    chosen = changes.get(CENTRAL_QUEUE)
    if chosen is not None and not await usable_central_queue(session, UUID(str(chosen))):
        raise ValidationProblem(
            "Some settings are not valid. Nothing was saved.",
            [
                FieldProblem(
                    "/handoff_central_queue_id",
                    "not_a_central_queue",
                    "Choose an active work queue that belongs to no branch.",
                )
            ],
        )


async def _check_on_call_doctor(session: AsyncSession, changes: Mapping[str, object | None]) -> None:
    """E15-S07-AC2, E17-S07-AC2: an active staff account of this tenant with a doctor link."""
    chosen = changes.get(ON_CALL_DOCTOR)
    if chosen is None:
        return
    found = await session.scalar(
        select(StaffUser.id).where(
            StaffUser.id == UUID(str(chosen)), StaffUser.active.is_(True), StaffUser.doctor_id.is_not(None)
        )
    )
    if found is None:
        raise ValidationProblem(
            "Some settings are not valid. Nothing was saved.",
            [
                FieldProblem(
                    "/alerts_on_call_doctor_staff_user_id",
                    "not_a_doctor_account",
                    "Choose an active staff account that is linked to a doctor.",
                )
            ],
        )


def _check_branch(after: Mapping[str, object], hospital: Mapping[str, object]) -> None:
    if after["default_language"] not in _as_list(hospital["enabled_languages"]):
        raise ValidationProblem(
            "Some settings are not valid. Nothing was saved.",
            [
                FieldProblem(
                    "/default_language", "not_enabled", "Choose one of the hospital's enabled languages."
                )
            ],
        )


async def _tenant_row(session: AsyncSession, *, lock: bool) -> ClinicSettings:
    query = select(ClinicSettings).where(ClinicSettings.tenant_id == current_tenant().tenant_id)
    if lock:
        query = query.with_for_update()
    row = await session.scalar(query)
    if row is None:
        raise NotFound("This hospital has no settings yet.")
    return row


async def _branch_row(session: AsyncSession, branch_id: UUID) -> BranchSettings | None:
    return await session.scalar(select(BranchSettings).where(BranchSettings.branch_id == branch_id))


async def _branches_overriding(session: AsyncSession) -> dict[UUID, set[str]]:
    rows = await session.execute(select(BranchSettings.branch_id, BranchSettings.overrides_doc))
    return {branch_id: set(branch_overrides(doc or {})) for branch_id, doc in rows.all()}


def _tenant_page(row: ClinicSettings) -> SettingsPage:
    values = tenant_values(columns_of(row), row.settings_doc)
    return SettingsPage(row.version, None, effective(values, {}), row.updated_at)


def _branch_page(row: ClinicSettings, branch_id: UUID, stored: BranchSettings | None) -> SettingsPage:
    values = tenant_values(columns_of(row), row.settings_doc)
    overrides = branch_overrides(stored.overrides_doc) if stored else {}
    return SettingsPage(
        stored.version if stored else UNSAVED_VERSION,
        branch_id,
        effective(values, overrides),
        stored.updated_at if stored else None,
    )
