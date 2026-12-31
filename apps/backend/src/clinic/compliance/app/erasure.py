"""Approved erasures across every store (E02-S06-T02; E02-S06-AC1, AC3, AC6, AC7; data LLD 5.3; seq. 13.8).

Approval. When the DPO approves an erasure request, `RightsDecisions.decide` calls `start` in the decision's
transaction. `start` resolves the subject, opens the request's one `erasure_jobs` row and emits
`erasure.approved` on the FIFO queue `erasure` (message group tenant:request). The subject is one of:
- the named person, with the account they registered as themselves;
- or, when no person is named, the asking account, with the person it registered as itself.
A dependant is never erased with the holder: each dependant is a separate person and needs a request of
their own (data LLD 5.3).

The cascade. `compliance.erasure` runs it as clinic_maintenance under the tenant's context, so no step
can reach another tenant whatever ids it is given (AC7).
- First delivery: it takes the inventory, writing one `erasure_steps` row per store in the data LLD order,
  each with the opaque ids that store needs (no name, number or text).
- Then it runs the steps in order, each in a savepoint:
  - a step whose inventory found nothing is `not_applicable`;
  - a step whose store has no runner yet (`erasure_steps.runners`) stays `pending`, and the chain waits;
  - a failure is recorded with its error code and attempt count, and stops the chain; it is retried after a
    jittered backoff from 5 minutes doubling to 6 hours, and from the fifth failure on it alerts;
  - a finished step emits `erasure.step_completed` (E02-S07-T01).
- The database step runs last, so a retry after any failure still knows what to delete.
- `erasure.progress` re-drives every job that is waiting, and alerts on any unfinished 24 hours after it
  started; the request stays `in_progress` and `certificate_ready` stays false (E02-S07-AC6).

Holds. A subject an active legal hold covers is not erased: the job waits as `blocked_by_hold` until the
hold is released. Rows shared with another held party are kept, and the database step counts them for
the certificate (AC3).

Audit. When the last step is final, one audit row `erasure.completed` is written (AC6). It holds the
request id and the subject's hash (the tenant's blind index of the subject's id), never a patient id or an
erased value. The certificate and the request's close are E02-S06-T04.
"""

import secrets
from collections.abc import Callable, Mapping
from datetime import datetime, timedelta
from typing import Any, Final
from uuid import UUID, uuid7

import structlog
from opentelemetry import metrics
from sqlalchemy import exists, false, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.assistant.infra.models import EvalCase
from clinic.care.infra.models import Document
from clinic.channels.infra.models import Call, InteractionSummary
from clinic.compliance.app.erasure_db import ERASABLE_DOCUMENTS, Subject, held_parties, reach
from clinic.compliance.app.erasure_steps import StepFailedError, StepRun, StepRunner
from clinic.compliance.app.rights import _event
from clinic.compliance.infra.models import ErasureJob, ErasureStep, RightsRequest
from clinic.knowledge.infra.models import AnswerFeedback
from clinic.patients.infra.models import FamilyLink, MergeDecision
from clinic.services.availability import utc_now
from clinic.shared.crypto import Crypto
from clinic.shared.db.unit_of_work import UnitOfWork
from clinic.shared.events import ERASURE_APPROVED, ERASURE_STEP_COMPLETED
from clinic.shared.messaging.envelope import Envelope
from clinic.shared.messaging.subscriptions import Subscription
from clinic.shared.outbox import DomainEvent
from clinic.shared.ports import AuditEntry, AuditWriter

log = structlog.get_logger(__name__)

# Data LLD 5.3, in order; the database last.
STEPS: Final = (
    "checkpoints",
    "langfuse_traces",
    "eval_cases",
    "vectors",
    "recordings",
    "transcripts",
    "s3_objects",
    "caches",
    "his_notice",
    "db_rows",
)
FINAL: Final = frozenset({"done", "not_applicable", "skipped_legal_hold"})
# Steps with work to do even when the inventory lists nothing: a search, computed key names, a notice, rows.
ALWAYS: Final = frozenset({"vectors", "caches", "his_notice", "db_rows"})
WAITING: Final = ("pending", "running", "blocked_by_hold")
COMPLETED: Final = "erasure.completed"
PROGRESS_JOB: Final = "erasure.progress"
ATTENTION_AFTER: Final = 5  # failures before the DPO and on-call are alerted (data LLD 5.3)
OVERDUE_AFTER: Final = timedelta(hours=24)  # E02-S07-AC6
FIRST_RETRY: Final = timedelta(minutes=5)
LONGEST_RETRY: Final = timedelta(hours=6)

_attention = metrics.get_meter(__name__).create_counter(
    "compliance_erasure_step_attention_total", description="Erasure steps failed five times or more"
)
_overdue = metrics.get_meter(__name__).create_counter(
    "compliance_erasure_overdue_total", description="Erasure jobs still unfinished 24 hours after approval"
)


async def start(uow: UnitOfWork, row: RightsRequest, approved_by: UUID) -> ErasureJob:
    """In the approval's transaction: the job, and the event that starts the cascade."""
    subject = await subject_of(uow.session, row)
    job = ErasureJob(
        id=uuid7(),
        rights_request_id=row.id,
        patient_id=subject.patient_id,
        account_holder_id=subject.account_holder_id,
        approved_by=approved_by,
    )
    uow.session.add(job)
    await uow.session.flush()
    uow.session.add(_event(row.id, "erasure_queued", "system"))
    uow.outbox.add(
        DomainEvent.of(ERASURE_APPROVED, row.id, {"rights_request_id": row.id, "erasure_job_id": job.id})
    )
    return job


async def subject_of(session: AsyncSession, row: RightsRequest) -> Subject:
    own = (FamilyLink.relationship == "self", FamilyLink.status == "active")
    if row.patient_id is not None:
        holder = await session.scalar(
            select(FamilyLink.account_holder_id).where(FamilyLink.patient_id == row.patient_id, *own)
        )
        return Subject(row.patient_id, holder)
    person = await session.scalar(
        select(FamilyLink.patient_id).where(FamilyLink.account_holder_id == row.account_holder_id, *own)
    )
    return Subject(person, row.account_holder_id)


class Erasure:
    def __init__(
        self,
        crypto: Crypto,
        audit: AuditWriter,
        runners: Mapping[str, StepRunner],
        *,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self._crypto = crypto
        self._audit = audit
        self._runners = runners
        self._clock = clock

    def subscription(self) -> Subscription:
        events = (ERASURE_APPROVED, ERASURE_STEP_COMPLETED)
        return Subscription("compliance.erasure", "erasure", events, self.advance, role="maintenance")

    async def advance(self, envelope: Envelope, uow: UnitOfWork) -> None:
        session = uow.session
        job = await session.get(
            ErasureJob, UUID(str(envelope.payload["erasure_job_id"])), with_for_update=True
        )
        if job is None or job.status not in WAITING:
            log.info("erasure_skipped", reason="not_waiting")
            return
        row = await session.get(RightsRequest, job.rights_request_id, with_for_update=True)
        if row is None:
            log.warning("erasure_skipped", reason="no_request")
            return
        now = self._clock()
        subject = Subject(job.patient_id, job.account_holder_id)
        if held_by := (await held_parties(session)).covering(subject):
            if job.status != "blocked_by_hold":
                job.status = "blocked_by_hold"
                session.add(_event(row.id, "erasure_blocked_by_hold", "system"))
            log.info("erasure_blocked", holds=len(held_by))
            return
        if job.status == "blocked_by_hold":  # the hold is released: back to where it stopped
            job.status = "pending" if job.started_at is None else "running"
            session.add(_event(row.id, "erasure_resumed", "system"))
        if job.status == "pending":
            await self._open(session, job, row, subject, now, uow.context.tenant_id)
        steps = {
            step.step: step
            for step in await session.scalars(select(ErasureStep).where(ErasureStep.erasure_job_id == job.id))
        }
        finished = await self._run(uow, job, subject, steps, now)
        if finished and certificate_ready(steps):
            await self._completed(uow, job, row, subject, steps)

    async def _open(
        self,
        session: AsyncSession,
        job: ErasureJob,
        row: RightsRequest,
        subject: Subject,
        now: datetime,
        tenant_id: UUID,
    ) -> None:
        inventory = await _inventory(session, subject, tenant_id)
        for name in STEPS:
            evidence = inventory.get(name, {})
            nothing = name not in ALWAYS and not any(evidence.values())
            session.add(
                ErasureStep(
                    id=uuid7(),
                    erasure_job_id=job.id,
                    step=name,
                    status="not_applicable" if nothing else "pending",
                    items_affected=0 if nothing else None,
                    evidence_doc={"inventory": evidence},
                    finished_at=now if nothing else None,
                )
            )
        job.status, job.started_at = "running", now
        row.status = "in_progress"
        row.version += 1
        session.add(_event(row.id, "erasure_started", "system"))
        await session.flush()

    async def _run(
        self,
        uow: UnitOfWork,
        job: ErasureJob,
        subject: Subject,
        steps: Mapping[str, ErasureStep],
        now: datetime,
    ) -> bool:
        """The steps in order, up to the first that does not finish; whether any finished in this call. A
        failed step is retried after a jittered backoff that doubles per attempt (data LLD 5.3)."""
        session, finished = uow.session, False
        for name in STEPS:
            step = steps[name]
            if step.status in FINAL:
                continue
            runner = self._runners.get(name)
            if runner is None:
                log.info("erasure_step_waiting", step=name, reason="no_runner")
                return finished
            if step.status == "failed" and now < step.updated_at + retry_after(step.attempts):
                log.info("erasure_step_waiting", step=name, reason="backoff", attempts=step.attempts)
                return finished
            step.status, step.started_at = "running", step.started_at or now
            step.attempts += 1
            inventory = dict(step.evidence_doc.get("inventory", {}))
            try:
                async with session.begin_nested():
                    done = await runner(StepRun(session, job, subject, inventory, now))
            except StepFailedError as failed:
                step.status, step.error_code = "failed", failed.code
                step.evidence_doc = {"inventory": inventory, "failure": failed.details}
                _failed(step)
                return finished
            except Exception as error:  # any store's failure: recorded on the step and retried by the job
                step.status, step.error_code = "failed", type(error).__name__
                _failed(step)
                return finished
            step.status, step.items_affected = done.status, done.items
            step.evidence_doc = {"inventory": inventory, "result": dict(done.evidence)}
            step.error_code, step.finished_at = None, now
            finished = True
            uow.outbox.add(
                DomainEvent.of(
                    ERASURE_STEP_COMPLETED,
                    job.rights_request_id,
                    {"rights_request_id": job.rights_request_id, "erasure_job_id": job.id, "step": name},
                )
            )
            log.info("erasure_step_done", step=name, items=done.items)
        return finished

    async def _completed(
        self,
        uow: UnitOfWork,
        job: ErasureJob,
        row: RightsRequest,
        subject: Subject,
        steps: Mapping[str, ErasureStep],
    ) -> None:
        keys = await self._crypto.keys(uow.context)
        hashed = {
            name: keys.blind_index("erasure_subject", str(value)).value.hex()
            for name, value in (("subject", subject.patient_id), ("account", subject.account_holder_id))
            if value is not None
        }
        uow.session.add(_event(row.id, "erasure_steps_done", "system"))
        self._audit.write(
            uow.session,
            AuditEntry(
                COMPLETED,
                "rights_requests",
                str(row.id),
                args={**hashed, "steps": {name: steps[name].status for name in STEPS}},
            ),
        )
        log.info("erasure_steps_done", steps=len(steps))


async def redrive(uow: UnitOfWork, now: datetime) -> int:
    """The job `erasure.progress`: `erasure.approved` again for every job that is still waiting (a step
    pending or failed, a hold to recheck). The handler takes up where the job stopped. Returns how many."""
    unfinished = exists().where(ErasureStep.erasure_job_id == ErasureJob.id, ErasureStep.status.not_in(FINAL))
    rows = await uow.session.execute(
        select(ErasureJob.id, ErasureJob.rights_request_id).where(
            ErasureJob.status.in_(WAITING), or_(ErasureJob.status != "running", unfinished)
        )
    )
    overdue = await uow.session.scalar(
        select(func.count()).where(
            ErasureJob.status.in_(WAITING), ErasureJob.started_at < now - OVERDUE_AFTER, unfinished
        )
    )
    if overdue:  # the DPO and on-call are alerted while the request stays in progress (E02-S07-AC6)
        _overdue.add(int(overdue))
        log.error("erasure_overdue", jobs=int(overdue))
    count = 0
    for job_id, request_id in rows:
        uow.outbox.add(
            DomainEvent.of(
                ERASURE_APPROVED, request_id, {"rights_request_id": request_id, "erasure_job_id": job_id}
            )
        )
        count += 1
    return count


def retry_after(attempts: int) -> timedelta:
    """5 minutes after the first failure, doubling to at most 6 hours, each within plus or minus 20 %."""
    wait: timedelta = min(FIRST_RETRY * (2 ** max(attempts - 1, 0)), LONGEST_RETRY)
    jitter: float = secrets.SystemRandom().uniform(0.8, 1.2)
    return wait * jitter


def certificate_ready(steps: Mapping[str, ErasureStep]) -> bool:
    """No certificate while any store is pending, running or failed (E02-S07-AC6, E02-S06-T04)."""
    return set(steps) == set(STEPS) and all(step.status in FINAL for step in steps.values())


def _failed(step: ErasureStep) -> None:
    if step.attempts >= ATTENTION_AFTER:
        _attention.add(1, {"step": step.step})
        log.error(
            "erasure_step_needs_attention", step=step.step, code=step.error_code, attempts=step.attempts
        )
    else:
        log.warning("erasure_step_failed", step=step.step, code=step.error_code, attempts=step.attempts)


async def _inventory(session: AsyncSession, subject: Subject, tenant_id: UUID) -> dict[str, dict[str, Any]]:
    """Per step, the opaque ids its store needs, read before anything is deleted."""
    found = await reach(session, subject)
    conversations = [str(each) for each in found.conversations]
    calls = list(found.calls)
    summaries = list(
        await session.scalars(
            select(InteractionSummary.id).where(
                or_(
                    InteractionSummary.conversation_id.in_(found.conversations),
                    InteractionSummary.call_id.in_(calls),
                )
            )
        )
    )
    p = subject.patient_id
    feedback = select(AnswerFeedback.id).where(AnswerFeedback.agent_run_id.in_(found.runs))
    decisions = select(MergeDecision.id).where(
        or_(MergeDecision.survivor_patient_id == p, MergeDecision.merged_patient_id == p)
    )
    cases = await session.scalars(
        select(EvalCase.id).where(
            or_(
                EvalCase.patient_id == p if p is not None else false(),
                (EvalCase.source_kind == "answer_feedback") & EvalCase.source_id.in_(feedback),
                (EvalCase.source_kind == "interaction_summary") & EvalCase.source_id.in_(summaries),
                (EvalCase.source_kind == "merge_decision") & EvalCase.source_id.in_(decisions),
            )
        )
    )
    recordings = await session.execute(
        select(Call.id, Call.recording_object_key).where(
            Call.id.in_(calls), Call.recording_object_key.is_not(None)
        )
    )
    transcripts = await session.scalars(
        select(Call.id).where(Call.id.in_(calls), Call.transcript_ct.is_not(None))
    )
    documents: list[UUID] = []
    if p is not None:
        documents.extend(
            await session.scalars(
                select(Document.id).where(Document.patient_id == p, Document.kind.in_(ERASABLE_DOCUMENTS))
            )
        )
    return {
        # LangGraph thread ids, `<tenant_id>:<conversation_id>` (data LLD 2.5).
        "checkpoints": {"threads": [f"{tenant_id}:{each}" for each in conversations]},
        "langfuse_traces": {"conversations": conversations},
        "eval_cases": {"cases": [str(each) for each in cases]},
        "recordings": {"calls": [str(call) for call, _ in recordings]},
        "transcripts": {
            "calls": [str(each) for each in transcripts],
            "summaries": [str(each) for each in summaries],
        },
        "s3_objects": {"documents": [str(each) for each in documents]},
    }
