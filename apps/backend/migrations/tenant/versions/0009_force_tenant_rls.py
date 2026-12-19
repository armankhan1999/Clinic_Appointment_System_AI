"""Bind the owner to the tenant policies, and take tenant_id from the context (P2-S04-T05; data LLD 4.1 rules
M-2, M-3, M-12, M-13, 4.5).

Switch revision for release R0.3, run as clinic_migrator with search_path set to the tenant schema (env.py).
On each of the 15 Phase 1 tables:

1. FORCE ROW LEVEL SECURITY, so clinic_migrator, which owns them, sees one tenant's rows at a time too: from
   here on a revision or script that reads or writes tenant rows sets the tenant first (rule M-13). The other
   tenant tables are forced since 0004 (rule M-11); only alembic_version, which has no tenant, is not.
2. tenant_id defaults to current_tenant_id() instead of tenant 1's constant, so an INSERT without a context
   fails with SQLSTATE 42501 instead of landing in tenant 1.

Both are catalog changes, in one ALTER TABLE per table and one statement for all 15, as in 0008. A lock it
cannot get within lock_timeout = '3s' leaves revision 0008 as it was.

Downgrade: NO FORCE and tenant 1's constant, as 0004 wrote it. It touches no row, and it refuses while the
cluster holds another tenant than tenant 1: the constant would put that tenant's new rows into tenant 1.

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-17
"""

import re
from collections.abc import Sequence

from alembic import op

from fingerprint import PHASE1_TABLES
from single_tenant import TENANT_1_ID, refuse_other_tenants

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
PHASE = "switch"

LOCK_TIMEOUT = "3s"
_IDENTIFIER = re.compile(r"[a-z_][a-z0-9_]{0,62}")


def _target() -> str:
    config = op.get_context().config
    if config is None:
        raise RuntimeError("run migrations through the Alembic command line (env.py sets the target)")
    schema: str = config.attributes["schema"]
    for name in (schema, *PHASE1_TABLES):
        if not _IDENTIFIER.fullmatch(name):
            raise ValueError(f"unsafe identifier {name!r}")
    return schema


def upgrade() -> None:
    schema = _target()
    op.execute(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'")
    statements = [
        f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY, "
        f"ALTER COLUMN tenant_id SET DEFAULT {schema}.current_tenant_id()"
        for table in PHASE1_TABLES
    ]
    op.execute(f"DO $$ BEGIN {'; '.join(statements)}; END $$")


def downgrade() -> None:
    _target()
    op.execute(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'")
    refuse_other_tenants(op.get_bind(), revision)
    statements = [
        f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY, "
        f"ALTER COLUMN tenant_id SET DEFAULT '{TENANT_1_ID}'::uuid"
        for table in PHASE1_TABLES
    ]
    op.execute(f"DO $$ BEGIN {'; '.join(statements)}; END $$")
