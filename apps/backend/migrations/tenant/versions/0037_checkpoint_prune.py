"""Deleting LangGraph checkpoints by thread, for the daily prune and erasure (E10-S08-T01; HLD RET-AI).

Expand revision, run as clinic_migrator with search_path set to the tenant schema (env.py).

1. checkpoints_thread_ts_idx on agent_state.checkpoints (thread_id, checkpoint ->> 'ts'), built
   CONCURRENTLY (rule M-4): the library writes 'ts' as an ISO 8601 UTC text, so text order is time order and
   the last checkpoint of a thread is found from the index. checkpoint_blobs and checkpoint_writes already
   have their thread_id index (revision 0028).
2. delete_checkpoint_thread(thread text): definer rights, deletes one thread's rows from the three state
   tables. For the erasure step (E02-S07) and the prune.
3. prune_checkpoints(idle_before text, max_threads integer): definer rights, deletes up to max_threads
   threads whose last checkpoint is older than idle_before, oldest first. Each thread is locked first under a
   1 s lock_timeout in a subtransaction of its own: a thread busy right now is skipped, never waited on, and
   one whose new checkpoint arrived meanwhile is kept. Returns the threads deleted.

Both functions live in the tenant schema, so a tenant's unit of work finds them without knowing the
agent_state schema's name, and run as their owner, which revision 0028's template T4 policy still binds:
only threads of the session's tenant are seen or deleted. search_path is pinned to pg_catalog, pg_temp and
every table is schema-qualified. Only the maintenance role may execute them.

Downgrade drops the two functions and the index; no data is touched.

Revision ID: 0037
Revises: 0036
Create Date: 2026-12-23
"""

from collections.abc import Sequence

from alembic import op
from sqlalchemy import text

from clinic.db.unfinished import step_by_step
from newtables import checked, target
from steps import INDEX_LOCK_TIMEOUT, Steps

revision: str = "0037"
down_revision: str | None = "0036"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
PHASE = "expand"

INDEX = "checkpoints_thread_ts_idx"
SIGNATURES = ("delete_checkpoint_thread(text)", "prune_checkpoints(text, integer)")


def _index_valid(schema: str) -> bool | None:
    row = (
        op.get_bind()
        .execute(
            text(
                "SELECT i.indisvalid FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid "
                "JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE n.nspname = :schema AND c.relname = :name"
            ),
            {"schema": schema, "name": INDEX},
        )
        .first()
    )
    return None if row is None else bool(row.indisvalid)


def _functions(schema: str, state: str) -> tuple[str, ...]:
    return (
        f"""CREATE OR REPLACE FUNCTION {schema}.delete_checkpoint_thread(thread text) RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    deleted integer;
BEGIN
    DELETE FROM {state}.checkpoint_writes WHERE thread_id = thread;
    DELETE FROM {state}.checkpoint_blobs WHERE thread_id = thread;
    DELETE FROM {state}.checkpoints WHERE thread_id = thread;
    GET DIAGNOSTICS deleted = ROW_COUNT;
    RETURN deleted;
END $$""",  # noqa: S608  # names checked in target() and checked(); the values are parameters
        f"""CREATE OR REPLACE FUNCTION {schema}.prune_checkpoints(idle_before text, max_threads integer)
RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp SET lock_timeout = '1s' AS $$
DECLARE
    thread text;
    pruned integer := 0;
BEGIN
    IF max_threads NOT BETWEEN 1 AND 10000 THEN
        RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'prune_checkpoints: max_threads out of range';
    END IF;
    FOR thread IN
        SELECT c.thread_id FROM {state}.checkpoints c
        GROUP BY c.thread_id HAVING max(c.checkpoint ->> 'ts') < idle_before
        ORDER BY max(c.checkpoint ->> 'ts') LIMIT max_threads
    LOOP
        BEGIN
            PERFORM 1 FROM {state}.checkpoints WHERE thread_id = thread FOR UPDATE;
            IF NOT EXISTS (
                SELECT FROM {state}.checkpoints
                WHERE thread_id = thread AND checkpoint ->> 'ts' >= idle_before
            ) THEN
                PERFORM {schema}.delete_checkpoint_thread(thread);
                pruned := pruned + 1;
            END IF;
        EXCEPTION WHEN lock_not_available THEN
            NULL;  -- busy now, so not idle: the next run looks again
        END;
    END LOOP;
    RETURN pruned;
END $$""",  # noqa: S608  # names checked in target() and checked(); the values are parameters
    )


def upgrade() -> None:
    where = target()
    roles = where.roles
    state = roles.agent_state_schema
    checked(state)
    with step_by_step(op.get_context(), where.schema, "upgrade", "0036", revision):
        steps = Steps(revision, "upgrade", where)
        valid = _index_valid(state)
        if not valid:
            op.execute(f"SET lock_timeout = '{INDEX_LOCK_TIMEOUT}'")
            if valid is not None:
                steps.run(f"dropped invalid {INDEX}", f"DROP INDEX CONCURRENTLY IF EXISTS {state}.{INDEX}")
            steps.run(
                f"built {INDEX}",
                f"CREATE INDEX CONCURRENTLY {INDEX} ON {state}.checkpoints "
                "(thread_id, (checkpoint ->> 'ts'))",
            )
        steps.run(
            "created the checkpoint delete functions",
            *_functions(where.schema, state),
            *(f"REVOKE ALL ON FUNCTION {where.schema}.{each} FROM PUBLIC" for each in SIGNATURES),
            *(
                f"GRANT EXECUTE ON FUNCTION {where.schema}.{each} TO {roles.maintenance_role}"
                for each in SIGNATURES
            ),
        )
    steps.report()


def downgrade() -> None:
    where = target()
    state = where.roles.agent_state_schema
    checked(state)
    with step_by_step(op.get_context(), where.schema, "downgrade", revision, "0036"):
        steps = Steps(revision, "downgrade", where)
        steps.run(
            "dropped the checkpoint delete functions",
            *(f"DROP FUNCTION IF EXISTS {where.schema}.{each}" for each in reversed(SIGNATURES)),
        )
        if _index_valid(state) is not None:
            op.execute(f"SET lock_timeout = '{INDEX_LOCK_TIMEOUT}'")
            steps.run(f"dropped {INDEX}", f"DROP INDEX CONCURRENTLY IF EXISTS {state}.{INDEX}")
    steps.report()
