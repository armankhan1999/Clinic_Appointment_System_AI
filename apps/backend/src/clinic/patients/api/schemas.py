"""Bodies and answers of the family endpoints, shared by the desk and the patient app."""

from dataclasses import dataclass
from datetime import date
from typing import Annotated
from uuid import UUID

from fastapi import Query
from pydantic import Field

from clinic.patients.app.family import Family, Member, MemberIn
from clinic.patients.domain.family import LABEL_MAX, NAME_MAX
from clinic.shared.api.schemas import Identifier, IsoDate, PlainText, QueryParams, RequestBody


class MemberBody(RequestBody):
    """Codes and limits are checked by the family rules, which answer per field (E06-S02-AC2)."""

    full_name: PlainText = Field(max_length=NAME_MAX * 2)
    date_of_birth: IsoDate
    sex: PlainText = Field(max_length=20)
    relationship: PlainText = Field(max_length=20)
    notice_version_id: Identifier

    def member(self) -> MemberIn:
        return MemberIn(
            self.full_name, self.date_of_birth, self.sex, self.relationship, self.notice_version_id
        )


class LocaleQuery(QueryParams):
    """The language the person reads: labels and the consent text come in it."""

    locale: str | None = Field(default=None, max_length=35, pattern=r"^[a-z]{2,3}(-[A-Za-z0-9]{2,8})*$")


Locale = Annotated[LocaleQuery, Query()]


@dataclass(frozen=True)
class MemberOut:
    person_id: UUID
    link_id: UUID
    full_name: str
    relationship: str
    date_of_birth: date | None
    sex: str | None
    can_book: bool
    is_guardian: bool


@dataclass(frozen=True)
class RelationshipOut:
    """`label_en` and `label_hi` are the hospital's own; null means the standard label of the catalogue."""

    code: str
    label_en: str | None
    label_hi: str | None


@dataclass(frozen=True)
class ConsentTextOut:
    notice_version_id: UUID
    kind: str
    locale: str
    version_no: int
    body_text: str


@dataclass(frozen=True)
class FamilyOut:
    members: list[MemberOut]
    max_members: int
    room_left: int
    relationships: list[RelationshipOut]
    consent_texts: list[ConsentTextOut]
    today: date


def member_out(member: Member) -> MemberOut:
    return MemberOut(
        member.person_id,
        member.link_id,
        member.full_name,
        member.relationship,
        member.date_of_birth,
        member.sex,
        member.can_book,
        member.is_guardian,
    )


def family_out(family: Family) -> FamilyOut:
    return FamilyOut(
        members=[member_out(m) for m in family.members],
        max_members=family.policy.max_members,
        room_left=family.room_left,
        relationships=[
            RelationshipOut(s.code, s.label_en, s.label_hi) for s in family.policy.relationships if s.offered
        ],
        consent_texts=[
            ConsentTextOut(t.notice_version_id, t.kind, t.locale, t.version_no, t.body_text)
            for t in family.consent_texts
        ],
        today=family.today,
    )


class RelationshipBody(RequestBody):
    code: PlainText = Field(max_length=20)
    offered: bool
    label_en: PlainText | None = Field(default=None, min_length=1, max_length=LABEL_MAX)
    label_hi: PlainText | None = Field(default=None, min_length=1, max_length=LABEL_MAX)
