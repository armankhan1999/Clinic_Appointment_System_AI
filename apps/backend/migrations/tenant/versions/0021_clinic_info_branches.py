"""One answer per topic, branch and language (data LLD 3.9, 4.1 rules M-3 to M-5, M-10; E09).

Expand revision for release R1, run as clinic_migrator with search_path set to the tenant schema (env.py).
clinic_info holds rows, so it runs step by step under the mark of clinic.db.unfinished.

An answer without a branch is valid in every branch, and an existing one is English, as Phase 1 wrote it. The
key on (tenant_id, topic) makes way for one on (tenant_id, branch_id, topic, locale) in which two missing
branches are equal. The new key is built concurrently as uq_clinic_info_topic_t and takes the old name in the
transaction that drops the old key, so a duplicate topic is refused at every moment. Until the rename it can
name either key; the admin service knows both since the release before (rule M-10).

Downgrade: the same in reverse. It refuses, with counts only, while an answer has a branch or another language
(rule M-12; overridden with -x allow_data_loss=0021), and always while a tenant has one topic twice.

Revision ID: 0021
Revises: 0020
Create Date: 2026-12-17
"""

from collections.abc import Sequence

from alembic import op
from sqlalchemy import Connection, text

from clinic.db.unfinished import step_by_step
from newtables import LOCK_TIMEOUT, count_rows, has_column, refuse_data_loss, target
from steps import Steps, tenant_key

revision: str = "0021"
down_revision: str | None = "0020"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
PHASE = "expand"

KEY = "uq_clinic_info_topic"
STAND_IN = "uq_clinic_info_topic_t"
PER_BRANCH = "(tenant_id, branch_id, topic, locale) NULLS NOT DISTINCT"
PER_TENANT = "(tenant_id, topic)"
CHECKS = {"ck_clinic_info_locale": ("clinic_info", "CHECK (char_length(locale) BETWEEN 2 AND 35)")}
BRANCH = tenant_key("clinic_info", "branch_id", "branches")
REPEATED_TOPIC = "topic IN (SELECT topic FROM clinic_info GROUP BY topic HAVING count(*) > 1)"
KEY_DEFINITION = text(
    "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
    "WHERE conrelid = to_regclass('clinic_info') AND conname = :name"
)


def _is_per_branch(bind: Connection) -> bool:
    return "branch_id" in bind.execute(KEY_DEFINITION, {"name": KEY}).scalar_one()


def _replace_key(steps: Steps, key: str) -> None:
    steps.build_index(STAND_IN, "clinic_info", key, unique=True)
    steps.run(
        f"replaced {KEY}",
        f"ALTER TABLE clinic_info DROP CONSTRAINT {KEY}",
        f"ALTER TABLE clinic_info ADD CONSTRAINT {KEY} UNIQUE USING INDEX {STAND_IN}",
    )


def upgrade() -> None:
    where = target()
    with step_by_step(op.get_context(), where.schema, "upgrade", "0020", revision):
        steps = Steps(revision, "upgrade", where)
        steps.run(
            "clinic_info columns",
            "ALTER TABLE clinic_info ADD COLUMN IF NOT EXISTS branch_id uuid, "
            "ADD COLUMN IF NOT EXISTS locale text NOT NULL DEFAULT 'en'",
        )
        steps.add_checks(CHECKS)
        steps.add_foreign_keys([BRANCH])
        if not _is_per_branch(op.get_bind()):
            _replace_key(steps, PER_BRANCH)
    steps.report()


def downgrade() -> None:
    where = target()
    bind = op.get_bind()
    repeated = count_rows(bind, {"clinic_info": REPEATED_TOPIC})
    if repeated:
        raise RuntimeError(
            f"0021 downgrade refused: {repeated['clinic_info']} answer(s) share their topic with another "
            "answer of their tenant, which the key of 0005 does not allow. No flag overrides this."
        )
    if has_column(bind, "clinic_info", "locale"):
        refuse_data_loss(revision, {"clinic_info": "branch_id IS NOT NULL OR locale <> 'en'"})
    with step_by_step(op.get_context(), where.schema, "downgrade", revision, "0020"):
        steps = Steps(revision, "downgrade", where)
        if _is_per_branch(bind):
            _replace_key(steps, PER_TENANT)
        else:  # an upgrade that stopped before the swap
            steps.drop_index(STAND_IN)
    op.execute(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'")
    # The check and the foreign key on these columns go with them.
    op.execute("ALTER TABLE clinic_info DROP COLUMN IF EXISTS branch_id, DROP COLUMN IF EXISTS locale")
    steps.report()
