"""Tenant revision 0007 stops before any statement when its target is not ready (P2-S04-T04).

Its effect on the catalog is proven on Postgres by tests/integration/test_tenant_policies.py.
"""

import importlib.util
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

from clinic.config import SchemaSet

from .test_config import make_settings

REVISION = (
    Path(__file__).resolve().parents[2] / "migrations" / "tenant" / "versions" / "0007_tenant_policies.py"
)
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


@pytest.fixture
def revision() -> ModuleType:
    spec = importlib.util.spec_from_file_location("revision_0007", REVISION)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_a_cluster_without_the_phase_2_roles_is_refused_before_any_statement(
    revision: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    schema_set = SchemaSet.named(make_settings(), "test")
    op = RecordingOp(schema_set, {"clinic_test_app", "clinic_test_gateway", "clinic_test_maintenance"})
    monkeypatch.setattr(revision, "op", op)
    with pytest.raises(RuntimeError, match=r"bootstrap_phase2\.sql") as caught:
        revision.upgrade()
    assert all(role in str(caught.value) for role in NEW_ROLES)
    assert op.statements == []


@pytest.mark.parametrize("direction", ["upgrade", "downgrade"])
@pytest.mark.parametrize("field", ["app_role", "maintenance_role", "agent_state_role", "analytics_ro_role"])
def test_an_unsafe_role_name_never_reaches_a_statement(
    revision: ModuleType, monkeypatch: pytest.MonkeyPatch, field: str, direction: str
) -> None:
    names = {**vars(SchemaSet.named(make_settings(), "test")), field: "clinic_app; drop role x\n"}
    op = RecordingOp(SchemaSet(**names), set())
    monkeypatch.setattr(revision, "op", op)
    with pytest.raises(ValueError, match="unsafe identifier"):
        getattr(revision, direction)()
    assert op.statements == []
