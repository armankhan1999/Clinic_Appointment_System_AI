"""The IRDAI clocks of a cashless case (E20-S06-AC1 to AC4, with a frozen clock): server times that never
change, corrections only as new entries with a reason, the 1-hour and 3-hour timers set, cancelled and fired,
the timeline PDF, and a case outside the caller's reach not found."""

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from clinic.compliance.infra.audit_log import SqlAuditWriter
from clinic.config import Settings
from clinic.db.models import AuditLog, ScheduledJob
from clinic.estimates.app.cases import InsuranceCases, NewCase, NewStep
from clinic.estimates.app.clock import IrdaiAlerts
from clinic.estimates.app.insurance_settings import InsuranceSettings, PayerFields
from clinic.estimates.domain.insurance import DISCHARGE_TIMER, PREAUTH_TIMER
from clinic.estimates.infra.models import InsuranceCaseEvent
from clinic.identity.app.access import StaffPrincipal
from clinic.shared.db.unit_of_work import UnitOfWork
from clinic.shared.errors import Conflict, NotFound, ValidationProblem
from clinic.shared.mail import Mail
from clinic.shared.tenancy import current_tenant
from clinic.shared.timers import Timer

from ..scheduling.chain import Chain, build_chain
from .test_insurance_settings import AUDIT_KEY, FINANCE, TPA, add_counters, cases, entitlements, staff

Factory = async_sessionmaker[AsyncSession]
T0 = datetime(2027, 1, 18, 4, 30, tzinfo=UTC)


@dataclass
class FrozenClock:
    now: datetime = T0

    def __call__(self) -> datetime:
        return self.now


@dataclass
class Mails:
    sent: list[Mail] = field(default_factory=list)

    async def send(self, mail: Mail) -> None:
        self.sent.append(mail)


async def _timers(sessions: Factory, case_id: uuid.UUID) -> list[tuple[str, str, datetime]]:
    async with sessions() as session:
        rows = await session.scalars(
            select(ScheduledJob)
            .where(ScheduledJob.subject_id == case_id)
            .order_by(ScheduledJob.status, ScheduledJob.due_at)
        )
        return [(r.job_kind, r.status, r.due_at) for r in rows]


async def _open(
    sessions: Factory, engine: AsyncEngine, schema: str, clock: FrozenClock
) -> tuple[Chain, StaffPrincipal, InsuranceCases, uuid.UUID]:
    chain = await build_chain(sessions)
    await add_counters(engine, schema)
    payer = await InsuranceSettings(sessions, entitlements(), SqlAuditWriter(AUDIT_KEY)).create(
        staff(FINANCE), "star_health", PayerFields(name="Star Health", kind="insurer"), "payer-1"
    )
    desk = staff(TPA, chain.whitefield)
    service = cases(sessions, clock)
    opened = await service.open(desk, NewCase(chain.patients[0], chain.whitefield, payer.payer.id), "case-1")
    return chain, desk, service, opened.detail.case.id


async def test_ac1_ac3_server_times_never_change_and_the_preauth_timer_follows_the_decision(
    settings: Settings, session_factory: Factory, migrator_engine: AsyncEngine
) -> None:
    clock = FrozenClock()
    _, desk, service, case_id = await _open(session_factory, migrator_engine, settings.db_test_schema, clock)

    submitted = await service.record(desk, case_id, NewStep("preauth_submitted"), "step-1")
    replay = await service.record(desk, case_id, NewStep("preauth_submitted"), "step-1")

    assert replay.replayed
    assert len(replay.detail.steps) == 1
    [step] = submitted.detail.steps
    assert (step.recorded_at, step.source, step.actor) == (T0, "desk", "desk: TPA Desk")
    assert await _timers(session_factory, case_id) == [(PREAUTH_TIMER, "scheduled", T0 + timedelta(hours=1))]
    with pytest.raises(Conflict):  # a waiting request is corrected, never recorded twice
        await service.record(desk, case_id, NewStep("preauth_submitted"), "step-2")

    clock.now = T0 + timedelta(minutes=75)
    late = await service.get(desk, case_id)
    assert late.case.preauth_clock is not None
    assert (late.case.preauth_clock.over, late.case.preauth_clock.elapsed_minutes) == (True, 75)

    decided = await service.record(desk, case_id, NewStep("preauth_decided", outcome="approved"), "step-3")

    assert decided.detail.case.status == "preauth_approved"
    assert await _timers(session_factory, case_id) == [(PREAUTH_TIMER, "cancelled", T0 + timedelta(hours=1))]
    with pytest.raises(ValidationProblem):
        await service.record(desk, case_id, NewStep("correction", corrects_event_id=step.id), "step-4")

    # Voiding the decision runs the clock again with a fresh timer; the voided step stays as it was.
    decision = decided.detail.steps[-1]
    corrected = await service.record(
        desk,
        case_id,
        NewStep("correction", corrects_event_id=decision.id, reason="Entered on the wrong case"),
        "s5",
    )

    assert corrected.detail.case.status == "preauth_submitted"
    assert [(s.event, s.voided, s.recorded_at) for s in corrected.detail.steps] == [
        ("preauth_submitted", False, T0),
        ("preauth_decided", True, T0 + timedelta(minutes=75)),
        ("correction", False, T0 + timedelta(minutes=75)),
    ]
    assert [t[:2] for t in await _timers(session_factory, case_id)] == [
        (PREAUTH_TIMER, "cancelled"),
        (PREAUTH_TIMER, "scheduled"),
    ]
    async with session_factory() as session:
        actions = list(
            await session.scalars(
                select(AuditLog.action).where(AuditLog.entity_id == str(case_id)).order_by(AuditLog.ts)
            )
        )
    assert actions == [
        "insurance.case_open",
        "insurance.case_step",
        "insurance.case_step",
        "insurance.case_correct",
    ]


async def test_ac1_ac2_ac4_discharge_clock_alerts_after_3_hours_and_the_timeline_exports(
    settings: Settings, session_factory: Factory, migrator_engine: AsyncEngine
) -> None:
    clock = FrozenClock()
    chain, desk, service, case_id = await _open(
        session_factory, migrator_engine, settings.db_test_schema, clock
    )
    requested = await service.record(desk, case_id, NewStep("final_auth_requested"), "step-1")

    assert requested.detail.case.discharge_auth_requested_at == T0
    with pytest.raises(Conflict):
        await service.record(desk, case_id, NewStep("final_auth_requested"), "step-2")
    [(kind, status, due)] = await _timers(session_factory, case_id)
    assert (kind, status, due) == (DISCHARGE_TIMER, "scheduled", T0 + timedelta(hours=3))

    mails = Mails()
    alerts = IrdaiAlerts(mails, SqlAuditWriter(AUDIT_KEY))
    async with UnitOfWork(session_factory, current_tenant()) as uow:
        await alerts(Timer(DISCHARGE_TIMER, chain.whitefield, "insurance_case", case_id, due), uow)
        # A timer for a clock that restarted at another time is left alone.
        await alerts(
            Timer(DISCHARGE_TIMER, chain.whitefield, "insurance_case", case_id, due + timedelta(1)), uow
        )
    async with session_factory() as session:
        alerted = list(
            await session.scalars(
                select(AuditLog.args_json).where(AuditLog.action == "insurance.irdai_alert")
            )
        )
        stored = (
            await session.scalars(
                select(InsuranceCaseEvent).where(InsuranceCaseEvent.insurance_case_id == case_id)
            )
        ).one()
    assert [args["clock"] for args in alerted] == [DISCHARGE_TIMER]
    assert stored.recorded_at == T0  # immutable: template T5 refuses an update

    clock.now = T0 + timedelta(hours=4)
    approved = await service.record(desk, case_id, NewStep("final_approved"), "step-3")
    assert approved.detail.case.discharge_clock is not None
    assert approved.detail.case.discharge_clock.over
    assert [t[1] for t in await _timers(session_factory, case_id)] == ["cancelled"]  # the approval stops it

    reference, pdf = await service.timeline_pdf(desk, case_id)
    assert pdf.startswith(b"%PDF")
    assert reference.encode() in pdf
    assert b"10:00:00 IST" in pdf
    assert b"04:30:00 UTC" in pdf

    elsewhere = staff(TPA, chain.hebbal)
    with pytest.raises(NotFound):
        await service.get(elsewhere, case_id)
    with pytest.raises(NotFound):
        await service.record(elsewhere, case_id, NewStep("discharged"), "step-4")
