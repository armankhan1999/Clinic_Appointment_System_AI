"""A profile claim waits out a dispute window before it moves a person (E06-S06; user decision 24 Dec 2026,
D-92; backend LLD 7.3 and 7.4 /family/claims and /profile-claims).

Expand revision, run as clinic_migrator with search_path set to the tenant schema (env.py).

1. profile_claims, born final: a matching claim is `pending` until `completes_at` (now plus the dispute
   window, default 48 hours); a caregiver's dispute makes it `disputed` until the front desk upholds it
   (`completed`) or rejects it (`rejected`); the claimant can cancel it (`cancelled`). A claim refused after
   three mismatches is kept as `refused`, without a person, for the front desk to review. One open claim per
   person and one per claimant (partial unique indexes); the completion job reads the due ones by
   ix_profile_claims_due. The table is empty, so its indexes are built in the same transaction.
2. ck_notifications_kind takes `profile_claim`, through a validated stand-in (Steps.replace_checks), so the
   table is never without the rule and no row is rewritten.

Downgrade refuses while a claim or a `profile_claim` notice exists (rule M-12; -x allow_data_loss=0046
overrides it, and the narrower check then fails on such a notice rather than drop it), then puts 0043's list
back and drops the table.

Revision ID: 0046
Revises: 0045
Create Date: 2026-12-24
"""

from collections.abc import Sequence

from alembic import op

from clinic.db.unfinished import step_by_step
from newtables import create_tables, drop_tables, existing_tables, refuse_data_loss, target
from steps import Steps

revision: str = "0046"
down_revision: str | None = "0045"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
PHASE = "expand"

TABLES = ("profile_claims",)

DDL = (
    """
CREATE TABLE profile_claims (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    patient_id uuid,
    claimant_id uuid NOT NULL,
    status text NOT NULL DEFAULT 'pending',
    share_history boolean NOT NULL DEFAULT false,
    caregiver_reminders boolean NOT NULL DEFAULT false,
    notice_version_id uuid,
    completes_at timestamptz,
    disputed_by uuid,
    disputed_at timestamptz,
    reviewed_by uuid,
    reviewed_at timestamptz,
    reason text,
    closed_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_profile_claims PRIMARY KEY (id),
    CONSTRAINT uq_profile_claims_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT ck_profile_claims_version CHECK (version >= 1),
    CONSTRAINT ck_profile_claims_status CHECK (
        status IN ('pending', 'disputed', 'completed', 'cancelled', 'rejected', 'refused')
    ),
    CONSTRAINT ck_profile_claims_subject CHECK (
        (status = 'refused') = (patient_id IS NULL) AND (patient_id IS NULL) = (completes_at IS NULL)
    ),
    CONSTRAINT ck_profile_claims_dispute CHECK (
        (disputed_by IS NULL) = (disputed_at IS NULL) AND (status <> 'disputed' OR disputed_at IS NOT NULL)
    ),
    CONSTRAINT ck_profile_claims_review CHECK (
        (reviewed_by IS NULL) = (reviewed_at IS NULL) AND (status <> 'rejected' OR (reviewed_by IS NOT NULL
        AND reason IS NOT NULL))
    ),
    CONSTRAINT ck_profile_claims_closed CHECK (
        (status IN ('completed', 'cancelled', 'rejected')) = (closed_at IS NOT NULL)
    ),
    CONSTRAINT ck_profile_claims_text CHECK (char_length(reason) BETWEEN 1 AND 300),
    CONSTRAINT fk_profile_claims_patient_id FOREIGN KEY (tenant_id, patient_id)
        REFERENCES patients (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_profile_claims_claimant_id FOREIGN KEY (tenant_id, claimant_id)
        REFERENCES account_holders (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_profile_claims_disputed_by FOREIGN KEY (tenant_id, disputed_by)
        REFERENCES account_holders (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_profile_claims_reviewed_by FOREIGN KEY (tenant_id, reviewed_by)
        REFERENCES staff_users (tenant_id, id) ON DELETE RESTRICT
)""",
    """
CREATE UNIQUE INDEX ux_profile_claims_open_person ON profile_claims (tenant_id, patient_id)
    WHERE status IN ('pending', 'disputed')""",
    """
CREATE UNIQUE INDEX ux_profile_claims_open_claimant ON profile_claims (tenant_id, claimant_id)
    WHERE status IN ('pending', 'disputed')""",
    """
CREATE INDEX ix_profile_claims_due ON profile_claims (tenant_id, completes_at) WHERE status = 'pending'""",
    """
CREATE INDEX ix_profile_claims_review ON profile_claims (tenant_id, id)
    WHERE status = 'disputed' OR (status = 'refused' AND reviewed_at IS NULL)""",
)

WIDER = {
    "ck_notifications_kind": (
        "notifications",
        "CHECK (kind IN ('clinic_cancelled', 'doctor_leave', 'booking_confirmed', 'reminder', "
        "'queue_update', 'delay_alert', 'waitlist_offer', 'payment_link', 'receipt', 'document_ready', "
        "'journey_step', 'survey', 'otp', 'complaint_update', 'referral_update', 'estimate', "
        "'insurance_update', 'staff_alert', 'family_update', 'profile_claim'))",
    )
}
# 0043's definition.
EARLIER = {
    "ck_notifications_kind": (
        "notifications",
        "CHECK (kind IN ('clinic_cancelled', 'doctor_leave', 'booking_confirmed', 'reminder', "
        "'queue_update', 'delay_alert', 'waitlist_offer', 'payment_link', 'receipt', 'document_ready', "
        "'journey_step', 'survey', 'otp', 'complaint_update', 'referral_update', 'estimate', "
        "'insurance_update', 'staff_alert', 'family_update'))",
    )
}


def upgrade() -> None:
    where = target()
    # A run that stopped after this transaction finds the table and goes on with the steps.
    if not existing_tables(op.get_bind(), TABLES):
        create_tables(where, DDL, TABLES)
    with step_by_step(op.get_context(), where.schema, "upgrade", "0045", revision):
        steps = Steps(revision, "upgrade", where)
        steps.replace_checks(WIDER)
    steps.report()


def downgrade() -> None:
    where = target()
    refuse_data_loss(revision, {"notifications": "kind = 'profile_claim'"})
    with step_by_step(op.get_context(), where.schema, "downgrade", revision, "0045"):
        steps = Steps(revision, "downgrade", where)
        steps.replace_checks(EARLIER)
    steps.report()
    drop_tables(revision, TABLES)
