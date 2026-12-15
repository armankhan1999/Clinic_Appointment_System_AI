"""Two-person approval of channel routes and the unrouted-webhook record (P2-S03-T01; data LLD 2.5, 3.2, 4.1;
P2-S03-AC2, AC6).

Platform history, shared cluster only. channel_routes exists (p001), so this revision follows the rules for
existing tables:

1. Transaction one, lock_timeout = '3s' (rule M-3): add changed_by_kind (constant default, stored in the
   catalog with no rewrite, rule M-7), requested_by_operator_id, approved_by_operator_id and effective_at
   (nullable); add the CHECKs and the foreign keys to operators NOT VALID (rule M-5); create
   unrouted_webhooks, born final (rule M-11).
2. Autocommit: VALIDATE CONSTRAINT for each, which takes only SHARE UPDATE EXCLUSIVE, so routing reads and
   writes go on (rule M-5).

If the connection drops after step 1 commits, the revision is not yet stamped; running it again sees
unrouted_webhooks and goes straight to step 2, which is safe to repeat.

An operator's route change is a row in status pending_approval with requested_by_operator_id; it becomes
active only with approved_by_operator_id, a different operator, and effective_at, the time it took effect
(P2-S03-AC6). resolve_channel_route (p001) returns active rows only, so a pending change routes nothing.

unrouted_webhooks keeps nothing about the sender: no payload, no sender number and no message ID
(P2-S03-AC2, data LLD 3.2); event_type and the provider name are checked to be short identifiers, so no
message text fits. The gateway may only insert; operations read and delete (7-day retention).

Downgrade (rule M-12) refuses while unrouted rows or operator approval data exist, unless run with
-x allow_data_loss=p004.

Revision ID: p004
Revises: p003
Create Date: 2026-12-15
"""

import re
from collections.abc import Sequence

from alembic import context, op
from sqlalchemy import text

from clinic.config import SchemaSet

revision: str = "p004"
down_revision: str | None = "p003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
PHASE = "expand"

_IDENTIFIER = re.compile(r"[a-z_][a-z0-9_]{0,62}")

ROUTE_COLUMNS = (
    "ADD COLUMN changed_by_kind text NOT NULL DEFAULT 'system'",
    "ADD COLUMN requested_by_operator_id uuid",
    "ADD COLUMN approved_by_operator_id uuid",
    "ADD COLUMN effective_at timestamptz",
)
# name -> definition; each is added NOT VALID, then validated (rule M-5).
ROUTE_CONSTRAINTS = {
    "ck_channel_routes_changed_by_kind": "CHECK (changed_by_kind IN ('system', 'operator'))",
    "ck_channel_routes_requested_by": (
        "CHECK (changed_by_kind <> 'operator' OR requested_by_operator_id IS NOT NULL)"
    ),
    # Data LLD 3.2, word for word.
    "ck_channel_routes_two_person": (
        "CHECK (changed_by_kind <> 'operator' OR status <> 'active' OR (approved_by_operator_id IS NOT NULL "
        "AND approved_by_operator_id IS DISTINCT FROM requested_by_operator_id))"
    ),
    "ck_channel_routes_effective_at": (
        "CHECK (changed_by_kind <> 'operator' OR status <> 'active' OR effective_at IS NOT NULL)"
    ),
    "fk_channel_routes_requested_by_operator_id": (
        "FOREIGN KEY (requested_by_operator_id) REFERENCES operators (id) ON DELETE RESTRICT"
    ),
    "fk_channel_routes_approved_by_operator_id": (
        "FOREIGN KEY (approved_by_operator_id) REFERENCES operators (id) ON DELETE RESTRICT"
    ),
}

UNROUTED_DDL = (
    """
CREATE TABLE unrouted_webhooks (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    provider text NOT NULL,
    external_key text,
    event_type text,
    signature_valid boolean NOT NULL,
    received_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT pk_unrouted_webhooks PRIMARY KEY (id),
    CONSTRAINT ck_unrouted_webhooks_provider CHECK (provider ~ '^[a-z][a-z0-9_]{1,39}$'),
    -- Our own account's identity, as in channel_routes.external_key; never the sender's.
    CONSTRAINT ck_unrouted_webhooks_external_key CHECK (char_length(external_key) BETWEEN 1 AND 200),
    -- The provider's event type only, for example messages or payment.captured: no spaces, so no text.
    CONSTRAINT ck_unrouted_webhooks_event_type CHECK (event_type ~ '^[A-Za-z0-9_.:-]{1,100}$')
)""",
    "CREATE INDEX ix_unrouted_webhooks_received_at ON unrouted_webhooks (received_at)",
)


def _target() -> tuple[str, SchemaSet]:
    config = op.get_context().config
    if config is None:
        raise RuntimeError("run migrations through the Alembic command line (env.py sets the target)")
    schema: str = config.attributes["schema"]
    schema_set: SchemaSet = config.attributes["schema_set"]
    for name in (schema, schema_set.gateway_role, schema_set.platform_ops_role):
        if not _IDENTIFIER.fullmatch(name):
            raise ValueError(f"unsafe identifier {name!r}")
    return schema, schema_set


def upgrade() -> None:
    _, roles = _target()
    expanded = op.get_bind().execute(text("SELECT to_regclass('unrouted_webhooks') IS NOT NULL")).scalar_one()
    if not expanded:
        op.execute("SET LOCAL lock_timeout = '3s'")
        op.execute(f"ALTER TABLE channel_routes {', '.join(ROUTE_COLUMNS)}")
        for name, definition in ROUTE_CONSTRAINTS.items():
            op.execute(f"ALTER TABLE channel_routes ADD CONSTRAINT {name} {definition} NOT VALID")
        for statement in UNROUTED_DDL:
            op.execute(statement)
        op.execute("ALTER TABLE unrouted_webhooks ENABLE ROW LEVEL SECURITY")
        op.execute("ALTER TABLE unrouted_webhooks FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY ops_all ON unrouted_webhooks FOR ALL TO {roles.platform_ops_role}, "
            "clinic_migrator USING (true) WITH CHECK (true)"
        )
        op.execute(
            f"CREATE POLICY gateway_insert ON unrouted_webhooks FOR INSERT TO {roles.gateway_role} "
            "WITH CHECK (true)"
        )
        op.execute(f"GRANT INSERT ON unrouted_webhooks TO {roles.gateway_role}")
        op.execute(f"GRANT SELECT, DELETE ON unrouted_webhooks TO {roles.platform_ops_role}")
    # Validation takes SHARE UPDATE EXCLUSIVE only and runs outside the transaction above (rule M-5).
    with op.get_context().autocommit_block():
        op.execute("SET lock_timeout = '10min'")
        for name in ROUTE_CONSTRAINTS:
            op.execute(f"ALTER TABLE channel_routes VALIDATE CONSTRAINT {name}")
        op.execute("RESET lock_timeout")


def _refuse_data_loss() -> None:
    """Rule M-12: approval data and unrouted records are dropped only with an approved change record."""
    if context.get_x_argument(as_dictionary=True).get("allow_data_loss") == revision:
        return
    counts = (
        op.get_bind()
        .execute(
            text(
                "SELECT"
                " (SELECT count(*) FROM unrouted_webhooks) AS unrouted_webhooks,"
                " (SELECT count(*) FROM channel_routes WHERE changed_by_kind <> 'system'"
                "   OR requested_by_operator_id IS NOT NULL OR approved_by_operator_id IS NOT NULL"
                "   OR effective_at IS NOT NULL) AS routes_with_approval_data"
            )
        )
        .one()
    )
    found = {name: value for name, value in counts._mapping.items() if value}
    if found:
        raise RuntimeError(
            f"p004 downgrade refused: rows this revision did not create exist {found} (data LLD 4.1 rule "
            "M-12); with an approved change record run again with -x allow_data_loss=p004."
        )


def downgrade() -> None:
    _target()
    _refuse_data_loss()
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute("DROP TABLE unrouted_webhooks")
    drops = [f"DROP CONSTRAINT {name}" for name in ROUTE_CONSTRAINTS]
    drops += [f"DROP COLUMN {column.split()[2]}" for column in ROUTE_COLUMNS]
    op.execute(f"ALTER TABLE channel_routes {', '.join(drops)}")
