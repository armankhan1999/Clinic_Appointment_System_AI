"""Which rollout of a versioned AI file a tenant is in (P6-S02-T03, P6-S02-AC3; P6-S05-AC2, AC3; ADR-216).

In order: an active rollout for the tenant itself; then an active rollout for every tenant whose percentage
covers the tenant's bucket, newest version first; then the most recently completed rollout, so a rollback
(which ends a rollout as `rolled_back`) puts the previous version back; else none, and the version the code
ships with applies. The bucket is a stable hash of the tenant id and the file's key, 0 to 99, so a tenant
stays in its cohort while a percentage only grows, and cohorts of different files are independent.
"""

import hashlib
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final

BUCKETS: Final = 100
_NEVER: Final = datetime.min.replace(tzinfo=UTC)


@dataclass(frozen=True, slots=True)
class Rollout:
    version: int
    content_sha256: bytes
    tenant_id: uuid.UUID | None  # None: every tenant
    percent: int
    status: str  # active or completed; others never apply
    ended_at: datetime | None
    version_id: uuid.UUID | None = None  # the platform.prompt_versions row


def bucket(key: str, tenant_id: uuid.UUID) -> int:
    digest = hashlib.sha256(f"{key}:{tenant_id}".encode()).digest()
    return int.from_bytes(digest[:8], "big") % BUCKETS


def chosen(key: str, tenant_id: uuid.UUID, rollouts: list[Rollout]) -> Rollout | None:
    mine = [r for r in rollouts if r.tenant_id in (None, tenant_id)]
    active = [r for r in mine if r.status == "active"]
    if own := [r for r in active if r.tenant_id == tenant_id]:
        return max(own, key=lambda r: r.version)
    place = bucket(key, tenant_id)
    for rollout in sorted((r for r in active if r.tenant_id is None), key=lambda r: r.version, reverse=True):
        if place < rollout.percent:
            return rollout
    completed = [r for r in mine if r.status == "completed"]
    return max(completed, key=lambda r: (r.ended_at or _NEVER, r.version)) if completed else None
