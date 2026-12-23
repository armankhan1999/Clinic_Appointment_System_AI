"""Knowledge search on Postgres: one tenant's approved passages only (E10-S04-AC4, AC5; E10-S04-T03).

Runs `CHUNKS_SQL` and `ANSWERS_SQL` as the app role, through row-level security and the tenant's own
partition, with the vector and the text branch both live. Two tenants hold the same words and the same
vector; each tenant also holds a draft version's chunk, an inactive chunk, a staff-only chunk, a pending
answer and an answer in another language, none of which a patient may be shown.
"""

import uuid
from collections.abc import Sequence
from typing import Literal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from clinic.assistant.contracts import EMBEDDING_DIMENSIONS, UsageRecord
from clinic.config import Settings
from clinic.knowledge.app.indexer import retract_document
from clinic.knowledge.app.retrieval import SEARCH_SETTINGS, KnowledgeSearch, Passage
from clinic.shared.db import tenant_session
from clinic.shared.tenancy import TENANT_1_ID, TenantContext, tenant_scope

from ..conftest import TEST_ACTOR
from ..test_identity_tables import add_tenant_b
from ..test_tenant_foundation import TENANT_B_ID, schema_tx

QUESTION = "What are the visiting hours for inpatients?"
VECTOR = [1.0] + [0.0] * (EMBEDDING_DIMENSIONS - 1)
LITERAL = "[" + ",".join(str(x) for x in VECTOR) + "]"

ROWS = (
    "insert into staff_users (id, email, display_name) values "
    "(:author, 'author@hospital.example', 'Author'), (:approver, 'approver@hospital.example', 'Approver')",
    "insert into knowledge_documents (id, doc_code, title, category, audience, owner_staff_user_id) "
    "values (:doc, 'PI-1', 'Visiting', 'patient_info', 'patient', :author)",
    "insert into knowledge_document_versions (id, document_id, version_no, source_object_key, "
    "content_sha256, author_id, approver_id, approved_at, status) values "
    "(:approved, :doc, 1, 'documents/pi-1/1', sha256('one'), :author, :approver, now(), 'approved'), "
    "(:pending, :doc, 2, 'documents/pi-1/2', sha256('two'), :author, null, null, 'pending_approval')",
    "insert into knowledge_chunks (document_version_id, chunk_no, audience, locale, is_active, content, "
    "token_count, embedding, embedding_model) values "
    "(:approved, 0, 'patient', 'en', true, :served, 12, cast(:vector as extensions.halfvec), 'test'), "
    "(:approved, 1, 'patient', 'en', false, 'Visiting hours inpatients: retired wording.', 6, "
    "cast(:vector as extensions.halfvec), 'test'), "
    "(:approved, 2, 'staff', 'en', true, 'Visiting hours inpatients: staff rota.', 6, "
    "cast(:vector as extensions.halfvec), 'test'), "
    "(:pending, 0, 'patient', 'en', true, 'Visiting hours inpatients: unapproved draft.', 6, "
    "cast(:vector as extensions.halfvec), 'test')",
    "insert into clinic_info (topic, aliases, answer, locale, status, proposed_by) values "
    "('visiting_hours', '{visitors}', :answer, 'en', 'approved', null), "
    "('visiting_hours', '{}', 'Hindi visiting hours inpatients.', 'hi', 'approved', null), "
    "('visiting_passes', '{}', 'Visiting hours inpatients: pending answer.', 'en', 'pending', :author)",
)


class FixedEmbedder:
    """A stand-in for the model: every text maps to the vector the chunks hold."""

    async def embed(
        self,
        texts: Sequence[str],
        *,
        task: Literal["query", "document"],
        usage: list[UsageRecord] | None = None,
    ) -> list[list[float]]:
        return [list(VECTOR) for _ in texts]


def scope(tenant: uuid.UUID) -> TenantContext:
    return TenantContext(tenant_id=tenant, actor=TEST_ACTOR, source="job", request_id="knowledge-search")


async def hospital(
    sessions: async_sessionmaker[AsyncSession], schema: str, tenant: uuid.UUID, name: str
) -> dict[str, str]:
    """One tenant's knowledge, written as the app role in its context; returns the texts it may serve."""
    keys = {k: uuid.uuid7() for k in ("author", "approver", "doc", "approved", "pending")}
    served = {
        "served": f"Visiting hours for inpatients at {name} run from four to seven.",
        "answer": f"Visiting hours for inpatients at {name}: four to seven.",
    }
    with tenant_scope(scope(tenant)):
        async with tenant_session(sessions) as session:
            await session.execute(SEARCH_SETTINGS, {"schema": schema})
            for statement in ROWS:
                await session.execute(text(statement), {**keys, **served, "vector": LITERAL})
    return {**served, "doc": str(keys["doc"])}


def shown(passages: tuple[Passage, ...]) -> set[tuple[str, str]]:
    return {(p.kind, p.text) for p in passages}


async def test_a_search_sees_only_its_own_tenants_approved_patient_passages(
    settings: Settings,
    migrator_engine: AsyncEngine,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    schema = settings.db_test_schema
    await add_tenant_b(migrator_engine, schema)
    for tenant in (TENANT_1_ID, TENANT_B_ID):
        async with schema_tx(migrator_engine, schema, tenant) as conn:
            await conn.execute(text("select create_tenant_partitions(:t)"), {"t": tenant})
    mine = await hospital(session_factory, schema, TENANT_1_ID, "Demo")
    theirs = await hospital(session_factory, schema, TENANT_B_ID, "Sunrise")

    for embedder in (FixedEmbedder(), None):  # vector and text together, then text alone
        search = KnowledgeSearch(session_factory, embedder)
        for tenant, expected in ((TENANT_1_ID, mine), (TENANT_B_ID, theirs)):
            with tenant_scope(scope(tenant)):
                passages = await search.search(QUESTION, locale="en")
            assert shown(passages) == {("chunk", expected["served"]), ("answer", expected["answer"])}, (
                tenant,
                embedder,
            )


async def test_a_retracted_document_is_not_served_to_the_next_question(
    settings: Settings,
    migrator_engine: AsyncEngine,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """E10-S04-AC4: retraction deactivates every chunk in the caller's transaction; there is no answer cache,
    so the next search no longer finds it, while the other tenant's copy of the same words is untouched."""
    schema = settings.db_test_schema
    await add_tenant_b(migrator_engine, schema)
    for tenant in (TENANT_1_ID, TENANT_B_ID):
        async with schema_tx(migrator_engine, schema, tenant) as conn:
            await conn.execute(text("select create_tenant_partitions(:t)"), {"t": tenant})
    mine = await hospital(session_factory, schema, TENANT_1_ID, "Demo")
    theirs = await hospital(session_factory, schema, TENANT_B_ID, "Sunrise")
    with tenant_scope(scope(TENANT_1_ID)):
        async with tenant_session(session_factory) as session:
            await retract_document(session, uuid.UUID(mine["doc"]))

    search = KnowledgeSearch(session_factory, FixedEmbedder())
    with tenant_scope(scope(TENANT_1_ID)):
        assert shown(await search.search(QUESTION, locale="en")) == {("answer", mine["answer"])}
    with tenant_scope(scope(TENANT_B_ID)):
        assert ("chunk", theirs["served"]) in shown(await search.search(QUESTION, locale="en"))
