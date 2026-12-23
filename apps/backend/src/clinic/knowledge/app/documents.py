"""The controlled-document register and retirement (E10-S04-AC4, E21; backend LLD api-knowledge).

Retiring a document archives it and sets every chunk of every version inactive in the same transaction
(`retract_document`), so the next question no longer retrieves it: there is no answer cache. Only someone
whose `knowledge.publish` reaches the document's branch and department may retire it, with `If-Match` on the
version they saw. The register lists the documents the caller's `knowledge.read` reaches.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from typing import Final

import structlog
from sqlalchemy import select

from clinic.identity.app.access import Place, StaffPrincipal
from clinic.identity.contracts import within
from clinic.identity.domain.permissions import Permission
from clinic.knowledge.app.indexer import retract_document
from clinic.knowledge.infra.models import KnowledgeDocument
from clinic.services.availability import utc_now
from clinic.shared.db.unit_of_work import SessionSource, UnitOfWork
from clinic.shared.errors import NotFound, PreconditionFailed
from clinic.shared.origin import Origin
from clinic.shared.ports import AuditEntry, AuditWriter
from clinic.shared.tenancy import current_tenant

log = structlog.get_logger(__name__)

MAX_DOCUMENTS: Final = 500  # one hospital's controlled documents, ordered by code
RETIRED: Final = "archived"


@dataclass(frozen=True, slots=True)
class DocumentView:
    id: uuid.UUID
    doc_code: str
    title: str
    category: str
    audience: str
    branch_id: uuid.UUID | None
    department_id: uuid.UUID | None
    status: str
    version: int
    review_due_date: date | None
    updated_at: datetime
    can_retire: bool  # the caller's knowledge.publish reaches it and it is not retired yet


class Documents:
    def __init__(
        self, sessions: SessionSource, audit: AuditWriter, *, clock: Callable[[], datetime] = utc_now
    ) -> None:
        self._sessions = sessions
        self._audit = audit
        self._clock = clock

    async def list(self, principal: StaffPrincipal) -> tuple[DocumentView, ...]:
        reach = principal.access.authorize(Permission.KNOWLEDGE_READ)
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            rows = (
                await uow.session.scalars(
                    select(KnowledgeDocument)
                    .where(
                        within(
                            reach,
                            branch=KnowledgeDocument.branch_id,
                            department=KnowledgeDocument.department_id,
                        )
                    )
                    .order_by(KnowledgeDocument.doc_code)
                    .limit(MAX_DOCUMENTS)
                )
            ).all()
            return tuple(_view(row, principal) for row in rows)

    async def retire(
        self, principal: StaffPrincipal, document_id: uuid.UUID, origin: Origin, expected_version: int
    ) -> DocumentView:
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            document = await uow.session.scalar(
                select(KnowledgeDocument).where(KnowledgeDocument.id == document_id).with_for_update()
            )
            if document is None:
                raise NotFound()
            # Outside the caller's reach the document does not exist for them (404).
            principal.access.authorize(Permission.KNOWLEDGE_READ, _place(document))
            principal.access.authorize(Permission.KNOWLEDGE_PUBLISH, _place(document))
            if document.version != expected_version:
                raise PreconditionFailed()
            if document.status == RETIRED:
                return _view(document, principal)  # a repeated retire changes nothing
            before = document.status
            document.status = RETIRED
            document.updated_by = principal.user_id
            document.version += 1
            await retract_document(uow.session, document.id)
            self._audit.write(
                uow.session,
                AuditEntry(
                    action="document.retired",
                    entity_type="knowledge_document",
                    entity_id=str(document.id),
                    branch_id=document.branch_id,
                    args={"from_status": before},
                    ip=origin.ip,
                    user_agent=origin.user_agent,
                ),
            )
            await uow.session.flush()
            await uow.session.refresh(document)  # updated_at is set by the database
            log.info("knowledge_document_retired", document_id=str(document.id))
            return _view(document, principal)


def _place(document: KnowledgeDocument) -> Place:
    return Place(document.branch_id, document.department_id)


def _view(row: KnowledgeDocument, principal: StaffPrincipal) -> DocumentView:
    return DocumentView(
        id=row.id,
        doc_code=row.doc_code,
        title=row.title,
        category=row.category,
        audience=row.audience,
        branch_id=row.branch_id,
        department_id=row.department_id,
        status=row.status,
        version=row.version,
        review_due_date=row.review_due_date,
        updated_at=row.updated_at,
        can_retire=row.status != RETIRED
        and principal.access.reaches(Permission.KNOWLEDGE_PUBLISH, _place(row)),
    )
