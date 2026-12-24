"""The gateway role reads only the account columns its webhook check uses (least privilege; data LLD 2.3,
3.12 payment_gateway_accounts; E19-S03-AC1).

Expand revision, run as clinic_migrator with search_path set to the tenant schema (env.py).

1. Revision 0042 granted the gateway role SELECT on eight columns of payment_gateway_accounts. Its webhook
   check (`payments/api/webhooks.py`) reads the account by id and provider and takes merchant_account_id,
   webhook_secret_ct, connected_at and created_at; it never reads tenant_id (the T1 policy reads it, which
   needs no column grant) or status. Those two grants are revoked.

Downgrade grants the two columns again, as 0042 left them. Neither direction touches data.

Revision ID: 0050
Revises: 0049
Create Date: 2026-12-24
"""

from collections.abc import Sequence

from alembic import op

from clinic.db.unfinished import step_by_step
from newtables import target
from steps import Steps

revision: str = "0050"
down_revision: str | None = "0049"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
PHASE = "expand"

UNUSED = "(tenant_id, status)"


def upgrade() -> None:
    where = target()
    gateway = where.roles.gateway_role
    with step_by_step(op.get_context(), where.schema, "upgrade", "0049", revision):
        steps = Steps(revision, "upgrade", where)
        steps.run(
            "revoked the gateway role's unused columns of payment_gateway_accounts",
            # The role holds only SELECT on these columns, so ALL takes exactly that away.
            f"REVOKE ALL {UNUSED} ON payment_gateway_accounts FROM {gateway}",
        )
    steps.report()


def downgrade() -> None:
    where = target()
    gateway = where.roles.gateway_role
    with step_by_step(op.get_context(), where.schema, "downgrade", revision, "0049"):
        steps = Steps(revision, "downgrade", where)
        steps.run(
            "granted the gateway role tenant_id and status of payment_gateway_accounts again",
            f"GRANT SELECT {UNUSED} ON payment_gateway_accounts TO {gateway}",
        )
    steps.report()
