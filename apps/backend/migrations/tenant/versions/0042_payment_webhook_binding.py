"""Payment webhooks bound to their account: the gateway process reads the account's own webhook secret, a
replayed body is found by its hash, and a revocation older than the account's latest connection is ignored
(E19-S03-AC1 to AC3; data LLD 3.12 payment_gateway_accounts, 3.17 webhook_inbox).

Expand revision, run as clinic_migrator with search_path set to the tenant schema (env.py).

1. payment_gateway_accounts.connected_at timestamptz NULL: when the hospital last connected the account.
   Nullable, no default, so adding it rewrites nothing; a row from before it falls back to created_at.
2. ix_webhook_inbox_payload, built CONCURRENTLY: (tenant_id, provider, payload_sha256). The event-id header
   is not signed, so the payments processor also refuses a body it already has under another id.
3. The gateway role may read the columns it needs to verify a payment webhook (the secret stays sealed with
   the tenant's key; template T1's policy already names the role) and nothing else of the table.

Downgrade revokes the grant, drops the index, and drops the column only when no account has a connection
time (rule M-12; -x allow_data_loss=0042 overrides it).

Revision ID: 0042
Revises: 0041
Create Date: 2026-12-23
"""

from collections.abc import Sequence

from alembic import op

from clinic.db.unfinished import step_by_step
from newtables import has_column, refuse_data_loss, target
from steps import Steps

revision: str = "0042"
down_revision: str | None = "0041"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
PHASE = "expand"

INDEX = "ix_webhook_inbox_payload"
KEY = "(tenant_id, provider, payload_sha256)"
COLUMNS = (
    "(id, tenant_id, provider, merchant_account_id, webhook_secret_ct, status, connected_at, created_at)"
)


def upgrade() -> None:
    where = target()
    gateway = where.roles.gateway_role
    with step_by_step(op.get_context(), where.schema, "upgrade", "0041", revision):
        steps = Steps(revision, "upgrade", where)
        steps.run(
            "added payment_gateway_accounts.connected_at",
            "ALTER TABLE payment_gateway_accounts ADD COLUMN IF NOT EXISTS connected_at timestamptz",
        )
        steps.build_index(INDEX, "webhook_inbox", KEY)
        steps.run(
            "granted the gateway role the webhook columns of payment_gateway_accounts",
            f"GRANT SELECT {COLUMNS} ON payment_gateway_accounts TO {gateway}",
        )
    steps.report()


def downgrade() -> None:
    where = target()
    gateway = where.roles.gateway_role
    # A run that stopped part way may have dropped the column already.
    if has_column(op.get_bind(), "payment_gateway_accounts", "connected_at"):
        refuse_data_loss(revision, {"payment_gateway_accounts": "connected_at IS NOT NULL"})
    with step_by_step(op.get_context(), where.schema, "downgrade", revision, "0041"):
        steps = Steps(revision, "downgrade", where)
        steps.run(
            "revoked the gateway role's webhook columns of payment_gateway_accounts",
            # Revoking on the table revokes its column privileges too; the role has none other here.
            f"REVOKE ALL ON payment_gateway_accounts FROM {gateway}",
        )
        steps.drop_index(INDEX)
        steps.run(
            "dropped payment_gateway_accounts.connected_at",
            "ALTER TABLE payment_gateway_accounts DROP COLUMN IF EXISTS connected_at",
        )
    steps.report()
