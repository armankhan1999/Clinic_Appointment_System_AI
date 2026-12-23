"""A hospital's fixed texts in each language, served only once a staff member approves them (E10-S05-T02,
E10-S05-AC2, AC3; backend LLD 7.3 `/tenant/texts`; CTL-49).

Fixed texts are the messages code sends as they are: confirmations, errors, the emergency reply, handoff
messages. The product ships an approved set in English and Hindi (`defaults`). A hospital may word any of
them its own way, in `translation_strings` kind `message_phrase`:

1. `propose` stores the new wording as a `draft` for one language. It needs the default's placeholders, such
   as `{number}`, exactly once each, so a reply can never lose the casualty number.
2. `approve` by someone other than the draft's author makes it the text patients get; the text it replaces
   is kept as `retired`. Approving a new English text retires that text's translations, which said the old
   English, and asks the model for a `machine_draft` in each other language the hospital offers. Until a
   person approves a translation, patients in that language get the hospital's English text, and the screen
   tells staff so (`stand_in`).

Nothing a model wrote is ever served: `served_texts` reads approved rows only.
"""

from __future__ import annotations

import asyncio
import re
import uuid
from collections import Counter
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Final, Literal

import structlog
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.identity.app.access import HOSPITAL, StaffPrincipal
from clinic.identity.domain.permissions import Permission
from clinic.knowledge.domain.errors import SegregationOfDuties
from clinic.platform.infra.models import TranslationString
from clinic.services.availability import utc_now
from clinic.shared.db.unit_of_work import SessionSource, UnitOfWork
from clinic.shared.errors import Conflict, FieldProblem, NotFound, PreconditionFailed, ValidationProblem
from clinic.shared.origin import Origin
from clinic.shared.ports import AuditEntry, AuditWriter
from clinic.shared.tenancy import current_tenant

log = structlog.get_logger(__name__)

KIND: Final = "message_phrase"
ENGLISH: Final = "en"
AUDIT_ACTION: Final = "settings.texts.updated"
OPEN: Final = ("draft", "machine_draft")
MAX_TEXT_CHARS: Final = 2000
_PLACEHOLDER = re.compile(r"\{[a-z_]+\}")

type Source = Literal["product", "hospital", "english_stand_in"]
# A draft in `locale` of an approved English text, or None when the model gave none.
type Drafter = Callable[[str, str], Awaitable[str | None]]


@dataclass(frozen=True, slots=True)
class Catalogue:
    """The product's approved fixed texts: locale -> key -> text. English holds every key."""

    texts: Mapping[str, Mapping[str, str]]

    @property
    def keys(self) -> tuple[str, ...]:
        return tuple(sorted(self.texts[ENGLISH]))

    def default(self, key: str, locale: str) -> str | None:
        return self.texts.get(locale, {}).get(key)


@dataclass(frozen=True, slots=True)
class TextVersion:
    id: uuid.UUID
    text: str
    status: str  # draft, machine_draft or approved
    by_you: bool  # the author cannot approve it
    created_at: datetime
    version: int


@dataclass(frozen=True, slots=True)
class Entry:
    locale: str
    served: str  # what a patient in this language gets now
    source: Source
    approved: TextVersion | None  # the hospital's approved wording
    draft: TextVersion | None  # waiting for a second person


@dataclass(frozen=True, slots=True)
class TextView:
    key: str
    english: Entry
    translation: Entry | None  # None when the list is for English only

    @property
    def stand_in(self) -> bool:
        """Patients in the translation's language get the English text until a translation is approved."""
        return self.translation is not None and self.translation.source == "english_stand_in"


@dataclass(frozen=True, slots=True)
class Approved:
    view: TextView
    translations: Mapping[str, Literal["drafted", "unavailable"]]  # locale -> machine draft outcome


async def served_texts(session: AsyncSession, locale: str) -> dict[str, str]:
    """The hospital's approved wording of each fixed text for a patient in `locale`, in the caller's unit of
    work: its approved text in `locale`, else its approved English (the stand-in). Keys missing here use the
    product's text in `locale`, else in English."""
    rows = (
        await session.execute(
            select(
                TranslationString.message_key, TranslationString.locale, TranslationString.text_value
            ).where(
                TranslationString.kind == KIND,
                TranslationString.status == "approved",
                TranslationString.locale.in_({locale, ENGLISH}),
            )
        )
    ).all()
    english = {key: text for key, found, text in rows if found == ENGLISH}
    own = {key: text for key, found, text in rows if found == locale}
    return {**english, **own}


def placeholders(text: str) -> Counter[str]:
    """`{number}`, `{doctor}`: filled in by code when the text is sent, so every wording keeps them."""
    return Counter(_PLACEHOLDER.findall(text))


def _placeholders(text: str) -> list[str]:
    return sorted(placeholders(text).elements())


class FixedTexts:
    def __init__(
        self,
        sessions: SessionSource,
        audit: AuditWriter,
        catalogue: Catalogue,
        drafter: Drafter | None,
        languages: Callable[[UnitOfWork], Awaitable[Sequence[str]]],
        *,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self._sessions = sessions
        self._audit = audit
        self._catalogue = catalogue
        self._drafter = drafter
        self._languages = languages  # the hospital's enabled reply languages
        self._clock = clock

    async def list(self, principal: StaffPrincipal, locale: str) -> tuple[TextView, ...]:
        principal.access.authorize(Permission.TENANT_TEXTS_READ, HOSPITAL)
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            rows = await _rows(uow.session, {ENGLISH, locale})
        return tuple(self._view(key, locale, rows, principal) for key in self._catalogue.keys)

    async def propose(
        self, principal: StaffPrincipal, key: str, locale: str, text: str, origin: Origin
    ) -> TextView:
        principal.access.authorize(Permission.TENANT_TEXTS_WRITE, HOSPITAL)
        default = self._catalogue.default(key, ENGLISH)
        if default is None:
            raise _invalid("/key", "unknown", "There is no fixed text with this key.")
        wording = text.strip()
        if _placeholders(wording) != _placeholders(default):
            names = ", ".join(_placeholders(default)) or "none"
            raise _invalid("/text", "placeholders", f"Keep each placeholder once, as in English: {names}.")
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            if locale not in {ENGLISH, *await self._languages(uow)}:
                raise _invalid("/locale", "not_enabled", "Turn this language on for the assistant first.")
            await _drop_open(uow.session, key, locale)
            draft = TranslationString(
                kind=KIND, message_key=key, locale=locale, text_value=wording, status="draft",
                created_by=principal.user_id, updated_by=principal.user_id,
            )  # fmt: skip
            uow.session.add(draft)
            await uow.session.flush()
            self._write_audit(uow, draft, origin, step="draft")
            rows = await _rows(uow.session, {ENGLISH, locale})
        log.info("fixed_text_draft_saved", key=key, locale=locale)
        return self._view(key, locale, rows, principal)

    async def approve(
        self, principal: StaffPrincipal, text_id: uuid.UUID, origin: Origin, expected_version: int
    ) -> Approved:
        principal.access.authorize(Permission.TENANT_TEXTS_APPROVE, HOSPITAL)
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            draft = await uow.session.scalar(
                select(TranslationString)
                .where(TranslationString.id == text_id, TranslationString.kind == KIND)
                .with_for_update()
            )
            if draft is None:
                raise NotFound()
            if draft.version != expected_version:
                raise PreconditionFailed()
            if draft.status not in OPEN:
                raise Conflict("This text is not waiting for approval.")
            if draft.created_by == principal.user_id:
                raise SegregationOfDuties("Someone other than its author must approve this text.")
            key, locale = draft.message_key, draft.locale
            # A new English text retires every translation and translation draft: they say the old English.
            await _retire(uow.session, key, None if locale == ENGLISH else [locale])
            await _drop_open(uow.session, key, None if locale == ENGLISH else locale, keep=draft.id)
            draft.status, draft.approved_by, draft.approved_at = "approved", principal.user_id, self._clock()
            draft.updated_by, draft.version = principal.user_id, draft.version + 1
            self._write_audit(uow, draft, origin, step="approve")
            english, others = draft.text_value, [x for x in await self._languages(uow) if x != ENGLISH]
        drafted = others if locale == ENGLISH else []
        results = await asyncio.gather(*(self._machine_draft(key, other, english) for other in drafted))
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            rows = await _rows(uow.session, {ENGLISH, locale})
        log.info("fixed_text_approved", key=key, locale=locale, machine_drafts=len(drafted))
        return Approved(self._view(key, locale, rows, principal), dict(zip(drafted, results, strict=True)))

    async def _machine_draft(self, key: str, locale: str, english: str) -> Literal["drafted", "unavailable"]:
        """A model's draft, stored for a person to approve; it is never served before that (AC3)."""
        if self._drafter is None:
            return "unavailable"
        try:
            text = await self._drafter(english, locale)
        except ValueError:  # a language the model does not draft
            return "unavailable"
        if text is None or not 0 < len(text) <= MAX_TEXT_CHARS:
            return "unavailable"
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            await _drop_open(uow.session, key, locale)
            uow.session.add(
                TranslationString(
                    kind=KIND, message_key=key, locale=locale, text_value=text, status="machine_draft"
                )
            )
        return "drafted"

    def _view(
        self, key: str, locale: str, rows: Sequence[TranslationString], principal: StaffPrincipal
    ) -> TextView:
        def entry(found_locale: str) -> Entry:
            source: Source
            approved = _pick(rows, key, found_locale, ("approved",))
            draft = _pick(rows, key, found_locale, OPEN)
            english = _pick(rows, key, ENGLISH, ("approved",))
            product = self._catalogue.default(key, found_locale)
            if approved is not None:
                served, source = approved.text_value, "hospital"
            elif english is not None and found_locale != ENGLISH:
                served, source = english.text_value, "english_stand_in"
            elif product is not None:
                served, source = product, "product"
            else:  # a language the product has no text in yet
                served, source = self._catalogue.default(key, ENGLISH) or "", "english_stand_in"
            return Entry(
                found_locale, served, source, _version(approved, principal), _version(draft, principal)
            )

        return TextView(key, entry(ENGLISH), entry(locale) if locale != ENGLISH else None)

    def _write_audit(self, uow: UnitOfWork, row: TranslationString, origin: Origin, *, step: str) -> None:
        # The audit writer hashes `after`: the row proves what was approved without holding the text.
        self._audit.write(
            uow.session,
            AuditEntry(
                action=AUDIT_ACTION,
                entity_type="translation_strings",
                entity_id=str(row.id),
                after={"text": row.text_value},
                args={"step": step, "key": row.message_key, "locale": row.locale},
                ip=origin.ip,
                user_agent=origin.user_agent,
            ),
        )


def _invalid(pointer: str, code: str, message: str) -> ValidationProblem:
    return ValidationProblem(message, [FieldProblem(pointer, code, message)])


def _version(row: TranslationString | None, principal: StaffPrincipal) -> TextVersion | None:
    if row is None:
        return None
    return TextVersion(
        row.id, row.text_value, row.status, row.created_by == principal.user_id, row.created_at, row.version
    )


def _pick(
    rows: Sequence[TranslationString], key: str, locale: str, statuses: Sequence[str]
) -> TranslationString | None:
    found = [r for r in rows if r.message_key == key and r.locale == locale and r.status in statuses]
    return max(found, key=lambda r: r.created_at, default=None)


async def _rows(session: AsyncSession, locales: set[str]) -> Sequence[TranslationString]:
    return (
        await session.scalars(
            select(TranslationString).where(
                TranslationString.kind == KIND,
                TranslationString.locale.in_(locales),
                TranslationString.status.in_(("approved", *OPEN)),
            )
        )
    ).all()


async def _drop_open(
    session: AsyncSession, key: str, locale: str | None, *, keep: uuid.UUID | None = None
) -> None:
    """Retire the open drafts of `key` in `locale` (every locale when None): a newer text replaces them."""
    statement = update(TranslationString).where(
        TranslationString.kind == KIND,
        TranslationString.message_key == key,
        TranslationString.status.in_(OPEN),
    )
    if locale is not None:
        statement = statement.where(TranslationString.locale == locale)
    if keep is not None:
        statement = statement.where(TranslationString.id != keep)
    await session.execute(statement.values(status="retired", version=TranslationString.version + 1))


async def _retire(session: AsyncSession, key: str, locales: Sequence[str] | None) -> None:
    """Retire the approved texts of `key` in `locales` (every locale when None)."""
    statement = update(TranslationString).where(
        TranslationString.kind == KIND,
        TranslationString.message_key == key,
        TranslationString.status == "approved",
    )
    if locales is not None:
        statement = statement.where(TranslationString.locale.in_(locales))
    await session.execute(statement.values(status="retired", version=TranslationString.version + 1))
