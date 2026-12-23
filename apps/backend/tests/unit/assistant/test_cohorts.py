"""A tenant's rollout of a versioned AI file (P6-S02-AC3, P6-S05-AC3): its own first, then the percentage
cohort its stable bucket falls in, then the last completed rollout."""

import uuid
from datetime import UTC, datetime

from clinic.assistant.domain.cohorts import BUCKETS, Rollout, bucket, chosen

KEY = "routing.models"
SHA = b"\x01" * 32


def rollout(version: int, *, tenant: uuid.UUID | None = None, percent: int = 100, status: str = "active",
            ended: int | None = None) -> Rollout:  # fmt: skip
    ended_at = None if ended is None else datetime(2026, 12, ended, tzinfo=UTC)
    return Rollout(version, SHA, tenant, percent, status, ended_at)


def tenants_in(percent: int, count: int = 400) -> tuple[list[uuid.UUID], list[uuid.UUID]]:
    ids = [uuid.UUID(int=n + 1) for n in range(count)]
    return [t for t in ids if bucket(KEY, t) < percent], [t for t in ids if bucket(KEY, t) >= percent]


def test_the_bucket_is_stable_and_spreads_tenants() -> None:
    tenant = uuid.UUID(int=7)
    assert bucket(KEY, tenant) == bucket(KEY, tenant)
    assert 0 <= bucket(KEY, tenant) < BUCKETS
    inside, outside = tenants_in(25)
    assert 50 < len(inside) < 150  # about a quarter of 400
    assert outside


def test_a_tenant_rollout_wins_and_reaches_that_tenant_only() -> None:
    a, b = uuid.UUID(int=1), uuid.UUID(int=2)
    rollouts = [rollout(1, status="completed", ended=1), rollout(2, tenant=a)]
    assert chosen(KEY, a, rollouts) == rollouts[1]
    assert chosen(KEY, b, rollouts) == rollouts[0]


def test_a_percentage_cohort_gets_the_new_version_and_the_rest_keep_the_old() -> None:
    inside, outside = tenants_in(30)
    rollouts = [rollout(1, status="completed", ended=1), rollout(2, percent=30)]
    assert {chosen(KEY, t, rollouts) for t in inside} == {rollouts[1]}
    assert {chosen(KEY, t, rollouts) for t in outside} == {rollouts[0]}


def test_after_a_rollback_the_last_completed_version_applies_and_nothing_means_the_shipped_one() -> None:
    tenant = uuid.UUID(int=3)
    # rolled_back and paused rollouts are never read (the store asks for active and completed only).
    rollouts = [rollout(1, status="completed", ended=1), rollout(2, status="completed", ended=5)]
    assert chosen(KEY, tenant, rollouts) == rollouts[1]
    assert chosen(KEY, tenant, [rollout(3, tenant=uuid.UUID(int=4))]) is None
