"""Only the database stamps audit_log.ts and id (E02-S09-AC1, AC2; data LLD 5.7; sealer security review).

Expand revision, run as clinic_migrator with search_path set to the tenant schema (env.py).

1. The app and maintenance roles lose table-wide INSERT on audit_log and get INSERT on every column but id
   and ts, so a writer can neither backdate a row below the sealer's window nor pick its id: ts takes its
   default, now(), the start of the writer's transaction, which the unit of work ends within
   TRANSACTION_TIMEOUT. A statement that names ts or id fails with SQLSTATE 42501. No writer names them; the
   owner still can, for fixtures. A later revision that adds an audit_log column grants INSERT on it
   (test_audit_chain checks the list).

Downgrade gives back table-wide INSERT; no row changes.

Revision ID: 0047
Revises: 0046
Create Date: 2026-12-24
"""

from collections.abc import Sequence

from alembic import op

from clinic.db.unfinished import step_by_step
from newtables import target
from steps import Steps

revision: str = "0047"
down_revision: str | None = "0046"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
PHASE = "expand"

WRITABLE = (
    "tenant_id", "actor_type", "actor_id", "patient_id", "action", "args_json", "result", "latency_ms",
    "request_id", "entity_type", "entity_id", "branch_id", "before_hash", "after_hash", "ip", "user_agent",
)  # fmt: skip


def upgrade() -> None:
    where = target()
    with step_by_step(op.get_context(), where.schema, "upgrade", "0046", revision):
        steps = Steps(revision, "upgrade", where)
        steps.run(
            "audit_log INSERT on every column but id and ts",
            f"REVOKE INSERT ON audit_log FROM {where.writers}",
            f"GRANT INSERT ({', '.join(WRITABLE)}) ON audit_log TO {where.writers}",
        )
    steps.report()


def downgrade() -> None:
    where = target()
    with step_by_step(op.get_context(), where.schema, "downgrade", revision, "0046"):
        steps = Steps(revision, "downgrade", where)
        # Revoking the table privilege revokes the column privileges with it.
        steps.run(
            "audit_log INSERT on the whole table",
            f"REVOKE INSERT ON audit_log FROM {where.writers}",
            f"GRANT INSERT ON audit_log TO {where.writers}",
        )
    steps.report()
