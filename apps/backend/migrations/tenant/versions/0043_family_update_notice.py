"""The account holder is told when the front desk approves or rejects a family change request (E06-S08-AC3;
data LLD 3.5 notifications): `notifications.kind` gains `family_update`.

Expand revision, run as clinic_migrator with search_path set to the tenant schema (env.py).

1. ck_notifications_kind is replaced through a validated stand-in (Steps.replace_checks), so the table is
   never without the rule and no row is rewritten.

Downgrade puts 0016's list back, and refuses while a `family_update` notice exists (rule M-12; -x
allow_data_loss=0043 overrides it, and the narrower check then fails on such a row rather than drop it).

Revision ID: 0043
Revises: 0042
Create Date: 2026-12-23
"""

from collections.abc import Sequence

from alembic import op

from clinic.db.unfinished import step_by_step
from newtables import refuse_data_loss, target
from steps import Steps

revision: str = "0043"
down_revision: str | None = "0042"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
PHASE = "expand"

WIDER = {
    "ck_notifications_kind": (
        "notifications",
        "CHECK (kind IN ('clinic_cancelled', 'doctor_leave', 'booking_confirmed', 'reminder', "
        "'queue_update', 'delay_alert', 'waitlist_offer', 'payment_link', 'receipt', 'document_ready', "
        "'journey_step', 'survey', 'otp', 'complaint_update', 'referral_update', 'estimate', "
        "'insurance_update', 'staff_alert', 'family_update'))",
    )
}
# 0016's definition.
EARLIER = {
    "ck_notifications_kind": (
        "notifications",
        "CHECK (kind IN ('clinic_cancelled', 'doctor_leave', 'booking_confirmed', 'reminder', "
        "'queue_update', 'delay_alert', 'waitlist_offer', 'payment_link', 'receipt', 'document_ready', "
        "'journey_step', 'survey', 'otp', 'complaint_update', 'referral_update', 'estimate', "
        "'insurance_update', 'staff_alert'))",
    )
}


def upgrade() -> None:
    where = target()
    with step_by_step(op.get_context(), where.schema, "upgrade", "0042", revision):
        steps = Steps(revision, "upgrade", where)
        steps.replace_checks(WIDER)
    steps.report()


def downgrade() -> None:
    where = target()
    refuse_data_loss(revision, {"notifications": "kind = 'family_update'"})
    with step_by_step(op.get_context(), where.schema, "downgrade", revision, "0042"):
        steps = Steps(revision, "downgrade", where)
        steps.replace_checks(EARLIER)
    steps.report()
