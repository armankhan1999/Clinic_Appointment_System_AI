"""Cashless-insurance cases and their timeline (E20-S06-T02, E20-S05-T01 desk steps; backend LLD 7.3
api-estimates /insurance-cases).

A case belongs to a branch: `insurance.manage` there is needed to open, read or record on it, and a case
outside the caller's reach, or another tenant's, is 404. A case copies its payer's checklist when it opens.

Each step is stored with this server's clock in UTC, never a time from the client, and is never changed
(template T5). A correction is a new event naming the step it voids, with a reason (422 without one); the
case then reads the latest step of each kind that no correction voided. Recording a pre-authorisation request
sets the `irdai_preauth_1h` timer and recording Final authorisation requested the `irdai_discharge_3h` timer,
in the step's transaction; the decision, the approval or a correction of the request cancels it
(`estimates.app.clock`). Every step and correction is audited.
"""

import json
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Final, Literal
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.db.models import ClinicSettings, Organisation, Patient, StaffUser
from clinic.estimates.app.clock import rearm_timers
from clinic.estimates.app.scope import patient_problem
from clinic.estimates.domain.insurance import (
    CLOSED_STATUSES,
    OUTCOME_STATUS,
    STEP_STATUS,
    ClockState,
    Outcome,
    PayerItem,
    StepEvent,
    StepRecord,
    discharge_clock,
    items_of,
    live_steps,
    preauth_clock,
    step_refusal,
)
from clinic.estimates.infra.models import InsuranceCase, InsuranceCaseEvent, Payer
from clinic.estimates.infra.references import allocate_reference
from clinic.estimates.infra.timeline_pdf import TimelineContent, TimelineStep, render_timeline
from clinic.identity.app.access import Place, StaffPrincipal
from clinic.identity.domain.permissions import Permission
from clinic.identity.infra.scoping import within
from clinic.org.infra.models import Branch
from clinic.platform.app.entitlements import Entitlements
from clinic.services.availability import utc_now
from clinic.shared.api.idempotency import claim, complete
from clinic.shared.api.pagination import CursorPage, Cursors
from clinic.shared.crypto import Crypto, Field
from clinic.shared.crypto.keys import TenantKeys
from clinic.shared.db.unit_of_work import SessionSource, UnitOfWork
from clinic.shared.errors import Conflict, FieldProblem, NotFound, ValidationProblem
from clinic.shared.ports import AuditEntry, AuditWriter
from clinic.shared.tenancy import current_tenant

FEATURE: Final = "F20"
OPEN_SCOPE: Final = "insurance_cases.open"
EVENT_SCOPE: Final = "insurance_cases.events"
POLICY_NUMBER: Final = Field("insurance_cases", "policy_number_ct")
MEMBER_ID: Final = Field("insurance_cases", "member_id_ct")
NOTE: Final = Field("insurance_case_events", "note_ct")
CASE_COUNTER: Final = "insurance_case"
DEFAULT_TIMEZONE: Final = "Asia/Kolkata"
STEP_LABELS: Final = {
    "documents_complete": "Documents complete",
    "preauth_submitted": "Pre-authorisation requested",
    "preauth_decided": "Pre-authorisation decided",
    "enhancement_requested": "Enhancement requested",
    "final_auth_requested": "Final authorisation requested",
    "final_approved": "Final approved",
    "discharged": "Discharged",
    "status_note": "Status note",
    "correction": "Correction",
}

type CaseFilter = Literal["open", "all"]


@dataclass(frozen=True, slots=True)
class ClockView:
    started_at: datetime
    stopped_at: datetime | None
    limit_minutes: int
    elapsed_minutes: int
    over: bool


@dataclass(frozen=True, slots=True)
class CaseView:
    id: uuid.UUID
    reference: str
    patient_id: uuid.UUID
    patient_name: str
    branch_id: uuid.UUID
    branch_name: str
    payer_id: uuid.UUID
    payer_name: str
    admission_ref: str | None
    is_emergency: bool
    policy_number_last4: str | None
    status: str
    preauth_clock: ClockView | None
    discharge_clock: ClockView | None
    discharge_auth_requested_at: datetime | None
    created_at: datetime
    version: int


@dataclass(frozen=True, slots=True)
class StepView:
    id: uuid.UUID
    event: str
    recorded_at: datetime
    source: str
    actor: str  # "desk: <name>" or "HIS"; never a raw id
    outcome: str | None
    note: str | None
    corrects_event_id: uuid.UUID | None
    reason: str | None
    voided: bool


@dataclass(frozen=True, slots=True)
class CaseDetail:
    case: CaseView
    checklist: tuple[PayerItem, ...]
    steps: tuple[StepView, ...]


@dataclass(frozen=True, slots=True)
class NewCase:
    patient_id: uuid.UUID
    branch_id: uuid.UUID
    payer_id: uuid.UUID
    admission_ref: str | None = None
    is_emergency: bool = False
    policy_number: str | None = None
    member_id: str | None = None


@dataclass(frozen=True, slots=True)
class NewStep:
    event: StepEvent | Literal["correction"]
    outcome: Outcome | None = None
    note: str | None = None
    corrects_event_id: uuid.UUID | None = None
    reason: str | None = None


@dataclass(frozen=True, slots=True)
class Recorded:
    detail: CaseDetail
    replayed: bool


def _clock_view(state: ClockState | None, now: datetime) -> ClockView | None:
    if state is None:
        return None
    return ClockView(
        state.started_at,
        state.stopped_at,
        int(state.limit.total_seconds() // 60),
        int(state.elapsed(now).total_seconds() // 60),
        state.over(now),
    )


def _records(rows: Sequence[InsuranceCaseEvent]) -> list[StepRecord]:
    return [StepRecord(r.id, r.event, r.recorded_at, r.corrects_event_id) for r in rows]


def last4(value: str) -> str | None:
    tail = "".join(char for char in value if char.isascii() and char.isalnum())[-4:]
    return tail if len(tail) == 4 else None


class InsuranceCases:
    def __init__(
        self,
        router: SessionSource,
        entitlements: Entitlements,
        audit: AuditWriter,
        crypto: Crypto,
        cursors: Cursors,
        *,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self._router = router
        self._entitlements = entitlements
        self._audit = audit
        self._crypto = crypto
        self._cursors = cursors
        self._clock = clock

    async def open(self, principal: StaffPrincipal, new: NewCase, key: str) -> Recorded:
        await self._entitlements.require(FEATURE)
        principal.access.authorize(Permission.INSURANCE_MANAGE, Place(new.branch_id))
        body = {
            "patient_id": new.patient_id,
            "branch_id": new.branch_id,
            "payer_id": new.payer_id,
            "admission_ref": new.admission_ref,
            "is_emergency": new.is_emergency,
            "policy": None if new.policy_number is None else last4(new.policy_number),
        }
        async with UnitOfWork(self._router, current_tenant()) as uow:
            session = uow.session
            replay = await claim(
                session, scope=OPEN_SCOPE, key=key, actor=f"staff:{principal.user_id}", body=body
            )
            if replay is not None and replay.resource_id is not None:
                return Recorded(await self._detail(uow, principal, replay.resource_id), True)
            problems: list[FieldProblem] = []
            if await session.scalar(select(Branch.id).where(Branch.id == new.branch_id)) is None:
                problems.append(FieldProblem("/branch_id", "not_found", "No such branch."))
            elif (found := await patient_problem(session, new.patient_id, new.branch_id)) is not None:
                problems.append(found)
            payer = await session.scalar(select(Payer).where(Payer.id == new.payer_id))
            if payer is None or payer.status != "active":
                problems.append(FieldProblem("/payer_id", "not_active", "Choose an active payer."))
            if new.policy_number is not None and last4(new.policy_number) is None:
                problems.append(FieldProblem("/policy_number", "too_short", "Enter the full policy number."))
            if problems or payer is None:
                raise ValidationProblem("The case could not be opened. Nothing was saved.", problems)
            case_id = uuid.uuid7()
            row = InsuranceCase(
                id=case_id,
                reference=await allocate_reference(session, CASE_COUNTER),
                patient_id=new.patient_id,
                branch_id=new.branch_id,
                payer_id=payer.id,
                admission_ref=new.admission_ref,
                is_emergency=new.is_emergency,
                checklist_doc=dict(payer.checklist_doc),
                created_by=principal.user_id,
                updated_by=principal.user_id,
            )
            if new.policy_number is not None or new.member_id is not None:
                keys = await self._crypto.keys(uow.context)
                if new.policy_number is not None:
                    sealed = keys.seal(POLICY_NUMBER, case_id, new.policy_number)
                    row.policy_number_ct, row.enc_key_version = sealed.ciphertext, sealed.key_version
                    row.policy_number_last4 = last4(new.policy_number)
                if new.member_id is not None:
                    sealed = keys.seal(MEMBER_ID, case_id, new.member_id)
                    row.member_id_ct, row.enc_key_version = sealed.ciphertext, sealed.key_version
            session.add(row)
            await session.flush()
            self._audit.write(
                session,
                AuditEntry(
                    "insurance.case_open",
                    "insurance_cases",
                    str(case_id),
                    patient_id=new.patient_id,
                    branch_id=new.branch_id,
                    args={"payer_id": str(payer.id), "is_emergency": new.is_emergency},
                ),
            )
            await complete(
                session,
                scope=OPEN_SCOPE,
                key=key,
                status=201,
                resource_type="insurance_cases",
                resource_id=case_id,
            )
            return Recorded(await self._detail(uow, principal, case_id), False)

    async def find(
        self, principal: StaffPrincipal, which: CaseFilter, cursor: str | None, limit: int
    ) -> CursorPage[CaseView]:
        await self._entitlements.require(FEATURE)
        reach = principal.access.authorize(Permission.INSURANCE_MANAGE)
        async with UnitOfWork(self._router, current_tenant()) as uow:
            query = select(InsuranceCase).where(
                within(reach, branch=InsuranceCase.branch_id, department=None)
            )
            if which == "open":
                query = query.where(InsuranceCase.status.not_in(CLOSED_STATUSES))
            if cursor is not None:
                query = query.where(InsuranceCase.id < self._cursors.decode(cursor))
            rows = (await uow.session.scalars(query.order_by(InsuranceCase.id.desc()).limit(limit + 1))).all()
            views = await self._views(uow.session, rows)
            return self._cursors.page(views, limit, [r.id for r in rows])

    async def get(self, principal: StaffPrincipal, case_id: uuid.UUID) -> CaseDetail:
        await self._entitlements.require(FEATURE)
        async with UnitOfWork(self._router, current_tenant()) as uow:
            return await self._detail(uow, principal, case_id)

    async def timeline_pdf(self, principal: StaffPrincipal, case_id: uuid.UUID) -> tuple[str, bytes]:
        """The case number and the timeline PDF (E20-S06-AC4); the export is audited."""
        await self._entitlements.require(FEATURE)
        async with UnitOfWork(self._router, current_tenant()) as uow:
            detail = await self._detail(uow, principal, case_id)
            session = uow.session
            hospital = await session.scalar(select(Organisation.display_name)) or ""
            zone = ZoneInfo(await session.scalar(select(ClinicSettings.timezone)) or DEFAULT_TIMEZONE)
            numbers = {step.id: index for index, step in enumerate(detail.steps, start=1)}
            steps = [
                TimelineStep(
                    STEP_LABELS.get(step.event, step.event),
                    step.recorded_at,
                    step.source,
                    step.actor,
                    _detail_line(step, numbers),
                    step.voided,
                )
                for step in detail.steps
            ]
            case = detail.case
            self._audit.write(
                session,
                AuditEntry(
                    "insurance.timeline_export",
                    "insurance_cases",
                    str(case.id),
                    patient_id=case.patient_id,
                    branch_id=case.branch_id,
                    args={"steps": len(steps)},
                ),
            )
            content = TimelineContent(
                hospital,
                case.branch_name,
                case.reference,
                case.payer_name,
                case.status,
                zone,
                steps,
                self._clock(),
            )
            return case.reference, render_timeline(content)

    async def record(
        self, principal: StaffPrincipal, case_id: uuid.UUID, step: NewStep, key: str
    ) -> Recorded:
        """A desk step or a correction. The time is this server's, taken here."""
        await self._entitlements.require(FEATURE)
        principal.access.authorize(Permission.INSURANCE_MANAGE)
        _check_step(step)
        body = {
            "event": step.event,
            "outcome": step.outcome,
            "note": step.note,
            "corrects_event_id": step.corrects_event_id,
            "reason": step.reason,
        }
        async with UnitOfWork(self._router, current_tenant()) as uow:
            session = uow.session
            row = await session.scalar(
                select(InsuranceCase).where(InsuranceCase.id == case_id).with_for_update()
            )
            if row is None:
                raise NotFound()
            principal.access.authorize(Permission.INSURANCE_MANAGE, Place(row.branch_id))
            scope = f"{EVENT_SCOPE}:{case_id}"
            replay = await claim(session, scope=scope, key=key, actor=f"staff:{principal.user_id}", body=body)
            if replay is not None:
                return Recorded(await self._detail(uow, principal, case_id), True)
            event_id = await self._append(uow, row, step, source="desk", actor=f"staff:{principal.user_id}")
            row.updated_by = principal.user_id
            await session.flush()
            await complete(
                session,
                scope=scope,
                key=key,
                status=201,
                resource_type="insurance_case_events",
                resource_id=event_id,
            )
            return Recorded(await self._detail(uow, principal, case_id), False)

    async def _append(
        self, uow: UnitOfWork, row: InsuranceCase, step: NewStep, *, source: str, actor: str
    ) -> uuid.UUID:
        """The one write path of a step, for the desk now and the HIS sync later (E04-S03-T04)."""
        session = uow.session
        if row.status in CLOSED_STATUSES:
            raise Conflict("This case is closed. Its timeline can no longer change.")
        events = (
            await session.scalars(
                select(InsuranceCaseEvent).where(InsuranceCaseEvent.insurance_case_id == row.id)
            )
        ).all()
        records = _records(events)
        if step.event == "correction":
            target = next((e for e in events if e.id == step.corrects_event_id), None)
            live = {r.id for r in live_steps(records)}
            if target is None or target.event == "correction":
                raise ValidationProblem(
                    "Choose a step of this case to correct.",
                    [FieldProblem("/corrects_event_id", "not_found", "No such step on this case.")],
                )
            if target.id not in live:
                raise Conflict("That step was already corrected.")
        elif (refusal := step_refusal(records, step.event)) is not None:
            raise Conflict(refusal)
        now = self._clock()
        event_id = uuid.uuid7()
        keys = await self._crypto.keys(uow.context)
        outcomes = _outcomes(events, keys)
        if step.outcome is not None:
            outcomes[event_id] = step.outcome
        added = InsuranceCaseEvent(
            id=event_id,
            insurance_case_id=row.id,
            event=step.event,
            recorded_at=now,
            source=source,
            actor=actor,
            corrects_event_id=step.corrects_event_id,
            reason=step.reason,
        )
        if step.note is not None or step.outcome is not None:
            note = json.dumps({"outcome": step.outcome, "text": step.note}, ensure_ascii=False)
            sealed = keys.seal(NOTE, event_id, note)
            added.note_ct, added.enc_key_version = sealed.ciphertext, sealed.key_version
        session.add(added)
        after = [*records, StepRecord(event_id, step.event, now, step.corrects_event_id)]
        before_status = row.status
        row.status = _status_after(after, outcomes)
        row.version += 1
        await session.flush()
        await rearm_timers(uow, row.id, row.branch_id, after)
        self._audit.write(
            session,
            AuditEntry(
                "insurance.case_correct" if step.event == "correction" else "insurance.case_step",
                "insurance_cases",
                str(row.id),
                patient_id=row.patient_id,
                branch_id=row.branch_id,
                before={"status": before_status},
                after={"status": row.status},
                args={
                    "event": step.event,
                    "event_id": str(event_id),
                    "source": source,
                    "outcome": step.outcome,
                    "corrects_event_id": None
                    if step.corrects_event_id is None
                    else str(step.corrects_event_id),
                },
            ),
        )
        return event_id

    async def _detail(self, uow: UnitOfWork, principal: StaffPrincipal, case_id: uuid.UUID) -> CaseDetail:
        session = uow.session
        row = await session.scalar(select(InsuranceCase).where(InsuranceCase.id == case_id))
        if row is None:
            raise NotFound()
        principal.access.authorize(Permission.INSURANCE_MANAGE, Place(row.branch_id))
        [view] = await self._views(session, [row])
        events = (
            await session.scalars(
                select(InsuranceCaseEvent)
                .where(InsuranceCaseEvent.insurance_case_id == case_id)
                .order_by(InsuranceCaseEvent.recorded_at, InsuranceCaseEvent.id)
            )
        ).all()
        live = {r.id for r in live_steps(_records(events))}
        names = await _actor_names(session, events)
        keys = await self._crypto.keys(uow.context) if any(e.note_ct for e in events) else None
        steps = tuple(_step_view(e, live, names, keys) for e in events)
        return CaseDetail(view, items_of(row.checklist_doc), steps)

    async def _views(self, session: AsyncSession, rows: Sequence[InsuranceCase]) -> list[CaseView]:
        if not rows:
            return []
        ids = [r.id for r in rows]
        patients = dict(
            (
                await session.execute(
                    select(Patient.id, Patient.full_name).where(Patient.id.in_({r.patient_id for r in rows}))
                )
            ).all()
        )
        branches = dict(
            (
                await session.execute(
                    select(Branch.id, Branch.name).where(Branch.id.in_({r.branch_id for r in rows}))
                )
            ).all()
        )
        payers = dict(
            (
                await session.execute(
                    select(Payer.id, Payer.name).where(Payer.id.in_({r.payer_id for r in rows}))
                )
            ).all()
        )
        events = (
            await session.scalars(
                select(InsuranceCaseEvent).where(InsuranceCaseEvent.insurance_case_id.in_(ids))
            )
        ).all()
        by_case: dict[uuid.UUID, list[StepRecord]] = {}
        for event in events:
            by_case.setdefault(event.insurance_case_id, []).append(
                StepRecord(event.id, event.event, event.recorded_at, event.corrects_event_id)
            )
        now = self._clock()
        views: list[CaseView] = []
        for row in rows:
            records = by_case.get(row.id, [])
            discharge = discharge_clock(records)
            views.append(
                CaseView(
                    row.id,
                    row.reference,
                    row.patient_id,
                    patients.get(row.patient_id) or "",
                    row.branch_id,
                    branches.get(row.branch_id, ""),
                    row.payer_id,
                    payers.get(row.payer_id, ""),
                    row.admission_ref,
                    row.is_emergency,
                    row.policy_number_last4,
                    row.status,
                    _clock_view(preauth_clock(records), now),
                    _clock_view(discharge, now),
                    None if discharge is None else discharge.started_at,
                    row.created_at,
                    row.version,
                )
            )
        return views


def _detail_line(step: StepView, numbers: dict[uuid.UUID, int]) -> str | None:
    parts: list[str] = []
    if step.outcome is not None:
        parts.append(f"Outcome: {step.outcome}")
    if step.corrects_event_id is not None:
        parts.append(f"Corrects step {numbers.get(step.corrects_event_id, '?')}. Reason: {step.reason or ''}")
    if step.note:
        parts.append(f"Note: {step.note}")
    return " ".join(parts) or None


def _check_step(step: NewStep) -> None:
    problems: list[FieldProblem] = []
    if step.event == "correction":
        if step.corrects_event_id is None:
            problems.append(FieldProblem("/corrects_event_id", "required", "Choose the step to correct."))
        if step.reason is None or not step.reason.strip():
            problems.append(FieldProblem("/reason", "required", "Give the reason for the correction."))
    elif step.corrects_event_id is not None or step.reason is not None:
        problems.append(FieldProblem("/reason", "not_allowed", "Only a correction takes a reason."))
    if step.event == "preauth_decided" and step.outcome is None:
        problems.append(FieldProblem("/outcome", "required", "Choose approved or rejected."))
    if step.event != "preauth_decided" and step.outcome is not None:
        problems.append(FieldProblem("/outcome", "not_allowed", "Only a decision has an outcome."))
    if problems:
        raise ValidationProblem("The step could not be recorded. Nothing was saved.", problems)


def _status_after(records: Sequence[StepRecord], outcomes: dict[uuid.UUID, str]) -> str:
    """The status the live steps lead to, so a correction can take it back; a decision's comes from its
    outcome. Settlement is not a step here."""
    status = "collecting_documents"
    for step in live_steps(records):
        if step.event == "preauth_decided":
            status = OUTCOME_STATUS.get(outcomes.get(step.id, ""), status)
        else:
            status = STEP_STATUS.get(step.event, status)
    return status


def _outcomes(events: Sequence[InsuranceCaseEvent], keys: TenantKeys) -> dict[uuid.UUID, str]:
    found: dict[uuid.UUID, str] = {}
    for event in events:
        if event.event == "preauth_decided" and event.note_ct is not None:
            outcome = json.loads(keys.open_text(NOTE, event.id, event.note_ct)).get("outcome")
            if isinstance(outcome, str):
                found[event.id] = outcome
    return found


async def _actor_names(session: AsyncSession, events: Sequence[InsuranceCaseEvent]) -> dict[str, str]:
    ids = {uuid.UUID(e.actor.removeprefix("staff:")) for e in events if e.actor.startswith("staff:")}
    if not ids:
        return {}
    rows = await session.execute(select(StaffUser.id, StaffUser.display_name).where(StaffUser.id.in_(ids)))
    return {f"staff:{user_id}": name for user_id, name in rows.all()}


def _step_view(
    event: InsuranceCaseEvent, live: set[uuid.UUID], names: dict[str, str], keys: TenantKeys | None
) -> StepView:
    outcome = text = None
    if event.note_ct is not None and keys is not None:
        opened = json.loads(keys.open_text(NOTE, event.id, event.note_ct))
        outcome, text = opened.get("outcome"), opened.get("text")
    actor = "HIS" if event.actor == "his" else f"desk: {names.get(event.actor, 'staff member')}"
    return StepView(
        event.id,
        event.event,
        event.recorded_at,
        event.source,
        actor,
        outcome,
        text,
        event.corrects_event_id,
        event.reason,
        event.event != "correction" and event.id not in live,
    )
