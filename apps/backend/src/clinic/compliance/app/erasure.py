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
- First delivery: it takes the inventory (erasure_inventory), writing one `erasure_steps` row per store in the
  data LLD order, each with the opaque ids that store needs (no name, number or text). The subject is paused
  in the same transaction: their account is blocked, so it cannot sign in, book, get notices or chat on, and
  every web session and unused code ends.
- Then it runs the steps in order, each in a savepoint:
  - a step whose inventory found nothing is `not_applicable`;
  - a step whose store has no runner yet (`erasure_steps.runners`) stays `pending`, and the chain waits;
  - a failure is recorded with its error code and attempt count, and stops the chain; it is retried after a
    jittered backoff from 5 minutes doubling to 6 hours, and from the fifth failure on it alerts;
  - a finished step emits `erasure.step_completed` (E02-S07-T01).
- The database step runs last, so a retry after any failure still knows what to delete. Just before it, in
  its transaction, the inventory is taken again: a finished step with something new (or, for a step that
  removes all it lists, anything left) is reopened with the fresh list, and the chain runs again from the
  first open step. The database step then checks those stores once more.
- `erasure.progress` re-drives every job that is waiting, and alerts on any unfinished 24 hours after it
  started; the request stays `in_progress` and `certificate_ready` stays false (E02-S07-AC6).

Holds. A subject an active legal hold covers is not erased: the job waits as `blocked_by_hold` until the
hold is released. Rows shared with another held party are kept, and the database step counts them for
the certificate (AC3).

Close. When the last step is final, in that transaction (E02-S06-T04): one audit row `erasure.completed`
(AC6) with the request id and the subject's hashes (the tenant's blind index of the subject's ids), never a
patient id or an erased value; then the certificate, the backup replay entry, the job `completed` and the
request `completed` (`certificates.issue`; AC4, AC5).
"""

import secrets
from collections.abc import Callable, Mapping
from datetime import datetime, timedelta
from typing import Any, Final
from uuid import UUID, uuid7

import structlog
from opentelemetry import metrics
from sqlalchemy import exists, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.compliance.app import certificates
from clinic.compliance.app.erasure_db import Subject, held_parties
from clinic.compliance.app.erasure_inventory import take
from clinic.compliance.app.erasure_steps import StepFailedError, StepRun, StepRunner
from clinic.compliance.app.rights import _event
from clinic.compliance.infra.models import ErasureJob, ErasureStep, RightsRequest
from clinic.identity.app.patient_ports import PatientAccess
from clinic.patients.infra.models import AccountHolder, FamilyLink
from clinic.services.availability import utc_now
from clinic.shared.crypto import Crypto, TenantKeys
from clinic.shared.db.unit_of_work import UnitOfWork
from clinic.shared.events import ERASURE_APPROVED, ERASURE_STEP_COMPLETED
from clinic.shared.messaging.envelope import Envelope
from clinic.shared.messaging.subscriptions import Subscription
from clinic.shared.object_store import ListableObjectStore, ObjectStore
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
# Steps that remove everything they list: anything a later inventory finds for them is left over.
REMOVES_ALL: Final = frozenset({"checkpoints", "eval_cases", "recordings", "transcripts"})
REFRESHES: Final = 3  # inventories before the database step in one delivery; more waits for the next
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
        access: PatientAccess,
        state_schema: str,
        objects: ObjectStore,
        replay_log: ListableObjectStore,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        """`objects` keeps the certificates and `replay_log` the replay entries (in production the audit
        archive bucket under Object Lock, data LLD 5.4; one local directory today, D-69)."""
        self._crypto = crypto
        self._audit = audit
        self._runners = runners
        self._access = access
        self._state_schema = state_schema
        self._objects = objects
        self._replay_log = replay_log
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
            await self._open(session, job, row, subject, now)
        steps = {
            step.step: step
            for step in await session.scalars(select(ErasureStep).where(ErasureStep.erasure_job_id == job.id))
        }
        finished = await self._run(uow, job, subject, steps, now)
        if finished and certificate_ready(steps):
            await self._completed(uow, job, row, subject, steps, now)

    async def _open(
        self,
        session: AsyncSession,
        job: ErasureJob,
        row: RightsRequest,
        subject: Subject,
        now: datetime,
    ) -> None:
        inventory = await take(session, subject, job.tenant_id, self._state_schema)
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
        await self._pause(session, job, subject)
        await session.flush()

    async def _pause(self, session: AsyncSession, job: ErasureJob, subject: Subject) -> None:
        """Nothing new about the subject while the stores are erased: the account is blocked (no sign-in,
        booking, notice or chat; erasure ends it as `erased`) and its sessions and unused codes end."""
        holder = subject.account_holder_id
        if holder is None:
            return
        await session.execute(
            update(AccountHolder)
            .where(AccountHolder.id == holder, AccountHolder.status == "active")
            .values(status="blocked", version=AccountHolder.version + 1, updated_by=job.approved_by)
        )
        ended = await self._access.end_holder_access(session, holder)
        log.info("erasure_subject_paused", sessions_ended=ended)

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
        session, finished, refreshes, position = uow.session, False, 0, 0
        keys: TenantKeys | None = None
        while position < len(STEPS):
            name = STEPS[position]
            position += 1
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
            if name == "db_rows" and await self._refresh(session, job, subject, steps):
                refreshes += 1
                if refreshes >= REFRESHES:
                    log.warning("erasure_step_waiting", step=name, reason="still_growing")
                    return finished
                position = 0
                continue
            keys = keys or await self._crypto.keys(uow.context)
            step.status, step.started_at = "running", step.started_at or now
            step.attempts += 1
            inventory = dict(step.evidence_doc.get("inventory", {}))
            earlier = list(step.evidence_doc.get("earlier", []))
            try:
                async with session.begin_nested():
                    done = await runner(StepRun(session, job, subject, inventory, now, keys))
            except StepFailedError as failed:
                step.status, step.error_code = "failed", failed.code
                step.evidence_doc = _evidence(inventory, earlier, failure=failed.details)
                _failed(step)
                return finished
            except Exception as error:  # any store's failure: recorded on the step and retried by the job
                step.status, step.error_code = "failed", type(error).__name__
                _failed(step)
                return finished
            step.status = done.status
            step.items_affected = done.items + sum(int(each.get("items") or 0) for each in earlier)
            step.evidence_doc = _evidence(inventory, earlier, result=dict(done.evidence))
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

    async def _refresh(
        self, session: AsyncSession, job: ErasureJob, subject: Subject, steps: Mapping[str, ErasureStep]
    ) -> list[str]:
        """The inventory again, in the database step's transaction: each finished step that the subject now
        reaches something new in, or that removes all it lists and still finds something, is reopened with
        the fresh list. Returns the reopened steps."""
        fresh = await take(session, subject, job.tenant_id, self._state_schema)
        reopened = []
        for name, found in fresh.items():
            step = steps[name]
            stored: Mapping[str, list[str]] = step.evidence_doc.get("inventory", {})
            gained = any(set(ids) - set(stored.get(key, [])) for key, ids in found.items())
            if step.status not in FINAL or not (gained or (name in REMOVES_ALL and any(found.values()))):
                continue
            earlier = [
                *step.evidence_doc.get("earlier", []),
                {
                    "status": step.status,
                    "items": step.items_affected,
                    "result": step.evidence_doc.get("result"),
                },
            ]
            step.status, step.items_affected, step.finished_at, step.error_code = "pending", None, None, None
            # Only what the subject still reaches: an id a hold has covered since is not carried forward.
            step.evidence_doc = _evidence(found, earlier)
            reopened.append(name)
        if reopened:
            await session.flush()
            log.info("erasure_steps_reopened", steps=reopened)
        return reopened

    async def _completed(
        self,
        uow: UnitOfWork,
        job: ErasureJob,
        row: RightsRequest,
        subject: Subject,
        steps: Mapping[str, ErasureStep],
        now: datetime,
    ) -> None:
        hashed = certificates.subject_hashes(await self._crypto.keys(uow.context), subject)
        uow.session.add(_event(row.id, "erasure_steps_done", "system"))
        self._audit.write(
            uow.session,
            AuditEntry(
                COMPLETED,
                "rights_requests",
                str(row.id),
                args={
                    **hashed.values,
                    "hash_key_version": hashed.key_version,
                    "steps": {name: steps[name].status for name in STEPS},
                },
            ),
        )
        log.info("erasure_steps_done", steps=len(steps))
        await certificates.issue(
            uow, job, row, steps, hashed, objects=self._objects, replay_log=self._replay_log, now=now
        )
        uow.session.add(_event(row.id, "erasure_completed", "system"))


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


def _evidence(inventory: Mapping[str, Any], earlier: list[Any], **outcome: Any) -> dict[str, Any]:
    """A step's evidence: what it was given, what it did, and what it did before it was reopened."""
    return {"inventory": dict(inventory), **outcome, **({"earlier": earlier} if earlier else {})}


def _failed(step: ErasureStep) -> None:
    if step.attempts >= ATTENTION_AFTER:
        _attention.add(1, {"step": step.step})
        log.error(
            "erasure_step_needs_attention", step=step.step, code=step.error_code, attempts=step.attempts
        )
    else:
        log.warning("erasure_step_failed", step=step.step, code=step.error_code, attempts=step.attempts)
