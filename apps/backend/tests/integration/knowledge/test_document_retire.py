"""Retiring a knowledge document takes its chunks out of retrieval in the same transaction, only for someone
whose knowledge.publish reaches it, and only at the version they saw (E10-S04-AC4; backend LLD api-knowledge).
"""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from clinic.config import Settings
from clinic.db.models import StaffUser
from clinic.identity.app.access import Access, RoleGrant, SessionFacts, StaffPrincipal
from clinic.knowledge.app.documents import Documents
from clinic.knowledge.infra.models import KnowledgeChunk, KnowledgeDocument, KnowledgeDocumentVersion
from clinic.shared.db import tenant_session
from clinic.shared.errors import Forbidden, NotFound, PreconditionFailed
from clinic.shared.origin import Origin
from clinic.shared.ports import AuditEntry
from clinic.shared.tenancy import TENANT_1_ID, current_tenant

from ..scheduling.chain import _branch
from ..test_tenant_foundation import schema_tx

pytestmark = pytest.mark.usefixtures("clean_db")

ORIGIN = Origin(ip="203.0.113.9", user_agent="document-retire-test")


class KeptAudit:
    def __init__(self) -> None:
        self.entries: list[AuditEntry] = []

    def write(self, session: AsyncSession, entry: AuditEntry) -> None:
        self.entries.append(entry)


def principal(user: uuid.UUID, permissions: set[str], branch: uuid.UUID | None = None) -> StaffPrincipal:
    now = datetime.now(UTC)
    grant = RoleGrant("qa", frozenset(permissions), branch)
    return StaffPrincipal(
        user, "qa", "QA", "admin", uuid.uuid7(), current_tenant().tenant_id, Access([grant]),
        SessionFacts("passkey", now + timedelta(hours=8), mfa_at=now),
    )  # fmt: skip


async def a_document(
    sessions: async_sessionmaker[AsyncSession], author: uuid.UUID, branch: uuid.UUID
) -> KnowledgeDocument:
    """A patient document at a branch with one approved version and two active chunks."""
    async with tenant_session(sessions) as session:
        document = KnowledgeDocument(
            doc_code="PI-1",
            title="Before a lipid test",
            category="patient_info",
            audience="patient",
            owner_staff_user_id=author,
            branch_id=branch,
            status="active",
        )
        session.add(document)
        await session.flush()
        version = KnowledgeDocumentVersion(
            document_id=document.id,
            version_no=1,
            source_object_key="documents/pi-1/1",
            content_sha256=b"\x01" * 32,
            author_id=author,
            approver_id=None,
            status="draft",
        )
        session.add(version)
        await session.flush()
        session.add_all(
            KnowledgeChunk(
                document_version_id=version.id, chunk_no=n, audience="patient", locale="en", is_active=True,
                content=f"Fast for ten hours, part {n}.", token_count=6,
            )
            for n in range(2)
        )  # fmt: skip
        await session.flush()
        await session.refresh(document)
        return document


async def active_chunks(sessions: async_sessionmaker[AsyncSession]) -> int:
    async with tenant_session(sessions) as session:
        return len((await session.scalars(select(KnowledgeChunk).where(KnowledgeChunk.is_active))).all())


async def test_retire_needs_publish_where_the_document_is_and_the_version_seen(
    settings: Settings, migrator_engine: AsyncEngine, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    async with schema_tx(migrator_engine, settings.db_test_schema, TENANT_1_ID) as conn:
        await conn.execute(text("select create_tenant_partitions(:t)"), {"t": TENANT_1_ID})
    here = _branch("whitefield", "Whitefield", "12.969800", "77.750000")
    there = _branch("hebbal", "Hebbal", "13.035800", "77.597000")
    author = uuid.uuid7()
    async with tenant_session(session_factory) as session:
        session.add_all([here, there])
        session.add(
            StaffUser(id=author, username="author", display_name="Author", password_hash="x", role="admin")
        )
    document = await a_document(session_factory, author, here.id)
    audit = KeptAudit()
    documents = Documents(session_factory, audit)
    qa = principal(author, {"knowledge.read", "knowledge.publish"})

    with pytest.raises(Forbidden):  # read only
        await documents.retire(principal(author, {"knowledge.read"}), document.id, ORIGIN, document.version)
    with pytest.raises(NotFound):  # another branch's publisher does not learn it exists
        await documents.retire(
            principal(author, {"knowledge.read", "knowledge.publish"}, there.id), document.id, ORIGIN, 1
        )
    assert [d.id for d in await documents.list(principal(author, {"knowledge.read"}, there.id))] == []
    with pytest.raises(PreconditionFailed):
        await documents.retire(qa, document.id, ORIGIN, document.version + 1)
    assert await active_chunks(session_factory) == 2
    assert audit.entries == []

    retired = await documents.retire(qa, document.id, ORIGIN, document.version)
    again = await documents.retire(qa, document.id, ORIGIN, retired.version)

    assert (retired.status, retired.version, retired.can_retire) == ("archived", document.version + 1, False)
    assert again.version == retired.version
    assert await active_chunks(session_factory) == 0
    assert [(e.action, e.entity_id) for e in audit.entries] == [("document.retired", str(document.id))]
