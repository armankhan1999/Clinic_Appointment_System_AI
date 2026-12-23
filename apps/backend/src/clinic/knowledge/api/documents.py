"""The controlled-document register in the staff API (E10-S04-AC4, E21; backend LLD api-knowledge).

`GET /knowledge/documents` needs `knowledge.read` and lists what it reaches. `POST .../retire` needs
`knowledge.publish` where the document is, and `If-Match` with the version the caller saw; the document's
chunks leave retrieval in the same transaction.
"""

from datetime import date, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response

from clinic.identity.api.deps import requires
from clinic.identity.app.access import StaffPrincipal
from clinic.identity.domain.permissions import Permission
from clinic.knowledge.app.documents import Documents, DocumentView
from clinic.shared.api.client import origin_of
from clinic.shared.api.concurrency import ExpectedVersion, etag
from clinic.shared.api.endpoint import endpoint
from clinic.shared.api.routing import StrictRoute
from clinic.shared.api.schemas import RequestBody

router = APIRouter(tags=["knowledge"], route_class=StrictRoute)

Reader = Annotated[StaffPrincipal, requires(Permission.KNOWLEDGE_READ)]
Publisher = Annotated[StaffPrincipal, requires(Permission.KNOWLEDGE_PUBLISH)]


def document_services(request: Request) -> Documents:
    services: Documents = request.app.state.assistant.documents
    return services


DocumentsDep = Annotated[Documents, Depends(document_services)]


class DocumentOut(RequestBody):
    id: UUID
    doc_code: str
    title: str
    category: str
    audience: str
    branch_id: UUID | None
    department_id: UUID | None
    status: str
    version: int
    review_due_date: date | None
    updated_at: datetime
    can_retire: bool


class DocumentsOut(RequestBody):
    items: list[DocumentOut]


def document_out(view: DocumentView) -> DocumentOut:
    return DocumentOut(
        id=view.id,
        doc_code=view.doc_code,
        title=view.title,
        category=view.category,
        audience=view.audience,
        branch_id=view.branch_id,
        department_id=view.department_id,
        status=view.status,
        version=view.version,
        review_due_date=view.review_due_date,
        updated_at=view.updated_at,
        can_retire=view.can_retire,
    )


@router.get("/knowledge/documents")
@endpoint(auth="staff", entitlement=None, idempotency="none", rate_limit="R")
async def list_documents(principal: Reader, documents: DocumentsDep) -> DocumentsOut:
    return DocumentsOut(items=[document_out(view) for view in await documents.list(principal)])


@router.post("/knowledge/documents/{document_id}/retire")
@endpoint(auth="staff", entitlement=None, idempotency="state", rate_limit="W")
async def retire_document(
    document_id: UUID,
    version: ExpectedVersion,
    request: Request,
    response: Response,
    principal: Publisher,
    documents: DocumentsDep,
) -> DocumentOut:
    view = await documents.retire(principal, document_id, origin_of(request), version)
    response.headers["ETag"] = etag(view.version)
    return document_out(view)
