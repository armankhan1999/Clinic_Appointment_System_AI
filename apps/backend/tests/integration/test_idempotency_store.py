"""The Idempotency-Key store of backend LLD 6.6 (local mode, ADR-222) against Postgres with forced row-level
security, as the app role: a replay goes only to the caller who made the first request, and only while the
key lives (24 hours, data LLD 3.17).
"""

import uuid
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from clinic.db.models import IdempotencyKey
from clinic.shared.api.idempotency import Replay, claim, complete
from clinic.shared.db.unit_of_work import UnitOfWork
from clinic.shared.errors import IdempotencyConflict
from clinic.shared.tenancy import current_tenant

SCOPE, KEY = "POST /api/v1/branches", "key-0123456789"
ASHA, RAVI = "staff:0193c1d2-0000-7000-8000-000000000001", "staff:0193c1d2-0000-7000-8000-000000000002"
BODY = {"code": "whitefield", "name": "Whitefield"}

type Factory = async_sessionmaker[AsyncSession]


async def first(factory: Factory, *, actor: str = ASHA, body: dict[str, Any] = BODY) -> uuid.UUID:
    """A request that claims the key, creates a resource and commits."""
    created = uuid.uuid7()
    async with UnitOfWork(factory, current_tenant()) as uow:
        assert await claim(uow.session, scope=SCOPE, key=KEY, actor=actor, body=body) is None
        await complete(
            uow.session, scope=SCOPE, key=KEY, status=201, resource_type="branch", resource_id=created
        )
    return created


async def again(factory: Factory, *, actor: str = ASHA, body: dict[str, Any] = BODY) -> Replay | None:
    async with UnitOfWork(factory, current_tenant()) as uow:
        return await claim(uow.session, scope=SCOPE, key=KEY, actor=actor, body=body)


async def expire(factory: Factory) -> None:
    """The key outlived its 24 hours and the purge job has not deleted it yet."""
    async with UnitOfWork(factory, current_tenant()) as uow:
        await uow.session.execute(update(IdempotencyKey).values(expires_at=func.now() - timedelta(seconds=1)))


async def test_the_same_caller_gets_the_first_outcome_back(session_factory: Factory) -> None:
    created = await first(session_factory)
    assert await again(session_factory) == Replay(201, "branch", created)


async def test_another_caller_with_the_same_key_and_body_gets_a_conflict_that_reveals_nothing(
    session_factory: Factory,
) -> None:
    await first(session_factory)
    with pytest.raises(IdempotencyConflict) as other_caller:
        await again(session_factory, actor=RAVI)
    with pytest.raises(IdempotencyConflict) as other_body:
        await again(session_factory, body={**BODY, "name": "Koramangala"})
    assert other_caller.value.extensions == other_body.value.extensions == {"reason": "key_reused"}
    assert other_caller.value.detail == other_body.value.detail


async def test_another_caller_gets_the_same_conflict_while_the_first_request_runs(
    session_factory: Factory,
) -> None:
    """External mode commits the key as in_progress first; a stranger must not learn that it is running."""
    async with UnitOfWork(session_factory, current_tenant()) as uow:
        assert await claim(uow.session, scope=SCOPE, key=KEY, actor=ASHA, body=BODY) is None
    with pytest.raises(IdempotencyConflict) as stranger:
        await again(session_factory, actor=RAVI)
    assert stranger.value.extensions == {"reason": "key_reused"}
    with pytest.raises(IdempotencyConflict) as owner:
        await again(session_factory)
    assert owner.value.extensions == {"reason": "in_progress"}


async def test_an_expired_key_is_claimed_afresh_and_never_replayed(session_factory: Factory) -> None:
    await first(session_factory)
    await expire(session_factory)
    assert await again(session_factory, actor=RAVI, body={**BODY, "name": "Koramangala"}) is None
    async with UnitOfWork(session_factory, current_tenant()) as uow:
        row = await uow.session.scalar(select(IdempotencyKey))
        assert row is not None
        assert (row.actor, row.status, row.response_status, row.resource_type, row.resource_id) == (
            RAVI,
            "in_progress",
            None,
            None,
            None,
        )
        assert row.expires_at - row.created_at == timedelta(hours=24)


async def test_an_expired_key_runs_again_for_its_first_caller(session_factory: Factory) -> None:
    created = await first(session_factory)
    await expire(session_factory)
    second = await first(session_factory)
    assert second != created
    assert await again(session_factory) == Replay(201, "branch", second)
