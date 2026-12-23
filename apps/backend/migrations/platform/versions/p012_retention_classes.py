"""The retention classes of data LLD 5.1 as data (E02-S01-T01, T02; data LLD 3.2 platform.retention_classes).

Platform history, shared cluster only.

- retention_classes (template T3: forced, runtime_read for the app, gateway and maintenance roles, ops_all
  for the ops role and the migrator) holds the twelve classes of section 5.1 with each class's floor
  (min_days), default period and basis. The privacy settings API refuses a period below its class's floor
  (422 RETENTION_BELOW_MINIMUM, E02-S01-AC2) and the retention job (E02-S05) reads the same rows. A NULL
  default means the hospital sets the period (clinical and financial records, with its counsel).
- Floors of 365 days for audit and security logs follow DPDP Rules 6(1)(e) and 8(3) and NFR-PRIV-2; the
  others are the product floors of section 5.1, several of them marked Not verified there.

Downgrade drops the table, which only holds this reference data.

Revision ID: p012
Revises: p010
Create Date: 2026-12-23
"""

import re
from collections.abc import Sequence

from alembic import op
from sqlalchemy import text

from clinic.config import SchemaSet

revision: str = "p012"
down_revision: str | None = "p010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
PHASE = "expand"

_IDENTIFIER = re.compile(r"[a-z_][a-z0-9_]{0,62}")

DDL = (
    """
CREATE TABLE retention_classes (
    code text NOT NULL,
    description text NOT NULL,
    min_days integer NOT NULL,
    default_days integer,
    max_days integer,
    basis text NOT NULL,
    archive_to_object_lock boolean NOT NULL DEFAULT false,
    CONSTRAINT pk_retention_classes PRIMARY KEY (code),
    CONSTRAINT ck_retention_classes_code CHECK (code ~ '^RC-[A-Z]{2,10}$'),
    CONSTRAINT ck_retention_classes_min_days CHECK (min_days >= 0),
    CONSTRAINT ck_retention_classes_range CHECK (
        default_days IS NULL OR (default_days >= min_days AND (max_days IS NULL OR default_days <= max_days))
    ),
    CONSTRAINT ck_retention_classes_text CHECK (
        char_length(description) BETWEEN 1 AND 200 AND char_length(basis) BETWEEN 1 AND 300
    )
)""",
)

# (code, description, min_days, default_days, basis, archive_to_object_lock), from data LLD 5.1.
CLASSES: tuple[tuple[str, str, int, int | None, str, bool], ...] = (
    ("RC-AUDIT", "Audit log, platform audit log and access grants", 365, None,
     "DPDP Rules 6(1)(e) and 8(3): logs at least one year; CERT-In 180 days in India; NFR-PRIV-2", True),
    ("RC-SEC", "Job runs, redaction counts, support tickets and security logs", 365, 400,
     "As RC-AUDIT; 400 because CloudWatch offers 365 or 400 (HLD 8.5)", False),
    ("RC-ID", "Patients, account holders, family links, identifiers and staff users", 365, 365,
     "DPDP Act s.8(7); whether Rule 6(1)(e) applies to the record itself is Not verified (counsel)", False),
    ("RC-BOOK", "Appointments, holds, queues, delays and waitlists", 365, 1095,
     "Proposed; NABH KPI history is kept in the roll-ups", False),
    ("RC-COMM", "Conversations, messages, calls, recordings and notifications", 30, 365,
     "HLD 8.5; recordings 30 (E12-S03-AC3); the content floor is Not verified (counsel)", False),
    ("RC-CLIN", "Clinical documents, prescriptions, reports and teleconsults", 365, None,
     "Not verified which Indian law sets a minimum for medical records; the hospital decides", False),
    ("RC-FIN", "Payments, refunds, estimates, tariffs and invoices", 365, None,
     "Not verified: CGST Act s.36 (72 months) against the official text", False),
    ("RC-METER", "Usage events", 365, None, "As RC-FIN", False),
    ("RC-AI", "Agent checkpoints, runs, drafts, usage and evaluation cases", 1, 90,
     "HLD 8.5 (RET-AI 30 days, RET-TRACE 90 days); P6-S04-AC4", False),
    ("RC-INT", "Webhook payloads, dead letters, sync runs and import files", 8, 90,
     "HLD 8.5 (RET-HOOK); dedupe keys outlive Meta's 7-day retries (P4-S04-AC3)", False),
    ("RC-TMP", "Sessions, one-time codes, invitations and other short-lived rows", 0, None,
     "HLD 8.5 (RET-EPHEMERAL): until expiry, then the table's sweep", False),
    ("RC-CFG", "Configuration and reference data", 0, None, "Contract: life of the tenant", False),
)  # fmt: skip


def _target() -> SchemaSet:
    config = op.get_context().config
    if config is None:
        raise RuntimeError("run migrations through the Alembic command line (env.py sets the target)")
    roles: SchemaSet = config.attributes["schema_set"]
    names = (roles.app_role, roles.gateway_role, roles.platform_ops_role, roles.maintenance_role)
    for name in names:
        if not _IDENTIFIER.fullmatch(name):
            raise ValueError(f"unsafe identifier {name!r}")
    return roles


def upgrade() -> None:
    roles = _target()
    ops = roles.platform_ops_role
    readers = f"{roles.app_role}, {roles.gateway_role}, {roles.maintenance_role}"
    op.execute("SET LOCAL lock_timeout = '3s'")
    for statement in DDL:
        op.execute(statement)
    op.execute("ALTER TABLE retention_classes ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE retention_classes FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY ops_all ON retention_classes FOR ALL TO {ops}, clinic_migrator "
        "USING (true) WITH CHECK (true)"
    )
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON retention_classes TO {ops}")
    op.execute(f"CREATE POLICY runtime_read ON retention_classes FOR SELECT TO {readers} USING (true)")
    op.execute(f"GRANT SELECT ON retention_classes TO {readers}")
    op.get_bind().execute(
        text(
            "INSERT INTO retention_classes "
            "(code, description, min_days, default_days, basis, archive_to_object_lock) "
            "VALUES (:code, :description, :min_days, :default_days, :basis, :archive)"
        ),
        [
            {
                "code": code, "description": about, "min_days": floor, "default_days": default,
                "basis": basis, "archive": archive,
            }
            for code, about, floor, default, basis, archive in CLASSES
        ],
    )  # fmt: skip


def downgrade() -> None:
    _target()
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute("DROP TABLE retention_classes")
