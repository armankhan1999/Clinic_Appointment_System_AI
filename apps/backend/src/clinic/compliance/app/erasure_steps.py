"""The erasure's step runners (E02-S07-T01, T02, T04; E02-S06-T01; data LLD 5.3 "Erasure steps by store").

Each runner gets the step's inventory (opaque ids taken before anything was deleted), works as
clinic_maintenance in the tenant's transaction, verifies its store and returns what it did, or raises
StepFailedError with a code and ids or counts only. Every runner is idempotent: a rerun finds nothing left.

- checkpoints: each thread through revision 0037's `delete_checkpoint_thread`, then a count of the three
  state tables for those thread ids must be 0 (E02-S07-AC1).
- langfuse_traces: this deployment sends no traces to any store yet (P6-S04 is not built). The step is
  not_applicable when none of the subject's assistant runs carries a trace id. A run that does carry one
  fails the step, because a trace store this code cannot reach would hold it.
- eval_cases: the cases sourced from the subject are deleted and counted per suite (E02-S07-AC4). No
  suite version is stored yet (P6-S06), so the affected suites are listed for the certificate instead.
- vectors: a check, not a delete. Section 3.9 builds chunks only from approved hospital documents. The
  tenant's active chunks are searched for the subject's phone numbers; a hit fails the step with the chunk
  ids, for the DPO to retract the document version (E02-S07-AC2). Names are not searched: a patient's name
  often matches a doctor's in the hospital's own documents.
- transcripts: call transcripts cleared and interaction summaries deleted (a handoff ticket loses its
  pointer to one), then counted (E02-S07-AC5).
- caches: no shared cache exists yet (Valkey is deferred, decision D-69). In-process entries expire within
  minutes, so the step is not_applicable.
- his_notice: not_applicable without a connector. With one, the step fails until connector notices are
  built (E08), so the DPO sends the notice by hand.
- db_rows: the tenant tables (erasure_db), verified by `identifiers_left`; always last.

Recordings and documents (S3, E02-S06-T03) have no runner yet: a job whose inventory lists them waits there.
"""

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final, Literal
from uuid import UUID

import phonenumbers
from sqlalchemy import Text, column, delete, func, literal, or_, select, table, update
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.assistant.infra.models import AgentRun, EvalCase
from clinic.channels.infra.models import Call, InteractionSummary
from clinic.compliance.app.erasure_db import Subject, erase_rows, identifiers_left
from clinic.compliance.infra.models import ErasureJob
from clinic.db.models import HandoffTicket, Patient
from clinic.integration.infra.models import Connector
from clinic.knowledge.infra.models import KnowledgeChunk

STATE_TABLES: Final = ("checkpoints", "checkpoint_blobs", "checkpoint_writes")
LIVE_CONNECTORS: Final = ("testing", "active", "paused", "error")


@dataclass(frozen=True, slots=True)
class StepRun:
    session: AsyncSession
    job: ErasureJob
    subject: Subject
    inventory: Mapping[str, Any]
    now: datetime


@dataclass(frozen=True, slots=True)
class StepDone:
    status: Literal["done", "not_applicable"]
    items: int
    evidence: Mapping[str, object]


class StepFailedError(Exception):
    """A store still holds something, or cannot be reached; `code` is lower-case, `details` ids and counts."""

    def __init__(self, code: str, details: Mapping[str, object] | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.details = dict(details or {})


type StepRunner = Callable[[StepRun], Awaitable[StepDone]]


def runners(state_schema: str) -> Mapping[str, StepRunner]:
    """Every runner this release has, the checkpoints step reading the `state_schema` tables."""
    return {
        "checkpoints": Checkpoints(state_schema),
        "langfuse_traces": traces,
        "eval_cases": eval_cases,
        "vectors": vectors,
        "transcripts": transcripts,
        "caches": caches,
        "his_notice": his_notice,
        "db_rows": erase_database,
    }


class Checkpoints:
    def __init__(self, state_schema: str) -> None:
        self._tables = [table(name, column("thread_id"), schema=state_schema) for name in STATE_TABLES]

    async def __call__(self, run: StepRun) -> StepDone:
        threads = [str(each) for each in run.inventory.get("threads", [])]
        schema = _schema(run.session)
        deleted = 0
        for thread in threads:
            call = getattr(func, schema).delete_checkpoint_thread(literal(thread, Text()))
            deleted += int(await run.session.scalar(select(call)) or 0)
        left = {}
        for state in self._tables:
            found = await run.session.scalar(
                select(func.count()).select_from(state).where(state.c.thread_id.in_(threads))
            )
            if found:
                left[state.name] = int(found)
        if left:
            raise StepFailedError("checkpoints_left", {"left": left})
        return StepDone("done", deleted, {"threads": len(threads), "checkpoints_deleted": deleted})


async def traces(run: StepRun) -> StepDone:
    conversations = [UUID(each) for each in run.inventory.get("conversations", [])]
    traced = await run.session.scalar(
        select(func.count()).where(
            AgentRun.conversation_id.in_(conversations), AgentRun.langfuse_trace_id.is_not(None)
        )
    )
    if traced:
        raise StepFailedError("trace_store_unreachable", {"traced_runs": int(traced)})
    return StepDone("not_applicable", 0, {"reason": "no_traces_recorded"})


async def eval_cases(run: StepRun) -> StepDone:
    cases = [UUID(each) for each in run.inventory.get("cases", [])]
    suites = dict(
        (
            await run.session.execute(
                select(EvalCase.suite, func.count()).where(EvalCase.id.in_(cases)).group_by(EvalCase.suite)
            )
        ).all()
    )
    await run.session.execute(delete(EvalCase).where(EvalCase.id.in_(cases)))
    if left := await run.session.scalar(select(func.count()).where(EvalCase.id.in_(cases))):
        raise StepFailedError("eval_cases_left", {"left": int(left)})
    # No suite version is stored yet (P6-S06): the certificate lists the suites that lost cases.
    return StepDone("done", sum(suites.values()), {"suites": suites, "suite_version": "not_stored"})


async def vectors(run: StepRun) -> StepDone:
    numbers = await _phone_forms(run.session, run.subject)
    if not numbers:
        return StepDone("done", 0, {"searched": "no_phone_on_record", "hits": 0})
    hits = list(
        await run.session.scalars(
            select(KnowledgeChunk.id).where(
                KnowledgeChunk.is_active, or_(*(KnowledgeChunk.content.contains(each) for each in numbers))
            )
        )
    )
    if hits:
        raise StepFailedError("subject_in_knowledge", {"chunks": [str(each) for each in hits]})
    return StepDone("done", 0, {"searched": "phone_numbers", "forms": len(numbers), "hits": 0})


async def transcripts(run: StepRun) -> StepDone:
    calls = [UUID(each) for each in run.inventory.get("calls", [])]
    summaries = [UUID(each) for each in run.inventory.get("summaries", [])]
    cleared: Any = await run.session.execute(
        update(Call).where(Call.id.in_(calls), Call.transcript_ct.is_not(None)).values(transcript_ct=None)
    )
    # A handoff ticket keeps its place without the summary it pointed at (its key is RESTRICT).
    await run.session.execute(
        update(HandoffTicket).where(HandoffTicket.summary_id.in_(summaries)).values(summary_id=None)
    )
    removed: Any = await run.session.execute(
        delete(InteractionSummary).where(InteractionSummary.id.in_(summaries))
    )
    left_calls = await run.session.scalar(
        select(func.count()).where(Call.id.in_(calls), Call.transcript_ct.is_not(None))
    )
    left_summaries = await run.session.scalar(
        select(func.count()).where(InteractionSummary.id.in_(summaries))
    )
    if left_calls or left_summaries:
        raise StepFailedError("transcripts_left", {"calls": left_calls, "summaries": left_summaries})
    return StepDone(
        "done",
        int(cleared.rowcount) + int(removed.rowcount),
        {"transcripts_cleared": int(cleared.rowcount), "summaries_deleted": int(removed.rowcount)},
    )


async def caches(run: StepRun) -> StepDone:
    return StepDone("not_applicable", 0, {"reason": "no_shared_cache"})  # decision D-69


async def his_notice(run: StepRun) -> StepDone:
    live = await run.session.scalar(select(func.count()).where(Connector.status.in_(LIVE_CONNECTORS)))
    if live:
        raise StepFailedError("connector_notice_not_built", {"connectors": int(live)})
    return StepDone("not_applicable", 0, {"reason": "no_connector"})


async def erase_database(run: StepRun) -> StepDone:
    """`db_rows`: the tenant tables (E02-S06-T01), verified by `identifiers_left`."""
    erased = await erase_rows(run.session, run.job.id, run.subject, run.job.approved_by, run.now)
    if erased.held_by:  # a hold placed since this delivery checked
        raise StepFailedError("held", {"held_by": [str(each) for each in erased.held_by]})
    left = await identifiers_left(
        run.session, run.subject, identity_retained=erased.identity_retained, now=run.now
    )
    if found := {name: count for name, count in left.items() if count}:
        raise StepFailedError("identifiers_left", {"left": found})
    return StepDone(
        "done",
        sum(erased.counts.values()),
        {
            "counts": erased.counts,
            "kept_for_holds": erased.kept_for_holds,
            "identity_retained": erased.identity_retained,
        },
    )


async def _phone_forms(session: AsyncSession, subject: Subject) -> list[str]:
    """The subject's number as E.164 and as its national digits, read before the database step clears it."""
    if subject.patient_id is None:
        return []
    phone = await session.scalar(select(Patient.phone).where(Patient.id == subject.patient_id))
    if not phone:
        return []
    try:
        parsed = phonenumbers.parse(phone, None)
    except phonenumbers.NumberParseException:
        return [phone]
    return list(dict.fromkeys((phone, str(parsed.national_number))))


def _schema(session: AsyncSession) -> str:
    return str(session.get_bind().get_execution_options()["schema_translate_map"][None])
