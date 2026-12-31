"""The drug master behind the prescription pad's search (E15-S01-T02; data LLD 3.2 platform.drug_master).

Platform history, shared cluster only; search_path is the platform schema (env.py).

- drug_master (profile P, template T3: forced, runtime_read for the app, gateway and maintenance roles,
  ops_all for the ops role and the migrator) holds the platform drug reference: generic name first, strength,
  form, brand names, the source's schedule (Schedule X and NDPS are refused on a video consult, E15-S01-AC5)
  and the Telemedicine Practice Guidelines list. No patient data. Rows come from an operations loader, never
  a tenant; a reload is a new source_version and the old version's rows become withdrawn.
- ix_drug_master_generic_trgm searches as the doctor types. It needs pg_trgm, which
  infrastructure/db/bootstrap_phase2.sql installs in the schema `extensions` (like pgvector), so the operator
  class is named with that schema. The table is new and empty, so a plain CREATE INDEX takes no lock anyone
  waits on.

Downgrade (rule M-12) refuses while a row exists, because a licensed master is reloaded only from its source,
unless run with -x allow_data_loss=p014.

Revision ID: p014
Revises: p013
Create Date: 2027-01-01
"""

import re
from collections.abc import Sequence

from alembic import context, op
from sqlalchemy import text

from clinic.config import SchemaSet

revision: str = "p014"
down_revision: str | None = "p013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
PHASE = "expand"

_IDENTIFIER = re.compile(r"[a-z_][a-z0-9_]{0,62}")

DDL = (
    """
CREATE TABLE drug_master (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    code text NOT NULL,
    source text NOT NULL,
    source_version text NOT NULL,
    generic_name text NOT NULL,
    strength text,
    dosage_form text,
    brand_names text[] NOT NULL DEFAULT '{}',
    schedule text NOT NULL DEFAULT 'none',
    telemedicine_list text,
    status text NOT NULL DEFAULT 'active',
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_drug_master PRIMARY KEY (id),
    CONSTRAINT uq_drug_master_source_code UNIQUE (source, source_version, code),
    CONSTRAINT ck_drug_master_schedule CHECK (schedule IN ('none', 'h', 'h1', 'x', 'ndps')),
    CONSTRAINT ck_drug_master_telemedicine CHECK (
        telemedicine_list IS NULL OR telemedicine_list IN ('o', 'a', 'b', 'prohibited')
    ),
    CONSTRAINT ck_drug_master_status CHECK (status IN ('active', 'withdrawn')),
    CONSTRAINT ck_drug_master_text CHECK (
        char_length(code) BETWEEN 1 AND 64
        AND char_length(source) BETWEEN 1 AND 100
        AND char_length(source_version) BETWEEN 1 AND 50
        AND char_length(generic_name) BETWEEN 1 AND 300
        AND (strength IS NULL OR char_length(strength) BETWEEN 1 AND 100)
        AND (dosage_form IS NULL OR char_length(dosage_form) BETWEEN 1 AND 100)
    ),
    CONSTRAINT ck_drug_master_brand_names CHECK (cardinality(brand_names) <= 50),
    CONSTRAINT ck_drug_master_version CHECK (version >= 1)
)""",
    "CREATE INDEX ix_drug_master_generic_trgm ON drug_master "
    "USING gin (lower(generic_name) extensions.gin_trgm_ops) WHERE status = 'active'",
)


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
    op.execute("ALTER TABLE drug_master ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE drug_master FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY ops_all ON drug_master FOR ALL TO {ops}, clinic_migrator "
        "USING (true) WITH CHECK (true)"
    )
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON drug_master TO {ops}")
    op.execute(f"CREATE POLICY runtime_read ON drug_master FOR SELECT TO {readers} USING (true)")
    op.execute(f"GRANT SELECT ON drug_master TO {readers}")


def _refuse_data_loss() -> None:
    if context.get_x_argument(as_dictionary=True).get("allow_data_loss") == revision:
        return
    rows = op.get_bind().execute(text("SELECT count(*) FROM drug_master")).scalar_one()
    if rows:
        raise RuntimeError(
            f"p014 downgrade refused: drug_master holds {rows} loaded rows (data LLD 4.1 rule M-12); with an "
            "approved change record run again with -x allow_data_loss=p014."
        )


def downgrade() -> None:
    _target()
    _refuse_data_loss()
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute("DROP TABLE drug_master")
