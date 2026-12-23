"""Indexing of approved patient-audience knowledge (E10-S04-T02; data LLD 3.9; ADR-215).

The approval step that makes a document version current calls `index_version` in its own transaction, and
retraction calls `retract_document` in its transaction, so a retracted item is never served after the next
question (E10-S04-AC4): there is no answer cache. Approved answers (`clinic_info`) are not copied here at all;
the search reads them in place (see `retrieval`).

Embeddings are best effort: a chunk the embedding model cannot take keeps a null embedding and is still found
by full-text search. Only staff-approved text is embedded, never a patient's message.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Sequence
from typing import Final

import structlog
from sqlalchemy import update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.assistant.contracts import Embedder, ModelCallFailedError, UsageRecord
from clinic.knowledge.infra.models import KnowledgeChunk, KnowledgeDocumentVersion

log = structlog.get_logger(__name__)

MAX_CHUNK_CHARS: Final = 1200
EMBEDDING_MODEL_NAME: Final = "gemini-embedding-001"
_PARAGRAPH = re.compile(r"\n\s*\n")
_DEVANAGARI = re.compile(r"[\u0900-\u097F]")


def chunk_text(content: str) -> list[str]:
    """Paragraphs packed up to MAX_CHUNK_CHARS; a longer paragraph is cut at sentence ends, then hard."""
    chunks: list[str] = []
    current = ""
    for paragraph in (p.strip() for p in _PARAGRAPH.split(content)):
        pieces = [paragraph] if len(paragraph) <= MAX_CHUNK_CHARS else _split_long(paragraph)
        for piece in pieces:
            if current and len(current) + 2 + len(piece) > MAX_CHUNK_CHARS:
                chunks.append(current)
                current = ""
            current = f"{current}\n\n{piece}" if current else piece
    if current:
        chunks.append(current)
    return chunks


def _split_long(paragraph: str) -> list[str]:
    out: list[str] = []
    current = ""
    for sentence in re.split(r"(?<=[.!?\u0964])\s+", paragraph):
        while len(sentence) > MAX_CHUNK_CHARS:
            out.append(sentence[:MAX_CHUNK_CHARS])
            sentence = sentence[MAX_CHUNK_CHARS:]
        if current and len(current) + 1 + len(sentence) > MAX_CHUNK_CHARS:
            out.append(current)
            current = ""
        current = f"{current} {sentence}" if current else sentence
    if current:
        out.append(current)
    return out


async def index_version(
    session: AsyncSession,
    embedder: Embedder | None,
    version: KnowledgeDocumentVersion,
    *,
    content: str,
    audience: str,
    branch_id: uuid.UUID | None = None,
    department_id: uuid.UUID | None = None,
    usage: list[UsageRecord] | None = None,
) -> int:
    """Write the approved version's chunks, active, and retire the document's earlier ones.

    The caller holds the approval's transaction, so the swap is atomic for readers; it meters the embedding
    call that `usage` receives in that unit of work."""
    if version.status != "approved":
        raise ValueError("only an approved version is indexed")
    parts = chunk_text(content)
    vectors: Sequence[Sequence[float] | None] = [None] * len(parts)
    # English text only: no India-committed model is assumed for other scripts (E10-S04-T02).
    if embedder is not None and parts and not _DEVANAGARI.search(content):
        try:
            vectors = await embedder.embed(parts, task="document", usage=usage)
        except ModelCallFailedError as failure:
            log.warning("knowledge_not_embedded", version_id=str(version.id), reason=failure.reason)
    await _deactivate(session, version.document_id)
    for number, (part, vector) in enumerate(zip(parts, vectors, strict=True)):
        await session.execute(
            insert(KnowledgeChunk).values(
                document_version_id=version.id,
                chunk_no=number,
                branch_id=branch_id,
                department_id=department_id,
                audience=audience,
                locale=version.language,
                is_active=True,
                content=part,
                token_count=len(part.split()),
                embedding=None if vector is None else "[" + ",".join(f"{x:.6f}" for x in vector) + "]",
                embedding_model=None if vector is None else EMBEDDING_MODEL_NAME,
                ts_config="english" if version.language.startswith("en") else "simple",
            )
        )
    log.info("knowledge_indexed", version_id=str(version.id), chunks=len(parts))
    return len(parts)


async def retract_document(session: AsyncSession, document_id: uuid.UUID) -> None:
    """Every chunk of the document stops being served in the caller's transaction (E10-S04-AC4)."""
    await _deactivate(session, document_id)


async def _deactivate(session: AsyncSession, document_id: uuid.UUID) -> None:
    versions = (
        KnowledgeDocumentVersion.__table__.select()
        .with_only_columns(KnowledgeDocumentVersion.id)
        .where(KnowledgeDocumentVersion.document_id == document_id)
    )
    await session.execute(
        update(KnowledgeChunk)
        .where(KnowledgeChunk.document_version_id.in_(versions.scalar_subquery()), KnowledgeChunk.is_active)
        .values(is_active=False)
    )
