"""What each erasure step still has to do: the opaque ids per store (E02-S06-T02; data LLD 5.3).

Taken when the job opens, and again before the database step in that step's transaction, so a chat turn, call
or summary written after the job opened is erased too. Each list holds only what is still there: the threads
with checkpoint rows, the calls with a transcript or a recording, and the summaries, eval cases and erasable
documents that exist. Rows shared with a held party are left out (`reach`).
"""

from collections.abc import Sequence
from typing import Any, Final
from uuid import UUID

from sqlalchemy import ColumnElement, TableClause, and_, column, false, func, or_, select, table
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.assistant.infra.models import EvalCase
from clinic.care.infra.models import Document
from clinic.channels.infra.models import Call, InteractionSummary
from clinic.compliance.app.erasure_db import ERASABLE_DOCUMENTS, Reach, Subject, reach
from clinic.knowledge.infra.models import AnswerFeedback
from clinic.patients.infra.models import MergeDecision

STATE_TABLES: Final = ("checkpoints", "checkpoint_blobs", "checkpoint_writes")

type Inventory = dict[str, dict[str, list[str]]]


def state_tables(state_schema: str) -> list[TableClause]:
    return [table(name, column("thread_id"), schema=state_schema) for name in STATE_TABLES]


def threads_of(tenant_id: UUID, conversations: Sequence[UUID]) -> list[str]:
    """LangGraph thread ids, `<tenant_id>:<conversation_id>` (data LLD 2.5)."""
    return [f"{tenant_id}:{each}" for each in conversations]


def summaries_of(found: Reach) -> ColumnElement[bool]:
    """The summaries of the subject's chats and calls; one that also concerns a held chat or call stays."""
    return and_(
        or_(
            InteractionSummary.conversation_id.is_(None),
            InteractionSummary.conversation_id.in_(found.conversations),
        ),
        or_(InteractionSummary.call_id.is_(None), InteractionSummary.call_id.in_(found.calls)),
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
    found = await reach(session, subject)
    summaries = list(await session.scalars(select(InteractionSummary.id).where(summaries_of(found))))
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
    recordings = await session.scalars(
        select(Call.id).where(Call.id.in_(found.calls), Call.recording_object_key.is_not(None))
    )
    transcripts = await session.scalars(
        select(Call.id).where(Call.id.in_(found.calls), Call.transcript_ct.is_not(None))
    )
    documents: list[UUID] = []
    if p is not None:
        documents.extend(
            await session.scalars(
                select(Document.id).where(Document.patient_id == p, Document.kind.in_(ERASABLE_DOCUMENTS))
            )
        )
    threads = await threads_with_rows(session, state_schema, threads_of(tenant_id, found.conversations))
    return {
        "checkpoints": {"threads": threads},
        "langfuse_traces": {"conversations": [str(each) for each in found.conversations]},
        "eval_cases": {"cases": _text(cases)},
        "recordings": {"calls": _text(recordings)},
        "transcripts": {"calls": _text(transcripts), "summaries": _text(summaries)},
        "s3_objects": {"documents": _text(documents)},
    }


async def left_in_stores(
    session: AsyncSession, subject: Subject, tenant_id: UUID, state_schema: str
) -> dict[str, int]:
    """The database step's last check: checkpoint threads, transcripts and summaries of the subject that are
    still there, each count 0 when the earlier steps saw everything."""
    found = await reach(session, subject)
    threads = await threads_with_rows(session, state_schema, threads_of(tenant_id, found.conversations))
    transcripts = await session.scalar(
        select(func.count()).where(Call.id.in_(found.calls), Call.transcript_ct.is_not(None))
    )
    summaries = await session.scalar(select(func.count()).where(summaries_of(found)))
    return {
        "checkpoint_threads": len(threads),
        "call_transcripts": int(transcripts or 0),
        "interaction_summaries": int(summaries or 0),
    }


def _text(ids: Any) -> list[str]:
    return [str(each) for each in ids]
