"""LangGraph checkpoints in the agent_state schema (data LLD 2.2, 2.5 template T4, 3.8; ADR-214; E10-S01-T01).

Expand revision, run as clinic_migrator. The four tables are the library's own: the ten statements of
langgraph-checkpoint-postgres 3.3.0's MIGRATIONS list (langgraph/checkpoint/postgres/base.py, numbered 0 to
9), copied here so that production never calls setup() and the checkpointer's role needs no DDL right. The
tables are new and empty, so their indexes are built in this transaction instead of CONCURRENTLY.

Ours on top: a check that every thread id is '<tenant id>:<conversation id>', row-level security enabled and
forced with template T4 (the thread id's tenant prefix must be the session's tenant), and grants. The
checkpointer's role reads and writes the three state tables and reads the version table; the maintenance
role reads and deletes (erasure and the daily prune, E10-S08). checkpoint_migrations holds 0 to 9, so the
library sees an up-to-date schema.

Downgrade: refuses, with counts only, while a checkpoint exists (rule M-12; overridden with
-x allow_data_loss=0028), then drops the four tables and the function grant.

Revision ID: 0028
Revises: 0029
Create Date: 2026-12-20
"""

from collections.abc import Sequence

from alembic import op

from newtables import LOCK_TIMEOUT, checked, existing_tables, lock_tables, refuse_data_loss, target

revision: str = "0028"
down_revision: str | None = "0029"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
PHASE = "expand"

STATE_TABLES = ("checkpoints", "checkpoint_blobs", "checkpoint_writes")
TABLES = ("checkpoint_migrations", *STATE_TABLES)
# Run with search_path set to the agent_state schema, then the tenant schema (for current_tenant_id()). The
# thread id check is the LLD's '^[0-9a-f-]{36}:[0-9a-f-]{36}$', spelt without braces for the SQL guard.
DDL = (
    "CREATE TABLE checkpoint_migrations (v integer PRIMARY KEY)",
    """CREATE TABLE checkpoints (
    thread_id text NOT NULL,
    checkpoint_ns text NOT NULL DEFAULT '',
    checkpoint_id text NOT NULL,
    parent_checkpoint_id text,
    type text,
    checkpoint jsonb NOT NULL,
    metadata jsonb NOT NULL DEFAULT '{}',
    PRIMARY KEY (thread_id, checkpoint_ns, checkpoint_id),
    CONSTRAINT ck_checkpoints_thread_id CHECK (
        thread_id ~ '^[0-9a-f-]+:[0-9a-f-]+$' AND char_length(thread_id) = 73 AND strpos(thread_id, ':') = 37
    )
)""",
    """CREATE TABLE checkpoint_blobs (
    thread_id text NOT NULL,
    checkpoint_ns text NOT NULL DEFAULT '',
    channel text NOT NULL,
    version text NOT NULL,
    type text NOT NULL,
    blob bytea,
    PRIMARY KEY (thread_id, checkpoint_ns, channel, version),
    CONSTRAINT ck_checkpoint_blobs_thread_id CHECK (
        thread_id ~ '^[0-9a-f-]+:[0-9a-f-]+$' AND char_length(thread_id) = 73 AND strpos(thread_id, ':') = 37
    )
)""",
    """CREATE TABLE checkpoint_writes (
    thread_id text NOT NULL,
    checkpoint_ns text NOT NULL DEFAULT '',
    checkpoint_id text NOT NULL,
    task_id text NOT NULL,
    idx integer NOT NULL,
    channel text NOT NULL,
    type text,
    blob bytea NOT NULL,
    task_path text NOT NULL DEFAULT '',
    PRIMARY KEY (thread_id, checkpoint_ns, checkpoint_id, task_id, idx),
    CONSTRAINT ck_checkpoint_writes_thread_id CHECK (
        thread_id ~ '^[0-9a-f-]+:[0-9a-f-]+$' AND char_length(thread_id) = 73 AND strpos(thread_id, ':') = 37
    )
)""",
    "CREATE INDEX checkpoints_thread_id_idx ON checkpoints (thread_id)",
    "CREATE INDEX checkpoint_blobs_thread_id_idx ON checkpoint_blobs (thread_id)",
    "CREATE INDEX checkpoint_writes_thread_id_idx ON checkpoint_writes (thread_id)",
    # The MIGRATIONS list's statements 0 to 9, which the DDL above stands for.
    "INSERT INTO checkpoint_migrations (v) SELECT generate_series(0, 9)",
)
TENANT_OF_THREAD = "split_part(thread_id, ':', 1) = (SELECT current_tenant_id())::text"


def upgrade() -> None:
    where = target()
    roles = where.roles
    state = roles.agent_state_schema
    checked(state)
    op.execute(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'")
    op.execute(f"SET LOCAL search_path TO {state}, {where.schema}")
    for statement in DDL:
        op.execute(statement)
    for table in STATE_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY thread_tenant ON {table} FOR ALL "
            f"TO {roles.agent_state_role}, {roles.maintenance_role}, clinic_migrator "
            f"USING ({TENANT_OF_THREAD}) WITH CHECK ({TENANT_OF_THREAD})"
        )
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO {roles.agent_state_role}")
        op.execute(f"GRANT SELECT, DELETE ON {table} TO {roles.maintenance_role}")
    op.execute(f"GRANT SELECT ON checkpoint_migrations TO {roles.agent_state_role}")
    op.execute(f"GRANT EXECUTE ON FUNCTION current_tenant_id() TO {roles.agent_state_role}")
    op.execute(f"SET LOCAL search_path TO {where.schema}")


def downgrade() -> None:
    where = target()
    roles = where.roles
    state = roles.agent_state_schema
    checked(state)
    # The helpers name tables without a schema; the tenant schema stays second for organisations.
    op.execute(f"SET LOCAL search_path TO {state}, {where.schema}")
    present = existing_tables(op.get_bind(), TABLES)
    if present:
        lock_tables(present)
    refuse_data_loss(revision, dict.fromkeys(STATE_TABLES, "true"))
    op.execute(f"REVOKE EXECUTE ON FUNCTION current_tenant_id() FROM {roles.agent_state_role}")
    for table in reversed(TABLES):
        op.execute(f"DROP TABLE IF EXISTS {table}")
    op.execute(f"SET LOCAL search_path TO {where.schema}")
