"""The erasure's step runners (E02-S07-T01, T02, T04; E02-S06-T01; data LLD 5.3 "Erasure steps by store").

Each runner gets the step's inventory (opaque ids taken before anything was deleted), works as
clinic_maintenance in the tenant's transaction, verifies its store and returns what it did, or raises
StepFailedError with a code and ids or counts only. Every runner is idempotent: a rerun finds nothing left.

- checkpoints: each listed thread still reachable through revision 0037's `delete_checkpoint_thread`, then a
  count of the three state tables for those thread ids must be 0 (E02-S07-AC1).
- langfuse_traces: this deployment sends no traces to any store yet (P6-S04 is not built). The step is
  not_applicable when none of the subject's assistant runs carries a trace id. A run that does carry one
  fails the step, because a trace store this code cannot reach would hold it.
- eval_cases: the listed cases still sourced from the subject are deleted and counted per suite
  (E02-S07-AC4). No suite version is stored yet (P6-S06), so the affected suites are listed for the
  certificate instead.
- vectors: a check, not a delete. Section 3.9 builds chunks only from approved hospital documents. The
  tenant's active chunks are searched for the subject's numbers: the person's phone (plain, else sealed), the
  account's phone and WhatsApp id. A sealed number that does not open fails the step, so the search never
  runs short; a hit fails it with the chunk ids, for the DPO to retract the document version (E02-S07-AC2).
  Knowledge gaps and routed questions whose redacted text still holds one of those numbers get "[removed]"
  in its place (data LLD 5.3, `knowledge_questions`: K, or P), checked again afterwards. Texts are compared
  by their digits only, with the digits of Indian scripts folded to 0-9, so "+91 98765 43210", "98765-43210"
  and a number in Devanagari digits all match the national number. The step takes the hold lock first.
  Names are not searched: a patient's name often matches a doctor's in the hospital's own documents.
- recordings: each listed call's recording erased from the object store, every version and copy, then
  checked gone and its key cleared (E02-S07-AC5).
- transcripts: the listed calls and summaries still reachable have their transcripts cleared and summaries
  deleted (a handoff ticket loses its pointer to one), then counted (E02-S07-AC5).
- s3_objects: the person's own copies (chat media, exports, support attachments) erased the same way and
  marked deleted; one a chat outside the subject's reach still shows stays (E02-S06-AC2). Clinical files
  are retained records and never listed.

Checkpoints, eval cases, recordings, transcripts and documents each take the tenant's hold lock shared, stop
when a hold now covers the subject, and work only on listed ids a fresh `reach` still finds: what a hold
placed since the inventory covers is kept and counted in `kept_for_holds` for the certificate (E02-S06-AC3).
- caches: no shared cache exists yet (Valkey is deferred, decision D-69). In-process entries expire within
  minutes, so the step is not_applicable.
- his_notice: not_applicable without a connector. With one, the step fails until connector notices are
  built (E08), so the DPO sends the notice by hand.
- db_rows: the tenant tables (erasure_db), verified by `identifiers_left` and by no checkpoint thread,
  transcript or summary of the subject being left (`left_in_stores`); always last.

An object key that does not parse, or names another tenant, fails the step before anything is erased from it.
Not built yet: payloads of dead letters stored as objects (the data LLD lists them under s3_objects).
"""

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final, Literal
from uuid import UUID

import phonenumbers
from sqlalchemy import ColumnElement, Text, delete, func, literal, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.assistant.infra.models import AgentRun, EvalCase
from clinic.care.infra.models import Document
from clinic.channels.app.outbound import HOLDER_WA_ID
from clinic.channels.infra.models import Call, InteractionSummary, Message
from clinic.compliance.app.erasure_db import (
    ERASABLE_DOCUMENTS,
    HeldParties,
    Reach,
    Subject,
    erase_rows,
    identifiers_left,
    lock_holds,
    reach,
)
from clinic.compliance.app.erasure_inventory import (
    eval_cases_of,
    left_in_stores,
    state_tables,
    summaries_of,
    threads_of,
)
from clinic.compliance.infra.models import ErasureJob
from clinic.db.models import HandoffTicket, Patient
from clinic.integration.infra.models import Connector
from clinic.knowledge.infra.models import KnowledgeChunk, KnowledgeGap, KnowledgeQuestion
from clinic.patients.app.family import HOLDER_PHONE, PERSON_PHONE
from clinic.patients.infra.models import AccountHolder
from clinic.shared.crypto import CipherError, Field, TenantKeys
from clinic.shared.object_store import ErasableObjectStore, ObjectKey
from clinic.shared.tenancy import current_tenant

LIVE_CONNECTORS: Final = ("testing", "active", "paused", "error")
REMOVED_TEXT: Final = "[removed]"  # data LLD 5.3, knowledge_questions
# The decimal digits of Arabic-Indic, Devanagari, Bengali, Gurmukhi, Gujarati, Odia, Tamil, Telugu, Kannada,
# Malayalam and full-width text: each block holds 0-9 in order from its zero.
_DIGIT_ZEROS: Final = (
    0x0660,
    0x06F0,
    0x0966,
    0x09E6,
    0x0A66,
    0x0AE6,
    0x0B66,
    0x0BE6,
    0x0C66,
    0x0CE6,
    0x0D66,
    0xFF10,
)
FOLD_FROM: Final = "".join(chr(zero + n) for zero in _DIGIT_ZEROS for n in range(10))
FOLD_TO: Final = "0123456789" * len(_DIGIT_ZEROS)
MIN_DIGITS: Final = 7  # shorter digit runs are too common in ordinary text to stand for a person


@dataclass(frozen=True, slots=True)
class StepRun:
    session: AsyncSession
    job: ErasureJob
    subject: Subject
    inventory: Mapping[str, Any]
    now: datetime
    keys: TenantKeys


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


def runners(state_schema: str, objects: ErasableObjectStore) -> Mapping[str, StepRunner]:
    """Every runner this release has: the checkpoints read the `state_schema` tables, and recordings and
    documents are erased from `objects`."""
    return {
        "checkpoints": Checkpoints(state_schema),
        "langfuse_traces": traces,
        "eval_cases": eval_cases,
        "vectors": vectors,
        "recordings": Recordings(objects),
        "transcripts": transcripts,
        "s3_objects": Documents(objects),
        "caches": caches,
        "his_notice": his_notice,
        "db_rows": Database(state_schema),
    }


class Checkpoints:
    def __init__(self, state_schema: str) -> None:
        self._tables = state_tables(state_schema)

    async def __call__(self, run: StepRun) -> StepDone:
        _, found = await _reachable(run)
        listed = [str(each) for each in run.inventory.get("threads", [])]
        reachable = set(threads_of(current_tenant().tenant_id, found.conversations))
        threads = [each for each in listed if each in reachable]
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
        kept = _kept(threads=len(listed) - len(threads))
        return StepDone(
            "done", deleted, {"threads": len(threads), "checkpoints_deleted": deleted, "kept_for_holds": kept}
        )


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
    held, found = await _reachable(run)
    listed = [UUID(each) for each in run.inventory.get("cases", [])]
    reachable = set(await eval_cases_of(run.session, run.subject, found, held))
    cases = [each for each in listed if each in reachable]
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
    return StepDone(
        "done",
        sum(suites.values()),
        {
            "suites": suites,
            "suite_version": "not_stored",
            "kept_for_holds": _kept(cases=len(listed) - len(cases)),
        },
    )


async def vectors(run: StepRun) -> StepDone:
    await _not_held(run)
    numbers = _digit_forms(await _phone_numbers(run))
    if not numbers:
        return StepDone("done", 0, {"searched": "no_phone_on_record", "hits": 0})

    def naming(column: Any) -> ColumnElement[bool]:
        return or_(*(_digits_of(column).contains(each, autoescape=True) for each in numbers))

    hits = list(
        await run.session.scalars(
            select(KnowledgeChunk.id).where(KnowledgeChunk.is_active, naming(KnowledgeChunk.content))
        )
    )
    if hits:
        raise StepFailedError("subject_in_knowledge", {"chunks": [str(each) for each in hits]})
    cleared = await _clear_knowledge_text(run, naming)
    return StepDone(
        "done",
        cleared,
        {"searched": "phone_numbers", "forms": len(numbers), "hits": 0, "texts_cleared": cleared},
    )


def _digits_of(column: Any) -> ColumnElement[str]:
    """The text's digits only, each script's digits folded to 0-9: spaces, dashes and brackets go."""
    return func.regexp_replace(func.translate(column, FOLD_FROM, FOLD_TO), "[^0-9]", "", "g", type_=Text())


def _digit_forms(numbers: list[str]) -> list[str]:
    """The digits each number is searched by: its national number, which every written form of it holds;
    all its digits when it does not parse. Runs under MIN_DIGITS are left out."""
    forms = []
    for number in numbers:
        try:
            forms.append(str(phonenumbers.parse(number, None).national_number))
        except phonenumbers.NumberParseException:
            forms.append("".join(each for each in number if each.isascii() and each.isdigit()))
    return [each for each in dict.fromkeys(forms) if len(each) >= MIN_DIGITS]


async def _clear_knowledge_text(run: StepRun, naming: Callable[[Any], ColumnElement[bool]]) -> int:
    """Unanswered questions and their routed copies are redacted before they are stored and link to no person;
    a number of the subject's that redaction missed is replaced, with the rest of that text (data LLD 5.3).
    Fails if any text still names one afterwards."""
    columns = (
        KnowledgeGap.question_redacted,
        KnowledgeQuestion.question_redacted,
        KnowledgeQuestion.answer_redacted,
    )
    cleared = 0
    for column in columns:
        result: Any = await run.session.execute(
            update(column.class_).where(naming(column)).values({column.key: REMOVED_TEXT})
        )
        cleared += int(result.rowcount)
    left = 0
    for column in columns:
        left += (
            await run.session.scalar(select(func.count()).select_from(column.class_).where(naming(column)))
            or 0
        )
    if left:
        raise StepFailedError("subject_in_knowledge_text", {"left": left})
    return cleared


async def transcripts(run: StepRun) -> StepDone:
    held, found = await _reachable(run)
    listed_calls = [UUID(each) for each in run.inventory.get("calls", [])]
    listed_summaries = [UUID(each) for each in run.inventory.get("summaries", [])]
    calls = [each for each in listed_calls if each in set(found.calls)]
    reachable = set(
        await run.session.scalars(
            select(InteractionSummary.id).where(
                InteractionSummary.id.in_(listed_summaries), summaries_of(found, held)
            )
        )
    )
    summaries = [each for each in listed_summaries if each in reachable]
    kept = _kept(calls=len(listed_calls) - len(calls), summaries=len(listed_summaries) - len(summaries))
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
        {
            "transcripts_cleared": int(cleared.rowcount),
            "summaries_deleted": int(removed.rowcount),
            "kept_for_holds": kept,
        },
    )


class Recordings:
    def __init__(self, objects: ErasableObjectStore) -> None:
        self._objects = objects

    async def __call__(self, run: StepRun) -> StepDone:
        _, found = await _reachable(run)
        listed = [UUID(each) for each in run.inventory.get("calls", [])]
        calls = [each for each in listed if each in set(found.calls)]
        rows = (
            await run.session.execute(
                select(Call.id, Call.recording_object_key).where(
                    Call.id.in_(calls), Call.recording_object_key.is_not(None)
                )
            )
        ).all()
        await _erase_objects(self._objects, [row.recording_object_key for row in rows])
        if rows:
            await run.session.execute(
                update(Call).where(Call.id.in_([row.id for row in rows])).values(recording_object_key=None)
            )
        kept = _kept(calls=len(listed) - len(calls))
        return StepDone("done", len(rows), {"recordings_erased": len(rows), "kept_for_holds": kept})


class Documents:
    def __init__(self, objects: ErasableObjectStore) -> None:
        self._objects = objects

    async def __call__(self, run: StepRun) -> StepDone:
        _, found = await _reachable(run)
        listed = [UUID(each) for each in run.inventory.get("documents", [])]
        if run.subject.patient_id is None or not listed:
            return StepDone("done", 0, {"objects_erased": 0})
        # Media a chat outside the subject's reach still shows: that chat is held, or someone else's.
        shown_elsewhere = select(Message.media_document_id).where(
            Message.media_document_id.is_not(None), Message.conversation_id.not_in(found.conversations)
        )
        rows = (
            await run.session.execute(
                select(Document.id, Document.object_key).where(
                    Document.id.in_(listed),
                    Document.patient_id == run.subject.patient_id,
                    Document.kind.in_(ERASABLE_DOCUMENTS),
                    Document.id.not_in(shown_elsewhere),
                )
            )
        ).all()
        await _erase_objects(self._objects, [row.object_key for row in rows])
        if rows:
            await run.session.execute(
                update(Document)
                .where(Document.id.in_([row.id for row in rows]))
                .values(deleted_at=func.coalesce(Document.deleted_at, run.now))
            )
        kept = _kept(documents=len(listed) - len(rows))
        return StepDone("done", len(rows), {"objects_erased": len(rows), "kept_for_holds": kept})


async def caches(run: StepRun) -> StepDone:
    return StepDone("not_applicable", 0, {"reason": "no_shared_cache"})  # decision D-69


async def his_notice(run: StepRun) -> StepDone:
    live = await run.session.scalar(select(func.count()).where(Connector.status.in_(LIVE_CONNECTORS)))
    if live:
        raise StepFailedError("connector_notice_not_built", {"connectors": int(live)})
    return StepDone("not_applicable", 0, {"reason": "no_connector"})


class Database:
    """`db_rows`: the tenant tables (E02-S06-T01), verified by `identifiers_left`, and the stores the earlier
    steps cleared checked once more in the same transaction: a chat turn or summary written after them fails
    the step, and the next delivery's inventory reopens the step that missed it."""

    def __init__(self, state_schema: str) -> None:
        self._state_schema = state_schema

    async def __call__(self, run: StepRun) -> StepDone:
        session, subject = run.session, run.subject
        erased = await erase_rows(session, run.job.id, subject, run.job.approved_by, run.now)
        if erased.held_by:  # a hold placed since this delivery checked
            raise StepFailedError("held", {"held_by": [str(each) for each in erased.held_by]})
        left = await identifiers_left(
            session, subject, identity_retained=erased.identity_retained, now=run.now
        )
        left.update(await left_in_stores(session, subject, current_tenant().tenant_id, self._state_schema))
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


async def _reachable(run: StepRun) -> tuple[HeldParties, Reach]:
    """The holds and what the subject still reaches, under the hold lock until the step's transaction ends."""
    held = await _not_held(run)
    return held, await reach(run.session, run.subject, held)


async def _not_held(run: StepRun) -> HeldParties:
    """The holds, under the hold lock until the step's transaction ends; fails if one covers the subject."""
    held = await lock_holds(run.session)
    if held_by := held.covering(run.subject):  # a hold placed since this delivery checked
        raise StepFailedError("held", {"held_by": [str(each) for each in held_by]})
    return held


async def _erase_objects(objects: ErasableObjectStore, texts: list[str]) -> None:
    """Every version of each object, in every copy; fails while any is still stored."""
    tenant_id = current_tenant().tenant_id
    keys = []
    for text in texts:
        try:
            key = ObjectKey.parse(text)
        except ValueError:
            raise StepFailedError("object_key_unreadable") from None
        if key.tenant_id != tenant_id:  # never another tenant's object, whatever a row says
            raise StepFailedError("object_key_foreign")
        keys.append(key)
    left = 0
    for key in keys:
        await objects.erase(key)
        left += await objects.remaining(key)
    if left:
        raise StepFailedError("objects_left", {"versions": left})


def _kept(**counts: int) -> dict[str, int]:
    return {name: count for name, count in counts.items() if count}


async def _phone_numbers(run: StepRun) -> list[str]:
    """The subject's numbers as stored, read before the database step clears them. Raises StepFailedError
    when a sealed number does not open."""
    session, subject, numbers = run.session, run.subject, []
    if subject.patient_id is not None:
        person = (
            await session.execute(
                select(Patient.phone, Patient.phone_ct).where(Patient.id == subject.patient_id)
            )
        ).one_or_none()
        if person is not None and person.phone:
            numbers.append(person.phone)
        elif person is not None and person.phone_ct is not None:
            numbers.append(_open(run.keys, PERSON_PHONE, subject.patient_id, person.phone_ct))
    if subject.account_holder_id is not None:
        holder = (
            await session.execute(
                select(AccountHolder.phone_ct, AccountHolder.whatsapp_wa_id_ct).where(
                    AccountHolder.id == subject.account_holder_id
                )
            )
        ).one_or_none()
        if holder is not None and holder.phone_ct is not None:
            numbers.append(_open(run.keys, HOLDER_PHONE, subject.account_holder_id, holder.phone_ct))
        if holder is not None and holder.whatsapp_wa_id_ct is not None:
            wa_id = _open(run.keys, HOLDER_WA_ID, subject.account_holder_id, holder.whatsapp_wa_id_ct)
            numbers.append(f"+{wa_id}")
    return numbers


def _open(keys: TenantKeys, field: Field, row_id: UUID, sealed: bytes) -> str:
    try:
        return keys.open_text(field, row_id, sealed)
    except CipherError:
        raise StepFailedError("phone_unreadable", {"field": f"{field.table}.{field.column}"}) from None


def _schema(session: AsyncSession) -> str:
    return str(session.get_bind().get_execution_options()["schema_translate_map"][None])
