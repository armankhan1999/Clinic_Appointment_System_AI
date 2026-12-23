"""`/api/v1/tenant/texts`: a hospital's fixed texts per language and their approval (E10-S05-T02; backend LLD
7.3 api-platform).

Reading needs `tenant.texts.read`, a new wording `tenant.texts.write`, an approval `tenant.texts.approve`; the
service refuses an approval by the text's author with 403 SEGREGATION_OF_DUTIES. An approval carries
`If-Match` with the text's version, so it never lands on a wording the approver did not see.
"""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Query, Request, Response
from pydantic import Field

from clinic.assistant.domain.settings import Language
from clinic.identity.api.deps import requires
from clinic.identity.app.access import StaffPrincipal
from clinic.identity.domain.permissions import Permission
from clinic.platform.app.texts import MAX_TEXT_CHARS, Entry, FixedTexts, TextVersion, TextView
from clinic.shared.api.client import origin_of
from clinic.shared.api.concurrency import ExpectedVersion, etag
from clinic.shared.api.endpoint import endpoint
from clinic.shared.api.routing import StrictRoute
from clinic.shared.api.schemas import PlainText, QueryParams, RequestBody

router = APIRouter(tags=["texts"], route_class=StrictRoute)

TextsReader = Annotated[StaffPrincipal, requires(Permission.TENANT_TEXTS_READ)]
TextsWriter = Annotated[StaffPrincipal, requires(Permission.TENANT_TEXTS_WRITE)]
TextsApprover = Annotated[StaffPrincipal, requires(Permission.TENANT_TEXTS_APPROVE)]
MessageKey = Annotated[str, Field(max_length=64, pattern=r"^[a-z][a-z0-9_]{0,63}$")]


def text_services(request: Request) -> FixedTexts:
    services: FixedTexts = request.app.state.assistant.texts
    return services


class VersionOut(RequestBody):
    id: UUID
    text: str
    status: str
    by_you: bool
    created_at: datetime
    version: int


class EntryOut(RequestBody):
    locale: str
    served: str
    source: Literal["product", "hospital", "english_stand_in"]
    approved: VersionOut | None
    draft: VersionOut | None


class TextOut(RequestBody):
    key: str
    english: EntryOut
    translation: EntryOut | None
    stand_in: bool  # patients in the translation's language get the English text for now (E10-S05-AC3)


class TextsOut(RequestBody):
    items: list[TextOut]


class ApprovedOut(RequestBody):
    item: TextOut
    machine_drafts: dict[str, Literal["drafted", "unavailable", "skipped"]]


class TextsParams(QueryParams):
    locale: Language = "hi"


class TextIn(RequestBody):
    key: MessageKey
    locale: Language
    text: PlainText = Field(min_length=1, max_length=MAX_TEXT_CHARS)


def _version(found: TextVersion | None) -> VersionOut | None:
    if found is None:
        return None
    return VersionOut(
        id=found.id,
        text=found.text,
        status=found.status,
        by_you=found.by_you,
        created_at=found.created_at,
        version=found.version,
    )


def _entry(found: Entry) -> EntryOut:
    return EntryOut(
        locale=found.locale,
        served=found.served,
        source=found.source,
        approved=_version(found.approved),
        draft=_version(found.draft),
    )


def text_out(view: TextView) -> TextOut:
    return TextOut(
        key=view.key,
        english=_entry(view.english),
        translation=_entry(view.translation) if view.translation is not None else None,
        stand_in=view.stand_in,
    )


@router.get("/tenant/texts")
@endpoint(auth="staff", entitlement=None, idempotency="none", rate_limit="R")
async def list_texts(
    query: Annotated[TextsParams, Query()], request: Request, principal: TextsReader
) -> TextsOut:
    views = await text_services(request).list(principal, query.locale)
    return TextsOut(items=[text_out(view) for view in views])


@router.post("/tenant/texts", status_code=201)
@endpoint(auth="staff", entitlement=None, idempotency="key", rate_limit="W")
async def propose_text(body: TextIn, request: Request, principal: TextsWriter) -> TextOut:
    view = await text_services(request).propose(
        principal, body.key, body.locale, body.text, origin_of(request)
    )
    return text_out(view)


@router.post("/tenant/texts/{text_id}/approve")
@endpoint(auth="staff", entitlement=None, idempotency="state", rate_limit="W")
async def approve_text(
    text_id: UUID,
    version: ExpectedVersion,
    request: Request,
    response: Response,
    principal: TextsApprover,
) -> ApprovedOut:
    approved = await text_services(request).approve(principal, text_id, origin_of(request), version)
    entry = approved.view.translation or approved.view.english
    current = entry.approved
    if current is not None:
        response.headers["ETag"] = etag(current.version)
    return ApprovedOut(item=text_out(approved.view), machine_drafts=dict(approved.translations))
