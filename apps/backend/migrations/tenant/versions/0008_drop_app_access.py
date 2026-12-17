"""Drop the permissive Phase 1 policies, so the tenant context decides for the app role (P2-S04-T05; data LLD
4.1 rules M-2, M-3, M-12, 4.5).

Switch revision for release R0.3, run as clinic_migrator with search_path set to the tenant schema (env.py).
Only code release N0 or later may run against it: a statement of the app role on a Phase 1 table sees the rows
of the tenant in context, and without a context it fails with SQLSTATE 42501. Grants and audit_log's
append-only trigger stay as they are.

DROP POLICY locks its table against reads and writes until COMMIT, so all 15 run in one statement, in the
revision's one transaction: a lock it cannot get within lock_timeout = '3s' leaves revision 0007 as it was.

Downgrade: creates app_access again as 0001 and 0003 wrote it. It touches no row, and it refuses while the
cluster holds another tenant than tenant 1, whose rows the app role could then read without a context.

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-17
"""

import re
from collections.abc import Sequence

from alembic import op

from clinic.config import SchemaSet
from fingerprint import PHASE1_TABLES
from single_tenant import refuse_other_tenants

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
PHASE = "switch"

LOCK_TIMEOUT = "3s"
_IDENTIFIER = re.compile(r"[a-z_][a-z0-9_]{0,62}")


def _target() -> str:
    config = op.get_context().config
    if config is None:
        raise RuntimeError("run migrations through the Alembic command line (env.py sets the target)")
    roles: SchemaSet = config.attributes["schema_set"]
    for name in (roles.app_role, *PHASE1_TABLES):
        if not _IDENTIFIER.fullmatch(name):
            raise ValueError(f"unsafe identifier {name!r}")
    return roles.app_role


def upgrade() -> None:
    _target()
    op.execute(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'")
    statements = [f"DROP POLICY app_access ON {table}" for table in PHASE1_TABLES]
    op.execute(f"DO $$ BEGIN {'; '.join(statements)}; END $$")


def downgrade() -> None:
    app = _target()
    op.execute(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'")
    refuse_other_tenants(op.get_bind(), revision)
    statements = [
        f"CREATE POLICY app_access ON {table} FOR ALL TO {app} USING (true) WITH CHECK (true)"
        for table in PHASE1_TABLES
    ]
    op.execute(f"DO $$ BEGIN {'; '.join(statements)}; END $$")
