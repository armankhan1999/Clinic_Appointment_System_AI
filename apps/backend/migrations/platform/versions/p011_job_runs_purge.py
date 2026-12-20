"""The maintenance role may delete its tenant's old job runs (backend LLD 8.5; data LLD 3.2, 5.1).

Platform history, shared cluster only. No table changes.

- The daily job `job_runs.purge` runs as clinic_maintenance and deletes the ended runs of windows more than
  30 days old, except the newest run of each job and scope. p007's policy tenant_runs already limits that
  role to the tenant in context for every command; this grants the command. Its conditions read job_name,
  tenant_id, scope_key, window_start and status, which p007 granted it already, and the unique key
  uq_job_runs_window (job_name, tenant_id, scope_key, window_start) serves them, so no index is added.

p010 is reserved for the AI kill-switch function and does not exist yet; this revision follows p009, and
p010 will follow this one.

Downgrade takes the grant back; the job then fails each night until this revision is applied again.

Revision ID: p011
Revises: p009
Create Date: 2026-12-21
"""

import re
from collections.abc import Sequence

from alembic import op

from clinic.config import SchemaSet

revision: str = "p011"
down_revision: str | None = "p009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
PHASE = "expand"

_IDENTIFIER = re.compile(r"[a-z_][a-z0-9_]{0,62}")


def _maintenance_role() -> str:
    config = op.get_context().config
    if config is None:
        raise RuntimeError("run migrations through the Alembic command line (env.py sets the target)")
    roles: SchemaSet = config.attributes["schema_set"]
    if not _IDENTIFIER.fullmatch(roles.maintenance_role):
        raise ValueError(f"unsafe identifier {roles.maintenance_role!r}")
    return roles.maintenance_role


def upgrade() -> None:
    maintenance = _maintenance_role()
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute(f"GRANT DELETE ON job_runs TO {maintenance}")


def downgrade() -> None:
    maintenance = _maintenance_role()
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute(f"REVOKE DELETE ON job_runs FROM {maintenance}")
