"""Tenant revisions 0005 and 0006 never print a key violation's values (rule M-14; security review L1).

Their counts are the detector; a row written after them can still break a key while an index is built or a
constraint validated, and the driver's message carries that row's values in its DETAIL.
"""

import importlib.util
import traceback
from pathlib import Path
from types import ModuleType

import pytest
from sqlalchemy.exc import IntegrityError, OperationalError

VERSIONS = Path(__file__).resolve().parents[2] / "migrations" / "tenant" / "versions"
REVISIONS = ("0005_tenant_keys.py", "0006_tenant_fks.py")
PHONE = "+12025550131"


def load(file_name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(f"revision_{file_name[:4]}", VERSIONS / file_name)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class DriverError(Exception):
    sqlstate = "23505"


class FailingOp:
    def __init__(self, error: Exception) -> None:
        self.error = error

    def execute(self, statement: str) -> None:
        raise self.error


def duplicate_key(statement: str) -> IntegrityError:
    detail = f"could not create unique index\nDETAIL:  Key (phone)=({PHONE}) is duplicated."
    return IntegrityError(statement, None, DriverError(detail))


@pytest.mark.parametrize("file_name", REVISIONS)
def test_a_key_violation_names_the_step_and_sqlstate_only(
    monkeypatch: pytest.MonkeyPatch, file_name: str
) -> None:
    module = load(file_name)
    statement = "CREATE UNIQUE INDEX CONCURRENTLY uq_patients_phone ON patients (phone)"
    monkeypatch.setattr(module, "op", FailingOp(duplicate_key(statement)))
    run = module._Run("downgrade", "clinic_test")

    with pytest.raises(RuntimeError) as caught:
        run.execute(statement, "built uq_patients_phone")

    message = str(caught.value)
    assert "'built uq_patients_phone'" in message
    assert "SQLSTATE 23505" in message
    assert caught.value.__cause__ is None
    assert caught.value.__suppress_context__
    rendered = "".join(traceback.format_exception(caught.value))
    assert PHONE not in rendered
    assert "DETAIL" not in rendered
    assert run.done == []


@pytest.mark.parametrize("file_name", REVISIONS)
def test_other_database_errors_pass_through(monkeypatch: pytest.MonkeyPatch, file_name: str) -> None:
    module = load(file_name)
    timeout = OperationalError(
        "ALTER TABLE patients ...", None, DriverError("canceling statement due to lock timeout")
    )
    monkeypatch.setattr(module, "op", FailingOp(timeout))

    with pytest.raises(OperationalError):
        module._Run("upgrade", "clinic_test").execute("ALTER TABLE patients ...", "attached a key")
