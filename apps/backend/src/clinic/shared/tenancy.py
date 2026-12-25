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
from clinic.shared.observability import bind_entry_point, bind_tenant, new_request_id, request_id_var

type Source = Literal["staff", "patient", "operator", "channel", "webhook", "job", "voice", "display"]
type ActorKind = Literal["staff", "patient", "channel_user", "operator", "system"]

# Opaque ids only (UUIDs, a 64-character channel-user hash, a job name); bounds what reaches audit rows.
MAX_ID_LENGTH: Final = 128

# The first tenant: the Phase 1 clinic, whose rows revision 0004 stamps with this id (data LLD 4.3). Version 7
# and RFC 9562 variant bits with a zero timestamp, so it sorts first and is recognisable in any log.
TENANT_1_ID: Final = UUID("00000000-0000-7000-8000-000000000001")
# Its first branch, code `main`: every Phase 1 roster, appointment, ticket and alert (revision 0011).
TENANT_1_MAIN_BRANCH_ID: Final = UUID("00000000-0000-7000-8000-000000000002")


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


def tenant_one_context(*, source: Source, actor: Actor, request_id: str) -> TenantContext:
    """Release N0 (data LLD 4.5): tenant 1's context for a Phase 1 edge.

    Phase 1 staff sessions and the Telegram channel do not carry a tenant yet, so their edges name tenant 1
    explicitly; each moves to the tenant of its session, channel route or job envelope when those carry it.
    """
    return TenantContext(tenant_id=TENANT_1_ID, actor=actor, source=source, request_id=request_id)


@contextmanager
def tenant_one_scope(entry: str, *, source: Source, actor: Actor) -> Iterator[TenantContext]:
    """Run a Phase 1 request, update, job or script as tenant 1 (release N0, data LLD 4.5).

    `entry` names the path in `tenant_context_missing` lines. The request id is the one already bound for this
    request or update, or a new one for a job or script.
    """
    request_id = request_id_var.get() or new_request_id()
    with (
        bind_entry_point(entry),
        tenant_scope(tenant_one_context(source=source, actor=actor, request_id=request_id)) as ctx,
    ):
        yield ctx
