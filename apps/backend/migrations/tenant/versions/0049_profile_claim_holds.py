"""Profile claims the front desk must decide although nobody disputed them (E06-S06, D-92; security review of
the dispute window, 24 Dec 2026).

Expand revision, run as clinic_migrator with search_path set to the tenant schema (env.py).

1. profile_claims.subject_bidx bytea NULL: a keyed hash (the tenant's blind-index key) of the normalised full
   name and date of birth the claim matched, so a desk edit of either during the window cancels the claim.
2. profile_claims.caregiver_notice text NOT NULL DEFAULT 'none' ('none', 'queued', 'delivered'): whether a
   caregiver's notice of the claim was queued when it opened, and taken by a channel by the end of the window.
   A window nobody in the family heard of never completes by itself.
3. profile_claims.hold_reason text NULL and the status `held`: an open claim that only the desk can uphold or
   reject: no caregiver was told (`caregivers_not_told`), the claimant's earlier claim on the person was
   disputed or rejected (`earlier_dispute`), or another number claimed the person meanwhile (`contested`).
4. The open-claim keys and the review index take `held` too; each new index is built CONCURRENTLY beside the
   old one, then takes its name.

The columns are nullable or have a constant default, so adding them rewrites nothing. Downgrade refuses, with
counts only, while any claim has a held status or a value in a new column (rule M-12; -x
allow_data_loss=0049 overrides it).

Revision ID: 0049
Revises: 0048
Create Date: 2026-12-24
"""

from collections.abc import Sequence

from alembic import op

from clinic.db.unfinished import step_by_step
from newtables import has_column, refuse_data_loss, target
from steps import Steps

revision: str = "0049"
down_revision: str | None = "0048"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
PHASE = "expand"

TABLE = "profile_claims"
OPEN_NOW = "('pending', 'disputed', 'held')"
OPEN_BEFORE = "('pending', 'disputed')"
REVIEW_NOW = "WHERE status IN ('disputed', 'held') OR (status = 'refused' AND reviewed_at IS NULL)"
REVIEW_BEFORE = "WHERE status = 'disputed' OR (status = 'refused' AND reviewed_at IS NULL)"


def _indexes(steps: Steps, open_statuses: str, review: str) -> None:
    steps.replace_index(
        "ux_profile_claims_open_person",
        TABLE,
        f"(tenant_id, patient_id) WHERE status IN {open_statuses}",
        unique=True,
    )
    steps.replace_index(
        "ux_profile_claims_open_claimant",
        TABLE,
        f"(tenant_id, claimant_id) WHERE status IN {open_statuses}",
        unique=True,
    )
    steps.replace_index("ix_profile_claims_review", TABLE, f"(tenant_id, id) {review}")


def upgrade() -> None:
    where = target()
    with step_by_step(op.get_context(), where.schema, "upgrade", "0048", revision):
        steps = Steps(revision, "upgrade", where)
        steps.run(
            "added profile_claims.subject_bidx, caregiver_notice and hold_reason",
            "ALTER TABLE profile_claims ADD COLUMN IF NOT EXISTS subject_bidx bytea",
            "ALTER TABLE profile_claims ADD COLUMN IF NOT EXISTS caregiver_notice text NOT NULL "
            "DEFAULT 'none'",
            "ALTER TABLE profile_claims ADD COLUMN IF NOT EXISTS hold_reason text",
        )
        steps.replace_checks(
            {
                "ck_profile_claims_status": (
                    TABLE,
                    "CHECK (status IN ('pending', 'disputed', 'held', 'completed', 'cancelled', 'rejected', "
                    "'refused'))",
                )
            }
        )
        steps.add_checks(
            {
                "ck_profile_claims_caregiver_notice": (
                    TABLE,
                    "CHECK (caregiver_notice IN ('none', 'queued', 'delivered'))",
                ),
                "ck_profile_claims_hold": (
                    TABLE,
                    "CHECK ((hold_reason IS NULL OR hold_reason IN ('caregivers_not_told', "
                    "'earlier_dispute', 'contested')) AND (status <> 'held' OR hold_reason IS NOT NULL))",
                ),
            }
        )
        _indexes(steps, OPEN_NOW, REVIEW_NOW)
    steps.report()


def downgrade() -> None:
    where = target()
    # A run that stopped part way may have dropped the columns already.
    if has_column(op.get_bind(), TABLE, "hold_reason"):
        refuse_data_loss(
            revision,
            {
                TABLE: "status = 'held' OR subject_bidx IS NOT NULL OR caregiver_notice <> 'none' "
                "OR hold_reason IS NOT NULL"
            },
        )
    with step_by_step(op.get_context(), where.schema, "downgrade", revision, "0048"):
        steps = Steps(revision, "downgrade", where)
        _indexes(steps, OPEN_BEFORE, REVIEW_BEFORE)
        steps.drop_constraint(TABLE, "ck_profile_claims_hold")
        steps.drop_constraint(TABLE, "ck_profile_claims_caregiver_notice")
        steps.replace_checks(
            {
                "ck_profile_claims_status": (
                    TABLE,
                    "CHECK (status IN ('pending', 'disputed', 'completed', 'cancelled', 'rejected', "
                    "'refused'))",
                )
            }
        )
        steps.run(
            "dropped profile_claims.subject_bidx, caregiver_notice and hold_reason",
            "ALTER TABLE profile_claims DROP COLUMN IF EXISTS hold_reason",
            "ALTER TABLE profile_claims DROP COLUMN IF EXISTS caregiver_notice",
            "ALTER TABLE profile_claims DROP COLUMN IF EXISTS subject_bidx",
        )
    steps.report()
