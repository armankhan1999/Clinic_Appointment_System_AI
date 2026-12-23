"""Approved answers in the staff API (E10-S12-T03; backend LLD 7.3): draft, second-person approval, history.

Every route needs `answers.manage`; the service also refuses an approval by the draft's author, or by the
proposer of a new answer or a pending change, with 403 SEGREGATION_OF_DUTIES. Writes carry `If-Match`
with the answer's version, so an approval never lands on a text the approver did not see.
"""

from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from pydantic import Field

from clinic.identity.api.deps import requires
from clinic.identity.app.access import StaffPrincipal
from clinic.identity.domain.permissions import Permission
from clinic.knowledge.app.answers import AnswerApprovals, AnswerView, VersionView
from clinic.shared.api.client import origin_of
from clinic.shared.api.concurrency import ExpectedVersion, etag
from clinic.shared.api.endpoint import endpoint
from clinic.shared.api.routing import StrictRoute
from clinic.shared.api.schemas import Identifier, PlainText, RequestBody

router = APIRouter(tags=["answers"], route_class=StrictRoute)

AnswerManager = Annotated[StaffPrincipal, requires(Permission.ANSWERS_MANAGE)]


def answer_services(request: Request) -> AnswerApprovals:
    services: AnswerApprovals = request.app.state.assistant.answers
    return services


Answers = Annotated[AnswerApprovals, Depends(answer_services)]


class DraftOut(RequestBody):
    id: UUID
    text: str
    by_you: bool
    created_at: datetime


class AnswerOut(RequestBody):
    id: UUID
    topic: str
    aliases: list[str]
    locale: str
    branch_id: UUID | None
    text: str
    version: int
    updated_at: datetime
    draft: DraftOut | None
    status: str
    pending_change: dict[str, Any] | None
    proposed_by_you: bool


class AnswersOut(RequestBody):
    items: list[AnswerOut]


class VersionOut(RequestBody):
    id: UUID
    status: str
    text: str
    created_at: datetime
    created_by: UUID | None
    approved_by: UUID | None
    approved_at: datetime | None


class VersionsOut(RequestBody):
    items: list[VersionOut]


class DraftIn(RequestBody):
    text: PlainText = Field(min_length=1, max_length=2000)


class ApproveIn(RequestBody):
    draft_id: Identifier


def answer_out(view: AnswerView) -> AnswerOut:
    draft = view.draft
    return AnswerOut(
        id=view.id,
        topic=view.topic,
        aliases=list(view.aliases),
        locale=view.locale,
        branch_id=view.branch_id,
        text=view.text,
        version=view.version,
        updated_at=view.updated_at,
        draft=DraftOut(id=draft.id, text=draft.text, by_you=draft.by_you, created_at=draft.created_at)
        if draft is not None
        else None,
        status=view.status,
        pending_change=view.pending_change,
        proposed_by_you=view.proposed_by_you,
    )


def version_out(view: VersionView) -> VersionOut:
    return VersionOut(
        id=view.id,
        status=view.status,
        text=view.text,
        created_at=view.created_at,
        created_by=view.created_by,
        approved_by=view.approved_by,
        approved_at=view.approved_at,
    )


@router.get("/answers")
@endpoint(auth="staff", entitlement=None, idempotency="none", rate_limit="R")
async def list_answers(principal: AnswerManager, answers: Answers) -> AnswersOut:
    return AnswersOut(items=[answer_out(view) for view in await answers.list(principal)])


@router.patch("/answers/{answer_id}")
@endpoint(auth="staff", entitlement=None, idempotency="natural", rate_limit="W")
async def propose_answer(
    answer_id: UUID,
    body: DraftIn,
    version: ExpectedVersion,
    request: Request,
    response: Response,
    principal: AnswerManager,
    answers: Answers,
) -> AnswerOut:
    view = await answers.propose(principal, answer_id, body.text, origin_of(request), version)
    response.headers["ETag"] = etag(view.version)
    return answer_out(view)


@router.delete("/answers/{answer_id}/draft", status_code=204)
@endpoint(auth="staff", entitlement=None, idempotency="natural", rate_limit="W")
async def discard_answer_draft(
    answer_id: UUID, request: Request, principal: AnswerManager, answers: Answers
) -> Response:
    await answers.discard(principal, answer_id, origin_of(request))
    return Response(status_code=204)


@router.post("/answers/{answer_id}/approve")
@endpoint(auth="staff", entitlement=None, idempotency="state", rate_limit="W")
async def approve_answer(
    answer_id: UUID,
    body: ApproveIn,
    version: ExpectedVersion,
    request: Request,
    response: Response,
    principal: AnswerManager,
    answers: Answers,
) -> AnswerOut:
    view = await answers.approve(principal, answer_id, body.draft_id, origin_of(request), version)
    response.headers["ETag"] = etag(view.version)
    return answer_out(view)


@router.post("/answers/{answer_id}/approve-change", status_code=204)
@endpoint(auth="staff", entitlement=None, idempotency="state", rate_limit="W")
async def approve_answer_change(
    answer_id: UUID, version: ExpectedVersion, request: Request, principal: AnswerManager, answers: Answers
) -> Response:
    """A new answer, or a change to an approved one's topic, aliases or existence (revision 0038)."""
    await answers.approve_change(principal, answer_id, origin_of(request), version)
    return Response(status_code=204)


@router.delete("/answers/{answer_id}/change", status_code=204)
@endpoint(auth="staff", entitlement=None, idempotency="natural", rate_limit="W")
async def discard_answer_change(
    answer_id: UUID, request: Request, principal: AnswerManager, answers: Answers
) -> Response:
    await answers.discard_change(principal, answer_id, origin_of(request))
    return Response(status_code=204)


@router.get("/answers/{answer_id}/versions")
@endpoint(auth="staff", entitlement=None, idempotency="none", rate_limit="R")
async def answer_versions(answer_id: UUID, principal: AnswerManager, answers: Answers) -> VersionsOut:
    return VersionsOut(items=[version_out(view) for view in await answers.versions(principal, answer_id)])
