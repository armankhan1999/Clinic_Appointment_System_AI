"""Idempotency-Key on creating POSTs, local mode (backend LLD 6.6, 7.2; ADR-222).

The key row is written in the same transaction as the business write. A concurrent duplicate waits on the
primary key until the first transaction ends, then finds the stored result and replays it; if the first one
rolled back, its row went with it and the retry runs normally. The row keeps the status code and a reference
to the created resource, never the response body, so it holds no personal data.

A replay goes only to the actor who made the first request: anyone else gets the same 409 as a reused key, so
the answer says nothing about the first request. A row past `expires_at` that the purge has not deleted yet is
dead: the next request with its key claims it afresh (data LLD 3.17: keys live 24 hours).
"""

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import timedelta
from typing import Annotated, Any, Final
from uuid import UUID

from fastapi import Depends, Header
from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.db.models import IdempotencyKey
from clinic.shared.errors import FieldProblem, IdempotencyConflict, IdempotencyKeyRequired, ValidationProblem

KEY: Final = re.compile(r"[A-Za-z0-9_-]{8,128}")
LIFETIME: Final = timedelta(hours=24)  # Proposed (LLD 6.6); the idempotency.purge job deletes older rows
REPLAYED_HEADER: Final = "Idempotent-Replayed"


@dataclass(frozen=True, slots=True)
class Replay:
    """What the first request with this key produced."""

    status: int
    resource_type: str | None
    resource_id: UUID | None


def request_hash(body: Mapping[str, Any]) -> bytes:
    return hashlib.sha256(
        json.dumps(body, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).digest()


async def claim(
    session: AsyncSession, *, scope: str, key: str, actor: str, body: Mapping[str, Any]
) -> Replay | None:
    """None when this request is the first with `key` in `scope`, or the key's earlier row has expired;
    otherwise the stored outcome.

    The same key from another actor, or with another body, is 409 IDEMPOTENCY_CONFLICT (reason key_reused).
    """
    fingerprint = request_hash(body)
    fresh = insert(IdempotencyKey).values(
        scope=scope,
        key=key,
        actor=actor,
        request_hash=fingerprint,
        status="in_progress",
        created_at=func.now(),
        expires_at=func.now() + LIFETIME,
    )
    claimed = await session.scalar(
        fresh.on_conflict_do_update(
            index_elements=["tenant_id", "scope", "key"],
            set_={
                "actor": fresh.excluded.actor,
                "request_hash": fresh.excluded.request_hash,
                "status": fresh.excluded.status,
                "response_status": None,
                "response_ct": None,
                "enc_key_version": None,
                "resource_type": None,
                "resource_id": None,
                "created_at": fresh.excluded.created_at,
                "expires_at": fresh.excluded.expires_at,
            },
            where=IdempotencyKey.expires_at <= func.now(),
        ).returning(IdempotencyKey.key)
    )
    if claimed is not None:
        return None
    prior = (
        await session.execute(
            select(IdempotencyKey).where(IdempotencyKey.scope == scope, IdempotencyKey.key == key)
        )
    ).scalar_one()
    if prior.actor != actor or prior.request_hash != fingerprint:
        raise IdempotencyConflict(
            "This Idempotency-Key was already used for a different request.", reason="key_reused"
        )
    if prior.status != "completed" or prior.response_status is None:
        raise IdempotencyConflict("This request is still being processed.", reason="in_progress")
    return Replay(prior.response_status, prior.resource_type, prior.resource_id)


async def complete(
    session: AsyncSession, *, scope: str, key: str, status: int, resource_type: str, resource_id: UUID
) -> None:
    await session.execute(
        update(IdempotencyKey)
        .where(IdempotencyKey.scope == scope, IdempotencyKey.key == key)
        .values(
            status="completed", response_status=status, resource_type=resource_type, resource_id=resource_id
        )
    )


async def _idempotency_key(
    idempotency_key: Annotated[str | None, Header(max_length=200)] = None,
) -> str:
    if idempotency_key is None:
        raise IdempotencyKeyRequired("Send an Idempotency-Key header with this request.")
    if KEY.fullmatch(idempotency_key) is None:
        raise ValidationProblem(
            "The Idempotency-Key header is not valid.",
            [FieldProblem("/Idempotency-Key", "invalid_key", "Use 8 to 128 letters, digits, '-' or '_'.")],
        )
    return idempotency_key


IdempotencyKeyHeader = Annotated[str, Depends(_idempotency_key)]
