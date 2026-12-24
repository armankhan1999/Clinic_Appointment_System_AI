"""A data rights decision is sent to the person who asked (E02-S04-AC6; data LLD 3.5 notifications):
`notifications.kind` gains `rights_update`.

Expand revision, run as clinic_migrator with search_path set to the tenant schema (env.py).

1. ck_notifications_kind is replaced through a validated stand-in (Steps.replace_checks), so the table is
   never without the rule and no row is rewritten.

Downgrade puts 0048's list back, and refuses while a `rights_update` notice exists (rule M-12; -x
allow_data_loss=0052 overrides it, and the narrower check then fails on such a row rather than drop it).

Revision ID: 0052
Revises: 0051
Create Date: 2026-12-24
"""

from collections.abc import Sequence

from alembic import op

from clinic.db.unfinished import step_by_step
from newtables import refuse_data_loss, target
from steps import Steps

revision: str = "0052"
down_revision: str | None = "0051"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
PHASE = "expand"

WIDER = {
    "ck_notifications_kind": (
        "notifications",
        "CHECK (kind IN ('clinic_cancelled', 'doctor_leave', 'booking_confirmed', 'reminder', "
        "'queue_update', 'delay_alert', 'waitlist_offer', 'payment_link', 'receipt', 'document_ready', "
        "'journey_step', 'survey', 'otp', 'complaint_update', 'referral_update', 'estimate', "
        "'insurance_update', 'staff_alert', 'family_update', 'profile_claim', 'privacy_notice', "
        "'rights_update'))",
    )
}
# 0048's definition.
EARLIER = {
    "ck_notifications_kind": (
        "notifications",
        "CHECK (kind IN ('clinic_cancelled', 'doctor_leave', 'booking_confirmed', 'reminder', "
        "'queue_update', 'delay_alert', 'waitlist_offer', 'payment_link', 'receipt', 'document_ready', "
        "'journey_step', 'survey', 'otp', 'complaint_update', 'referral_update', 'estimate', "
        "'insurance_update', 'staff_alert', 'family_update', 'profile_claim', 'privacy_notice'))",
    )
}


def upgrade() -> None:
    where = target()
    with step_by_step(op.get_context(), where.schema, "upgrade", "0051", revision):
        steps = Steps(revision, "upgrade", where)
        steps.replace_checks(WIDER)
    steps.report()


def downgrade() -> None:
    where = target()
    refuse_data_loss(revision, {"notifications": "kind = 'rights_update'"})
    with step_by_step(op.get_context(), where.schema, "downgrade", revision, "0051"):
        steps = Steps(revision, "downgrade", where)
        steps.replace_checks(EARLIER)
    steps.report()
