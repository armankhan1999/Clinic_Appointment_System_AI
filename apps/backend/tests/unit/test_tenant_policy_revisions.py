"""Tenant revisions 0007 to 0009 stop before any statement when their target is not ready (P2-S04-T04, T05).

Their effect on the catalog is proven on Postgres by tests/integration/test_tenant_policies.py.
"""

import importlib.util
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

from clinic.config import SchemaSet

from .test_config import make_settings

VERSIONS = Path(__file__).resolve().parents[2] / "migrations" / "tenant" / "versions"
NEW_ROLES = {"clinic_test_agent_state", "clinic_test_analytics_ro"}


class RecordingOp:
    """Alembic's `op` with a catalog that holds `roles` only; it records every statement the revision runs."""

    def __init__(self, schema_set: SchemaSet, roles: set[str]) -> None:
        self.statements: list[str] = []
        self._roles = roles
        self._config = SimpleNamespace(
            attributes={"schema": schema_set.tenant_schema, "schema_set": schema_set}
        )

    def get_context(self) -> Any:
        return SimpleNamespace(config=self._config)

    def get_bind(self) -> Any:
        rows = SimpleNamespace(scalars=lambda: list(self._roles))
        return SimpleNamespace(execute=lambda *_: rows)

    def execute(self, statement: str) -> None:
        self.statements.append(statement)


def load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(f"revision_{name}", VERSIONS / f"{name}.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_a_cluster_without_the_phase_2_roles_is_refused_before_any_statement(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    revision = load("0007_tenant_policies")
    schema_set = SchemaSet.named(make_settings(), "test")
    op = RecordingOp(schema_set, {"clinic_test_app", "clinic_test_gateway", "clinic_test_maintenance"})
    monkeypatch.setattr(revision, "op", op)
    with pytest.raises(RuntimeError, match=r"bootstrap_phase2\.sql") as caught:
        revision.upgrade()
    assert all(role in str(caught.value) for role in NEW_ROLES)
    assert op.statements == []


@pytest.mark.parametrize("direction", ["upgrade", "downgrade"])
@pytest.mark.parametrize(
    ("name", "field"),
    [
        ("0007_tenant_policies", "app_role"),
        ("0007_tenant_policies", "maintenance_role"),
        ("0007_tenant_policies", "agent_state_role"),
        ("0007_tenant_policies", "analytics_ro_role"),
        ("0008_drop_app_access", "app_role"),
        ("0009_force_tenant_rls", "tenant_schema"),
    ],
)
def test_an_unsafe_name_never_reaches_a_statement(
    monkeypatch: pytest.MonkeyPatch, name: str, field: str, direction: str
) -> None:
    revision = load(name)
    names = {**vars(SchemaSet.named(make_settings(), "test")), field: "clinic_app; drop role x\n"}
    op = RecordingOp(SchemaSet(**names), set())
    monkeypatch.setattr(revision, "op", op)
    with pytest.raises(ValueError, match="unsafe identifier"):
        getattr(revision, direction)()
    assert op.statements == []
