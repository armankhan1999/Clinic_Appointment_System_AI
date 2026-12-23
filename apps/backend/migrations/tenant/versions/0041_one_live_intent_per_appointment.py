"""One open or paid payment intent per appointment (E19-S02-AC2; data LLD 3.12 payment_intents).

Expand revision, run as clinic_migrator with search_path set to the tenant schema (env.py). No table changes.

The intent service locks the appointment row and refuses a second intent while one is open or paid; this key
holds the same rule against any other writer, so an appointment can never be charged twice through us.

1. ux_payment_intents_appointment_live, built CONCURRENTLY: (tenant_id, appointment_id) WHERE the status is
   created, link_sent, paid or partially_refunded. An intent that expired, was cancelled, failed or was
   refunded in full leaves room for a new one.

Upgrade stops, and changes nothing, while an appointment already has two such intents (the counts are named;
finance settles them first). Downgrade drops the key. No data is lost either way.

Revision ID: 0041
Revises: 0040
Create Date: 2026-12-23
"""

from collections.abc import Sequence

from alembic import op

from clinic.db.unfinished import step_by_step
from newtables import count_rows, target
from steps import Steps

revision: str = "0041"
down_revision: str | None = "0040"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
PHASE = "expand"

LIVE = "('created', 'link_sent', 'paid', 'partially_refunded')"
INDEX = "ux_payment_intents_appointment_live"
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
        steps.build_index(INDEX, "payment_intents", KEY, unique=True)
    steps.report()


def downgrade() -> None:
    where = target()
    with step_by_step(op.get_context(), where.schema, "downgrade", revision, "0040"):
        steps = Steps(revision, "downgrade", where)
        steps.drop_index(INDEX)
    steps.report()
