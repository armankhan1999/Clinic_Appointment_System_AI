"""Tenant policies on the Phase 1 tables, and the rights of the Phase 2 roles (P2-S04-T04; data LLD 2.3-2.5,
4.1 rules M-2, M-3, M-12, 4.5).

Expand revision for release R0.2, run as clinic_migrator with search_path set to the tenant schema (env.py).
infrastructure/db/bootstrap_phase2.sql creates the roles first. Everything runs in one transaction, so a lock
it cannot get within lock_timeout = '3s' (rule M-3) leaves revision 0006 as it was, and the run is repeated.

1. EXECUTE on current_tenant_id() for the agent-state and analytics roles, the two that revision 0004 could
   not name because they did not exist.
2. The maintenance role gets the app role's DML on every table (2.3), and on every later table through
   clinic_migrator's default privileges: as for the app role, an append-only table must take UPDATE and DELETE
   back from both. Nothing on alembic_version and no sequence: an identity column needs no right, and only the
   app role draws tenant 1's appointment numbers.
3. organisations and tenant_counters: a tenant is created by the maintenance role alone and removed by no
   runtime role, so INSERT and DELETE are taken from the app role, which had them through 0001's default
   privileges. The app role reads both and updates them (shared/db/counters.py takes the next number).
4. tenant_isolation (template T1) on the 15 Phase 1 tables beside app_access, and 0004's eight policies of
   that name widened to T1's whole role list. Permissive policies are ORed, so for the app role app_access
   USING (true) still decides and Phase 1 code that sets no tenant keeps working until revision 0008 drops it.
   The other roles have no app_access policy: the tenant context governs them from here on. The owner is
   bound from revision 0009 on (FORCE).
   CREATE POLICY and ALTER POLICY lock their table against reads and writes until COMMIT, so all 23 run last
   and in one statement: the locks then last for that statement and the commit, not for a network round trip
   per table. GRANT and REVOKE lock no table.

Downgrade: the same in reverse, back to revision 0006's catalog. It touches no row, so it never refuses.

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-16
"""

import re
from collections.abc import Iterable, Sequence

from alembic import op
from sqlalchemy import text

from clinic.config import SchemaSet
from fingerprint import PHASE1_TABLES

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
PHASE = "expand"

LOCK_TIMEOUT = "3s"
_IDENTIFIER = re.compile(r"[a-z_][a-z0-9_]{0,62}")

# Rows that stand for a tenant: created with it, changed by it, removed only by the database owner.
TENANT_ROOT_TABLES = ("organisations", "tenant_counters")
KERNEL_TABLES = (
    "outbox_events", "webhook_inbox", "consumed_events", "idempotency_keys", "scheduled_jobs", "dead_letters",
)  # fmt: skip
APPEND_ONLY_TABLES = ("audit_log",)
DML_TABLES = tuple(table for table in (*PHASE1_TABLES, *KERNEL_TABLES) if table not in APPEND_ONLY_TABLES)


def _target() -> tuple[str, SchemaSet]:
    config = op.get_context().config
    if config is None:
        raise RuntimeError("run migrations through the Alembic command line (env.py sets the target)")
    schema: str = config.attributes["schema"]
    roles: SchemaSet = config.attributes["schema_set"]
    names = (
        schema, roles.app_role, roles.gateway_role, roles.maintenance_role, roles.agent_state_role,
        roles.analytics_ro_role, *PHASE1_TABLES, *TENANT_ROOT_TABLES, *KERNEL_TABLES,
    )  # fmt: skip
    for name in names:
        if not _IDENTIFIER.fullmatch(name):
            raise ValueError(f"unsafe identifier {name!r}")
    return schema, roles


def _refuse_missing_roles(roles: SchemaSet) -> None:
    needed = (
        roles.app_role, roles.gateway_role, roles.maintenance_role, roles.agent_state_role,
        roles.analytics_ro_role,
    )  # fmt: skip
    found = op.get_bind().execute(
        text("SELECT rolname FROM pg_roles WHERE rolname = ANY(:names)"), {"names": list(needed)}
    )
    missing = sorted(set(needed) - set(found.scalars()))
    if missing:
        raise RuntimeError(
            f"{revision} upgrade refused: these database roles do not exist: {', '.join(missing)}. Run "
            "infrastructure/db/bootstrap_phase2.sql as the database owner, then upgrade again."
        )


def _in_one_statement(statements: Iterable[str]) -> None:
    op.execute(f"DO $$ BEGIN {'; '.join(statements)}; END $$")


def upgrade() -> None:
    schema, roles = _target()
    app, maintenance = roles.app_role, roles.maintenance_role
    _refuse_missing_roles(roles)
    op.execute(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'")

    op.execute(
        f"GRANT EXECUTE ON FUNCTION {schema}.current_tenant_id() "
        f"TO {roles.agent_state_role}, {roles.analytics_ro_role}"
    )

    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {', '.join(DML_TABLES)} TO {maintenance}")
    op.execute(f"GRANT SELECT, INSERT ON {', '.join(APPEND_ONLY_TABLES)} TO {maintenance}")
    op.execute(f"GRANT SELECT, INSERT, UPDATE ON {', '.join(TENANT_ROOT_TABLES)} TO {maintenance}")
    op.execute(
        f"ALTER DEFAULT PRIVILEGES FOR ROLE clinic_migrator IN SCHEMA {schema} "
        f"GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {maintenance}"
    )
    op.execute(f"REVOKE INSERT, DELETE ON {', '.join(TENANT_ROOT_TABLES)} FROM {app}")

    # Template T1's list (data LLD 2.5).
    policy_roles = f"{app}, {roles.gateway_role}, {maintenance}, {roles.analytics_ro_role}, clinic_migrator"
    _in_one_statement(
        [
            f"CREATE POLICY tenant_isolation ON {table} AS PERMISSIVE FOR ALL TO {policy_roles} "
            f"USING (tenant_id = (SELECT {schema}.current_tenant_id())) "
            f"WITH CHECK (tenant_id = (SELECT {schema}.current_tenant_id()))"
            for table in PHASE1_TABLES
        ]
        + [
            f"ALTER POLICY tenant_isolation ON {table} TO {policy_roles}"
            for table in (*TENANT_ROOT_TABLES, *KERNEL_TABLES)
        ]
    )


def downgrade() -> None:
    schema, roles = _target()
    app, maintenance = roles.app_role, roles.maintenance_role
    op.execute(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'")

    op.execute(f"GRANT INSERT, DELETE ON {', '.join(TENANT_ROOT_TABLES)} TO {app}")
    op.execute(
        f"ALTER DEFAULT PRIVILEGES FOR ROLE clinic_migrator IN SCHEMA {schema} "
        f"REVOKE SELECT, INSERT, UPDATE, DELETE ON TABLES FROM {maintenance}"
    )
    maintained = (*DML_TABLES, *APPEND_ONLY_TABLES, *TENANT_ROOT_TABLES)
    op.execute(f"REVOKE SELECT, INSERT, UPDATE, DELETE ON {', '.join(maintained)} FROM {maintenance}")
    op.execute(
        f"REVOKE EXECUTE ON FUNCTION {schema}.current_tenant_id() "
        f"FROM {roles.agent_state_role}, {roles.analytics_ro_role}"
    )

    policy_roles = f"{app}, {roles.gateway_role}, {maintenance}, clinic_migrator"  # as 0004 wrote them
    _in_one_statement(
        [
            f"ALTER POLICY tenant_isolation ON {table} TO {policy_roles}"
            for table in (*TENANT_ROOT_TABLES, *KERNEL_TABLES)
        ]
        + [f"DROP POLICY tenant_isolation ON {table}" for table in PHASE1_TABLES]
    )
