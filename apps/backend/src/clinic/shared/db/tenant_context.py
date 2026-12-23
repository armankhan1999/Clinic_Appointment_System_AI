"""The tenant context's contract with Postgres (data LLD 2.4; backend LLD 6.4).

The unit of work's first statement in every transaction is `SET_CONTEXT`. Row-level security policies read
`app.tenant_id` through `clinic.current_tenant_id()`, which raises SQLSTATE 42501 with the message below when
the setting is missing or empty, so a statement without a context fails instead of returning rows.
"""

from datetime import timedelta
from typing import Final

from sqlalchemy import TextClause, text
from sqlalchemy.exc import DBAPIError

from clinic.shared.tenancy import TenantContext

# set_config(name, value, true) is SET LOCAL with bind parameters: each value ends at COMMIT or ROLLBACK, so a
# pooled connection never carries one tenant's id into the next borrower's transaction (data LLD 2.6). A
# session-level form is refused by tests/unit/test_session_settings_guard.py. The execution option marks the
# statement for the connection guard (context_guard.py), which reports a transaction that runs without it.
TENANT_CONTEXT_OPTION: Final = "clinic_tenant_context"
# Postgres ends the session of a tenant transaction that runs longer (transaction_timeout, Postgres 17), so an
# audit row, stamped with its transaction's start, commits within the audit sealer's margin (audit_chain.py).
TRANSACTION_TIMEOUT: Final = timedelta(seconds=90)
SET_CONTEXT: Final[TextClause] = text(
    "select set_config('app.tenant_id', :tenant_id, true),"
    " set_config('app.actor', :actor, true),"
    " set_config('app.request_id', :request_id, true),"
    " set_config('transaction_timeout', '90s', true)"
).execution_options(**{TENANT_CONTEXT_OPTION: True})

# Marks the lookup that finds a request's tenant (lookup.py): the guard does not report it.
TENANT_LOOKUP_OPTION: Final = "clinic_tenant_lookup"

INSUFFICIENT_PRIVILEGE: Final = "42501"
# The SQLSTATE alone is not enough: a write into another tenant's row (RLS WITH CHECK), a missing grant and
# the append-only audit trigger raise 42501 too, and those are not a missing context.
MISSING_CONTEXT_MESSAGE: Final = "tenant context is not set"


def context_parameters(ctx: TenantContext) -> dict[str, str]:
    return {"tenant_id": str(ctx.tenant_id), "actor": ctx.actor.label, "request_id": ctx.request_id}


def is_missing_tenant_context(exc: BaseException) -> bool:
    """True when a statement failed because its transaction had no tenant context."""
    if not isinstance(exc, DBAPIError) or exc.orig is None:
        return False
    sqlstate = getattr(exc.orig, "sqlstate", None)
    return sqlstate == INSUFFICIENT_PRIVILEGE and exc.orig.args[:1] == (MISSING_CONTEXT_MESSAGE,)
