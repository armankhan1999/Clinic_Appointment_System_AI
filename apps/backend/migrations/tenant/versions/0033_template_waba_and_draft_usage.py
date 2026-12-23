"""Template submission and AI reply drafts (E03-S04-T02, E10-S09-T01; data LLD 3.6, 3.8).

Expand revision, run as clinic_migrator with search_path set to the tenant schema (env.py).

1. channel_accounts.business_account_id: the WhatsApp Business Account (Meta now says "messaging account")
   that a number belongs to, as Embedded Signup returns it. Templates are submitted to it and its template
   status webhooks name it. Nullable: Telegram and the other channels have none. Adding a nullable column
   without a default rewrites nothing; its shape check is added NOT VALID and then validated (rule M-5).
2. ck_ai_usage_purpose gains 'draft': a staff reply draft (E10-S09) is metered as its own purpose. The wider
   rule is validated beside the old one and then takes its name, so the ledger is never without it.

Downgrade: refuses, with counts only, while a usage row has purpose 'draft' (the ledger is append-only and the
bill rests on it) or an account holds a business account id (overridden with -x allow_data_loss=0033; the id
comes back when the number is connected again); then restores the old check and drops the column. Run it in a
quiet window, as the 0030 downgrade: the count and the steps are separate transactions.

Revision ID: 0033
Revises: 0032
Create Date: 2026-12-21
"""

from collections.abc import Sequence

from alembic import op

from clinic.db.unfinished import step_by_step
from newtables import refuse_data_loss, target
from steps import Steps

revision: str = "0033"
down_revision: str | None = "0032"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
PHASE = "expand"

PURPOSES = (
    "'chat', 'voice', 'summary', 'embedding', 'translation', 'classification', 'document_read', 'dictation'"
)
WITH_DRAFT = {"ck_ai_usage_purpose": ("ai_usage", f"CHECK (purpose IN ({PURPOSES}, 'draft'))")}
WITHOUT_DRAFT = {"ck_ai_usage_purpose": ("ai_usage", f"CHECK (purpose IN ({PURPOSES}))")}
BUSINESS_ACCOUNT = {
    "ck_channel_accounts_business_account": (
        "channel_accounts",
        "CHECK (business_account_id IS NULL OR "
        "(business_account_id ~ '^[0-9]{5,30}$' AND channel = 'whatsapp'))",
    )
}


def upgrade() -> None:
    where = target()
    with step_by_step(op.get_context(), where.schema, "upgrade", "0032", revision):
        steps = Steps(revision, "upgrade", where)
        steps.run(
            "added channel_accounts.business_account_id",
            "ALTER TABLE channel_accounts ADD COLUMN IF NOT EXISTS business_account_id text",
        )
        steps.add_checks(BUSINESS_ACCOUNT)
        steps.replace_checks(WITH_DRAFT)
    steps.report()


def downgrade() -> None:
    where = target()
    refuse_data_loss(
        revision,
        {"ai_usage": "purpose = 'draft'", "channel_accounts": "business_account_id IS NOT NULL"},
    )
    with step_by_step(op.get_context(), where.schema, "downgrade", revision, "0032"):
        steps = Steps(revision, "downgrade", where)
        steps.replace_checks(WITHOUT_DRAFT)
        steps.drop_constraint("channel_accounts", "ck_channel_accounts_business_account")
        steps.run(
            "dropped channel_accounts.business_account_id",
            "ALTER TABLE channel_accounts DROP COLUMN IF EXISTS business_account_id",
        )
    steps.report()
