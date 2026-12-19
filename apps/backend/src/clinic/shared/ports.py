"""Ports that several contexts call and one other context implements (backend LLD 6.9).

`AuditWriter` is implemented by compliance and writes into the caller's transaction, as Phase 1's
`AuditService.record` does, for the current tenant (`clinic.shared.tenancy`) only.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Literal, Protocol
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

type AuditActorType = Literal["staff", "patient", "system", "agent", "patient_button"]


@dataclass(frozen=True, slots=True)
class AuditEntry:
    """One audit row (backend LLD 6.4). `before` and `after` are stored as hashes only, so the row proves what
    changed without holding the values; `args` holds ids and codes and is checked for forbidden keys."""

    action: str
    entity_type: str
    entity_id: str
    result: str = "OK"
    patient_id: UUID | None = None
    branch_id: UUID | None = None
    before: Mapping[str, object] | None = None
    after: Mapping[str, object] | None = None
    args: Mapping[str, object] = field(default_factory=dict)
    ip: str | None = None
    user_agent: str | None = None


class AuditWriter(Protocol):
    def write(self, session: AsyncSession, entry: AuditEntry) -> None:
        """Add the row to `session`'s transaction, as the current tenant's actor and request."""
        ...
