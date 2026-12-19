"""Appointment references without a database (P2-S04-T10; data LLD 1.2, 3.4, 4.3).

Every path that inserts an appointment takes its reference from `clinic.shared.db.counters`; the guard below
fails when one leaves `ref` to the column default, which belongs to the previous release until contract
revision 0029 drops it. The Postgres side is in tests/integration/test_appointment_refs.py.
"""

import ast
import re
from dataclasses import replace
from pathlib import Path
from typing import NoReturn, cast
from uuid import UUID, uuid4

import httpx
import pytest
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.api.app import create_app
from clinic.api.deps import SESSION_COOKIE, ApiServices
from clinic.config import DbTarget
from clinic.db.session import make_engine
from clinic.services.staff_auth import StaffAuthService, StaffPrincipal, csrf_token_for
from clinic.services.staff_ops import StaffOpsService
from clinic.shared.db.counters import MissingCounterError, allocate_appointment_ref, format_reference
from clinic.shared.errors import MissingTenantContext

from ..phase1_roles import phase1_access
from .test_config import make_settings
from .test_session_settings_guard import string_literals

BACKEND = Path(__file__).resolve().parents[2]
TENANT_B_ID = UUID("0190a5f2-0000-7000-8000-00000000000b")


@pytest.mark.parametrize(
    ("number", "reference"),
    [(1, "APT-000001"), (123, "APT-000123"), (999_999, "APT-999999"), (1_000_000, "APT-1000000")],
)
def test_a_reference_is_the_prefix_a_hyphen_and_at_least_six_digits(number: int, reference: str) -> None:
    assert format_reference("APT", number) == reference


async def test_a_session_outside_a_unit_of_work_gets_no_reference() -> None:
    """The tenant is the transaction's own; without one nothing is allocated and nothing connects."""
    settings = make_settings(db_ssl="disable")
    engine = make_engine(DbTarget.test(settings), settings, null_pool=True)
    connects: list[object] = []
    event.listen(engine.sync_engine, "do_connect", lambda *args: connects.append(args))
    try:
        async with AsyncSession(engine) as session:
            with pytest.raises(MissingTenantContext):
                await allocate_appointment_ref(session)
    finally:
        await engine.dispose()
    assert connects == []


# --- a missing counter reaches staff as the existing generic failure ---


class SignedIn:
    async def authenticate(self, _token: str, *, touch: bool) -> StaffPrincipal:
        return StaffPrincipal(
            uuid4(), "reception1", "Reception", "receptionist", uuid4(), access=phase1_access("receptionist")
        )


class NoCounter:
    async def book(self, *_args: object, **_kwargs: object) -> NoReturn:
        raise MissingCounterError(TENANT_B_ID, "appointment")


async def test_a_missing_counter_answers_the_generic_500_without_naming_the_tenant() -> None:
    app = create_app(make_settings())
    services: ApiServices = app.state.services
    app.state.services = replace(
        services, auth=cast(StaffAuthService, SignedIn()), ops=cast(StaffOpsService, NoCounter())
    )
    token = "session-token-for-unit-test"
    body = {"doctor_id": str(uuid4()), "start": "2030-01-08T10:00:00+05:30", "patient": {"id": str(uuid4())}}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver", cookies={SESSION_COOKIE: token}
    ) as client:
        response = await client.post(
            "/api/v1/appointments", json=body, headers={"X-CSRF-Token": csrf_token_for(token)}
        )
    assert response.status_code == 500, response.text
    error = response.json()["error"]
    assert (error["code"], error["message"]) == ("ERROR", "Something went wrong. Please try again.")
    assert str(TENANT_B_ID) not in response.text
    assert "counter" not in response.text


# --- guard: no insert path relies on the column default ---

# The application, its scripts and the E2E fixtures, which write to the dev schema. Test factories may use
# the default: they stand for rows the previous release wrote.
SCANNED = (
    *sorted((BACKEND / "src" / "clinic").rglob("*.py")),
    *sorted((BACKEND / "scripts").glob("*.py")),
    *sorted((BACKEND / "tests" / "e2e_support").glob("*.py")),
)
_RAW_INSERT = re.compile(r"\binsert\s+into\s+[\w.\"?]*\bappointments\b", re.IGNORECASE)


def _is_appointment(node: ast.expr, names: set[str]) -> bool:
    if isinstance(node, ast.Attribute):  # models.Appointment, Appointment.__table__
        return node.attr == "Appointment" or _is_appointment(node.value, names)
    return isinstance(node, ast.Name) and node.id in names


def inserts_without_a_reference(source: str) -> list[str]:
    """Each place that builds an Appointment without `ref=`, or inserts into appointments another way."""
    tree = ast.parse(source)
    names = {
        alias.asname or alias.name  # from clinic.db.models import Appointment as A
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom)
        for alias in node.names
        if alias.name == "Appointment"
    }
    found: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        called = ast.unparse(node.func)
        if called in names or called.endswith(".Appointment"):
            if not any(keyword.arg == "ref" for keyword in node.keywords):
                found.append(f"line {node.lineno}: {called}() without ref=")
        elif "insert" in called.rpartition(".")[2]:
            # Core and bulk inserts: each row needs its own reference, and no path here has a reason for them.
            owner = [node.func.value] if isinstance(node.func, ast.Attribute) else []
            if any(_is_appointment(target, names) for target in (*node.args, *owner)):
                found.append(f"line {node.lineno}: {called}()")
    found += ["raw SQL insert" for literal in string_literals(source) if _RAW_INSERT.search(literal)]
    return found


@pytest.mark.parametrize(
    "statement",
    [
        "session.add(Appointment(patient_id=p, doctor_id=d))",
        "session.add(Row(patient_id=p))",
        "session.add(models.Appointment(patient_id=p))",
        "session.execute(insert(Appointment).values(patient_id=p))",
        "session.execute(pg_insert(Appointment).values(patient_id=p))",
        "session.execute(Appointment.__table__.insert().values(patient_id=p))",
        "session.bulk_insert_mappings(Appointment, rows)",
        "session.execute(text('INSERT INTO appointments (patient_id) VALUES (:p)'))",
        "session.execute(text(f'insert into \"{schema}\".appointments (patient_id) values (:p)'))",
    ],
)
def test_the_guard_catches_an_insert_that_would_use_the_default(statement: str) -> None:
    source = f"from clinic.db.models import Appointment, Appointment as Row\n{statement}\n"
    assert len(inserts_without_a_reference(source)) == 1


@pytest.mark.parametrize(
    "statement",
    [
        "session.add(Appointment(ref=await allocate_appointment_ref(session), patient_id=p))",
        "session.scalars(select(Appointment).where(Appointment.ref == ref))",
        "session.execute(insert(Reminder).values(appointment_id=a))",
        "parts.insert(0, part)",
        "'Insert the appointments into the calendar.'",
    ],
)
def test_the_guard_allows_a_referenced_appointment_and_other_statements(statement: str) -> None:
    source = f"from clinic.db.models import Appointment\nasync def f() -> None:\n    {statement}\n"
    assert inserts_without_a_reference(source) == []


def test_no_path_inserts_an_appointment_without_its_own_reference() -> None:
    assert SCANNED
    offenders = [
        f"{path.relative_to(BACKEND).as_posix()}: {found}"
        for path in SCANNED
        for found in inserts_without_a_reference(path.read_text(encoding="utf-8"))
    ]
    assert offenders == []
