"""The three plans and their features, tenant 1 on the Clinic plan, and the specialty list (P2-S07-T03,
E01-S03-T01; data LLD 3.2; backend LLD 11.3; decision D-82).

Platform history, shared cluster only.

- plans: clinic, hospital and hospital_chain, all active. plan_features follow backend LLD 11.3. F2, F3,
  F5, F6, F7 and F9 are in every plan and are never gated, so no row names them. F15.dictation (operations
  only, through an approved override) and F22.embedded_bi (a paid add-on) are in no plan.
  limit.branches is 1 for Clinic and Hospital; for a chain it is the contracted number, written into the
  tenant's own entitlement at onboarding, so the chain's plan row carries no value. limit.connectors is 1
  with F4 (Hospital); a chain's number is contracted the same way.
- tenant 1, where this cluster has it, gets the Clinic plan's rows as its entitlements (source 'plan'), so
  the Phase 1 clinic keeps every Phase 1 endpoint and its one branch.
- specialties (template T3: forced, runtime_read for the app, gateway and maintenance roles, ops_all for the
  ops role and the owner) holds the 13 starter departments of D-82 (Proposed). Codes match the pattern of
  departments.specialty_code (tenant revision 0011), which the service checks against this list.

Downgrade (rule M-12) refuses while another tenant has entitlements from these plans, unless run with
-x allow_data_loss=p009. Tenant 1's rows end rather than go: entitlement rows are never deleted
(guard_tenant_entitlement, p003).

Revision ID: p009
Revises: p008
Create Date: 2026-12-20
"""

import importlib.util
import re
import uuid
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from alembic import context, op
from sqlalchemy import text

from clinic.config import SchemaSet

revision: str = "p009"
down_revision: str | None = "p008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
PHASE = "expand"

TENANT_1_ID = "00000000-0000-7000-8000-000000000001"
_IDENTIFIER = re.compile(r"[a-z_][a-z0-9_]{0,62}")

HOSPITAL_SWITCHES = (
    "F1.departments", "F4", "F8", "F10.regional", "F11", "F12", "F13", "F14.risk", "F14.risk_model", "F15",
    "F16", "F17", "F18.scorecards", "F19", "F20", "F21",
)  # fmt: skip
CHAIN_SWITCHES = (*HOSPITAL_SWITCHES, "F1.chain", "F4.hub", "F22")
# (code, name, sort order, switches, limits); a limit of None is set per contract on the tenant's row.
PLANS: tuple[tuple[str, str, int, tuple[str, ...], dict[str, int | None]], ...] = (
    ("clinic", "Clinic", 1, (), {"limit.branches": 1}),
    ("hospital", "Hospital", 2, HOSPITAL_SWITCHES, {"limit.branches": 1, "limit.connectors": 1}),
    (
        "hospital_chain",
        "Hospital chain",
        3,
        CHAIN_SWITCHES,
        {"limit.branches": None, "limit.connectors": None},
    ),
)
TENANT_1_PLAN = "clinic"

# D-82 (Proposed): the starter department catalogue a new Hospital-plan tenant is offered (E01-S03-AC1).
SPECIALTIES = (
    ("general_medicine", "General Medicine"),
    ("paediatrics", "Paediatrics"),
    ("orthopaedics", "Orthopaedics"),
    ("cardiology", "Cardiology"),
    ("obstetrics_gynaecology", "Obstetrics and Gynaecology"),
    ("dermatology", "Dermatology"),
    ("ent", "ENT"),
    ("ophthalmology", "Ophthalmology"),
    ("general_surgery", "General Surgery"),
    ("neurology", "Neurology"),
    ("psychiatry", "Psychiatry"),
    ("dentistry", "Dentistry"),
    ("emergency_medicine", "Emergency Medicine"),
)

SPECIALTIES_DDL = (
    """
CREATE TABLE specialties (
    code text NOT NULL,
    name text NOT NULL,
    parent_code text,
    CONSTRAINT pk_specialties PRIMARY KEY (code),
    CONSTRAINT fk_specialties_parent_code FOREIGN KEY (parent_code)
        REFERENCES specialties (code) ON DELETE RESTRICT,
    CONSTRAINT ck_specialties_code CHECK (code ~ '^[a-z0-9_]{1,40}$'),
    CONSTRAINT ck_specialties_name CHECK (char_length(name) BETWEEN 1 AND 120)
)""",
    "CREATE INDEX ix_specialties_parent_code ON specialties (parent_code) WHERE parent_code IS NOT NULL",
)


def _target() -> tuple[str, SchemaSet]:
    config = op.get_context().config
    if config is None:
        raise RuntimeError("run migrations through the Alembic command line (env.py sets the target)")
    schema: str = config.attributes["schema"]
    schema_set: SchemaSet = config.attributes["schema_set"]
    names = (
        schema, schema_set.app_role, schema_set.gateway_role, schema_set.platform_ops_role,
        schema_set.maintenance_role,
    )  # fmt: skip
    for name in names:
        if not _IDENTIFIER.fullmatch(name):
            raise ValueError(f"unsafe identifier {name!r}")
    return schema, schema_set


def _p003_features() -> Sequence[tuple[Any, ...]]:
    """The catalogue rows p003 seeds: (code, kind, unit, name, description)."""
    spec = importlib.util.spec_from_file_location(
        "p003_entitlements", Path(__file__).with_name("p003_entitlements.py")
    )
    if spec is None or spec.loader is None:
        raise RuntimeError("p009: revision p003 is not next to p009")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    features: Sequence[tuple[Any, ...]] = module.SEED_FEATURES
    return features


def _restore_catalogue(bind: Any) -> None:
    """Puts back any of p003's feature rows that are missing, so every plan feature below has its row. On a
    database where p003 ran this inserts nothing; a test schema whose tables were emptied gets them back."""
    bind.execute(
        text(
            "INSERT INTO features (id, code, name, kind, unit, description) "
            "VALUES (:id, :code, :name, :kind, :unit, :description) ON CONFLICT (code) DO NOTHING"
        ),
        [
            {"id": uuid.uuid7(), "code": code, "name": name, "kind": kind, "unit": unit, "description": about}
            for code, kind, unit, name, about in _p003_features()
        ],
    )


def upgrade() -> None:
    _, roles = _target()
    ops = roles.platform_ops_role
    bind = op.get_bind()
    op.execute("SET LOCAL lock_timeout = '3s'")
    for statement in SPECIALTIES_DDL:
        op.execute(statement)
    op.execute("ALTER TABLE specialties ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE specialties FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY ops_all ON specialties FOR ALL TO {ops}, clinic_migrator "
        "USING (true) WITH CHECK (true)"
    )
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON specialties TO {ops}")
    readers = f"{roles.app_role}, {roles.gateway_role}, {roles.maintenance_role}"
    op.execute(f"CREATE POLICY runtime_read ON specialties FOR SELECT TO {readers} USING (true)")
    op.execute(f"GRANT SELECT ON specialties TO {readers}")
    bind.execute(
        text("INSERT INTO specialties (code, name) VALUES (:code, :name)"),
        [{"code": code, "name": name} for code, name in SPECIALTIES],
    )

    _restore_catalogue(bind)
    for code, name, order, switches, limits in PLANS:
        plan_id = uuid.uuid7()
        bind.execute(
            text(
                "INSERT INTO plans (id, code, name, status, sort_order) "
                "VALUES (:id, :code, :name, 'active', :order)"
            ),
            {"id": plan_id, "code": code, "name": name, "order": order},
        )
        rows: list[dict[str, object]] = [
            {"plan": plan_id, "code": switch, "limit": None} for switch in switches
        ]
        rows += [{"plan": plan_id, "code": limit, "limit": value} for limit, value in limits.items()]
        for row in rows:
            added = bind.execute(
                text(
                    "INSERT INTO plan_features (plan_id, feature_id, enabled, limit_value) "
                    "SELECT :plan, id, true, :limit FROM features WHERE code = :code"
                ),
                row,
            )
            if added.rowcount != 1:
                raise RuntimeError(f"p009: feature {row['code']} is not in p003's catalogue")

    bind.execute(
        text(
            "INSERT INTO tenant_entitlements (tenant_id, feature_id, source, enabled, limit_value) "
            "SELECT t.id, pf.feature_id, 'plan', pf.enabled, pf.limit_value "
            "FROM plan_features pf JOIN plans p ON p.id = pf.plan_id CROSS JOIN tenants t "
            "WHERE p.code = :plan AND t.id = :tenant"
        ),
        {"plan": TENANT_1_PLAN, "tenant": TENANT_1_ID},
    )


def _refuse_data_loss() -> None:
    """Rule M-12: entitlements other tenants hold from these plans are customer contracts."""
    if context.get_x_argument(as_dictionary=True).get("allow_data_loss") == revision:
        return
    others = (
        op.get_bind()
        .execute(
            text(
                "SELECT count(*) FROM tenant_entitlements "
                "WHERE source = 'plan' AND effective_to IS NULL AND tenant_id <> :tenant"
            ),
            {"tenant": TENANT_1_ID},
        )
        .scalar_one()
    )
    if others:
        raise RuntimeError(
            f"p009 downgrade refused: {others} plan entitlements of other tenants exist. Plans and "
            "entitlements are customer contracts (data LLD 4.1 rule M-12); with an approved change record "
            "run again with -x allow_data_loss=p009."
        )


def downgrade() -> None:
    _target()
    _refuse_data_loss()
    bind = op.get_bind()
    op.execute("SET LOCAL lock_timeout = '3s'")
    bind.execute(
        text(
            "UPDATE tenant_entitlements SET effective_to = clock_timestamp() "
            "WHERE tenant_id = :tenant AND source = 'plan' AND effective_to IS NULL"
        ),
        {"tenant": TENANT_1_ID},
    )
    bind.execute(
        text("DELETE FROM plans WHERE code = ANY(CAST(:codes AS text[]))"),
        {"codes": [code for code, *_ in PLANS]},
    )
    op.execute("DROP TABLE specialties")
