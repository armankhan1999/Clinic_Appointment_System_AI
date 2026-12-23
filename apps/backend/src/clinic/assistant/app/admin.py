"""What hospital administrators manage of the assistant (E10-S12-T02, P6-S08-T03, E10-S11-T06, P6-S07-T04).

- Settings: the `assistant` section of `clinic_settings.settings_doc` (switch, languages, handoff hours). It
  cannot be switched on without an emergency number (E10-S12-AC1); a regional language needs the plan
  feature (E10-S06-AC1). The emergency number and phrases stay in the tenant settings (`PATCH
  /tenant/settings`), which the chat reads on its next message.
- The AI switch: `platform.set_tenant_ai_enabled` for the tenant in context, with a reason to switch off and a
  second factor proven within the step-up window; audited as `ai.kill_switch_changed`. This process drops its
  cached state at once, the others within 60 s (NFR-AI-4).
- Usage: `ai_usage` by the hospital's day, channel and purpose, from the tenant's own rows only (RLS).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Final

import structlog
from sqlalchemy import DateTime, func, literal, select

from clinic.assistant.contracts import AiGate
from clinic.assistant.domain.errors import LanguageNotCertified
from clinic.assistant.domain.settings import (
    SECTION,
    AssistantSettings,
    HandoffHours,
    added_regional,
    checked_handoff_hours,
    checked_languages,
    require_number_to_enable,
    section_doc,
    section_of,
    uncertified,
)
from clinic.assistant.infra.ai_state import runtime_query, set_ai_enabled
from clinic.assistant.infra.models import AgentRun, AiUsage
from clinic.channels.infra.models import Conversation
from clinic.db.models import ClinicSettings
from clinic.identity.app.access import HOSPITAL, StaffPrincipal
from clinic.identity.domain.permissions import Permission
from clinic.platform.app.entitlements import Entitlements
from clinic.platform.domain.settings import REGIONAL_LANGUAGES
from clinic.services.availability import utc_now
from clinic.shared.db.unit_of_work import SessionSource, UnitOfWork
from clinic.shared.errors import FieldProblem, NotFound, PreconditionFailed, StepUpRequired, ValidationProblem
from clinic.shared.events import TENANT_SETTINGS_CHANGED
from clinic.shared.origin import Origin
from clinic.shared.outbox import DomainEvent
from clinic.shared.ports import AuditEntry, AuditWriter
from clinic.shared.tenancy import current_tenant

log = structlog.get_logger(__name__)

MAX_USAGE_DAYS: Final = 92
MAX_REASON_CHARS: Final = 500


@dataclass(frozen=True, slots=True)
class SettingsView:
    settings: AssistantSettings
    emergency_number: str
    emergency_phrase_count: int
    version: int


@dataclass(frozen=True, slots=True)
class SettingsPatch:
    enabled: bool | None = None
    languages: tuple[str, ...] | None = None
    handoff_hours: tuple[str, tuple[str, ...], time, time] | None = None  # time zone, days, start, end


@dataclass(frozen=True, slots=True)
class SwitchView:
    ai_enabled: bool


@dataclass(frozen=True, slots=True)
class UsageRow:
    day: date
    channel: str
    purpose: str
    calls: int
    tokens_in: int
    tokens_out: int
    conversations: int
    cost_paise: int


class AssistantAdmin:
    def __init__(
        self,
        sessions: SessionSource,
        audit: AuditWriter,
        entitlements: Entitlements,
        gate: AiGate,
        platform_schema: str,
        *,
        step_up_max_age: timedelta,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self._sessions = sessions
        self._audit = audit
        self._entitlements = entitlements
        self._gate = gate
        self._schema = platform_schema
        self._step_up_max_age = step_up_max_age
        self._clock = clock

    # --- settings (E10-S12-T02) ---

    async def settings(self, principal: StaffPrincipal) -> SettingsView:
        principal.access.authorize(Permission.ASSISTANT_SETTINGS_MANAGE, HOSPITAL)
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            return _view(await _settings_row(uow, lock=False))

    async def update_settings(
        self, principal: StaffPrincipal, patch: SettingsPatch, origin: Origin, expected_version: int
    ) -> SettingsView:
        principal.access.authorize(Permission.ASSISTANT_SETTINGS_MANAGE, HOSPITAL)
        languages = checked_languages(patch.languages) if patch.languages is not None else None
        hours = checked_handoff_hours(*patch.handoff_hours) if patch.handoff_hours is not None else None
        ctx = current_tenant()
        async with UnitOfWork(self._sessions, ctx) as uow:
            row = await _settings_row(uow, lock=True)
            if row.version != expected_version:
                raise PreconditionFailed()
            before = section_of(row.settings_doc)
            if languages is not None and (added := added_regional(before.languages, languages)):
                # Checked before any write; the answer may come from a second connection. The plan first
                # (403), then the language's evaluation (409, E10-S06-AC2, AC3).
                await self._entitlements.require(REGIONAL_LANGUAGES)
                if missing := uncertified(added):
                    raise LanguageNotCertified(
                        f"{', '.join(missing)} cannot be turned on until its evaluation has passed."
                    )
            after = AssistantSettings(
                enabled=before.enabled if patch.enabled is None else patch.enabled,
                languages=before.languages if languages is None else languages,
                handoff_hours=before.handoff_hours if hours is None else hours,
            )
            require_number_to_enable(after.enabled, row.emergency_number)
            stored = row.settings_doc.get(SECTION)
            row.settings_doc = {
                **row.settings_doc,
                SECTION: section_doc(after, stored if isinstance(stored, dict) else None),
            }
            row.updated_by = principal.user_id
            row.version += 1
            uow.outbox.add(
                DomainEvent.of(
                    TENANT_SETTINGS_CHANGED,
                    ctx.tenant_id,
                    {"scope": "tenant", "target_id": ctx.tenant_id, "section": SECTION},
                )
            )
            self._audit.write(
                uow.session,
                AuditEntry(
                    action="settings.assistant.updated",
                    entity_type="clinic_settings",
                    entity_id=str(ctx.tenant_id),
                    before=_audit_doc(before),
                    after=_audit_doc(after),
                    ip=origin.ip,
                    user_agent=origin.user_agent,
                ),
            )
            log.info("assistant_settings_updated", enabled=after.enabled, languages=list(after.languages))
            return _view(row)

    # --- the AI switch (P6-S08-T03) ---

    async def switch_state(self, principal: StaffPrincipal) -> SwitchView:
        principal.access.authorize(Permission.ASSISTANT_SETTINGS_MANAGE, HOSPITAL)
        ctx = current_tenant()
        async with UnitOfWork(self._sessions, ctx) as uow:
            row = (await uow.session.execute(runtime_query(self._schema, ctx))).one_or_none()
        if row is None:
            raise NotFound()
        return SwitchView(bool(row.ai_enabled))

    async def set_switch(
        self, principal: StaffPrincipal, enabled: bool, reason: str | None, origin: Origin
    ) -> SwitchView:
        principal.access.authorize(Permission.ASSISTANT_SETTINGS_MANAGE, HOSPITAL)
        reason = (reason or "").strip() or None
        if not enabled and reason is None:
            raise ValidationProblem(
                "Say why AI is being switched off.",
                [FieldProblem("/reason", "required", "Give a reason of up to 500 characters.")],
            )
        if reason is not None and len(reason) > MAX_REASON_CHARS:
            raise ValidationProblem(
                "The reason is too long.",
                [FieldProblem("/reason", "too_long", "Give a reason of up to 500 characters.")],
            )
        ctx = current_tenant()
        async with UnitOfWork(self._sessions, ctx) as uow:
            await self._require_fresh_sign_in(uow, principal)
            before = await set_ai_enabled(
                uow, self._schema, enabled=enabled, reason=reason, actor=f"staff:{principal.user_id}"
            )
            self._audit.write(
                uow.session,
                AuditEntry(
                    action="ai.kill_switch_changed",
                    entity_type="tenant_controls",
                    entity_id=str(ctx.tenant_id),
                    before={"ai_enabled": before},
                    after={"ai_enabled": enabled},
                    # The reason is free text; the platform row keeps it, the audit row its length only.
                    args={"reason_chars": len(reason or "")},
                    ip=origin.ip,
                    user_agent=origin.user_agent,
                ),
            )
        self._gate.invalidate(ctx.tenant_id)
        log.warning("ai_switch_changed", ai_enabled=enabled, was=before)
        return SwitchView(enabled)

    async def _require_fresh_sign_in(self, uow: UnitOfWork, principal: StaffPrincipal) -> None:
        facts = principal.session
        proofs = [at for at in (facts.mfa_at, facts.reauth_at) if at] if facts else []
        now: datetime | None = await uow.session.scalar(select(func.now())) if proofs else None
        if not proofs or now is None or now - max(proofs) > self._step_up_max_age:
            raise StepUpRequired("Please sign in again to switch AI on or off.")

    # --- usage (E10-S11-T06, P6-S07-T04) ---

    async def usage(self, principal: StaffPrincipal, start: date, end: date) -> tuple[UsageRow, ...]:
        principal.access.authorize(Permission.ASSISTANT_USAGE_READ, HOSPITAL)
        if end < start or (end - start).days >= MAX_USAGE_DAYS:
            raise ValidationProblem(
                "Choose a range of up to 92 days.",
                [
                    FieldProblem(
                        "/to", "out_of_range", "The end must be on or after the start, at most 92 days."
                    )
                ],
            )
        ctx = current_tenant()
        async with UnitOfWork(self._sessions, ctx) as uow:
            zone = (await uow.session.execute(runtime_query(self._schema, ctx))).one_or_none()
            tz = zone.timezone if zone is not None else "Asia/Kolkata"
            day = func.date(func.timezone(tz, AiUsage.created_at)).label("day")
            channel = func.coalesce(Conversation.channel, literal("staff")).label("channel")
            first = func.timezone(tz, func.cast(literal(start.isoformat()), DateTime(timezone=False)))
            last = func.timezone(
                tz, func.cast(literal((end + timedelta(days=1)).isoformat()), DateTime(timezone=False))
            )
            rows = (
                await uow.session.execute(
                    select(
                        day,
                        channel,
                        AiUsage.purpose,
                        func.count(),
                        func.coalesce(func.sum(AiUsage.tokens_in), 0),
                        func.coalesce(func.sum(AiUsage.tokens_out), 0),
                        func.count(func.distinct(AiUsage.thread_id)),
                        func.coalesce(func.sum(AiUsage.cost_paise), 0),
                    )
                    .select_from(AiUsage)
                    .outerjoin(AgentRun, AgentRun.id == AiUsage.agent_run_id)
                    .outerjoin(Conversation, Conversation.id == AgentRun.conversation_id)
                    .where(AiUsage.created_at >= first, AiUsage.created_at < last)
                    .group_by(day, channel, AiUsage.purpose)
                    .order_by(day, channel, AiUsage.purpose)
                )
            ).all()
        return tuple(UsageRow(r[0], r[1], r[2], r[3], r[4], r[5], r[6], r[7]) for r in rows)


async def _settings_row(uow: UnitOfWork, *, lock: bool) -> ClinicSettings:
    query = select(ClinicSettings)
    row = await uow.session.scalar(query.with_for_update() if lock else query)
    if row is None:
        raise NotFound()
    return row


def _view(row: ClinicSettings) -> SettingsView:
    return SettingsView(
        section_of(row.settings_doc), row.emergency_number, len(row.emergency_phrases), row.version
    )


def _audit_doc(settings: AssistantSettings) -> dict[str, object]:
    hours: HandoffHours = settings.handoff_hours
    return {
        "enabled": settings.enabled,
        "languages": list(settings.languages),
        "handoff_days": list(hours.days),
        "handoff_start": hours.start.isoformat(timespec="minutes"),
        "handoff_end": hours.end.isoformat(timespec="minutes"),
        "time_zone": hours.time_zone,
    }
