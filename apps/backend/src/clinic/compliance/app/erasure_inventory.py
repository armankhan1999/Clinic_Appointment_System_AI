"""What each erasure step still has to do: the opaque ids per store (E02-S06-T02; data LLD 5.3).

Taken when the job opens, and again before the database step in that step's transaction, so a chat turn, call
or summary written after the job opened is erased too. Each list holds only what is still there: the threads
with checkpoint rows, the calls with a transcript or a recording, and the summaries, eval cases and erasable
documents that exist. Rows shared with a held party are left out (`reach`, `summaries_of`).
"""

from collections.abc import Sequence
from typing import Any, Final
from uuid import UUID

from sqlalchemy import ColumnElement, TableClause, and_, column, false, func, or_, select, table
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.assistant.infra.models import EvalCase
from clinic.care.infra.models import Document
from clinic.channels.infra.models import Call, InteractionSummary
from clinic.compliance.app.erasure_db import (
    ERASABLE_DOCUMENTS,
    HeldParties,
    Reach,
    Subject,
    held_parties,
    reach,
)
from clinic.knowledge.infra.models import AnswerFeedback
from clinic.patients.infra.models import MergeDecision

STATE_TABLES: Final = ("checkpoints", "checkpoint_blobs", "checkpoint_writes")

type Inventory = dict[str, dict[str, list[str]]]


def state_tables(state_schema: str) -> list[TableClause]:
    return [table(name, column("thread_id"), schema=state_schema) for name in STATE_TABLES]


def threads_of(tenant_id: UUID, conversations: Sequence[UUID]) -> list[str]:
    """LangGraph thread ids, `<tenant_id>:<conversation_id>` (data LLD 2.5)."""
    return [f"{tenant_id}:{each}" for each in conversations]


def summaries_of(found: Reach, held: HeldParties) -> ColumnElement[bool]:
    """The summaries of the subject's chats or calls, apart from any that also concerns a chat or call a hold
    covers."""
    summary = InteractionSummary
    return and_(
        or_(summary.conversation_id.in_(found.conversations), summary.call_id.in_(found.calls)),
        or_(summary.conversation_id.is_(None), summary.conversation_id.not_in(held.covered_conversations())),
        or_(summary.call_id.is_(None), summary.call_id.not_in(held.covered_calls())),
    )


async def eval_cases_of(
    session: AsyncSession, subject: Subject, found: Reach, held: HeldParties
) -> list[UUID]:
    """The evaluation examples taken from the subject: their record, their chats' feedback and summaries, and
    their merge decisions."""
    p = subject.patient_id
    feedback = select(AnswerFeedback.id).where(AnswerFeedback.agent_run_id.in_(found.runs))
    summaries = select(InteractionSummary.id).where(summaries_of(found, held))
    decisions = select(MergeDecision.id).where(
        or_(MergeDecision.survivor_patient_id == p, MergeDecision.merged_patient_id == p) if p else false()
    )
    return list(
        await session.scalars(
            select(EvalCase.id).where(
                or_(
                    EvalCase.patient_id == p if p is not None else false(),
                    (EvalCase.source_kind == "answer_feedback") & EvalCase.source_id.in_(feedback),
                    (EvalCase.source_kind == "interaction_summary") & EvalCase.source_id.in_(summaries),
                    (EvalCase.source_kind == "merge_decision") & EvalCase.source_id.in_(decisions),
                )
            )
        )
    )


async def threads_with_rows(session: AsyncSession, state_schema: str, threads: Sequence[str]) -> list[str]:
    present: set[str] = set()
    for state in state_tables(state_schema):
        present.update(
            await session.scalars(select(state.c.thread_id).where(state.c.thread_id.in_(threads)).distinct())
        )
    return [each for each in threads if each in present]


async def take(session: AsyncSession, subject: Subject, tenant_id: UUID, state_schema: str) -> Inventory:
    """Per step, the ids its store still holds, read before anything is deleted."""
    held = await held_parties(session)
    found = await reach(session, subject, held)
    summaries = await session.scalars(select(InteractionSummary.id).where(summaries_of(found, held)))
    recordings = await session.scalars(
        select(Call.id).where(Call.id.in_(found.calls), Call.recording_object_key.is_not(None))
    )
    transcripts = await session.scalars(
        select(Call.id).where(Call.id.in_(found.calls), Call.transcript_ct.is_not(None))
    )
    documents: list[UUID] = []
    if subject.patient_id is not None:
        documents.extend(
            await session.scalars(
                select(Document.id).where(
                    Document.patient_id == subject.patient_id, Document.kind.in_(ERASABLE_DOCUMENTS)
                )
            )
        )
    threads = await threads_with_rows(session, state_schema, threads_of(tenant_id, found.conversations))
    return {
        "checkpoints": {"threads": threads},
        "langfuse_traces": {"conversations": _text(found.conversations)},
        "eval_cases": {"cases": _text(await eval_cases_of(session, subject, found, held))},
        "recordings": {"calls": _text(recordings)},
        "transcripts": {"calls": _text(transcripts), "summaries": _text(summaries)},
        "s3_objects": {"documents": _text(documents)},
    }


async def left_in_stores(
    session: AsyncSession, subject: Subject, tenant_id: UUID, state_schema: str
) -> dict[str, int]:
    """The database step's last check: checkpoint threads, transcripts and summaries of the subject that are
    still there, by the inventory's own rules; each count is 0 when the earlier steps saw everything."""
    held = await held_parties(session)
    found = await reach(session, subject, held)
    threads = await threads_with_rows(session, state_schema, threads_of(tenant_id, found.conversations))
    transcripts = await session.scalar(
        select(func.count()).where(Call.id.in_(found.calls), Call.transcript_ct.is_not(None))
    )
    summaries = await session.scalar(select(func.count()).where(summaries_of(found, held)))
    return {
        "checkpoint_threads": len(threads),
        "call_transcripts": int(transcripts or 0),
        "interaction_summaries": int(summaries or 0),
    }


def _text(ids: Any) -> list[str]:
    return [str(each) for each in ids]
