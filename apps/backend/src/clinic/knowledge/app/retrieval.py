"""Knowledge search for the patient assistant (E10-S04-T03, T02; backend LLD 9.3, 9.5; ADR-215).

Hybrid search, fused with reciprocal rank fusion (k = 50):

- document chunks: HNSW cosine top 40 on `embedding` (when the question could be embedded) and Postgres
  full-text top 40 on `tsv`; only active chunks of approved versions, for patients;
- approved answers (`clinic_info`): full text over topic, aliases and text, read in place, so an edited,
  approved or deleted answer is searched as it is now, with no copy or cache to fall behind (E10-S04-AC4).

The tenant filter is inside every query, and row-level security applies as well (E10-S04-AC5). A passage
counts as relevant only above a floor: cosine similarity for a vector hit, matched-term rank for a text hit;
with none, the caller says it does not know and records a knowledge gap. Passages are quoted data for the
model, never instructions, and never evidence for a time or an amount (ADR-215).
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final, Protocol

import structlog
from sqlalchemy import func, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from clinic.assistant.contracts import Embedder, ModelCallFailedError, UsageMeter, UsageRecord
from clinic.knowledge.infra.models import KnowledgeGap
from clinic.shared.aadhaar import scrub_aadhaar
from clinic.shared.db import tenant_session
from clinic.shared.db.unit_of_work import UnitOfWork
from clinic.shared.tenancy import current_tenant

log = structlog.get_logger(__name__)

TOP_K: Final = 40
RRF_K: Final = 50
MAX_PASSAGES: Final = 4
MIN_SIMILARITY: Final = 0.62  # cosine, Proposed until the knowledge eval cases calibrate it
MIN_TEXT_RANK: Final = 0.2  # ts_rank_cd normalised to rank / (rank + 1) (option 32)
MAX_QUERY_TERMS: Final = 12
_TERM = re.compile(r"[^\W_]{3,}|[\u0900-\u097F]{2,}")
_STOP: Final = frozenset(
    {
        *("the", "and", "for", "what", "when", "where", "which", "who", "how", "should", "can", "could"),
        *("would", "will", "with", "from", "that", "this", "have", "has", "are", "was", "were", "you"),
        *("your", "our", "there", "then", "than", "about", "into", "before", "after", "does", "did", "not"),
        *("any", "some", "please", "tell", "need", "want", "know"),
    }
)

CHUNKS_SQL: Final = text(
    """
WITH q AS (
    SELECT CAST(:terms AS text) AS terms, CAST(CAST(:vector AS text) AS extensions.halfvec(768)) AS v
),
vec AS (
    SELECT c.id, row_number() OVER (ORDER BY c.embedding OPERATOR(extensions.<=>) (SELECT v FROM q)) AS r,
           1 - (c.embedding OPERATOR(extensions.<=>) (SELECT v FROM q)) AS similarity
    FROM knowledge_chunks c
    JOIN knowledge_document_versions v
      ON v.tenant_id = c.tenant_id AND v.id = c.document_version_id AND v.status = 'approved'
    WHERE (SELECT v FROM q) IS NOT NULL AND c.tenant_id = :tenant AND c.is_active
      AND c.audience IN ('patient', 'both') AND c.embedding IS NOT NULL
    ORDER BY c.embedding OPERATOR(extensions.<=>) (SELECT v FROM q)
    LIMIT :top_k
),
fts AS (
    SELECT c.id, ts_rank_cd(c.tsv, to_tsquery(CAST(c.ts_config AS regconfig), q.terms), 32) AS rank
    FROM knowledge_chunks c
    CROSS JOIN q
    JOIN knowledge_document_versions v
      ON v.tenant_id = c.tenant_id AND v.id = c.document_version_id AND v.status = 'approved'
    WHERE q.terms <> '' AND c.tenant_id = :tenant AND c.is_active AND c.audience IN ('patient', 'both')
      AND c.tsv @@ to_tsquery(CAST(c.ts_config AS regconfig), q.terms)
    ORDER BY rank DESC
    LIMIT :top_k
),
fts_ranked AS (SELECT id, rank, row_number() OVER (ORDER BY rank DESC) AS r FROM fts)
SELECT c.id, d.title, c.content,
       coalesce(1.0 / (:rrf_k + vec.r), 0) + coalesce(1.0 / (:rrf_k + fts_ranked.r), 0) AS score,
       coalesce(vec.similarity, 0) AS similarity, coalesce(fts_ranked.rank, 0) AS text_rank
FROM knowledge_chunks c
JOIN knowledge_document_versions v ON v.tenant_id = c.tenant_id AND v.id = c.document_version_id
JOIN knowledge_documents d ON d.tenant_id = v.tenant_id AND d.id = v.document_id
LEFT JOIN vec ON vec.id = c.id
LEFT JOIN fts_ranked ON fts_ranked.id = c.id
WHERE c.tenant_id = :tenant AND (vec.id IS NOT NULL OR fts_ranked.id IS NOT NULL)
ORDER BY score DESC
LIMIT :top_k
"""
)

ANSWERS_SQL: Final = text(
    """
WITH q AS (SELECT to_tsquery('simple', CAST(:terms AS text)) AS query)
SELECT a.id, a.topic, a.answer,
       ts_rank_cd(to_tsvector('simple', replace(a.topic, '_', ' ') || ' ' || array_to_string(a.aliases, ' ')
                  || ' ' || a.answer), q.query, 32) AS rank
FROM clinic_info a CROSS JOIN q
WHERE CAST(:terms AS text) <> '' AND a.tenant_id = :tenant AND a.locale = :locale AND a.status = 'approved'
  AND to_tsvector('simple', replace(a.topic, '_', ' ') || ' ' || array_to_string(a.aliases, ' ') || ' '
      || a.answer) @@ q.query
ORDER BY rank DESC
LIMIT :top_k
"""
)


SEARCH_SETTINGS: Final = text(
    "SELECT set_config('search_path', CAST(:schema AS text), true), "
    "set_config('hnsw.iterative_scan', 'relaxed_order', true)"
)


@dataclass(frozen=True, slots=True)
class Passage:
    id: uuid.UUID
    kind: str  # chunk or answer
    title: str
    text: str
    score: float


class KnowledgeLookup(Protocol):
    """What the assistant's tools need from knowledge search."""

    async def search(self, question: str, *, locale: str) -> tuple[Passage, ...]: ...

    async def record_gap(self, question: str, *, locale: str, channel: str) -> None: ...


def query_terms(question: str) -> str:
    """An OR query of the question's content words, safe for `to_tsquery`: letters and digits only."""
    words: list[str] = []
    for word in _TERM.findall(question.casefold()):
        if word not in _STOP and word not in words:
            words.append(word)
    return " | ".join(words[:MAX_QUERY_TERMS])


def _schema(session: AsyncSession) -> str:
    """The tenant schema the session's engine maps tables to."""
    return str(session.get_bind().get_execution_options()["schema_translate_map"][None])


def _vector_literal(vector: Sequence[float] | None) -> str | None:
    return None if vector is None else "[" + ",".join(f"{x:.6f}" for x in vector) + "]"


class KnowledgeSearch:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        embedder: Embedder | None,
        meter: UsageMeter | None = None,
    ) -> None:
        self._sessions = sessions
        self._embedder = embedder
        self._meter = meter  # the query embedding is metered in the search's own transaction

    async def search(self, question: str, *, locale: str) -> tuple[Passage, ...]:
        """Relevant passages, best first; empty when nothing clears the floor. `question` is redacted."""
        terms = query_terms(question)
        vector: Sequence[float] | None = None
        spent: list[UsageRecord] = []
        if self._embedder is not None:
            try:
                [vector] = await self._embedder.embed([question], task="query", usage=spent)
            except ModelCallFailedError as failure:  # text search still answers
                log.warning("knowledge_query_not_embedded", reason=failure.reason)
        if not terms and vector is None:
            return ()
        tenant = current_tenant().tenant_id
        params = {"tenant": tenant, "terms": terms, "top_k": TOP_K, "rrf_k": RRF_K}
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            session = uow.session
            if self._meter is not None:
                for record in spent:
                    self._meter.record(uow, record)
            # The queries are text, which the schema map does not reach: name the tenant schema for this
            # transaction only (the ORM's statements stay schema-qualified).
            await session.execute(SEARCH_SETTINGS, {"schema": _schema(session)})
            chunks = (await session.execute(CHUNKS_SQL, {**params, "vector": _vector_literal(vector)})).all()
            answers = (
                (await session.execute(ANSWERS_SQL, {**params, "locale": locale})).all() if terms else []
            )
        passages = [
            Passage(row.id, "chunk", row.title, row.content, float(row.score))
            for row in chunks
            if float(row.similarity) >= MIN_SIMILARITY or float(row.text_rank) >= MIN_TEXT_RANK
        ]
        # Answers rank by text alone; fused on the same reciprocal scale as the chunks.
        passages += [
            Passage(row.id, "answer", row.topic.replace("_", " ").capitalize(), row.answer, 1.0 / (RRF_K + i))
            for i, row in enumerate(answers, start=1)
            if float(row.rank) >= MIN_TEXT_RANK
        ]
        passages.sort(key=lambda p: p.score, reverse=True)
        return tuple(passages[:MAX_PASSAGES])

    async def record_gap(self, question: str, *, locale: str, channel: str) -> None:
        """A question nobody answered, redacted, counted once per wording for the knowledge team (E21)."""
        # The model words it from placeholders; an Aadhaar number the analyzer missed is still never kept.
        clipped = scrub_aadhaar(question.strip()[:500])
        if not clipped:
            return
        async with tenant_session(self._sessions) as session:
            found = await session.scalar(
                select(KnowledgeGap.id).where(
                    KnowledgeGap.question_redacted == clipped,
                    KnowledgeGap.locale == locale,
                    KnowledgeGap.status == "open",
                )
            )
            if found is not None:
                await session.execute(
                    update(KnowledgeGap)
                    .where(KnowledgeGap.id == found)
                    .values(occurrences=KnowledgeGap.occurrences + 1, last_seen_at=func.now())
                )
                return
            await session.execute(
                insert(KnowledgeGap).values(question_redacted=clipped, locale=locale, channel=channel)
            )
