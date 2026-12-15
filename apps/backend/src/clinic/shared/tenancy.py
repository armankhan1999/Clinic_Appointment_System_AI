"""The tenant context: built once per request, message or job from a server-side source (backend LLD 6.3).

The edge of each process (HTTP dependency, webhook processor, queue handler, voice tool call) builds one
`TenantContext` from the staff session, the verified channel identity or our own job envelope, never from a
header, body, query string or model output, and enters `tenant_scope`. Code below reads it with
`current_tenant()`, which raises instead of falling back to "no filter".
"""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Final, Literal
from uuid import UUID

from clinic.shared.errors import MissingTenantContext
from clinic.shared.observability import bind_tenant

type Source = Literal["staff", "patient", "operator", "channel", "webhook", "job", "voice"]
type ActorKind = Literal["staff", "patient", "channel_user", "operator", "system"]

# Opaque ids only (UUIDs, a 64-character channel-user hash, a job name); bounds what reaches audit rows.
MAX_ID_LENGTH: Final = 128


@dataclass(frozen=True, slots=True)
class Actor:
    kind: ActorKind
    audit_id: str  # staff_user id, account holder id, channel-user hash, operator id or job name
    grant_id: UUID | None = None  # set only when an operator acts under an access grant (ADR-225)

    def __post_init__(self) -> None:
        if not 0 < len(self.audit_id) <= MAX_ID_LENGTH:
            raise ValueError(f"audit_id must be 1 to {MAX_ID_LENGTH} characters")

    @property
    def label(self) -> str:
        """The `app.actor` setting that audit triggers read, for example `staff:<uuid>` (data LLD 2.4)."""
        return f"{self.kind}:{self.audit_id}"


@dataclass(frozen=True, slots=True)
class TenantContext:
    tenant_id: UUID
    actor: Actor
    source: Source
    request_id: str
    branch_id: UUID | None = None
    locale: str = "en"
    db_route: str = "pooled"  # or a dedicated-database key from the tenant catalog (ADR-205)

    def __post_init__(self) -> None:
        # Raw SQL rows are untyped, so a text id could reach here unnoticed by the type checker.
        if not isinstance(self.tenant_id, UUID):
            raise TypeError("tenant_id must be a UUID")
        if not 0 < len(self.request_id) <= MAX_ID_LENGTH:
            raise ValueError(f"request_id must be 1 to {MAX_ID_LENGTH} characters")


_current: ContextVar[TenantContext | None] = ContextVar("tenant_ctx", default=None)


def current_tenant() -> TenantContext:
    """The tenant of the request, message or job being handled; raises when there is none (P2-S02-AC3)."""
    ctx = _current.get()
    if ctx is None:
        raise MissingTenantContext()
    return ctx


@contextmanager
def tenant_scope(ctx: TenantContext) -> Iterator[TenantContext]:
    """Make `ctx` the current tenant until the block ends, for this task and the tasks it starts.

    Log lines and the current span inside the block carry `tenant_id` and `request_id` (P2-S02-AC5).
    """
    token = _current.set(ctx)
    try:
        with bind_tenant(ctx.tenant_id, ctx.request_id):
            yield ctx
    finally:
        _current.reset(token)
