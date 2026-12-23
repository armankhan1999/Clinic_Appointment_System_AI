"""One open or paid payment intent per appointment, and a link cancel that is retried until the gateway
confirms it (E19-S02-AC2, AC4; data LLD 3.12 payment_intents).

Expand revision, run as clinic_migrator with search_path set to the tenant schema (env.py).

The intent service locks the appointment row and refuses a second intent while one is open or paid; this key
holds the same rule against any other writer, so an appointment can never be charged twice through us. An
intent that ended here while the gateway did not confirm its link's cancellation keeps a live link there;
until the retry job hears back, that appointment takes no new intent either.

1. payment_intents.link_cancel_pending_since timestamptz NULL: when an unconfirmed cancel began. Nullable,
   no default, so adding it rewrites nothing.
2. ix_payment_intents_cancel_pending, built CONCURRENTLY, for the retry job: the few rows that have one.
3. ux_payment_intents_appointment_live, built CONCURRENTLY: (tenant_id, appointment_id) WHERE the status is
   created, link_sent, paid or partially_refunded. An intent that expired, was cancelled, failed or was
   refunded in full leaves room for a new one.

Upgrade stops, and changes nothing, while an appointment already has two such intents (the counts are named;
finance settles them first). Downgrade drops the key and the index, and drops the column only when no intent
holds a pending cancel (rule M-12; -x allow_data_loss=0041 overrides it).

Revision ID: 0041
Revises: 0040
Create Date: 2026-12-23
"""

from collections.abc import Sequence

from alembic import op

from clinic.db.unfinished import step_by_step
from newtables import count_rows, has_column, refuse_data_loss, target
from steps import Steps

revision: str = "0041"
down_revision: str | None = "0040"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
PHASE = "expand"

LIVE = "('created', 'link_sent', 'paid', 'partially_refunded')"
INDEX = "ux_payment_intents_appointment_live"
PENDING = "ix_payment_intents_cancel_pending"
PENDING_KEY = "(link_cancel_pending_since) WHERE link_cancel_pending_since IS NOT NULL"
KEY = "(tenant_id, appointment_id) WHERE appointment_id IS NOT NULL AND status IN " + LIVE
# Rows that share their appointment with another open or paid intent.
TWICE = (
    "appointment_id IS NOT NULL AND status IN ('created', 'link_sent', 'paid', 'partially_refunded') "
    "AND EXISTS (SELECT 1 FROM payment_intents other WHERE other.tenant_id = payment_intents.tenant_id "
    "AND other.appointment_id = payment_intents.appointment_id AND other.id <> payment_intents.id "
    "AND other.status IN ('created', 'link_sent', 'paid', 'partially_refunded'))"
)


def upgrade() -> None:
    where = target()
    twice = count_rows(op.get_bind(), {"payment_intents": TWICE})
    if twice:
        raise RuntimeError(
            f"0041 upgrade stopped: {twice['payment_intents']} payment intent(s) share an appointment with "
            "another open or paid intent. Settle them first; nothing was changed."
        )
    with step_by_step(op.get_context(), where.schema, "upgrade", "0040", revision):
        steps = Steps(revision, "upgrade", where)
        steps.run(
            "added payment_intents.link_cancel_pending_since",
            "ALTER TABLE payment_intents ADD COLUMN IF NOT EXISTS link_cancel_pending_since timestamptz",
        )
        steps.build_index(PENDING, "payment_intents", PENDING_KEY)
        steps.build_index(INDEX, "payment_intents", KEY, unique=True)
    steps.report()


def downgrade() -> None:
    where = target()
    # A run that stopped part way may have dropped the column already.
    if has_column(op.get_bind(), "payment_intents", "link_cancel_pending_since"):
        refuse_data_loss(revision, {"payment_intents": "link_cancel_pending_since IS NOT NULL"})
    with step_by_step(op.get_context(), where.schema, "downgrade", revision, "0040"):
        steps = Steps(revision, "downgrade", where)
        steps.drop_index(INDEX)
        steps.drop_index(PENDING)
        steps.run(
            "dropped payment_intents.link_cancel_pending_since",
            "ALTER TABLE payment_intents DROP COLUMN IF EXISTS link_cancel_pending_since",
        )
    steps.report()
