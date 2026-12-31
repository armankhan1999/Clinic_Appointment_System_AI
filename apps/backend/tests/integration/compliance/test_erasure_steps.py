"""Non-database erasure steps (E02-S07-T01, T02; E02-S07-AC1, AC6; data LLD 5.3).

A store that fails is retried after its backoff and never before, the request stays in progress, a job
unfinished after 24 hours raises the alert, and no certificate is possible until the store recovers. The
checkpoints step deletes the subject's threads from the three state tables and only this tenant's.
"""

import secrets
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine
from structlog.testing import capture_logs

from clinic.compliance.app.erasure import Erasure, certificate_ready, redrive, retry_after
from clinic.compliance.app.erasure_db import Subject
from clinic.compliance.app.erasure_steps import Checkpoints, StepDone, StepRun
from clinic.compliance.infra.models import ErasureJob, ErasureStep
from clinic.config import Settings
from clinic.db.models import OutboxEvent
from clinic.shared.crypto import Crypto, LocalKeyWrapper
from clinic.shared.db import DbRouter, UnitOfWork
from clinic.shared.events import ERASURE_STEP_COMPLETED
from clinic.shared.tenancy import TENANT_1_ID, current_tenant

from ...unit.test_crypto import FakeKeyStore
from ..assistant.test_checkpoint_delete import add, rows
from ..test_agent_state_checkpoints import TENANT_B, empty_state, state_tx, thread
from ..test_outbox_relay import context
from .test_consent_desk import Factory
from .test_erasure_db import Stores, _approve_erasure, _approved
from .test_privacy_settings import KeptAudit
from .test_retention_functions import maintenance
from .test_rights_decisions import Desk, request_row

__all__ = ["empty_state", "maintenance"]


class Clock:
    def __init__(self) -> None:
        self.now = datetime.now(UTC)

    def __call__(self) -> datetime:
        return self.now


async def _steps(router: DbRouter, job_id: uuid.UUID) -> dict[str, ErasureStep]:
    async with UnitOfWork(router, current_tenant()) as uow:
        found = await uow.session.scalars(select(ErasureStep).where(ErasureStep.erasure_job_id == job_id))
        return {step.step: step for step in found}


def test_retries_wait_five_minutes_then_double_to_at_most_six_hours_with_jitter() -> None:
    assert timedelta(minutes=4) <= retry_after(1) <= timedelta(minutes=6)
    assert timedelta(minutes=8) <= retry_after(2) <= timedelta(minutes=12)
    assert retry_after(20) <= timedelta(hours=6) * 1.2


async def test_ac6_a_failing_store_is_retried_after_its_backoff_and_blocks_the_certificate_until_it_recovers(
    session_factory: Factory, maintenance: DbRouter
) -> None:
    desk = Desk(session_factory)
    request_id, job_id, _, _ = await _approve_erasure(desk, session_factory)
    stores, calls = Stores(), []

    async def flaky(run: StepRun) -> StepDone:
        calls.append(run.now)
        if len(calls) == 1:
            raise OSError("store unreachable")
        return StepDone("done", 0, {"found": 0})

    stores.runners["vectors"] = flaky
    clock = Clock()
    crypto = Crypto(FakeKeyStore(), LocalKeyWrapper(secrets.token_bytes(32)))
    erasure = Erasure(crypto, KeptAudit(), stores.runners, clock=clock)

    async def deliver() -> None:
        async with UnitOfWork(maintenance, current_tenant()) as uow:
            await erasure.advance(_approved(request_id, job_id), uow)

    await deliver()
    steps = await _steps(maintenance, job_id)
    assert (steps["vectors"].status, steps["vectors"].attempts, steps["vectors"].error_code) == (
        "failed",
        1,
        "OSError",
    )
    assert steps["db_rows"].status == "pending"  # the database waits for the store
    assert not certificate_ready(steps)
    assert (await request_row(session_factory, request_id)).status == "in_progress"

    clock.now += timedelta(minutes=1)  # inside the backoff: not retried
    await deliver()
    assert len(calls) == 1

    with capture_logs() as logs:
        async with UnitOfWork(maintenance, current_tenant()) as uow:
            await redrive(uow, clock.now + timedelta(hours=25))
    assert [entry["jobs"] for entry in logs if entry["event"] == "erasure_overdue"] == [1]

    clock.now += timedelta(minutes=10)  # past the longest first backoff (6 minutes)
    await deliver()
    steps = await _steps(maintenance, job_id)
    assert len(calls) == 2
    assert (steps["vectors"].status, steps["vectors"].attempts) == ("done", 2)
    assert steps["db_rows"].status == "done"
    assert certificate_ready(steps)
    async with UnitOfWork(maintenance, current_tenant()) as uow:
        completed = list(
            await uow.session.scalars(
                select(OutboxEvent.payload).where(
                    OutboxEvent.event_type == ERASURE_STEP_COMPLETED.type,
                    OutboxEvent.aggregate_id == request_id,
                )
            )
        )
    assert sorted(each["step"] for each in completed) == ["caches", "db_rows", "his_notice", "vectors"]


async def test_ac1_the_checkpoints_step_deletes_the_threads_of_its_tenant_only(
    settings: Settings, migrator_engine: AsyncEngine, maintenance: DbRouter, empty_state: None
) -> None:
    mine, theirs = thread(TENANT_1_ID), thread(TENANT_B)
    at = datetime.now(UTC)
    async with state_tx(migrator_engine, settings, TENANT_1_ID) as conn:
        await add(conn, mine, at)
    async with state_tx(migrator_engine, settings, TENANT_B) as conn:
        await add(conn, theirs, at)
    job = ErasureJob(id=uuid.uuid7(), rights_request_id=uuid.uuid7(), approved_by=uuid.uuid7())
    step = Checkpoints(settings.db_test_agent_state_schema)

    async with UnitOfWork(maintenance, context(TENANT_1_ID)) as uow:
        subject = Subject(uuid.uuid7(), None)
        done = await step(StepRun(uow.session, job, subject, {"threads": [mine, theirs]}, at))

    assert (done.status, done.evidence["checkpoints_deleted"]) == ("done", 1)
    assert await rows(migrator_engine, settings, TENANT_1_ID, mine) == (0, 0, 0)
    assert await rows(migrator_engine, settings, TENANT_B, theirs) == (1, 1, 1)  # another tenant's: unseen
