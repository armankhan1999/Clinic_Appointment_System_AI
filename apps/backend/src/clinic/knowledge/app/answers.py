"""Approved answers: an edit waits for a second staff member (E10-S12-T03, E10-S12-AC4, AC5; backend LLD 9.3).

The assistant quotes `clinic_info.answer` verbatim. Changing that text is two steps by two people:

1. `propose`: the editor's text is stored as a draft version in `translation_strings` (kind `answer`, key the
   answer's id, its locale). A newer proposal replaces an open draft; drafts are not versions of record.
2. `approve`: someone other than the draft's author makes it current. The version it replaces is kept with
   status `retired`, so the history shows every text patients were given. Revision 0027's check refuses an
   approved answer whose approver is its author, so the rule holds even outside this service.

A new answer, and a change to an approved answer's topic or aliases or its deletion, waits the same way
(revision 0038): `clinic_info.status` is 'pending' until someone other than its proposer approves it, and
`pending_change` holds the change while the approved values are served. Only approved answers are served
(services/faq.py, knowledge/app/retrieval.py). The Phase 1 FAQ admin (services/admin.py) proposes through
these same steps, so there is no path around the second person.

Every step is audited as `settings.assistant.updated` with hashes of the values only, never the values.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final

import structlog
from sqlalchemy import ColumnElement, delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.db.models import ClinicInfo
from clinic.identity.app.access import HOSPITAL, StaffPrincipal
from clinic.identity.domain.permissions import Permission
from clinic.knowledge.domain.errors import AnswerApprovalRequired, SegregationOfDuties
from clinic.platform.infra.models import TranslationString
from clinic.services.availability import utc_now
from clinic.services.booking import constraint_name
from clinic.services.faq import normalise_name
from clinic.shared.db.unit_of_work import SessionSource, UnitOfWork
from clinic.shared.errors import Conflict, NotFound, PreconditionFailed
from clinic.shared.origin import Origin
from clinic.shared.ports import AuditEntry, AuditWriter
from clinic.shared.tenancy import current_tenant

log = structlog.get_logger(__name__)

KIND: Final = "answer"
AUDIT_ACTION: Final = "settings.assistant.updated"
MAX_ANSWERS: Final = 500  # one hospital's answers: Phase 1 hospitals have a few dozen
MAX_VERSIONS: Final = 50
# Revision 0021's key and its temporary name while 0021 runs (rule M-10), as services/admin.py maps them.
TOPIC_TAKEN: Final = frozenset({"uq_clinic_info_topic", "uq_clinic_info_topic_t"})


@dataclass(frozen=True, slots=True)
class DraftView:
    id: uuid.UUID
    text: str
    by_you: bool  # the author cannot approve it
    created_at: datetime


@dataclass(frozen=True, slots=True)
class AnswerView:
    id: uuid.UUID
    topic: str
    aliases: tuple[str, ...]
    locale: str
    branch_id: uuid.UUID | None
    text: str
    version: int
    updated_at: datetime
    draft: DraftView | None
    status: str  # approved (served) or pending (new, not served yet)
    pending_change: dict[str, Any] | None  # topic, aliases or delete, waiting for a second person
    proposed_by_you: bool  # the proposer of the new entry or the change cannot approve it


@dataclass(frozen=True, slots=True)
class VersionView:
    id: uuid.UUID
    status: str  # draft, approved (current) or retired
    text: str
    created_at: datetime
    created_by: uuid.UUID | None
    approved_by: uuid.UUID | None
    approved_at: datetime | None


class AnswerApprovals:
    def __init__(
        self, sessions: SessionSource, audit: AuditWriter, *, clock: Callable[[], datetime] = utc_now
    ) -> None:
        self._sessions = sessions
        self._audit = audit
        self._clock = clock

    async def list(self, principal: StaffPrincipal) -> tuple[AnswerView, ...]:
        principal.access.authorize(Permission.ANSWERS_MANAGE, HOSPITAL)
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            answers = (
                await uow.session.scalars(
                    select(ClinicInfo).order_by(ClinicInfo.topic, ClinicInfo.locale).limit(MAX_ANSWERS)
                )
            ).all()
            drafts = {
                (row.message_key, row.locale): row
                for row in await uow.session.scalars(
                    select(TranslationString).where(
                        TranslationString.kind == KIND, TranslationString.status == "draft"
                    )
                )
            }
        return tuple(_view(a, drafts.get((str(a.id), a.locale)), principal) for a in answers)

    async def propose(
        self,
        principal: StaffPrincipal,
        answer_id: uuid.UUID,
        text: str,
        origin: Origin,
        expected_version: int,
    ) -> AnswerView:
        principal.access.authorize(Permission.ANSWERS_MANAGE, HOSPITAL)
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            answer = await _answer(uow, answer_id, expected_version)
            if answer.status != "approved":
                raise AnswerApprovalRequired(
                    "This answer is new: approve or remove it before changing its text."
                )
            draft = await stage_text_draft(uow.session, answer, text, principal.user_id)
            answer.version += 1  # an approval under the old If-Match is refused: it saw other text
            await uow.session.flush()
            await uow.session.refresh(answer)
            self._write_audit(uow, answer, origin, step="draft", before=answer.answer, after=text)
            view = _view(answer, draft, principal)
        log.info("answer_draft_saved", answer_id=str(answer_id))
        return view

    async def discard(self, principal: StaffPrincipal, answer_id: uuid.UUID, origin: Origin) -> None:
        principal.access.authorize(Permission.ANSWERS_MANAGE, HOSPITAL)
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            answer = await _answer(uow, answer_id, None)
            removed = await uow.session.execute(
                delete(TranslationString)
                .where(*_of(str(answer.id), answer.locale), TranslationString.status == "draft")
                .returning(TranslationString.text_value)
            )
            dropped = removed.scalar_one_or_none()
            if dropped is None:
                raise NotFound()
            self._write_audit(uow, answer, origin, step="discard", before=dropped, after=answer.answer)

    async def approve(
        self,
        principal: StaffPrincipal,
        answer_id: uuid.UUID,
        draft_id: uuid.UUID,
        origin: Origin,
        expected_version: int,
    ) -> AnswerView:
        principal.access.authorize(Permission.ANSWERS_MANAGE, HOSPITAL)
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            answer = await _answer(uow, answer_id, expected_version)
            key = str(answer.id)
            draft = await uow.session.scalar(
                select(TranslationString)
                .where(
                    *_of(key, answer.locale),
                    TranslationString.id == draft_id,
                    TranslationString.status == "draft",
                )
                .with_for_update()
            )
            if draft is None:
                raise NotFound()
            if draft.created_by == principal.user_id:
                raise SegregationOfDuties("Someone other than the author of this text must approve it.")
            now = await uow.session.scalar(select(func.now())) or self._clock()
            current = await uow.session.scalar(
                select(TranslationString)
                .where(*_of(key, answer.locale), TranslationString.status == "approved")
                .with_for_update()
            )
            if current is not None:
                current.status, current.updated_by = "retired", principal.user_id
            else:
                # The first edit of a Phase 1 answer: keep the text patients were given until now.
                uow.session.add(
                    TranslationString(
                        kind=KIND,
                        message_key=key,
                        locale=answer.locale,
                        text_value=answer.answer,
                        status="retired",
                        created_by=answer.updated_by,
                        updated_by=principal.user_id,
                        created_at=answer.updated_at,  # when patients first got it, so history stays in order
                    )
                )
            await uow.session.flush()  # the partial unique index allows one approved row per answer
            before = answer.answer
            draft.status, draft.approved_by, draft.approved_at = "approved", principal.user_id, now
            draft.updated_by = principal.user_id
            answer.answer, answer.updated_by = draft.text_value, principal.user_id
            answer.version += 1
            await uow.session.flush()
            await uow.session.refresh(answer)
            self._write_audit(uow, answer, origin, step="approve", before=before, after=answer.answer)
            view = _view(answer, None, principal)
        log.info("answer_approved", answer_id=str(answer_id), version=view.version)
        return view

    async def approve_change(
        self, principal: StaffPrincipal, answer_id: uuid.UUID, origin: Origin, expected_version: int
    ) -> None:
        """Approve a new answer, or the pending change to an approved one, as someone not its proposer."""
        principal.access.authorize(Permission.ANSWERS_MANAGE, HOSPITAL)
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            answer = await _answer(uow, answer_id, expected_version)
            change = answer.pending_change
            if answer.status == "approved" and change is None:
                raise NotFound()
            if answer.proposed_by == principal.user_id:
                raise SegregationOfDuties("Someone other than the person who proposed this must approve it.")
            now = await uow.session.scalar(select(func.now())) or self._clock()
            before, step = _structure(answer), "approve_change"
            if answer.status == "pending":
                step = "approve_new"
                if taken := await names_taken(
                    uow.session, (answer.topic, *answer.aliases), except_id=answer.id
                ):
                    raise Conflict(f"Another answer already uses {', '.join(sorted(taken))}.")
                uow.session.add(
                    TranslationString(
                        kind=KIND,
                        message_key=str(answer.id),
                        locale=answer.locale,
                        text_value=answer.answer,
                        status="approved",
                        created_by=answer.proposed_by,
                        updated_by=principal.user_id,
                        approved_by=principal.user_id,
                        approved_at=now,
                    )
                )
                answer.status = "approved"
            elif change is not None and change.get("delete"):
                await uow.session.execute(
                    update(TranslationString)
                    .where(*_of(str(answer.id), answer.locale), TranslationString.status != "retired")
                    .values(status="retired", updated_by=principal.user_id)
                )
                await uow.session.execute(
                    delete(TranslationString).where(
                        *_of(str(answer.id), answer.locale), TranslationString.status == "draft"
                    )
                )
                self._write_change_audit(uow, answer, origin, "approve_delete", before, {})
                await uow.session.delete(answer)
                return
            elif change is not None:
                if taken := await names_taken(uow.session, _names(change), except_id=answer.id):
                    raise Conflict(f"Another answer already uses {', '.join(sorted(taken))}.")
                if "topic" in change:
                    answer.topic = change["topic"]
                if "aliases" in change:
                    answer.aliases = list(change["aliases"])
            answer.pending_change, answer.proposed_by = None, None
            answer.updated_by = principal.user_id
            answer.version += 1
            try:
                await uow.session.flush()
            except IntegrityError as exc:
                if constraint_name(exc) not in TOPIC_TAKEN:
                    raise
                raise Conflict("Another answer already uses that topic.") from exc
            self._write_change_audit(uow, answer, origin, step, before, _structure(answer))
        log.info("answer_change_approved", answer_id=str(answer_id), step=step)

    async def discard_change(self, principal: StaffPrincipal, answer_id: uuid.UUID, origin: Origin) -> None:
        """Drop a new answer that was never approved, or the pending change to an approved one."""
        principal.access.authorize(Permission.ANSWERS_MANAGE, HOSPITAL)
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            answer = await _answer(uow, answer_id, None)
            before = _structure(answer)
            if answer.status == "pending":
                self._write_change_audit(uow, answer, origin, "discard_new", before, {})
                await uow.session.delete(answer)
                return
            if answer.pending_change is None:
                raise NotFound()
            answer.pending_change, answer.proposed_by = None, None
            answer.version += 1
            await uow.session.flush()
            self._write_change_audit(uow, answer, origin, "discard_change", before, _structure(answer))

    async def versions(self, principal: StaffPrincipal, answer_id: uuid.UUID) -> tuple[VersionView, ...]:
        principal.access.authorize(Permission.ANSWERS_MANAGE, HOSPITAL)
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            answer = await _answer(uow, answer_id, None, lock=False)
            rows = (
                await uow.session.scalars(
                    select(TranslationString)
                    .where(*_of(str(answer.id), answer.locale))
                    .order_by(TranslationString.created_at.desc(), TranslationString.id)
                    .limit(MAX_VERSIONS)
                )
            ).all()
        return tuple(
            VersionView(
                id=row.id,
                status=row.status,
                text=row.text_value,
                created_at=row.created_at,
                created_by=row.created_by,
                approved_by=row.approved_by,
                approved_at=row.approved_at,
            )
            for row in rows
        )

    def _write_change_audit(
        self,
        uow: UnitOfWork,
        answer: ClinicInfo,
        origin: Origin,
        step: str,
        before: dict[str, Any],
        after: dict[str, Any],
    ) -> None:
        self._audit.write(
            uow.session,
            AuditEntry(
                action=AUDIT_ACTION,
                entity_type="clinic_info",
                entity_id=str(answer.id),
                branch_id=answer.branch_id,
                before=before,
                after=after,
                args={"step": step, "locale": answer.locale},
                ip=origin.ip,
                user_agent=origin.user_agent,
            ),
        )

    def _write_audit(
        self, uow: UnitOfWork, answer: ClinicInfo, origin: Origin, *, step: str, before: str, after: str
    ) -> None:
        # The texts are hashed by the audit writer; the row proves what changed without holding them.
        self._audit.write(
            uow.session,
            AuditEntry(
                action=AUDIT_ACTION,
                entity_type="clinic_info",
                entity_id=str(answer.id),
                branch_id=answer.branch_id,
                before={"answer": before},
                after={"answer": after},
                args={"step": step, "locale": answer.locale},
                ip=origin.ip,
                user_agent=origin.user_agent,
            ),
        )


def _structure(answer: ClinicInfo) -> dict[str, Any]:
    return {
        "topic": answer.topic,
        "aliases": list(answer.aliases),
        "answer": answer.answer,
        "status": answer.status,
        "pending_change": answer.pending_change,
    }


def _names(change: dict[str, Any]) -> tuple[str, ...]:
    return tuple(name for name in (change.get("topic"), *change.get("aliases", ())) if name)


async def names_taken(
    session: AsyncSession, names: Iterable[str], *, except_id: uuid.UUID | None
) -> set[str]:
    """The given topics and aliases that another answer already uses, as served or as proposed, compared as
    a patient's word is matched (services/faq.py): an alias may not take over another answer's name."""
    wanted = {normalise_name(name): name for name in names}
    rows = await session.execute(
        select(ClinicInfo.id, ClinicInfo.topic, ClinicInfo.aliases, ClinicInfo.pending_change)
    )
    taken: set[str] = set()
    for row in rows:
        if row.id == except_id:
            continue
        others = {row.topic, *row.aliases, *_names(row.pending_change or {})}
        taken |= {normalise_name(other) for other in others}
    return {wanted[key] for key in wanted.keys() & taken}


async def stage_text_draft(
    session: AsyncSession, answer: ClinicInfo, text: str, author: uuid.UUID
) -> TranslationString:
    """New text for an approved answer, kept as its one open draft until someone else approves it."""
    key = str(answer.id)
    await session.execute(
        delete(TranslationString).where(*_of(key, answer.locale), TranslationString.status == "draft")
    )
    draft = TranslationString(
        kind=KIND,
        message_key=key,
        locale=answer.locale,
        text_value=text,
        status="draft",
        created_by=author,
        updated_by=author,
    )
    session.add(draft)
    await session.flush()
    return draft


def _of(key: str, locale: str) -> tuple[ColumnElement[bool], ...]:
    return (
        TranslationString.kind == KIND,
        TranslationString.message_key == key,
        TranslationString.locale == locale,
    )


async def _answer(
    uow: UnitOfWork, answer_id: uuid.UUID, expected_version: int | None, *, lock: bool = True
) -> ClinicInfo:
    query = select(ClinicInfo).where(ClinicInfo.id == answer_id)
    answer = await uow.session.scalar(query.with_for_update() if lock else query)
    if answer is None:
        raise NotFound()
    if expected_version is not None and answer.version != expected_version:
        raise PreconditionFailed()
    return answer


def _view(answer: ClinicInfo, draft: TranslationString | None, principal: StaffPrincipal) -> AnswerView:
    return AnswerView(
        id=answer.id,
        topic=answer.topic,
        aliases=tuple(answer.aliases),
        locale=answer.locale,
        branch_id=answer.branch_id,
        text=answer.answer,
        version=answer.version,
        updated_at=answer.updated_at,
        draft=DraftView(draft.id, draft.text_value, draft.created_by == principal.user_id, draft.created_at)
        if draft is not None
        else None,
        status=answer.status,
        pending_change=answer.pending_change,
        proposed_by_you=answer.proposed_by == principal.user_id,
    )
